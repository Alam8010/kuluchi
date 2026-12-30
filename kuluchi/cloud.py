"""Kuluchi's mind when it is Gemini, DeepSeek, or one of the many models on OpenRouter.

They all understand the same way of talking, "chat completions". What comes with
a reply besides its words, such as Gemini's signatures, has to go back to them
unchanged; so whatever isn't known here is kept as it came.
"""

from __future__ import annotations

import json
import logging
from collections import deque
from collections.abc import AsyncIterator
from typing import Any

import httpx2

from . import instructions, phrases
from .config import Settings, model_setting
from .pc import PC
from .phrases import Phrase
from .providers import Key, Provider
from .talker import Asked, BrainProblem, Call, Result, Slow, Talker, Wrote

log = logging.getLogger("kuluchi.brain")


class _Refused(Exception):
    def __init__(self, status: int, code: str = "", about_key: bool = False) -> None:
        super().__init__(f"{status} {code}")
        self.status, self.about_key = status, about_key


class Cloud(Talker):
    PATIENCE = 90.0  # give up if there is no sign of life for this long

    def __init__(self, settings: Settings, pc: PC, recent: deque[str], provider: Provider, key: Key | None = None) -> None:
        super().__init__(settings, pc, recent)
        self._provider, self._name = provider, provider.name
        self._key = key or Key(provider.id)
        self._http: httpx2.AsyncClient | None = None
        self._told = ""  # the instructions; they stay the same for one conversation, which makes answers quicker
        self._without: set[str] = set()  # what the chosen model turned out not to have
        self._offers = [
            {"type": "function", "function": {
                "name": tool.name, "description": tool.description,
                "parameters": {part: value for part, value in tool.input_schema.items() if part != "additionalProperties"},
            }}
            for tool in self._tools.values()
        ]  # fmt: skip

    async def start(self) -> None:
        if not self._key.is_here:
            raise BrainProblem(phrases.signed_out(self._name))
        if not self._http:
            self._http = httpx2.AsyncClient(timeout=httpx2.Timeout(self.PATIENCE, connect=15))

    async def stop(self) -> None:
        http, self._http = self._http, None
        if http:
            await http.aclose()

    async def _write(self, reply: Wrote) -> AsyncIterator[str | Slow]:
        if len(self._history) == 2 or not self._told:
            self._told = instructions.full(self._settings, self._pc.facts.all(), self._recent, search="", expert=False)
        while True:
            try:
                async for piece in self._stream(reply):
                    yield piece
                return
            except _Refused as problem:
                log.warning("%s refused: %s", self._name, problem)
                if reply.text or problem.about_key or not (part := self._can_do_without(problem.status)):
                    raise BrainProblem(self._explain(problem)) from problem
                self._without.add(part)
            except httpx2.TimeoutException as problem:
                raise BrainProblem(phrases.silent(self._name)) from problem
            except (httpx2.HTTPError, ValueError) as problem:
                log.warning("couldn't reach %s: %s", self._name, type(problem).__name__)
                raise BrainProblem(phrases.lost(self._name) if reply.text else phrases.out_of_reach(self._name)) from problem

    def _can_do_without(self, status: int) -> str:
        """Not every model can see pictures, for example. It is better to go on without that than not at all."""
        if status not in (400, 404, 415, 422):
            return ""
        if "pictures" not in self._without and any(isinstance(entry, Result) and entry.pictures for entry in self._history):
            return "pictures"
        return "" if "extras" in self._without else "extras"

    async def _stream(self, reply: Wrote) -> AsyncIterator[str]:
        asks: dict[str, Any] = {
            "model": getattr(self._settings, model_setting(self._provider.id)) or self._provider.offers[0].id,
            "messages": self._messages(), "tools": self._offers, "tool_choice": "auto",
            "stream": True, "stream_options": {"include_usage": True},
        }  # fmt: skip
        if "extras" not in self._without:
            asks |= self._provider.extras
        message: dict[str, Any] = {"role": "assistant", "content": None}
        calls: list[dict[str, Any]] = []
        ended = ""
        async with self._http.stream(
            "POST", f"{self._provider.api}/chat/completions", json=asks, headers={"Authorization": f"Bearer {self._key.get()}"}
        ) as answer:
            if answer.status_code != 200:
                raise _refusal(answer.status_code, await answer.aread())
            async for line in answer.aiter_lines():
                if not line.startswith("data:") or not (data := line[5:].strip()):
                    continue  # some send remarks in between, only to show that they are still there
                if data == "[DONE]":
                    break
                news = json.loads(data)
                if news.get("error"):
                    raise _refusal(200, data.encode())
                if usage := news.get("usage"):
                    self._size = usage.get("total_tokens") or self._size
                for choice in news.get("choices") or ():
                    delta = choice.get("delta") or {}
                    if text := delta.get("content"):
                        reply.text += text
                        yield text
                    _collect(delta, message, calls)
                    ended = choice.get("finish_reason") or ended
        if not ended:
            raise httpx2.RemoteProtocolError("the reply ended in the middle")
        message["content"] = reply.text or None
        for call in calls:
            del call["index"]
        if calls:
            message["tool_calls"] = calls
        elif not reply.text:
            return  # it had nothing to say
        reply.original = [message]
        reply.calls = [Call(call["id"], call["function"]["name"], call["function"]["arguments"]) for call in calls]

    def _messages(self) -> list[dict[str, Any]]:
        """The conversation so far, in the form that they want."""
        messages: list[dict[str, Any]] = [{"role": "system", "content": self._told}]
        pictures: list[str] = []
        for entry in [*self._history[:-1], None]:
            if pictures and not isinstance(entry, Result):  # the results of tools can only be text, so pictures come after them
                shown = [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{picture}"}} for picture in pictures]
                messages.append({"role": "user", "content": [{"type": "text", "text": "(This is the picture from your tool.)"}, *shown]})
                pictures = []
            match entry:
                case Asked():
                    messages.append({"role": "user", "content": f"[{entry.when:%A %d %B %Y, %I:%M %p}] {entry.text}"})
                case Wrote(original=[message]):
                    messages.append(message)
                case Wrote(text=text) if text:  # it was cut off
                    messages.append({"role": "assistant", "content": text})
                case Result():
                    text = entry.text
                    if entry.pictures and "pictures" in self._without:
                        text += "\n(You can't see pictures. Use read_screen instead.)"
                    elif entry.pictures:
                        pictures += entry.pictures
                    messages.append({"role": "tool", "tool_call_id": entry.call.id, "content": text or "Done."})
        return messages

    def _explain(self, problem: _Refused) -> Phrase:
        if problem.about_key or problem.status == 401:
            return phrases.bad_key(self._name)
        if problem.status == 402:
            return phrases.no_credit(self._name)
        if problem.status == 429:
            return phrases.too_much(self._name)
        return phrases.troubled(self._name)


def _collect(delta: dict[str, Any], message: dict[str, Any], calls: list[dict[str, Any]]) -> None:
    """Puts together what comes in pieces."""
    for part in ("reasoning_content", "reasoning_details", "extra_content"):
        if value := delta.get(part):
            if isinstance(value, dict):
                message[part] = message.get(part, {}) | value
            else:
                message[part] = message[part] + value if part in message else value
    for piece in delta.get("tool_calls") or ():
        place, function = piece.get("index"), piece.get("function") or {}
        call = next((call for call in reversed(calls) if place is None or call["index"] == place), None)
        starts = bool(function.get("name")) and (not call or piece.get("id") and piece["id"] != call["id"])
        if starts or not call:  # (Gemini may give several calls the same number)
            call = {"index": place, "id": piece.get("id") or f"call_{len(calls)}", "type": "function", "function": {"name": "", "arguments": ""}}
            calls.append(call)
        call["function"]["name"] = call["function"]["name"] or function.get("name") or ""
        call["function"]["arguments"] += function.get("arguments") or ""
        call |= {part: value for part, value in piece.items() if part not in ("index", "id", "type", "function") and value}


def _refusal(status: int, body: bytes) -> _Refused:
    try:
        said = json.loads(body)
    except ValueError:
        said = {}
    said = said[0] if isinstance(said, list) and said else said
    error = said.get("error") if isinstance(said, dict) else None
    if not isinstance(error, dict):
        error = {}
    code = error.get("code")
    if status == 200 and isinstance(code, int):  # it went wrong in the middle of a reply
        status = code
    about_key = "api key" in str(error.get("message") or "").lower()  # Google says 400 to a wrong key
    return _Refused(status, str(error.get("status") or error.get("type") or code or "")[:60], about_key)
