"""Works out when someone is talking to Kuluchi, and when they have finished.

It runs on its own thread, so Kuluchi never misses a word while he thinks or
talks. It reports Woke, Started, Nothing and Heard (see events.py).

While he sleeps, he pays attention only when somebody begins to talk. The first
two seconds of that are turned into text, here on this PC, to see whether it was
"Hey Kuluchi" or "Hey Chicken". If not, sound and text are forgotten at once:
nothing of it is kept, written to the log or sent anywhere.
"""

from __future__ import annotations

import ctypes
import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace

import numpy as np

from . import words
from .config import Settings
from .events import Heard, Nothing, Started, Woke
from .hearing_urdu import UrduTranscriber
from .power import full_speed
from .speech import HEARING_RATE, SpeechDetector, Transcriber, TurnDetector, goes_up

log = logging.getLogger("kuluchi.listening")

_STEP = SpeechDetector.CHUNK / HEARING_RATE  # 32 ms


class Ears(threading.Thread):
    PAUSE = 0.2  # this much silence is worth asking "was that the end?"
    A_MOMENT = 0.7  # how long to wait when more may follow, but probably won't
    CALL = 1.9  # his name comes within the first so many seconds of what somebody says
    SURE = -0.25  # how sure the English recogniser is when it was English; see Transcriber
    BREATH = 0.3  # after a pause as long as this, the next words may be the beginning of something new
    LEAD_IN = 0.5  # sound kept from just before someone was noticed talking
    LONG = 8.0  # stretches longer than this are transcribed as they go
    LONGEST = 90.0
    # What counts as someone talking: (this many 32 ms slices, of the latest so many, at least this speech-like).
    # If a noise or his own voice ever disturbs Kuluchi while he talks, `strictness` goes up a step.
    RULES = ((3, 5, 0.5), (5, 8, 0.6), (8, 10, 0.7), (14, 16, 0.8))
    DELAY = 0.4  # his voice may take this long to leave the speaker, cross the room and reach the microphone
    LIKENESS = 0.65  # between what he plays and what is picked up; above this, it's his own voice

    def __init__(self, settings: Settings) -> None:
        super().__init__(name="ears", daemon=True)
        self.report: Callable[[object], None] = lambda event: None
        self.is_his_own: Callable[[str, str], bool] = lambda text, other: False  # are these the words he is just saying?
        self._patience = settings.patience_seconds
        self._interruptible = settings.let_me_interrupt
        self._pool, self._urdu_pool = ThreadPoolExecutor(1, "transcriber"), ThreadPoolExecutor(1, "Urdu transcriber")
        urdu = self._urdu_pool.submit(UrduTranscriber) if settings.urdu else None
        self._vad, self._turn, self._transcribe = SpeechDetector(), TurnDetector(), Transcriber()
        self._transcribe_urdu = urdu.result() if urdu else None
        self._lately_urdu = False  # which language was spoken last
        self._chunks: queue.SimpleQueue[tuple[np.ndarray, float] | None] = queue.SimpleQueue()

        self.awake = False  # in a conversation: anything said counts, no wake word needed
        self.muted = False
        self.strictness = 0  # how hard it is to interrupt Kuluchi by voice

        self._recent: deque[tuple[np.ndarray, float]] = deque(maxlen=int(1.5 / _STEP))
        # How loud it was lately, from the microphone and from Kuluchi himself (that reaches back further).
        lately = int(1.5 / _STEP)
        self._picked_up = deque([0.0] * lately, maxlen=lately)
        self._played = deque([0.0] * (lately + int(self.DELAY / _STEP)), maxlen=lately + int(self.DELAY / _STEP))
        self._warned = 0.0
        self._clear()
        self._hang_up()

    def hear(self, chunk: np.ndarray, kuluchi: float = 0.0) -> None:
        """Takes the next 32 ms from the microphone, and how loud Kuluchi himself was at that moment."""
        self._chunks.put((chunk, kuluchi))

    def stop(self) -> None:
        self._chunks.put(None)

    def run(self) -> None:
        # Hearing "stop" must not have to wait while the next sentence is being prepared.
        ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), 2)
        while (item := self._chunks.get()) is not None:
            behind = self._chunks.qsize() * _STEP
            if behind > 0.4 and time.monotonic() - self._warned > 5:
                log.warning("listening is %.1f s behind", behind)
                self._warned = time.monotonic()
            if self.muted:
                self._recent.clear()
                self._clear()
                self._hang_up()
                continue
            try:
                self._step(*item)
            except Exception:
                log.exception("listening stumbled; starting this turn afresh")
                self._clear()
                self.report(Nothing())
        if self._transcribe_urdu:
            self._transcribe_urdu.close()

    # ---- one 32 ms step ----

    def _step(self, chunk: np.ndarray, kuluchi: float) -> None:
        speech = self._vad(chunk)
        self._recent.append((chunk, speech))
        self._picked_up.append(float(np.sqrt(np.mean(chunk**2))))
        self._played.append(kuluchi)
        over_kuluchi = max(list(self._played)[-int(0.5 / _STEP) :]) > 0.001
        if self._audio and (self.awake or self._named):
            self._follow(chunk, speech)
        elif self._audio:  # he went to sleep in the middle of it
            self._clear()
        elif self.awake and self._someone_is_talking(over_kuluchi):
            self._hang_up()
            self._begin(self.LEAD_IN, over_kuluchi)
            self.report(Started())
        elif not self.awake or over_kuluchi and (self.strictness or not self._interruptible):
            self._listen_for_name(chunk, speech, over_kuluchi)
        elif self._call:
            self._hang_up()

    # ---- waiting to be called ----

    def _hang_up(self) -> None:
        """Forgets what might have been a call."""
        self._call: list[tuple[np.ndarray, float]] = []
        self._call_pause = 0.0
        self._call_judged = 0.0  # up to where it has been checked, in seconds
        self._call_over = False  # it wasn't for him
        self._called: Future | None = None

    def _listen_for_name(self, chunk: np.ndarray, speech: float, over_kuluchi: bool) -> None:
        """Somebody talks while he sleeps. Is it "Hey Kuluchi" or "Hey Chicken"?"""
        if not self._call:
            needed, latest, level = self.RULES[0]
            if sum(speech >= level for _, speech in list(self._recent)[-latest:]) >= needed:
                self._call = list(self._recent)[-int(self.LEAD_IN / _STEP) :]
                full_speed(True)  # while he sleeps, he is slow, to spare the battery
            return
        self._call_pause = 0.0 if speech >= 0.35 else self._call_pause + _STEP
        if not self._call_over:
            self._call.append((chunk, speech))
        length = len(self._call) * _STEP
        if self._called and self._called.done():
            answer, self._called = self._called.result(), None
            if answer == "yes":
                self._answer_call(over_kuluchi)
                return
            self._call_over = answer == "no" or length > 2 * self.CALL
        if not self._called and not self._call_over and length - self._call_judged > 0.3:
            if self._call_pause >= self.PAUSE or length >= max(self.CALL, self._call_judged + 0.6):
                self._call_judged = length
                self._called = self._pool.submit(self._is_call, np.concatenate([chunk for chunk, _ in self._call]), over_kuluchi)
        if not self._called and self._call_pause >= (self.BREATH if self._call_over else 1.2):
            self._hang_up()
            if not self.awake:
                full_speed(False)

    def _is_call(self, audio: np.ndarray, over_kuluchi: bool) -> str:
        """ "yes", "no", or "maybe" if there was only a "Hey" so far."""
        started = time.perf_counter()
        text, sure = self._transcribe(audio)
        called = words.calls_him(text)
        # In Urdu, English ears hear nonsense, and aren't sure of it. Then the other recogniser may understand it better.
        # (They aren't sure of his own echo either, and listening to that twice would make him stumble.)
        unsure = sure < self.SURE and not over_kuluchi
        if not called and self._transcribe_urdu and (unsure or words.may_be_hey(text)):
            called = words.calls_him(self._urdu_pool.submit(self._listen_for_urdu, audio).result())
        if called:
            log.info("he was called; %.0f ms to be sure of it", 1000 * (time.perf_counter() - started))
        return "yes" if called else "maybe" if words.only_hey(text) else "no"

    def _answer_call(self, over_kuluchi: bool) -> None:
        """It was for him. What was said since then belongs to it, so he catches up with that."""
        call = self._call
        self._hang_up()
        self._clear()
        self._named, self._from_sleep, self._over_kuluchi = True, not self.awake, over_kuluchi
        self.report(Woke())
        self._audio = [call[0][0]]
        for chunk, speech in call[1:]:
            self._follow(chunk, speech)

    def _someone_is_talking(self, over_kuluchi: bool) -> bool:
        if over_kuluchi and not self._interruptible:
            return False  # then only his name stops him
        needed, latest, level = self.RULES[self.strictness if over_kuluchi else 0]
        talking = sum(speech >= level for _, speech in list(self._recent)[-latest:]) >= needed
        return talking and not (over_kuluchi and self._is_kuluchi())

    def _is_kuluchi(self) -> bool:
        """Has his own voice got past the echo canceller? Then it gets louder and softer just as he does."""
        picked_up, played = (np.log10(np.maximum(levels, 0.003)) for levels in (self._picked_up, self._played))
        picked_up = picked_up - picked_up.mean()
        played = np.lib.stride_tricks.sliding_window_view(played, len(picked_up))  # one row for each possible delay
        played = played - played.mean(axis=1, keepdims=True)
        likeness = played @ picked_up / (np.linalg.norm(played, axis=1) * np.linalg.norm(picked_up) + 1e-9)
        return likeness.max() > self.LIKENESS

    # ---- following a turn from start to finish ----

    def _clear(self) -> None:
        self._audio: list[np.ndarray] = []
        self._named = False
        self._from_sleep = False
        self._over_kuluchi = False
        self._silence = 0.0
        self._voiced = 0
        self._loudness = 0.0
        self._length = 0.0
        self._earlier: list[Future] = []
        self._judgement: Future | None = None
        self._judged = 0

    def _begin(self, seconds: float, over_kuluchi: bool) -> None:
        self._clear()
        self._over_kuluchi = over_kuluchi
        self._audio = [chunk for chunk, _ in list(self._recent)[-int(seconds / _STEP) :]]

    def _follow(self, chunk: np.ndarray, speech: float) -> None:
        self._audio.append(chunk)
        self._length += _STEP
        level = float(np.sqrt(np.mean(chunk**2)))
        if speech >= 0.5:
            self._loudness = max(level, self._loudness * 0.995)
        # Talk that is much quieter than the speaker (a TV, someone across the room) counts as silence.
        voiced = speech >= 0.35 and level >= 0.15 * self._loudness
        self._voiced = self._voiced + 1 if voiced else 0
        self._silence = 0.0 if self._voiced >= 2 else self._silence + _STEP

        if self._silence == 0:
            if self._judgement and self._judged * _STEP >= self.LONG:
                self._earlier.append(self._judgement)  # keep that part's text; carry on from there
                self._audio = self._audio[self._judged :]
            self._judgement = None
        elif self._judgement is None and self._silence >= self.PAUSE:
            self._judge()
        elif self._judgement and self._judgement.done() and self._silence >= self._judgement.result()[1]:
            self._finish()
        if self._length > self.LONGEST:
            self._judge()
            self._finish()

    def _judge(self) -> None:
        self._judged = len(self._audio)
        self._judgement = self._pool.submit(self._listen_back, np.concatenate(self._audio), self._named)

    def _listen_back(self, audio: np.ndarray, named: bool) -> tuple[words.Hearing, float]:
        """What was said, and how long a silence means that was all of it."""
        started = time.perf_counter()
        urdu = self._urdu_pool.submit(self._listen_for_urdu, audio)  # at the same time as for English
        sounds_finished = self._turn(audio)
        heard = words.which_language(*self._transcribe(audio), urdu.result(), self._lately_urdu)
        if heard.urdu and " " not in heard.text and goes_up(audio):
            heard = replace(heard, text=f"{heard.text}؟")  # the recogniser leaves that out, but "جی؟" doesn't mean "جی"
        text = heard.text
        finished = sounds_finished > 0.5 and not words.trails_off(text)
        if not self._earlier and (named or words.calls_him(text)) and not words.without_name(text, other=heard.other)[0]:
            wait = self.A_MOMENT  # after only his name, the question may follow at once
        elif self._over_kuluchi and self.is_his_own(text, heard.other):
            wait = 0.0  # his own echo; nobody is going to finish that sentence
        elif finished and (sounds_finished > 0.9 or not text.endswith((",", "،"))) or words.is_whole_answer(text):
            wait = 0.0
        elif self._over_kuluchi and words.is_acknowledgement(text):
            wait = 0.0  # an "mm-hmm" never sounds finished; don't keep him waiting
        elif finished or words.is_follow_up(text) or self._over_kuluchi and " " not in text:
            wait = self.A_MOMENT
        else:
            wait = self._patience
        log.info(
            "%.1f s of %s read in %.0f ms; sounds finished: %.2f; waiting %.1f s", len(audio) / HEARING_RATE,
            "Urdu" if heard.urdu else "English", 1000 * (time.perf_counter() - started), sounds_finished, wait,
        )  # fmt: skip
        log.debug("so far: %r, or %r", text, heard.other)
        return heard, wait

    def _listen_for_urdu(self, audio: np.ndarray) -> str:
        if not self._transcribe_urdu:
            return ""
        try:
            return self._transcribe_urdu(audio)
        except Exception:
            log.exception("couldn't listen for Urdu")
            return ""  # English still works

    def _finish(self) -> None:
        parts = [part.result()[0] for part in (*self._earlier, self._judgement)]
        text, other = (" ".join(texts).strip().rstrip(",،") for texts in zip(*((part.text, part.other) for part in parts)))
        named, from_sleep, over_kuluchi = self._named, self._from_sleep, self._over_kuluchi
        stopped_at = time.monotonic() - self._silence
        self._clear()
        if not named and not any(c.isalnum() for c in text):
            self.report(Nothing())
            return
        self._lately_urdu = urdu = parts[-1].urdu
        text, sure = words.without_name(text, already_talking=not (named and from_sleep), other=other)
        close_call = any(part.close_call for part in parts)
        self.report(Heard(text, sure or not (named and from_sleep), stopped_at, over_kuluchi, urdu, other, close_call))
