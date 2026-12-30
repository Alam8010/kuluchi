"""Microphone and speaker, with echo cancellation, and turning other sounds down.

Kuluchi listens while he talks, so that you can interrupt him. On laptop
speakers the microphone then hears Kuluchi too. WebRTC's echo canceller (the one
video calls use) is told exactly what is being played and removes it, which
leaves your voice.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import sounddevice as sd
from livekit.rtc import AudioFrame, AudioProcessingModule

from .speech import HEARING_RATE, SPEAKING_RATE, SpeechDetector

log = logging.getLogger("kuluchi.audio")

_MIC_STEP = HEARING_RATE // 100  # the echo canceller works in 10 ms steps
_SPEAKER_STEP = SPEAKING_RATE // 100
_FADE = 1 / (0.04 * SPEAKING_RATE)  # 40 ms fades: quick, but no clicks
_REWIND = int(0.25 * SPEAKING_RATE)


@dataclass(eq=False)
class Clip:
    """One piece of speech (or a sound), and how much of it has been played."""

    text: str
    samples: np.ndarray
    played: int = 0

    def heard(self, ahead: int = 0) -> str:
        """The words that have come out of the speaker so far, and maybe a few of the next ones."""
        words = self.text.split()
        return " ".join(words[: round(len(words) * self.played / max(1, len(self.samples))) + ahead])


class Audio:
    """Delivers cleaned-up microphone audio in 32 ms chunks, and plays clips.

    `on_chunk` gets each chunk, and how loud Kuluchi himself was at that moment. It
    is called from the audio thread, so it should hand them over and return.
    """

    def __init__(self, on_chunk: Callable[[np.ndarray, float], None], microphone: str = "", speaker: str = "") -> None:
        self._on_chunk = on_chunk
        self._wanted = {"input": microphone, "output": speaker}
        self.is_open = self.resting = False
        self.microphone_on = True
        self._speaker: sd.OutputStream | None = None
        self._microphone: sd.InputStream | None = None
        self._opened_with = ("", "")
        self._changing = threading.RLock()  # PortAudio can't open or close two things at once

        self._lock = threading.Lock()
        self._clips: deque[Clip] = deque()
        self._finished: list[Clip] = []
        self._gain = 1.0
        self._paused = False
        self._dropping = False

        self._pending = np.zeros(0, np.float32)
        self._last_mic = 0.0  # when the microphone last delivered something,
        self._last_signal = 0.0  # and when that was more than pure silence
        self.speaker_level = 0.0
        self.microphone_level = 0.0

    # ---- opening and closing ----

    def open(self) -> None:
        if os.environ.get("KULUCHI_SILENT"):  # for trying out the finished program without a sound
            raise RuntimeError("KULUCHI_SILENT is set")
        with self._changing:
            self._opened_with = _default_devices()
            self._canceller = AudioProcessingModule(
                echo_cancellation=True, noise_suppression=False, high_pass_filter=True, auto_gain_control=True
            )
            try:
                self._speaker = sd.OutputStream(
                    device=self._device("output"), samplerate=SPEAKING_RATE, channels=1, dtype="float32",
                    blocksize=2 * _SPEAKER_STEP, latency=0.08, extra_settings=_any_rate(), callback=self._to_speaker,
                )  # fmt: skip
                self._speaker.start()
                if self.microphone_on:
                    self._open_microphone()
            except Exception:
                self.close()
                raise
            self.is_open = True
            streams = filter(None, (self._microphone, self._speaker))
            log.info("audio open: %s", [sd.query_devices(s.device)["name"] for s in streams])

    def _open_microphone(self) -> None:
        self._microphone = sd.InputStream(
            device=self._device("input"), samplerate=HEARING_RATE, channels=1, dtype="int16",
            blocksize=2 * _MIC_STEP, latency=0.04, extra_settings=_any_rate(), callback=self._from_microphone,
        )  # fmt: skip
        self._canceller.set_stream_delay_ms(int(1000 * (self._microphone.latency + self._speaker.latency)))
        self._last_mic = self._last_signal = time.monotonic()
        self._microphone.start()

    def use_microphone(self, on: bool) -> None:
        """Lets go of the microphone completely, or takes it back."""
        with self._changing:
            self._last_mic = time.monotonic()
            self.microphone_on = on
            if self._microphone and not on:
                self._microphone.close(ignore_errors=True)
                self._microphone = None
            elif self.is_open and not self._microphone and on:
                try:
                    self._open_microphone()
                except (RuntimeError, sd.PortAudioError):
                    self.close()  # everything will be opened again

    def close(self) -> None:
        with self._changing:
            self.is_open = False
            streams, self._microphone, self._speaker = (self._microphone, self._speaker), None, None
            for stream in filter(None, streams):
                with contextlib.suppress(sd.PortAudioError):
                    stream.close(ignore_errors=True)

    def rest(self, on: bool) -> None:
        """Lets go of the microphone and the speaker, so that the PC can sleep."""
        self.resting = on
        if on:
            self.close()

    def reopen(self) -> None:
        with self._changing:
            self.close()
            sd._terminate()  # PortAudio only notices new devices when it restarts
            sd._initialize()
            self.open()

    def needs_reopening(self) -> bool:
        """True at first, when headphones are plugged in or out, and if the microphone stopped delivering."""
        if self.resting:
            return False
        stuck = self.microphone_on and time.monotonic() - self._last_mic > 3
        return not self.is_open or stuck or _default_devices() != self._opened_with

    @property
    def hears_nothing_at_all(self) -> bool:
        """A working microphone always picks up a little noise. Pure silence means it is off or blocked."""
        return self.is_open and self.microphone_on and time.monotonic() - self._last_signal > 3

    def _device(self, kind: str) -> int:
        api = next(a for a in sd.query_hostapis() if a["name"] == "Windows WASAPI")
        wanted = self._wanted[kind].lower()
        if wanted:
            for index in api["devices"]:
                device = sd.query_devices(index)
                if wanted in device["name"].lower() and device[f"max_{kind}_channels"]:
                    return index
            log.warning("no %s device matches %r; using the Windows default", kind, wanted)
        index = api[f"default_{kind}_device"]
        if index < 0:
            raise RuntimeError("No microphone was found." if kind == "input" else "No speaker was found.")
        return index

    # ---- microphone ----

    def _from_microphone(self, block: np.ndarray, frames: int, when, status) -> None:
        self._last_mic = time.monotonic()
        if block.any():
            self._last_signal = self._last_mic
        for start in range(0, frames, _MIC_STEP):
            step = AudioFrame(bytearray(block[start : start + _MIC_STEP]), HEARING_RATE, 1, _MIC_STEP)
            self._canceller.process_stream(step)
            clean = np.frombuffer(step.data, np.int16).astype(np.float32) / 32768
            self._pending = np.concatenate([self._pending, clean])
        while len(self._pending) >= SpeechDetector.CHUNK:
            chunk, self._pending = self._pending[: SpeechDetector.CHUNK], self._pending[SpeechDetector.CHUNK :]
            self.microphone_level = float(np.sqrt(np.mean(chunk**2)))
            self._on_chunk(chunk, self.speaker_level)

    # ---- speaker ----

    def play(self, clip: Clip) -> None:
        with self._lock:
            if self._dropping:
                self._clips.clear()
                self._dropping = False
            self._clips.append(clip)

    def pause(self) -> None:
        """Goes quiet but remembers the place, for when someone may be starting to talk."""
        with self._lock:
            self._paused = True

    def resume(self) -> None:
        """Carries on from a moment before the pause."""
        with self._lock:
            if self._paused and self._clips:
                self._clips[0].played = max(0, self._clips[0].played - _REWIND)
            self._paused = False

    def stop(self) -> None:
        """Goes quiet for good, and forgets what was still to come."""
        with self._lock:
            self._finished.clear()
            self._dropping = bool(self._clips)
            self._paused = False

    def heard(self, ahead: int = 0) -> str:
        """The words that have come out of the speaker since the last reply began, and maybe a few of the next ones."""
        with self._lock:
            current = [c.heard(ahead) for c in list(self._clips)[:1]] if not self._dropping else []
            return " ".join(filter(None, [c.text for c in self._finished] + current))

    def saying(self) -> str:
        """The sentence being spoken right now."""
        with self._lock:
            return self._clips[0].text if self._clips and not self._dropping else ""

    def seconds_left(self) -> float:
        with self._lock:
            left = sum(len(c.samples) - c.played for c in self._clips)
            return 0.0 if self._dropping else left / SPEAKING_RATE

    @property
    def busy(self) -> bool:
        """Is there still something to say (even if paused)?"""
        with self._lock:
            return bool(self._clips) and not self._dropping

    def _to_speaker(self, out: np.ndarray, frames: int, when, status) -> None:
        with self._lock:
            block = self._next_block(frames)
        out[:, 0] = block
        self.speaker_level = float(np.sqrt(np.mean(block**2)))
        # Tell the echo canceller what is about to be heard.
        played = (np.clip(block, -1, 1) * 32767).astype(np.int16)
        for start in range(0, frames, _SPEAKER_STEP):
            step = AudioFrame(bytearray(played[start : start + _SPEAKER_STEP]), SPEAKING_RATE, 1, _SPEAKER_STEP)
            self._canceller.process_reverse_stream(step)

    def _next_block(self, frames: int) -> np.ndarray:
        block = np.zeros(frames, np.float32)
        quiet = self._paused or self._dropping
        if quiet and self._gain == 0:
            if self._dropping:
                self._clips.clear()
            return block
        filled = 0
        while filled < frames and self._clips:
            clip = self._clips[0]
            piece = clip.samples[clip.played : clip.played + frames - filled]
            block[filled : filled + len(piece)] = piece
            clip.played += len(piece)
            filled += len(piece)
            if clip.played >= len(clip.samples):
                self._finished.append(self._clips.popleft())
        steps = np.arange(1, frames + 1) * _FADE
        ramp = np.maximum(0, self._gain - steps) if quiet else np.minimum(1, self._gain + steps)
        self._gain = float(ramp[-1])
        return block * ramp


class OtherSounds(threading.Thread):
    """Turns music and videos down while you and Kuluchi talk, and back up afterwards.

    Windows remembers each app's volume. So what was turned down is written to
    a file as well: if Kuluchi is cut off in the middle, or the app is closed,
    its volume is put right as soon as possible.
    """

    SHARE = 0.2  # how much of their volume other apps keep

    def __init__(self, record: Path) -> None:
        super().__init__(name="other sounds", daemon=True)
        self._record = record
        self._lowered: dict[str, tuple[float, float]] = {}  # app: (its volume, what it was turned down to)
        if record.exists():
            self._lowered = {app: tuple(pair) for app, pair in json.loads(record.read_text(encoding="utf-8")).items()}
        self._quiet = self._stopping = False
        self._changed = threading.Event()

    def quieten(self) -> None:
        self._quiet = True
        self._changed.set()

    def restore(self) -> None:
        self._quiet = False
        self._changed.set()

    def stop(self) -> None:
        self._stopping = True
        self.restore()
        self.join(3)

    def run(self) -> None:
        import comtypes

        comtypes.CoInitialize()
        while not self._stopping:
            self._adjust()
            # Look again every few seconds: music may start in the middle, or a closed app come back.
            self._changed.wait(5 if self._quiet or self._lowered else None)
            self._changed.clear()
        self._adjust()

    def _adjust(self) -> None:
        from comtypes import COMError
        from pycaw.pycaw import AudioUtilities

        before = dict(self._lowered)
        try:
            for session in AudioUtilities.GetAllSessions():
                app, volume = session.Identifier, session.SimpleAudioVolume
                playing = session.State == 1 and session.ProcessId not in (0, os.getpid())
                now = volume.GetMasterVolume()
                if self._quiet and playing and app not in self._lowered:
                    self._lowered[app] = (now, now * self.SHARE)
                    self._remember()
                    volume.SetMasterVolume(now * self.SHARE, None)
                elif not self._quiet and app in self._lowered:
                    original, lowered = self._lowered.pop(app)
                    if abs(now - lowered) < 0.01:  # otherwise someone has changed it since: leave it
                        volume.SetMasterVolume(original, None)
        except (COMError, OSError):
            log.warning("couldn't adjust other apps' volume", exc_info=True)
        if self._lowered != before:
            self._remember()

    def _remember(self) -> None:
        self._record.parent.mkdir(parents=True, exist_ok=True)
        self._record.write_text(json.dumps(self._lowered), encoding="utf-8")


def _any_rate() -> sd.WasapiSettings:
    """Lets Windows convert between our sample rates and channels and those of the device."""
    return sd.WasapiSettings(auto_convert=True)


def _default_devices() -> tuple[str, str]:
    """Windows' ids for the default microphone and speaker, to notice when they change."""
    import comtypes
    from pycaw.pycaw import AudioUtilities

    comtypes.CoInitialize()
    try:
        ids = []
        for flow in (1, 0):  # microphone, speaker
            try:
                enumerator = AudioUtilities.GetDeviceEnumerator()
                ids.append(enumerator.GetDefaultAudioEndpoint(flow, 0).GetId())
            except comtypes.COMError:
                ids.append("")
        return ids[0], ids[1]
    finally:
        comtypes.CoUninitialize()


def chime() -> np.ndarray:
    """The soft two-note sound that means "go ahead, I'm listening"."""
    t = np.arange(int(0.16 * SPEAKING_RATE)) / SPEAKING_RATE
    tones = [np.sin(2 * np.pi * f * t) * np.exp(-t * 22) * np.minimum(1, t * 300) for f in (659.3, 987.8)]
    gap = int(0.09 * SPEAKING_RATE)
    sound = np.zeros(gap + len(t), np.float32)
    sound[: len(t)] += tones[0].astype(np.float32)
    sound[gap:] += tones[1].astype(np.float32)
    return sound * 0.12
