"""Kuluchi's mind. Which one that is can be chosen: Claude, GPT, Gemini and others, or a model that runs on this PC.

The rest of Kuluchi talks to a `Brain` and doesn't have to know which one is in
there. The last things that were said stay when it is changed, so a
conversation can go on with another brain.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import AsyncIterator

from . import phrases, providers
from .config import Settings
from .pc import PC
from .talker import BrainProblem

log = logging.getLogger("kuluchi.brain")

LOCAL = "local:"  # what the choice of a model on this PC begins with, as in "local:gemma-4-e2b"


class Brain:
    def __init__(self, settings: Settings, pc: PC) -> None:
        self._settings, self._pc = settings, pc
        self._recent: deque[str] = deque(maxlen=12)
        self.choice = settings.brain
        self._mind = self._get(self.choice)
        self._waking: asyncio.Task[None] | None = None

    def _get(self, choice: str):
        """Each is imported only when it is needed: what the others are made of would take time and memory."""
        if choice == "claude":
            from .claude import Claude

            return Claude(self._settings, self._pc, self._recent)
        if choice == "gpt":
            from .gpt import Gpt

            return Gpt(self._settings, self._pc, self._recent)
        if choice in providers.ALL:
            from .cloud import Cloud

            return Cloud(self._settings, self._pc, self._recent, providers.ALL[choice])
        if choice.startswith(LOCAL):
            from . import library
            from .offline import Offline

            model = library.find(choice.removeprefix(LOCAL))
            if model and model.is_here:
                return Offline(self._settings, self._pc, self._recent, model)
        return None

    async def use(self, choice: str) -> None:
        """Changes to another brain, or to another model of the same one."""
        await self.stop()
        log.info("the brain is now: %s", choice or "none")
        self.choice, self._mind = choice, self._get(choice)
        await self.start()

    async def ask(self, message: str, urdu: bool = False) -> AsyncIterator[str]:
        """Sends what was said, and yields the reply piece by piece while it is being written.

        `urdu` is the language it was said in. The big models notice that themselves; the small ones have to be told,
        and it's for what is said without asking them.
        """
        if not self._mind:
            raise BrainProblem(phrases.NO_MODEL)
        async with contextlib.aclosing(self._mind.ask(message, urdu)) as reply:
            async for piece in reply:
                yield piece

    async def interrupt(self) -> None:
        if self._mind:
            await self._mind.interrupt()

    async def start(self) -> None:
        if self._mind:
            await self._mind.start()

    def wake(self) -> None:
        """Somebody has just said his name: use the time until they have finished talking to get ready."""
        if self._mind and (not self._waking or self._waking.done()):
            self._waking = asyncio.create_task(self._get_ready())

    async def _get_ready(self) -> None:
        with contextlib.suppress(BrainProblem):  # he will say it himself when he is asked something
            await self.start()

    async def tidy_up(self) -> None:
        if self._mind:
            await self._mind.tidy_up()

    async def stop(self) -> None:
        if self._waking:
            self._waking.cancel()
        if self._mind:
            await self._mind.stop()
