"""What can happen in a conversation. The ears and the window report these; conversation.py reacts."""

from __future__ import annotations

from dataclasses import dataclass

# ---- from the ears ----


@dataclass(frozen=True)
class Woke:
    """ "Hey Jarvis" was heard; there may be more to come."""


@dataclass(frozen=True)
class Started:
    """Someone began to talk during a conversation."""


@dataclass(frozen=True)
class Nothing:
    """...but it was only a cough, a click or background noise."""


@dataclass(frozen=True)
class Heard:
    """Someone finished talking."""

    text: str  # empty if they only said "Hey Jarvis"
    sure: bool = True  # False if the wake word may have been a false alarm
    stopped_at: float = 0.0  # when they stopped talking (time.monotonic)
    over_kuluchi: bool = False  # it began while he was talking himself
    urdu: bool = False
    other: str = ""  # what the recogniser of the other language made of it
    close_call: bool = False  # it could have been the other language after all


@dataclass(frozen=True)
class TimeToSleep:
    """Nobody has said anything for a while, or the PC itself is about to sleep."""


# ---- from the window ----


@dataclass(frozen=True)
class Tapped:
    """The chicken was clicked: wake up, stop talking, or go back to sleep."""


@dataclass(frozen=True)
class Muted:
    on: bool


@dataclass(frozen=True)
class NewVoice:
    name: str


@dataclass(frozen=True)
class NewBrain:
    choice: str  # see Settings.brain; empty if the one in use has gone
    name: str = ""  # for saying it
