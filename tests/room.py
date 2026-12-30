"""A pretend room, for testing whole conversations without speakers, a microphone or a real brain.

The person's lines are synthesized speech. The microphone hears them plus
Kuluchi's own voice, delayed and echoing off the walls, just like on a laptop.
Everything else is the real thing: echo canceller, wake word, transcriber,
turn detection, voice and conversation.
"""

from __future__ import annotations

import asyncio
import ctypes
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from kuluchi.approval import Approval, Brake
from kuluchi.audio import Audio
from kuluchi.config import Settings
from kuluchi.conversation import Conversation
from kuluchi.listening import Ears
from kuluchi.memory import Reminders
from kuluchi.power import full_speed
from kuluchi.speech import HEARING_RATE, SPEAKING_RATE, Voice


def to_hearing_rate(audio: np.ndarray, rate: int = SPEAKING_RATE) -> np.ndarray:
    count = round(len(audio) * HEARING_RATE / rate)
    spectrum = np.fft.rfft(audio)[: count // 2 + 1]
    return (np.fft.irfft(spectrum, count) * (count / len(audio))).astype(np.float32)


class Room(threading.Thread):
    """Plays the parts of the speaker, the air and the microphone, in real time."""

    def __init__(self, audio: Audio, echo: float, distortion: float) -> None:
        super().__init__(daemon=True)
        self.audio = audio
        self._distortion = distortion  # small speakers played loud don't reproduce sound faithfully
        rng = np.random.default_rng(1)
        walls = np.exp(-np.arange(1600) / 260) * rng.normal(size=1600)
        self._walls = echo * walls / np.sqrt(np.sum(walls**2))
        self._echo = np.zeros(1600 + 1280)  # Kuluchi's voice on its way to the microphone, 80 ms behind
        self._speech = np.zeros(0, np.float32)
        self._rng = rng
        self._lock = threading.Lock()
        self.running = True
        self.talking_until = 0.0
        self.sound: list[tuple[float, float]] = []  # (time, loudness) of what Kuluchi played

    def say(self, line: np.ndarray) -> None:
        with self._lock:
            self._speech = np.concatenate([self._speech, line])
            self.talking_until = time.monotonic() + len(self._speech) / HEARING_RATE

    def run(self) -> None:
        # Windows gives real audio threads priority too.
        ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), 15)
        frames, step = 2 * SPEAKING_RATE // 100, 2 * HEARING_RATE // 100
        due = time.perf_counter()
        while self.running:
            out = np.zeros((frames, 1), np.float32)
            self.audio._to_speaker(out, frames, None, None)
            self.sound.append((time.monotonic(), float(np.abs(out).max())))
            played = np.interp(np.arange(step) * frames / step, np.arange(frames), out[:, 0])
            if self._distortion:
                played = np.tanh(played * self._distortion) / self._distortion
            self._echo = np.concatenate([self._echo, played])[-(1600 + 1280 + step) :]
            heard = np.convolve(self._echo[: 1600 + step], self._walls, "valid")[-step:]
            with self._lock:
                speech, self._speech = self._speech[:step], self._speech[step:]
            heard[: len(speech)] += speech
            heard += self._rng.normal(0, 0.0008, step)
            block = (np.clip(heard, -1, 1) * 32767).astype(np.int16)[:, None]
            self.audio._from_microphone(block, step, None, None)
            due += 0.02
            time.sleep(max(0.0, due - time.perf_counter()))

    def quiet_since(self, when: float) -> float:
        """How many seconds after `when` Kuluchi fell silent (for at least 0.3 s)."""
        last = when
        for at, loudness in self.sound:
            if at < when or loudness < 0.004:
                continue
            if at - last > 0.3:
                break
            last = at
        return last - when

    def longest_pause(self, start: float, end: float) -> float:
        """The longest silence between things Kuluchi said in that time."""
        loud = [at for at, loudness in self.sound if start <= at <= end and loudness > 0.004]
        return max((b - a for a, b in zip(loud, loud[1:])), default=0.0)


