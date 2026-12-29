"""The part that GPT and the models on this PC have in common: a conversation, in which the brain may use tools.

(Claude's own software does all this by itself; see claude.py.)

A `Talker` keeps the conversation, runs the tools the brain asks for, and lets it
go on until it has nothing more to do. How to reach the brain, and in which form
it wants the conversation, is up to gpt.py and offline.py.
"""

from __future__ import annotations

import json
import logging
import random
import time
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import phrases
from .config import Settings
from .pc import PC, tools_for
from .phrases import Phrase

log = logging.getLogger("kuluchi.brain")


class BrainProblem(Exception):
    """The brain can't answer right now. The phrase is what Kuluchi can say about it."""

    def __init__(self, phrase: Phrase) -> None:
        super().__init__(phrase.english)
        self.phrase = phrase


# ---- what a conversation consists of ----


@dataclass(eq=False)
class Asked:
    """What the person said."""

    text: str
    when: datetime
    urdu: bool = False


@dataclass(eq=False)
class Call:
    """The brain wants to use a tool."""

    id: str
    name: str
    arguments: str = ""  # as JSON


@dataclass(eq=False)
class Wrote:
    """What the brain answered, and the tools it asked for."""

    text: str = ""
    calls: list[Call] = field(default_factory=list)
    original: list[dict[str, Any]] = field(default_factory=list)  # as it came, if it has to go back that way


@dataclass(eq=False)
class Result:
    """What came of a tool."""

    call: Call
    text: str
    pictures: list[str] = field(default_factory=list)  # JPEG, in base64


@dataclass(frozen=True)
class Slow:
    """The brain has begun something that takes a while, such as "WebSearch"."""

    what: str


class Talker(ABC):
    """One conversation with one brain."""

    STEPS = 40  # tools in a row, for one request
    LONG = 40_000  # tokens; a conversation that has become longer starts afresh when he goes to sleep

    def __init__(self, settings: Settings, pc: PC, recent: deque[str]) -> None:
        self._settings, self._pc = settings, pc
        self._recent = recent  # the last things that were said, shared by all brains
        self._history: list[Asked | Wrote | Result] = []
        self._size = 0  # in tokens
        self._used_at = time.monotonic()
        self._tools = {tool.name: tool for tool in self._choose(tools_for(pc))}

    # ---- for each kind of brain ----

    @abstractmethod
    def _write(self, reply: Wrote) -> AsyncIterator[str | Slow]:
        """Sends the conversation, and fills in the reply while handing on each piece of text."""

    async def start(self) -> None:
        """Gets ready, so that the first answer comes sooner."""

    async def stop(self) -> None:
        """Lets go of everything."""

    def _choose(self, tools: Iterable[Any]) -> Iterable[Any]:
        return tools

    # ---- a question and its answer ----

    async def ask(self, message: str, urdu: bool = False) -> AsyncIterator[str]:
        """Yields the reply piece by piece while it is being written. Closing or cancelling this stops everything."""
        await self.start()
        self._used_at = time.monotonic()
        self._history.append(Asked(message, datetime.now(), urdu))
        said = ""
        try:
            for _ in range(self.STEPS):
                reply = Wrote()
                self._history.append(reply)
                async for piece in self._write(reply):
                    if isinstance(piece, Slow):
                        piece = "" if said else self._before(piece.what, urdu)
                    said += piece
                    if piece:
                        yield piece
                if not reply.calls:
                    return
                if not said and (first := self._before(f"mcp__pc__{reply.calls[0].name}", urdu)):
                    said += first
                    yield first
                elif reply.text:
                    yield "\n"  # what follows is a new thought
                for call in reply.calls:
                    self._history.append(await self._use(call))
            log.warning("gave up after %d steps", self.STEPS)
        finally:
            self._tie_up()
            if said.strip():
                self._recent += [f"They said: {message}", f"You said: {said.strip()}"]

    async def interrupt(self) -> None:
        """Whoever asked has already stopped listening, and that was enough. (Claude needs to be told.)"""

    @staticmethod
    def _before(what: str, urdu: bool) -> str:
        slow = phrases.BEFORE_SLOW_THINGS.get(what)
        return random.choice(slow).said(urdu) + "\n" if slow else ""

    async def _use(self, call: Call) -> Result:
        tool = self._tools.get(call.name)
        if not tool:
            return Result(call, f"There is no tool called '{call.name}'.")
        try:
            arguments = json.loads(call.arguments or "{}")
            _check(arguments, tool.input_schema)
        except ValueError as mistake:
            return Result(call, f"The tool wasn't used, because its arguments are wrong: {mistake}")
        parts = (await tool.handler(arguments))["content"]
        text = "\n".join(part["text"] for part in parts if part["type"] == "text")
        return Result(call, text, [part["data"] for part in parts if part["type"] == "image"])

    def _tie_up(self) -> None:
        """If the reply was cut off, the conversation has loose ends. No brain accepts that, so they are tied up."""
        done = {id(entry.call) for entry in self._history if isinstance(entry, Result)}
        last = next((entry for entry in reversed(self._history) if isinstance(entry, Wrote)), None)
        if last and not (last.text or last.calls):
            self._history.remove(last)
        elif last:
            self._history += [Result(call, "(They cut you off, so this wasn't finished.)") for call in last.calls if id(call) not in done]

    async def tidy_up(self) -> None:
        """Between conversations: a long or old one becomes a fresh one, which is answered faster and costs less."""
        if self._history and (self._size > self.LONG or time.monotonic() - self._used_at > 3 * 3600):
            log.info("starting afresh (the conversation was %d tokens)", self._size)
            self._history.clear()
            self._size = 0


def _check(arguments: Any, schema: dict[str, Any]) -> None:
    """Small models sometimes make up arguments, or write a number as text. What can be put right is put right."""
    if not isinstance(arguments, dict):
        raise ValueError("they should be an object")
    known, kinds = schema["properties"], {"integer": int, "number": float, "boolean": bool, "string": str}
    for name in [name for name, value in arguments.items() if name not in known or value is None and name not in schema["required"]]:
        if arguments[name] is not None:
            raise ValueError(f"there is no '{name}'")
        del arguments[name]
    if missing := [name for name in schema["required"] if name not in arguments]:
        raise ValueError(f"'{missing[0]}' is missing")
    for name, value in arguments.items():
        kind = kinds[known[name]["type"]]
        if kind is bool and str(value).lower() in {"true", "false"}:
            arguments[name] = value = str(value).lower() == "true"
        elif kind in (int, float) and not isinstance(value, bool):
            try:
                arguments[name] = value = kind(float(value))
            except (TypeError, ValueError):
                raise ValueError(f"'{name}' should be a number") from None
        if kind is str and isinstance(value, (int, float)):
            arguments[name] = value = str(value)
        if not isinstance(value, kind) or isinstance(value, bool) != (kind is bool):
            raise ValueError(f"'{name}' should be a {known[name]['type']}")
        choices = known[name].get("enum")
        if choices and value not in choices:
            near = next((choice for choice in choices if choice.replace(" ", "") == value.lower().replace("_", "").replace(" ", "")), None)
            if near is None:
                raise ValueError(f"'{name}' should be one of: {', '.join(choices)}")
            arguments[name] = near
