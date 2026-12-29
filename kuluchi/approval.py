"""What Kuluchi may do, and when he has to stop.

Approval: risky things wait for a yes that was really spoken.
Brake:    "stop" works at once, even in the middle of a click.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from . import words


class Sorry(Exception):
    """Something couldn't be done, with an explanation for Claude to pass on."""


class AskFirst(Sorry):
    """Only the person can settle this. Claude has to ask them, and nothing happens until they have answered."""


class NeedsYes(AskFirst):
    """The person has to say yes first."""


class Stopped(Exception):
    """They said stop, or something else that ends what he was doing."""


class Approval:
    """Holds a risky action until the person has really said yes to it."""

    SECOND_THOUGHTS = 10.0  # seconds in which the biggest ones can still be called off

    def __init__(self) -> None:
        self._asked, self._yes, self._until = "", False, 0.0
        self._soon: threading.Timer | None = None
        self.times_heard = 0  # how often they have said something; tells whether they can have answered a question

    def heard(self, text: str, other: str = "") -> bool:
        """Called with everything the person says, and with what the recogniser of the other language made of it.

        True if that has called something off.
        """
        self.times_heard += 1
        no = words.has_a_no(text) or words.has_a_no(other)
        self._yes = bool(self._asked) and time.monotonic() < self._until and words.is_yes(text, other)
        if not self._yes and (no or not words.is_pardon(text)):  # after "Sorry?" he asks once more, and the yes to that counts
            self._asked = ""
        return no and self.call_off()

    def check(self, action: str) -> None:
        if self._yes and self._asked == action:
            self._asked, self._yes = "", False
            return
        self._asked, self._yes, self._until = action, False, time.monotonic() + 60
        raise NeedsYes(
            f"Not done yet: this needs their spoken yes. Ask them in a few words whether to {action}, and wait. "
            "Once they have said yes, call this tool again in exactly the same way."
        )

    def do_soon(self, action: Callable[[], object]) -> None:
        self.call_off()
        self._soon = threading.Timer(self.SECOND_THOUGHTS, action)
        self._soon.daemon = True
        self._soon.start()

    def call_off(self) -> bool:
        """Stops what was going to happen soon. True if there was something, and it was in time."""
        soon, self._soon = self._soon, None
        if soon is None or not soon.is_alive():
            return False
        soon.cancel()
        return True


class Brake:
    """Stops his hands when somebody speaks.

    As soon as a voice is heard he holds still, because it may be saying "stop". If it was only a cough he carries on.
    Otherwise everything he was doing ends there, and nothing more is done until Claude has something new to answer.
    """

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._held = self._stopped = False
        self._turn = 0
        self._here = threading.local()  # which turn the work in this thread belongs to

    # From the conversation:

    def hold(self) -> None:
        self._change(held=True)

    def carry_on(self) -> None:
        self._change(held=False)

    def stop(self) -> None:
        self._change(held=False, stopped=True)

    def new_turn(self) -> None:
        self._change(held=False, stopped=False, turn=self._turn + 1)

    def _change(self, held: bool, stopped: bool | None = None, turn: int | None = None) -> None:
        with self._changed:
            self._held = held
            self._stopped = self._stopped if stopped is None else stopped
            self._turn = self._turn if turn is None else turn
            self._changed.notify_all()

    # From the tools:

    @property
    def turn(self) -> int:
        """The turn that is going on, or -1 after a stop."""
        return -1 if self._stopped else self._turn

    def work_for(self, turn: int) -> None:
        """What this thread does from now on is for that turn, and ends with it."""
        self._here.turn = turn

    def check(self) -> None:
        """Comes before every click and key press. Waits while somebody is talking."""
        with self._changed:
            self._changed.wait_for(lambda: self._is_over() or not self._held)
            if self._is_over():
                raise Stopped("Stopped, because they said something.")

    def _is_over(self) -> bool:
        return self._stopped or getattr(self._here, "turn", self._turn) != self._turn
