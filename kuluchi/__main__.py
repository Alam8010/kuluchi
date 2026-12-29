"""Starts Kuluchi: python -m kuluchi

With --check it only makes sure that the speech models are there. "Start
Kuluchi.bat" does that the first time, and after a problem.
"""

from __future__ import annotations

import asyncio
import ctypes
import faulthandler
import functools
import logging
import logging.handlers
import subprocess
import sys
import threading

import pywintypes
import win32api
import win32con
import win32event
import win32gui
import winerror

from . import signin
from .config import DATA, LOGS, READY, Settings
from .events import TimeToSleep
from .power import Bedtime, full_speed

log = logging.getLogger("kuluchi")


def main() -> None:
    full_speed(True)
    signin.use_only_kuluchi_sign_in()
    if "--check" in sys.argv:
        check()
        return

    ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on high-resolution screens
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Kuluchi")  # his own taskbar button and icon
    only_one = win32event.CreateMutex(None, False, "Kuluchi is running")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        _show_the_running_one()
        return
    if not _alone():
        return
    _keep_a_log()
    _open_no_text_windows()
    try:
        settings = Settings.load()
    except ValueError as problem:
        ctypes.windll.user32.MessageBoxW(None, f"{problem}\n\nCorrect it, then start Kuluchi again.", "Kuluchi", 0x30)
        return

    from .choices import Choices
    from .window import Window

    choices = Choices(settings, changed=lambda: window.show(models=True))
    window = Window(settings, choices)
    mind = Mind(settings, window)
    mind.start()
    window.run()
    choices.close()
    mind.stop()
    del only_one


def check() -> None:
    from . import models

    READY.unlink(missing_ok=True)
    try:
        settings = Settings.load()
        models.download()
        if settings.urdu:
            from .hearing_urdu import UrduTranscriber

            print("Getting ready to listen for Urdu...", flush=True)  # the first time, that can take a while
            UrduTranscriber().close()
    except (ValueError, RuntimeError) as problem:
        sys.exit(f"\n{problem}")
    READY.touch()


class Mind(threading.Thread):
    """Everything behind the window: loads the models, then runs the conversation until the window closes."""

    def __init__(self, settings: Settings, window) -> None:
        super().__init__(name="mind", daemon=True)
        self._settings, self._window = settings, window
        self._loop: asyncio.AbstractEventLoop | None = None
        self._life: asyncio.Task[None] | None = None

    def stop(self) -> None:
        if self._loop and self._life:
            self._loop.call_soon_threadsafe(self._life.cancel)
        self.join(12)

    def run(self) -> None:
        try:
            asyncio.run(self._live())
        except asyncio.CancelledError:
            log.info("goodbye")
        except Exception as problem:
            log.exception("Kuluchi had to stop")
            READY.unlink(missing_ok=True)  # so that the next start checks everything
            self._window.show(state="problem", problem=f"I had to stop: {problem}\nThe log has the details.")

    async def _live(self) -> None:
        self._loop, self._life = asyncio.get_running_loop(), asyncio.current_task()
        # Imported here so that the window doesn't have to wait for them; they take a few seconds.
        from .audio import Audio, OtherSounds
        from .brain import Brain
        from .conversation import Conversation
        from .listening import Ears
        from .pc import PC
        from .speech import Voice
        from .urdu import in_urdu_letters

        DATA.mkdir(parents=True, exist_ok=True)
        pc = PC()
        brain = Brain(self._settings, pc)
        brain.wake()  # in the background; a model on this PC takes a while to load
        ears, voice, *_ = await asyncio.gather(
            asyncio.to_thread(Ears, self._settings),
            asyncio.to_thread(Voice, self._settings.voice, self._settings.speaking_speed),
            asyncio.to_thread(in_urdu_letters, "जी"),  # the first word takes a moment
        )
        audio = Audio(ears.hear, self._settings.microphone, self._settings.speaker)
        others = OtherSounds(DATA / "turned_down.json")
        talk = Conversation(
            self._settings, audio, ears, voice, brain, pc.approval, pc.reminder_list, self._window.show, others, pc.brake
        )
        others.start()
        ears.start()
        devices = asyncio.create_task(self._look_after_devices(audio, talk))
        self._window.audio, self._window.post = audio, talk.post
        self._window.choices.connect(talk.post, brain.choice)
        log.info("ready")
        try:
            while not audio.is_open:
                await asyncio.sleep(0.1)
            await talk.run()
        finally:
            devices.cancel()
            ears.stop()
            await asyncio.to_thread(others.stop)
            await asyncio.to_thread(audio.close)
            await brain.stop()

    async def _look_after_devices(self, audio, talk) -> None:
        """Opens the microphone and speaker, opens them again when they change, and lets go of them at bedtime."""
        bedtime, told = Bedtime(), ""
        while True:
            problem = ""
            rest = bedtime.now or bedtime.left_alone_on_battery and talk.seconds_asleep > 600
            try:
                if rest != audio.resting:
                    log.info("letting the PC sleep" if rest else "the PC is in use again")
                    if rest:
                        talk.post(TimeToSleep())
                    await asyncio.to_thread(audio.rest, rest)
                    self._window.show(resting=rest)
                if await asyncio.to_thread(audio.needs_reopening):
                    await asyncio.to_thread(audio.reopen)
                if audio.hears_nothing_at_all:
                    problem = "Your microphone is switched off or blocked"
            except Exception as error:
                problem = "I can't reach your microphone or speaker"
                if problem != told:
                    log.warning("couldn't open the microphone and speaker: %s", error)
            if problem != told:
                told = problem
                self._window.show(problem=problem)
            await asyncio.sleep(1)


def _alone() -> bool:
    """Jarvis, who may be on this PC as well, wakes up at the same words. With both running, both would answer."""
    while True:
        try:
            win32api.CloseHandle(win32event.OpenMutex(win32con.SYNCHRONIZE, False, "Jarvis is running"))
        except pywintypes.error:
            return True
        text = "Jarvis is running, and he listens for “Hey Jarvis” too, so both of us would answer you at once.\n\nClose Jarvis, then press Retry."
        if ctypes.windll.user32.MessageBoxW(None, text, "Kuluchi", 0x35) != win32con.IDRETRY:
            return False


def _keep_a_log() -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(LOGS / "kuluchi.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.WARNING, handlers=[handler])
    log.setLevel(logging.INFO)  # what happened and how long it took, but not what anyone said
    faulthandler.enable((LOGS / "crash.log").open("w"))
    sys.excepthook = lambda *error: log.critical("unexpected error", exc_info=error)
    threading.excepthook = lambda e: log.critical("%s stopped", e.thread, exc_info=(e.exc_type, e.exc_value, e.exc_traceback))


def _open_no_text_windows() -> None:
    """Programs that Kuluchi starts in the background, like Claude's, would otherwise open a black text window."""
    start = subprocess.Popen.__init__

    @functools.wraps(start)
    def quietly(self, *args, creationflags=0, **kwargs):
        start(self, *args, creationflags=creationflags | subprocess.CREATE_NO_WINDOW, **kwargs)

    subprocess.Popen.__init__ = quietly


def _show_the_running_one() -> None:
    if window := win32gui.FindWindow("TkTopLevel", "Kuluchi"):
        win32gui.ShowWindow(window, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(window)


if __name__ == "__main__":
    main()
