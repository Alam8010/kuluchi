"""Kuluchi's mind when it is a model on this PC: no account, and no internet needed.

The model runs in a program of its own (llama.cpp's server), which only this PC
can reach. Such a small model needs more guidance than Claude or GPT: it gets
fewer tools, short instructions, and where a sentence is clearly a command it
has to choose a tool, because otherwise it tends to just say that it did it.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from collections import deque
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from typing import Any

import httpx2
import psutil
import win32job

from . import instructions, library, phrases
from .config import LOCAL, LOGS, Settings
from .pc import PC
from .talker import Asked, BrainProblem, Call, Result, Slow, Talker, Wrote

log = logging.getLogger("kuluchi.brain")

# What it can do with the PC. Reading the screen and clicking on things is too hard for models of this size.
TOOLS = set(
    "open_app control_window volume media brightness find_files open_file open_in_browser open_settings pc_status power "
    "remind_me list_reminders cancel_reminder take_note read_notes remember stay_awake".split()
)
JUST_TALK = "just_talk"

# A sentence with one of these in it asks for something to be done. It doesn't matter if it is wrong now and then:
# the model can still choose to just talk.
_COMMAND = re.compile(
    r"(?i)\b(open|close|start|launch|play|pause|stop|skip|next|turn|set|mute|unmute|remind|cancel|find|look for|search|"
    r"write down|note|remember|lock|sleep|restart|shut|minimi[sz]e|maximi[sz]e|show|switch|go to|louder|quieter|brighter|"
    r"dimmer|volume|battery)\b|کھول|بند|چلا|لگا|یاد (?:دلا|رکھ)|لکھ|ڈھونڈ|تلاش|کم کر|بڑھا|تیز کر|روک|لاک|بیٹری"
)
_ABOUT_TIME = re.compile(
    r"(?i)\b(time|date|day|today|tomorrow|tonight|week|month|year|remind|at|o'clock|old|when)\b|\d|بج|وقت|آج|کل|دن|تاریخ|کب|یاد دلا"
)
# "I've locked your PC", without having done anything
_CLAIMS_IT = re.compile(
    r"(?i)^(?:(?:sure|okay|ok|all right|of course)\W+)?i(?: have|'ve| will|'ll| am|'m)(?: now)? "
    r"(?:open|clos|set|turn|lock|play|paus|remind|start|launch|sav|not(?:ed|ing)|add|shut|restart|mut|search)"
)
# "A little quieter" in Urdu; small models tend to take that for "mute"
_QUIETER, _LOUDER = re.compile(r"آواز.*(?:کم|آہستہ|ہلک)"), re.compile(r"آواز.*(?:بڑھا|زیادہ|تیز|اونچ)")
_NOTES = re.compile(r"^(?:\([^()]*\)\s*)+")  # from his own software, for the bigger brains


class Offline(Talker):
    STEPS = 6
    ROOM = 8192  # tokens; more would need more memory
    LONG = 3000  # reading a long conversation again takes long
    TOO_LONG = 6000
    LEFT_ALONE = 20 * 60  # seconds after which it gives the memory back

    def __init__(self, settings: Settings, pc: PC, recent: deque[str], model: library.Model) -> None:
        super().__init__(settings, pc, recent)
        self._model = model
        self._engine = Engine()
        self._earlier: list[str] = []
        self._system = {"role": "system", "content": self._instructions()}
        self._offers = [
            {"type": "function", "function": {
                "name": tool.name, "description": tool.description.partition("\n")[0], "parameters": tool.input_schema,
            }}
            for tool in self._tools.values()
        ] + [
            {"type": "function", "function": {
                "name": JUST_TALK, "description": "Use this if none of the other tools fits what they want.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            }}
        ]  # fmt: skip
        self._starting: asyncio.Task[None] | None = None
        self._leaving: asyncio.Task[None] | None = None

    def _choose(self, tools: Iterable[Any]) -> Iterable[Any]:
        return [tool for tool in tools if tool.name in TOOLS]

    def _instructions(self) -> str:
        facts = self._pc.facts.all()
        known = "\n\nWhat you know about them:\n" + "\n".join(f"- {fact}" for fact in facts[-20:]) if facts else ""
        return instructions.short(self._settings) + known

    # ---- starting and stopping ----

    async def start(self) -> None:
        if self._leaving:
            self._leaving.cancel()
        if self._engine.is_running:
            return
        if not self._starting or self._starting.done():
            self._starting = asyncio.create_task(self._start())
        await asyncio.shield(self._starting)  # being interrupted shouldn't mean beginning again

    async def _start(self) -> None:
        began = time.monotonic()
        try:
            await self._engine.start(self._model.path, self.ROOM)
            loaded = time.monotonic()
            await self._read_instructions()
        except (EngineProblem, httpx2.HTTPError, OSError) as error:
            log.warning("the model on this PC didn't start: %r", error)
            await self._engine.stop()
            raise BrainProblem(phrases.NOT_ENOUGH_MEMORY) from error
        log.info("%s was loaded in %.1f s, and ready after %.1f s", self._model.name, loaded - began, time.monotonic() - began)

    async def _read_instructions(self) -> None:
        """Reading them takes the model many seconds, so what it has made of them is kept in a file for next time."""
        asks = self._request([self._system, {"role": "user", "content": "Hello"}], "auto")
        key = hashlib.sha256(json.dumps([asks, library.ENGINE_FILE.fingerprint, self.ROOM]).encode()).hexdigest()[:16]
        kept = f"{self._model.id}-{key}.bin"
        if (self._engine.KEPT / kept).exists():
            reply = await self._engine.http.post("/slots/0?action=restore", json={"filename": kept})
            if reply.status_code == 200:
                return
        (await self._engine.http.post("/v1/chat/completions", json=asks | {"stream": False, "max_tokens": 1})).raise_for_status()
        for old in self._engine.KEPT.glob(f"{self._model.id}-*.bin"):
            old.unlink(missing_ok=True)
        await self._engine.http.post("/slots/0?action=save", json={"filename": kept})

    async def stop(self) -> None:
        for task in (self._leaving, self._starting):
            if task and not task.done() and task is not asyncio.current_task():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, BrainProblem):
                    await task
        await self._engine.stop()

    async def tidy_up(self) -> None:
        await super().tidy_up()
        if self._leaving:
            self._leaving.cancel()
        self._leaving = asyncio.create_task(self._leave())

    async def _leave(self) -> None:
        await asyncio.sleep(self.LEFT_ALONE)
        log.info("nobody needed the model for a while; giving its memory back")
        await self._engine.stop()

    # ---- the conversation, in the form that the model wants ----

    async def ask(self, message: str, urdu: bool = False) -> AsyncIterator[str]:
        if message.startswith("(") and not _NOTES.sub("", message):  # he has just been started, and should greet them
            yield phrases.HELLO.said(urdu)
            return
        async with contextlib.aclosing(super().ask(message, urdu)) as reply:
            async for piece in reply:
                yield piece

    async def _write(self, reply: Wrote) -> AsyncIterator[str | Slow]:
        if len(self._history) == 2:  # the beginning of a conversation, which may go on from one with another brain
            self._earlier = [f"- {line[:240]}" for line in list(self._recent)[-6:]]
        self._make_room()
        messages = self._messages()
        before = self._history[-2]
        wanted = isinstance(before, Asked) and (bool(_COMMAND.search(_told(before))) or self._waits_for_a_yes(before))
        try:
            if wanted:
                async for _ in self._stream(messages, "required", reply):
                    pass  # it isn't writing to them now
                reply.calls = [call for call in reply.calls if call.name != JUST_TALK][:3]
                reply.text = ""
                if reply.calls:
                    return
            claims = False
            held = ""  # the first words wait until it is clear that they aren't a false claim
            async for piece in self._stream(messages, "none" if wanted else "auto", reply):
                if held is None:
                    yield piece
                    continue
                held += piece
                if isinstance(before, Asked) and not wanted and _CLAIMS_IT.match(held.lstrip()):
                    claims = True
                    break
                if len(held.split()) > 5 or not re.match(r"(?i)\W*(i\b|sure|ok|all right|of course)", held):
                    yield held
                    held = None
            if claims:
                reply.text, reply.calls = "", []
                async for _ in self._stream(messages, "required", reply):
                    pass
                reply.calls = [call for call in reply.calls if call.name != JUST_TALK][:3]
                reply.text = "" if reply.calls else held.strip() + "…"
                if not reply.calls:  # there is no tool for it, so it can't be true
                    reply.text = ""
                    async for piece in self._stream([*messages, _CANT], "none", reply):
                        yield piece
                return
            if held:
                yield held
            reply.calls = [call for call in reply.calls if call.name != JUST_TALK][:3]
            if not reply.text.strip() and not reply.calls:
                yield self._instead(before, reply)
        except httpx2.HTTPError as error:
            log.warning("lost the model on this PC: %r", error)
            await self._engine.stop()
            raise BrainProblem(phrases.NOT_ENOUGH_MEMORY) from error

    def _instead(self, before: Asked | Wrote | Result, reply: Wrote) -> str:
        """Small models now and then have nothing to say after using a tool."""
        urdu = next(entry.urdu for entry in reversed(self._history) if isinstance(entry, Asked))
        says_it = isinstance(before, Result) and not urdu and len(before.text) < 200
        reply.text = before.text.partition("\n")[0] if says_it else phrases.DONE.said(urdu)
        return reply.text

    def _waits_for_a_yes(self, asked: Asked) -> bool:
        earlier = [entry for entry in self._history[: self._history.index(asked)] if isinstance(entry, Result)]
        return bool(earlier) and earlier[-1].text.startswith("Not done yet") and self._history.index(asked) - self._history.index(earlier[-1]) <= 2

    def _make_room(self) -> None:
        """A conversation that has become too long loses its beginning."""
        if self._size < self.TOO_LONG:
            return
        questions = [place for place, entry in enumerate(self._history) if isinstance(entry, Asked)]
        del self._history[: questions[-2] if len(questions) > 2 else questions[-1]]
        self._size, self._earlier = 0, []

    def _messages(self) -> list[dict[str, Any]]:
        messages, urdu = [self._system], False
        for entry in self._history[:-1]:
            match entry:
                case Asked():
                    urdu = entry.urdu
                    before = ""
                    if len(messages) == 1 and self._earlier:
                        before = "What was said before:\n" + "\n".join(self._earlier) + "\n\nNow they say:\n"
                    messages.append({"role": "user", "content": before + self._question(entry)})
                case Wrote():
                    message: dict[str, Any] = {"role": "assistant", "content": entry.text}
                    if entry.calls:
                        message["tool_calls"] = [
                            {"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}}
                            for call in entry.calls
                        ]
                    messages.append(message)
                case Result():
                    now = "Ask them now, in one short question" if entry.text.startswith("Not done yet") else "Tell them that in a few words"
                    text = f"{entry.text[:1500]}\n\n{now}, in {'Urdu' if urdu else 'English'}."
                    messages.append({"role": "tool", "tool_call_id": entry.call.id, "content": text})
        return messages

    def _question(self, asked: Asked) -> str:
        """What works with small models was found by trying: the note has to come after the question, not before it."""
        text = _told(asked)
        if self._waits_for_a_yes(asked):
            note = f"If that was a yes, call the same tool again in exactly the same way. If not, call {JUST_TALK}."
        elif _COMMAND.search(text):
            note = "Call the right tool."
            if _QUIETER.search(text) or _LOUDER.search(text):
                note += f" It means: volume, with change {-10 if _QUIETER.search(text) else 10}."
        else:
            note = f"Answer in {'Urdu' if asked.urdu else 'English'}."
        if _ABOUT_TIME.search(text):
            note += f" It is {asked.when:%A %d %B %Y, %I:%M %p}."
        return f"{text}\n\n{note}"

    def _request(self, messages: list[dict[str, Any]], tools: str) -> dict[str, Any]:
        return {
            "messages": messages, "tools": self._offers, "tool_choice": tools, "stream": True, "max_tokens": 400,
            "temperature": 0.3, "cache_prompt": True, "chat_template_kwargs": {"enable_thinking": False},
        }  # fmt: skip

    async def _stream(self, messages: list[dict[str, Any]], tools: str, reply: Wrote) -> AsyncIterator[str]:
        calls: dict[int, Call] = {}
        began, first = time.monotonic(), 0.0
        async with self._engine.http.stream("POST", "/v1/chat/completions", json=self._request(messages, tools)) as answer:
            answer.raise_for_status()
            async for line in answer.aiter_lines():
                if not line.startswith("data: {"):
                    continue
                news = json.loads(line[6:])
                if "error" in news:
                    raise httpx2.RemoteProtocolError(str(news["error"])[:200])
                if timing := news.get("timings"):
                    self._size = timing.get("cache_n", 0) + timing.get("prompt_n", 0) + timing.get("predicted_n", 0)
                for choice in news.get("choices", ()):
                    delta = choice["delta"]
                    first = first or time.monotonic() - began
                    for part in delta.get("tool_calls") or ():
                        call = calls.setdefault(part["index"], Call(f"call{len(self._history)}x{part['index']}", ""))
                        call.name += part["function"].get("name") or ""
                        call.arguments += part["function"].get("arguments") or ""
                    if piece := delta.get("content"):
                        reply.text += piece
                        yield piece
        reply.calls = list(calls.values())
        log.info("the model on this PC began after %.1f s and took %.1f s", first, time.monotonic() - began)


_CANT = {
    "role": "user",
    "content": "(You can't do that, because you have no tool for it. Tell them so in one short sentence, in their language.)",
}


def _told(asked: Asked) -> str:
    """Only what they said themselves. (When there is nothing but a note, as in the beginning, that is what to answer.)"""
    return _NOTES.sub("", asked.text).strip() or asked.text.strip("() ")


class EngineProblem(Exception):
    pass


class Engine:
    """llama.cpp's server, with one model in it. It listens only to this PC, and only to whoever has the key."""

    KEPT = LOCAL / "kept"
    PATIENCE = 240  # seconds, for loading a big model from a slow disk

    def __init__(self) -> None:
        self._program: subprocess.Popen[bytes] | None = None
        self._job: Any = None
        self.http = httpx2.AsyncClient()

    @property
    def is_running(self) -> bool:
        return self._program is not None and self._program.poll() is None

    async def start(self, model: Path, room: int) -> None:
        await self.stop()
        if not library.PROGRAM.exists():
            raise EngineProblem("the program isn't there")
        key, port = secrets.token_urlsafe(24), _free_port()
        self.http = httpx2.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", headers={"Authorization": f"Bearer {key}"}, timeout=httpx2.Timeout(180, connect=5),
            trust_env=False,
        )  # fmt: skip
        self.KEPT.mkdir(parents=True, exist_ok=True)
        LOGS.mkdir(parents=True, exist_ok=True)
        cores = psutil.cpu_count(logical=False) or 4
        command = [
            library.PROGRAM, "-m", model, "--host", "127.0.0.1", "--port", port, "--ctx-size", room, "--parallel", 1,
            "--threads", min(cores, 8), "--offline", "--no-ui", "--slot-save-path", self.KEPT,
            # On the graphics chip of an ordinary laptop it would be slower, and more often wrong.
            "--device", "none", "--gpu-layers", 0,
        ]  # fmt: skip
        # Microsoft's runtime, which the program needs, came with Kuluchi's own Python.
        env = os.environ | {"LLAMA_API_KEY": key, "PATH": f"{sys.prefix}{os.pathsep}{os.environ['PATH']}"}
        with (LOGS / "engine.log").open("wb") as output:
            self._program = subprocess.Popen(
                [str(part) for part in command], env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )  # fmt: skip
        self._tie_to_kuluchi()
        await self._wait_until_loaded()

    def _tie_to_kuluchi(self) -> None:
        """However Kuluchi ends, even in a crash, the program ends too; it would otherwise go on using a lot of memory."""
        self._job = win32job.CreateJobObject(None, "")
        limits = win32job.QueryInformationJobObject(self._job, win32job.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(self._job, win32job.JobObjectExtendedLimitInformation, limits)
        win32job.AssignProcessToJobObject(self._job, int(self._program._handle))

    async def _wait_until_loaded(self) -> None:
        async with asyncio.timeout(self.PATIENCE):
            while self.is_running:
                with contextlib.suppress(httpx2.TransportError):
                    if (await self.http.get("/health")).status_code == 200:
                        return
                await asyncio.sleep(0.1)
        raise EngineProblem("it ended by itself")

    async def stop(self) -> None:
        program, self._program = self._program, None
        if program and program.poll() is None:
            program.terminate()
            await asyncio.to_thread(program.wait, 10)
        await self.http.aclose()
        self._job = None


def _free_port() -> int:
    with socket.socket() as test:
        test.bind(("127.0.0.1", 0))
        return test.getsockname()[1]
