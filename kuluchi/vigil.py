"""Staying awake: for as long as they asked, Kuluchi doesn't fall asleep by himself, even if nobody says anything."""

from __future__ import annotations

import math
import time
from datetime import datetime, timedelta


class Vigil:
    def __init__(self) -> None:
        self.until = 0.0  # time.monotonic; infinity means until they tell him to sleep

    def keep(self, minutes: float) -> None:
        self.until = time.monotonic() + 60 * minutes

    def end(self) -> None:
        self.until = 0.0

    @property
    def is_on(self) -> bool:
        return time.monotonic() < self.until

    @property
    def shown(self) -> str:
        """What the window says about it."""
        if not self.is_on:
            return ""
        if math.isinf(self.until):
            return "awake until you say “go to sleep”"
        end = datetime.now() + timedelta(seconds=self.until - time.monotonic())
        return f"awake until {end:%I:%M %p}".replace(" 0", " ")
