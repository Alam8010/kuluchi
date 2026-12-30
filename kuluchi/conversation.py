"""Runs the conversation: when Kuluchi listens, thinks, talks, stops and sleeps.

Asleep, he reacts only to "Hey Kuluchi" and "Hey Chicken". After that a conversation
is open: he answers, then keeps listening for a while, so you can just carry on
talking. If they ask him to stay awake, that while lasts as long as they said.
If you speak while he is talking he pauses at once, and then either carries on
(it was a cough, an "uh-huh" or his own echo) or stops and answers you.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from . import phrases, words
from .approval import Approval, Brake
from .audio import Audio, Clip, OtherSounds, chime
from .brain import Brain
from .config import Settings, sounds_like_a_woman
from .events import Heard, Muted, NewBrain, NewVoice, Nothing, Started, Tapped, TimeToSleep, Woke
from .instructions import END, QUIET
from .listening import Ears
from .memory import Reminder, Reminders
from .power import full_speed
from .speech import Voice
from .talker import BrainProblem
from .urdu import in_urdu_letters
from .vigil import Vigil

log = logging.getLogger("kuluchi.conversation")

GREETING = "(You have just been started. Greet them in one short sentence.)"


@dataclass(frozen=True)
class _Finished:
    """A reply has been said to the end."""

    reply: int
    said: str = ""
    goodbye: bool = False


class Conversation:
    def __init__(
        self,
        settings: Settings,
        audio: Audio,
        ears: Ears,
        voice: Voice,
        brain: Brain,
        approval: Approval,
        reminders: Reminders,
        show: Callable[..., None],
        others: OtherSounds | None = None,
        brake: Brake | None = None,
        vigil: Vigil | None = None,
    ) -> None:
        self._settings = settings
        self._audio, self._ears, self._voice, self._brain = audio, ears, voice, brain
        self._approval, self._reminders, self._show, self._others = approval, reminders, show, others
        self._brake = brake or Brake()  # for his hands: the mouse and the keyboard
        self._vigil = vigil or Vigil()  # whether he was asked to stay awake
        self._loop = asyncio.get_running_loop()
        self._events: asyncio.Queue[object] = asyncio.Queue()
        self._voice_box = ThreadPoolExecutor(1, "voice")
        self._reply: asyncio.Task[None] | None = None
        self._replies = 0
        self._they_are_talking = False
        self._sleep_at: float | None = None  # None while asleep, replying, or while they are talking
        self._open_until = 0.0  # the conversation stays open until then, unless something is said
        self._music_at: float | None = None  # when music may be loud again, although he is still awake
        self._urdu = False  # the language of the last thing that was said to him
        self._note = ""  # something the brain should know with the next message
        self._got_out = ""  # what they had heard of a reply when it was stopped
        self._last_words = ""  # the reply that has just been said
        self._may_sleep = False  # they said something that could mean: go to sleep
        self._stopped_talking_at = 0.0
        self._calm_replies = 0  # in a row, without being disturbed for nothing
        self._fell_asleep_at = time.monotonic()
        ears.report, ears.is_his_own = self.post, self._is_his_own

    def post(self, event: object) -> None:
        """Reports something that happened. Can be called from any thread."""
        with contextlib.suppress(RuntimeError):  # already closing down
            self._loop.call_soon_threadsafe(self._events.put_nowait, event)

    @property
    def seconds_asleep(self) -> float:
        return 0.0 if self._ears.awake or self._reply else time.monotonic() - self._fell_asleep_at

    async def run(self) -> None:
        reminding = asyncio.create_task(self._watch_reminders())
        self._start(self._answer(GREETING))
        try:
            while True:
                event = await self._next_event()
                try:
                    await self._handle(event)
                except Exception:
                    log.exception("couldn't handle %s", type(event).__name__)
        finally:
            reminding.cancel()
            await self._hush()
            self._quieten_others(False)

    async def _next_event(self) -> object:
        times = [at for at in (self._sleep_at, self._music_at) if at is not None and math.isfinite(at)]
        left = max(0.0, min(times) - time.monotonic()) if times else None
        try:
            return await asyncio.wait_for(self._events.get(), left)
        except TimeoutError:
            if self._music_at is not None and self._music_at <= time.monotonic():
                self._quieten_others(False)
                return None
            return TimeToSleep()

    async def _handle(self, event: object) -> None:
        match event:
            case Woke():
                self._ears.awake = True
                self._brain.wake()
                self._hold_on()
            case Started() | Nothing() | Heard() if not self._ears.awake:
                pass  # left over from before he went to sleep
            case Started():
                self._hold_on()
            case Nothing():
                self._they_are_talking = False
                if self._audio.busy:
                    self._false_alarm()
                self._carry_on()
            case Heard():
                self._they_are_talking = False
                await self._on_heard(event)
            case _Finished(reply=self._replies):
                self._on_finished(event)
            case TimeToSleep():
                await self._hush()
                self._sleep()
            case Reminder():
                self._remind(event)
            case Tapped():
                await self._on_tapped()
            case Muted():
                await self._hush()
                await self._mute(event.on)
                self._sleep()
            case NewVoice():
                await self._hush()
                self._start(self._try_voice(event.name))
            case NewBrain():
                await self._hush()
                self._start(self._change_brain(event))

    # ---- what was heard ----

    async def _on_heard(self, heard: Heard) -> None:
        text, both = heard.text, (heard.text, heard.other)  # the second is from the recogniser of the other language
        spoken = self._just_said(heard.over_kuluchi)
        log.debug("heard %r, or %r, while or just after saying %r", *both, spoken[-80:])
        self._stopped_talking_at = heard.stopped_at
        if not text:  # just his name
            await self._hush()
            self._go_ahead()
            return
        stop = any(map(words.is_stop, both))
        if self._is_his_own(*both, spoken):
            self._false_alarm()
            self._carry_on()
            return
        if self._reply and words.is_acknowledgement(text) and not {"?", "؟"} & set(spoken):
            self._carry_on()
            return
        self._urdu = heard.urdu
        self._may_sleep = any(map(words.may_mean_bedtime, both))
        called_off = self._approval.heard(*both)
        self._show(you=text)
        busy = bool(self._reply)
        await self._hush()
        if stop and not called_off:
            self._listen(self._settings.follow_up_seconds) if busy or self._vigil.is_on else self._sleep()
            return
        if not called_off and any(map(words.is_bedtime, both)):
            self._vigil.end()
            self._start(self._good_night())
            return
        if (minutes := next((found for found in map(words.stay_awake, both) if found), None)) and not called_off:
            self._vigil.keep(minutes)
            self._start(self._say(phrases.staying_awake(minutes).said(self._urdu)))
            return
        note = "" if heard.sure else "(Your wake word was unclear, so this may not have been meant for you.) "
        if called_off:
            note += "(What was about to happen to the PC has been called off, just in time.) "
        if heard.urdu and heard.other:
            note += f'(To an English ear it was: "{heard.other}") '
        elif heard.close_call:
            note += f'(To an Urdu ear it was: "{heard.other}") '
        self._start(self._answer(note + text))

    def _just_said(self, over_kuluchi: bool = True) -> str:
        return self._audio.heard(ahead=2) or (self._last_words if over_kuluchi else "")

    def _is_his_own(self, text: str, other: str, spoken: str | None = None) -> bool:
        """Is that only his own voice, picked up by the microphone? The ears ask this too, from their thread."""
        spoken = self._just_said() if spoken is None else spoken
        if any(map(words.is_stop, (text, other))) or spoken.endswith(("?", "؟")):
            return False  # after a question, his own words are likely to be the answer: "At five or at six?" "At six."
        return words.is_echo(text, spoken) or words.is_echo(other, spoken)

    async def _on_tapped(self) -> None:
        asleep, busy = not self._ears.awake, bool(self._reply)
        await self._hush()
        if self._ears.muted:
            await self._mute(False)
        if asleep or busy:
            self._brain.wake()
            self._go_ahead()
        else:
            self._sleep()

    def _hold_on(self) -> None:
        """Someone started talking: go quiet, hold still, and wait to hear what it is."""
        self._brake.hold()
        full_speed(True)
        self._they_are_talking = True
        self._sleep_at = None
        if self._reply:
            self._audio.pause()
        self._quieten_others()
        self._show(state="listening")

    def _false_alarm(self) -> None:
        """A noise, or his own voice, disturbed him. Be harder to interrupt until that stops happening."""
        self._calm_replies = 0
        self._ears.strictness = min(self._ears.strictness + 1, len(self._ears.RULES) - 1)
        log.info("disturbed for nothing; strictness is now %d", self._ears.strictness)

    def _carry_on(self) -> None:
        """It was nothing. Go back to what was happening before."""
        self._brake.carry_on()
        if self._reply:
            self._audio.resume()
            self._show(state="speaking" if self._audio.busy else "thinking")
        else:
            self._listen()

    # ---- listening and sleeping ----

    def _go_ahead(self) -> None:
        """Answers his name with a sound that means "I'm listening"."""
        self._audio.play(Clip("", chime()))
        self._quieten_others()
        self._listen(self._settings.follow_up_seconds)

    def _listen(self, seconds: float = 0.0) -> None:
        """Keeps the conversation open for this long, or longer if it already was."""
        now = time.monotonic()
        self._open_until = max(self._open_until, now + seconds)
        self._sleep_at = None if self._they_are_talking else max(self._open_until, now + 1.5, self._vigil.until)
        self._music_at = max(self._open_until, now + 1.5) if self._vigil.is_on and not self._they_are_talking else None
        self._ears.awake = True
        self._show(state="listening", vigil=self._vigil.shown)

    async def _mute(self, on: bool) -> None:
        self._ears.muted = on
        await asyncio.to_thread(self._audio.use_microphone, not on)

    def _sleep(self) -> None:
        self._ears.awake = self._they_are_talking = False
        self._fell_asleep_at = time.monotonic()
        self._sleep_at, self._open_until = None, 0.0
        self._vigil.end()
        self._quieten_others(False)
        self._show(state="muted" if self._ears.muted else "asleep", vigil="")
        full_speed(False)
        self._tidying = asyncio.create_task(self._tidy_up())

    async def _tidy_up(self) -> None:
        with contextlib.suppress(BrainProblem):
            await self._brain.tidy_up()

    def _quieten_others(self, on: bool = True) -> None:
        """Turns music and videos down during a conversation, and back up afterwards."""
        self._music_at = None
        if self._others:
            self._others.quieten() if on else self._others.restore()

    # ---- replying ----

    def _start(self, work: Coroutine[Any, Any, tuple[str, bool]]) -> None:
        """Begins to say something; `work` returns what was said, and whether that was goodbye."""
        full_speed(True)
        self._sleep_at = None
        self._last_words = ""
        self._replies += 1
        self._brake.new_turn()
        self._show(state="thinking")
        self._reply = asyncio.create_task(self._see_through(self._replies, work))

    async def _see_through(self, reply: int, work: Coroutine[Any, Any, tuple[str, bool]]) -> None:
        finished = _Finished(reply)
        try:
            finished = _Finished(reply, *await work)
        except Exception:
            log.exception("a reply went wrong")
            await self._brain.interrupt()
        self._events.put_nowait(finished)

    def _on_finished(self, finished: _Finished) -> None:
        self._reply, self._last_words = None, finished.said
        self._audio.stop()
        self._calm_replies += 1
        if self._calm_replies >= 5 * self._ears.strictness:
            self._ears.strictness, self._calm_replies = max(0, self._ears.strictness - 1), 0
        overheard = not finished.said and time.monotonic() >= self._open_until
        goodbye = finished.goodbye and not self._they_are_talking and (self._may_sleep or not self._vigil.is_on)
        if goodbye or overheard and not self._vigil.is_on or self._ears.muted:
            self._sleep()
        else:
            # A question deserves some thinking time. If he stayed quiet, the wait isn't extended.
            follow_up = self._settings.follow_up_seconds * (2 if finished.said.endswith(("?", "؟")) else 1)
            self._listen(follow_up if finished.said else 0)

    async def _hush(self) -> None:
        """Stops talking and doing things, and stops the brain from writing any more of the reply."""
        self._brake.stop()
        self._got_out = self._audio.heard()
        self._audio.stop()
        reply, self._reply = self._reply, None
        self._replies += 1  # whatever that reply still reports is out of date
        if reply:
            reply.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reply
            await self._brain.interrupt()

    async def _answer(self, message: str) -> tuple[str, bool]:
        note, self._note = self._note, ""
        text: asyncio.Queue[str | None] = asyncio.Queue()
        writing = asyncio.create_task(self._write(note + message, text))
        try:
            return await self._talk(text)
        except asyncio.CancelledError:  # the brain thinks they heard it all, or that he had time to answer
            heard = f'cut you off. All they heard was: "{self._got_out}"' if self._got_out else "spoke before you could answer."
            self._note = f"(They {heard}) "
            raise
        finally:
            writing.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await writing

    async def _write(self, message: str, text: asyncio.Queue[str | None]) -> None:
        """Hands over the brain's reply while it is being written."""
        try:
            async for piece in self._brain.ask(message, self._urdu):
                text.put_nowait(piece)
        except BrainProblem as problem:
            text.put_nowait(f"\n{problem.phrase.said(self._urdu)}")
        except Exception:
            log.exception("the brain stumbled")
            text.put_nowait(f"\n{phrases.STUMBLED.said(self._urdu)}")
        text.put_nowait(None)

    async def _talk(self, text: asyncio.Queue[str | None]) -> tuple[str, bool]:
        """Says each piece as soon as it is ready, preparing the next one while the last is playing."""
        sentences, said, goodbye = words.Sentences(), "", False
        waits, quiet_since = (phrase.said(self._urdu) for phrase in phrases.STILL_WORKING), time.monotonic()
        while True:
            while not text.empty():
                sentences.add(text.get_nowait())
            if sentences.done:
                break
            piece = sentences.next(self._voice.letters_within(self._audio.seconds_left() - 0.2))
            if not piece:
                with contextlib.suppress(TimeoutError):
                    sentences.add(await asyncio.wait_for(text.get(), 0.2))
                    continue
                if self._audio.busy:
                    quiet_since = time.monotonic()
                if time.monotonic() - quiet_since < 12:
                    continue
                piece, quiet_since = next(waits, ""), time.monotonic()
            goodbye = goodbye or END in piece
            piece = words.speakable(piece.replace(END, "").replace(QUIET, ""))
            if not piece:
                continue
            hurry = self._audio.seconds_left() < self._voice.seconds_for(piece) + 0.2
            samples = await self._loop.run_in_executor(self._voice_box, self._voice, piece, hurry)
            if not said:
                self._quieten_others()
                if self._stopped_talking_at:
                    log.info("answered %.1f s after they stopped", time.monotonic() - self._stopped_talking_at)
                    self._stopped_talking_at = 0.0
            elif not self._audio.busy:
                log.debug("the next piece came too late")
            shown = in_urdu_letters(piece)
            self._audio.play(Clip(shown, samples))
            if not self._they_are_talking:
                self._show(state="speaking")
            said = f"{said} {shown}".strip()
            while self._audio.seconds_left() > 8:  # don't prepare far more than may ever be heard
                await asyncio.sleep(0.2)
        while self._audio.busy:
            await asyncio.sleep(0.03)
        return said, goodbye

    async def _say(self, words_to_say: str) -> tuple[str, bool]:
        text: asyncio.Queue[str | None] = asyncio.Queue()
        text.put_nowait(words_to_say)
        text.put_nowait(None)
        return await self._talk(text)

    async def _good_night(self) -> tuple[str, bool]:
        said, _ = await self._say(phrases.GOOD_NIGHT.said(self._urdu))
        return said, True

    # ---- things other than answers ----

    async def _watch_reminders(self) -> None:
        while True:
            for reminder in self._reminders.take_due(datetime.now()):
                self._events.put_nowait(reminder)
            await asyncio.sleep(1)

    def _remind(self, reminder: Reminder) -> None:
        if self._reply or self._they_are_talking:  # don't talk over anyone
            self._loop.call_later(2, self._events.put_nowait, reminder)
            return
        text = phrases.reminder(reminder.about, reminder.due)
        self._note = f'(You have just said to them, unasked: "{text}") '
        self._audio.play(Clip("", chime()))
        self._start(self._say(text))

    async def _try_voice(self, name: str) -> tuple[str, bool]:
        await self._loop.run_in_executor(self._voice_box, self._voice.use, name)
        sample = phrases.VOICE_SAMPLE
        if not self._settings.urdu:
            return await self._say(sample.english)
        self._note = f"(You speak with a {'woman' if sounds_like_a_woman(name) else 'man'}'s voice from now on.) "
        return await self._say(f"{sample.english}\n{sample.urdu}")

    async def _change_brain(self, new: NewBrain) -> tuple[str, bool]:
        phrase = phrases.now_using(new.name) if new.choice else phrases.NO_MODEL
        try:
            await self._brain.use(new.choice)
        except BrainProblem as problem:
            phrase = problem.phrase
        return await self._say(phrase.said(self._urdu))
