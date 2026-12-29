"""Speech to text in Urdu, done by a small helper program.

GigaAM Urdu runs on the graphics chip. That way the English recogniser, which
listens at the same time, isn't slowed down. But when the graphics driver starts
again, after an update for example, programs that are using the chip may crash.
Then only the helper is lost, and Kuluchi starts a new one. If the chip can't be
used at all, the processor does the work.
"""

from __future__ import annotations

import contextlib
import logging
import os
from multiprocessing import Pipe, Process
from multiprocessing.connection import Connection

import numpy as np

from .config import MODELS
from .power import full_speed
from .urdu import whole_words

log = logging.getLogger("kuluchi.hearing_urdu")

_CHIPS = {"vulkan": "graphics chip", "cpu": "processor"}


class UrduTranscriber:
    """Writes down what was said, in Urdu letters. It hears words in everything, even in silence (see words.py)."""

    PATIENCE = 10.0  # seconds to wait for an answer that normally takes a fraction of one

    def __init__(self) -> None:
        self._start()

    def _start(self) -> None:
        for chips in (("vulkan", "cpu"), ("cpu",)):  # a faulty graphics driver may crash the helper before it gets to "cpu"
            self._line, its_end = Pipe()
            self._helper = Process(target=_help, args=(its_end, chips), daemon=True)
            self._helper.start()
            its_end.close()  # now each side notices when the other one is gone
            try:
                chip, problems = self._answer(within=60)
            except (EOFError, OSError):
                self._helper.join(2)
                chip, problems = "", [f"it stopped at once ({self._helper.exitcode})"]
            if problems:
                log.warning("trouble with the Urdu recogniser: %s", "; ".join(problems))
            if chip:
                log.info("listening for Urdu on the %s", chip)
                return
        raise RuntimeError("I can't listen for Urdu. To go on in English only, set urdu = false in settings.toml.")

    def __call__(self, audio: np.ndarray) -> str:
        audio = audio.astype(np.float32)
        try:
            return self._ask(audio)
        except (EOFError, OSError):
            self._helper.join(2)
            log.warning("the helper for Urdu has stopped (%s); starting a new one", self._helper.exitcode)
            self._start()
            return self._ask(audio)

    def _ask(self, audio: np.ndarray) -> str:
        self._line.send(audio)
        return self._answer(self.PATIENCE)

    def _answer(self, within: float):
        if not self._line.poll(within):
            self._helper.kill()  # it's stuck
        return self._line.recv()  # if the helper is gone, this raises EOFError

    def close(self) -> None:
        self._line.close()  # which ends the helper too


def _help(line: Connection, chips: tuple[str, ...]) -> None:
    """All that the helper does: turn one recording after another into text, until Kuluchi ends."""
    os.dup2(os.open(os.devnull, os.O_WRONLY), 2)  # the library's technical messages would clutter the setup window
    import transcribe_cpp

    full_speed(True)
    transcribe_cpp.set_log_callback(lambda *_: None)
    works_on, problems = "", []
    for chip in chips:
        try:
            session = transcribe_cpp.Model(MODELS / "stt-urdu" / "urdu-gigaam.gguf", backend=chip).session(n_threads=4)
            session.run(np.zeros(16_000, np.float32))  # the first time takes longer
            works_on = _CHIPS[chip]
            break
        except transcribe_cpp.TranscribeError as problem:
            problems.append(f"{_CHIPS[chip]}: {problem}")
    with contextlib.suppress(EOFError, OSError):
        line.send((works_on, problems))
        while works_on:
            line.send(whole_words(session.run(line.recv()).text.strip()))