class PretendBrain:
    """Gives canned replies, written out word by word."""

    def __init__(self, replies: dict[str, str]) -> None:
        self._replies = replies
        self.does = {}  # what he does on the PC before he replies
        self.asked: list[str] = []
        self.interrupted = self.woken = 0
        self.used: list[str] = []  # the models that were chosen
        self._busy = False

    async def ask(self, message: str, urdu: bool = False):
        self.asked.append(message)
        self._busy = True
        await asyncio.sleep(0.3)
        said = message.rpartition(") ")[2].lower()  # without the notes from his own software
        reply = next((r for key, r in self._replies.items() if key in said), "[quiet]")
        for work in (work for key, work in self.does.items() if key in said):
            await asyncio.to_thread(work)
        for word in reply.split(" "):
            yield word + " "
            await asyncio.sleep(0.02)
        self._busy = False

    async def interrupt(self) -> None:
        self.interrupted += self._busy
        self._busy = False

    async def tidy_up(self) -> None:
        pass

    def wake(self) -> None:
        self.woken += 1

    async def use(self, choice: str) -> None:
        self.used.append(choice)


class NoCanceller:
    """An echo canceller that does nothing."""

    def process_stream(self, step) -> None:
        pass

    def process_reverse_stream(self, step) -> None:
        pass


class Stage:
    """Sets everything up once (the models take a few seconds to load), then runs scenes."""

    def __init__(self, brain, settings: Settings | None = None, person: str = "F5") -> None:
        full_speed(True)
        self.settings = settings or Settings(follow_up_seconds=4)
        self.brain, self.brake = brain, Brake()
        self.echo, self.distortion, self.canceller = 0.5, 0.0, True
        self.voice = Voice(self.settings.voice)
        self.person = person
        self._lines: dict[str, np.ndarray] = {}
        self._folder = tempfile.TemporaryDirectory()  # removed when the tests are over
        self.states: list[tuple[float, str]] = []
        self.captions: list[str] = []
        self.vigil = ""

    def rehearse(self, *lines: str) -> None:
        """Prepares the person's lines, so that doing so can't slow down a scene. Urdu ones are in Devanagari."""
        for text in lines:
            np.random.seed(1)  # the voice says a line a little differently each time, and now and then it would be misheard
            samples, rate = self.voice._engine(text, self.person, 0.95, False)
            samples = to_hearing_rate(np.asarray(samples), rate)
            loud = np.flatnonzero(np.abs(samples) > 0.01)
            samples = samples[loud[0] : loud[-1] + 800]
            self._lines[text] = samples * 0.07 / np.sqrt(np.mean(samples**2))

    def _show(self, state: str | None = None, you: str | None = None, vigil: str | None = None) -> None:
        if state and (not self.states or self.states[-1][1] != state):
            self.states.append((time.monotonic(), state))
        if you:
            self.captions.append(you)
        self.vigil = self.vigil if vigil is None else vigil

    @property
    def state(self) -> str:
        return self.states[-1][1] if self.states else ""

    async def run(self, scene) -> None:
        ears = self.ears = Ears(self.settings)
        self.audio = Audio(ears.hear)
        from livekit.rtc import AudioProcessingModule

        self.audio._canceller = AudioProcessingModule(
            echo_cancellation=True, noise_suppression=False, high_pass_filter=True, auto_gain_control=True
        )
        if not self.canceller:
            self.audio._canceller = NoCanceller()
        self.room = Room(self.audio, self.echo, self.distortion)
        reminders = Reminders(Path(self._folder.name) / "reminders.json")
        self.talk = Conversation(
            self.settings, self.audio, ears, self.voice, self.brain, Approval(), reminders, self._show, brake=self.brake
        )
        ears.start()
        self.room.start()
        running = asyncio.create_task(self.talk.run())
        try:
            await scene(self)
        finally:
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
            self.room.running = False
            ears.stop()

    # ---- stage directions ----

    async def say(self, text: str) -> float:
        """The person says something. Returns when they finished."""
        self.room.say(self._lines[text])
        while time.monotonic() < self.room.talking_until:
            await asyncio.sleep(0.01)
        return time.monotonic()

    async def until(self, state: str, within: float = 15) -> float:
        """Waits for a state, and returns how long that took."""
        start = time.monotonic()
        while self.state != state:
            if time.monotonic() - start > within:
                raise AssertionError(f"still {self.state!r}, not {state!r}, after {within} s")
            await asyncio.sleep(0.01)
        return time.monotonic() - start

    async def until_asked(self, times: int, within: float = 6) -> None:
        """Waits until the brain has been asked this many times."""
        async with asyncio.timeout(within):
            while len(self.brain.asked) < times:
                await asyncio.sleep(0.01)
