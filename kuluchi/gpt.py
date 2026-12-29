"""Kuluchi's mind when it is GPT, on your own ChatGPT plan."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import AsyncIterator
from typing import Any

import httpx2

from . import instructions, phrases
from .config import Settings
from .gpt_signin import Account, SignedOut, SignInProblem
from .pc import PC
from .phrases import Phrase
from .talker import Asked, BrainProblem, Call, Result, Slow, Talker, Wrote

log = logging.getLogger("kuluchi.brain")

NAME = "GPT"


class _Refused(Exception):
    def __init__(self, status: int, code: str, param: str) -> None:
        super().__init__(f"{status} {code} {param}")
        self.status, self.code, self.param = status, code, param


class Gpt(Talker):
    PATIENCE = 90.0  # give up if GPT shows no sign of life for this long

    def __init__(self, settings: Settings, pc: PC, recent: deque[str], account: Account | None = None) -> None:
        super().__init__(settings, pc, recent)
        self._account = account or Account()
        self._http: httpx2.AsyncClient | None = None
        self._told = ""  # the instructions; they stay the same for one conversation, which makes answers quicker
        self._without: set[str] = set()  # what the chosen model turned out not to have
        self._offers = {
            "type": "namespace",
            "name": "pc",
            "description": "Everything you can do on this person's PC.",
            "tools": [
                {"type": "function", "name": tool.name, "description": tool.description, "parameters": tool.input_schema}
                for tool in self._tools.values()
            ],
        }

    async def start(self) -> None:
        if not self._account.is_signed_in:
            raise BrainProblem(phrases.signed_out(NAME))
        if not self._http:
            self._http = httpx2.AsyncClient(timeout=httpx2.Timeout(self.PATIENCE, connect=15))

    async def stop(self) -> None:
        http, self._http = self._http, None
        if http:
            await http.aclose()

    async def _write(self, reply: Wrote) -> AsyncIterator[str | Slow]:
        if len(self._history) == 2 or not self._told:
            self._told = instructions.full(self._settings, self._pc.facts.all(), self._recent, search="web_search", expert=False)
        renewed = False
        while True:
            try:
                async for piece in self._stream(reply, renewed):
                    yield piece
                return
            except _Refused as problem:
                log.warning("GPT refused: %s", problem)
                if problem.status == 401 and not renewed:
                    renewed = True
                elif problem.code == "subscription_sharing_unsupported_capability" and (part := self._can_do_without(problem.param)):
                    self._without.add(part)
                else:
                    raise BrainProblem(_explain(problem)) from problem
            except SignedOut as problem:
                raise BrainProblem(phrases.signed_out(NAME)) from problem
            except httpx2.TimeoutException as problem:
                raise BrainProblem(phrases.silent(NAME)) from problem
            except (httpx2.HTTPError, SignInProblem) as problem:
                log.warning("couldn't reach GPT: %r", problem)
                raise BrainProblem(phrases.lost(NAME) if reply.text else phrases.out_of_reach(NAME)) from problem

    def _can_do_without(self, param: str) -> str:
        """Not every model can search the web, for example. It is better to go on without that than not at all."""
        for part in ("reasoning", "web_search"):
            if part not in self._without and (param.startswith(part) or part == "web_search" and param.startswith("tools")):
                return part
        return ""

    async def _model(self) -> str:
        if not self._settings.gpt_model:
            offered = await asyncio.to_thread(self._account.models)
            if not offered:
                raise BrainProblem(phrases.NOT_ALLOWED)
            self._settings.gpt_model = offered[0][0]
        return self._settings.gpt_model

    async def _stream(self, reply: Wrote, renew: bool) -> AsyncIterator[str | Slow]:
        token = await asyncio.to_thread(self._account.token, renew)
        asks: dict[str, Any] = {
            "model": await self._model(), "instructions": self._told, "input": self._input(), "store": False, "stream": True,
            "tools": [self._offers] if "web_search" in self._without else [self._offers, {"type": "web_search"}],
        }  # fmt: skip
        if "reasoning" not in self._without:
            asks["reasoning"] = {"effort": "low"}  # answering at once matters more than pondering
        items: list[dict[str, Any]] = []
        async with self._http.stream(
            "POST", f"{self._account.api}/responses", json=asks, headers={"Authorization": f"Bearer {token}"}
        ) as answer:
            if answer.status_code != 200:
                raise _refusal(answer.status_code, await answer.aread())
            async for line in answer.aiter_lines():
                if not line.startswith("data:") or line[5:].strip() in ("", "[DONE]"):
                    continue
                news = json.loads(line[5:])
                match news.get("type"):
                    case "response.output_text.delta":
                        reply.text += news["delta"]
                        yield news["delta"]
                    case "response.output_item.added" if news["item"]["type"] == "web_search_call":
                        yield Slow("WebSearch")
                    case "response.output_item.done":
                        items.append(news["item"])
                        if news["item"]["type"] == "message":
                            yield "\n"  # what follows is a new thought
                    case "response.completed":
                        usage = news["response"].get("usage") or {}
                        self._size = usage.get("total_tokens", self._size)
                        # Only now is it sure that the tools are really wanted.
                        reply.original = items
                        reply.calls = [
                            Call(item["call_id"], item["name"], item["arguments"]) for item in items if item["type"] == "function_call"
                        ]
                        return
                    case "response.failed" | "response.incomplete":
                        problem = news["response"].get("error") or {}
                        raise _Refused(200, str(problem.get("code") or news["type"]), "")
                    case "error":
                        raise _Refused(200, str(news.get("code") or "error"), str(news.get("param") or ""))
        raise httpx2.RemoteProtocolError("the reply ended in the middle")

    def _input(self) -> list[dict[str, Any]]:
        """The conversation so far, in the form that GPT wants."""
        items: list[dict[str, Any]] = []
        for entry in self._history[:-1]:
            match entry:
                case Asked():
                    text = f"[{entry.when:%A %d %B %Y, %I:%M %p}] {entry.text}"
                    items.append({"role": "user", "content": [{"type": "input_text", "text": text}]})
                case Wrote(original=[_, *_]):
                    items += entry.original
                case Wrote(text=text) if text:  # it was cut off
                    items.append({"role": "assistant", "content": [{"type": "output_text", "text": text}]})
                case Result():
                    output: str | list[dict[str, Any]] = entry.text
                    if entry.pictures:
                        output = [{"type": "input_text", "text": entry.text}] + [
                            {"type": "input_image", "image_url": f"data:image/jpeg;base64,{picture}", "detail": "auto"}
                            for picture in entry.pictures
                        ]
                    items.append({"type": "function_call_output", "call_id": entry.call.id, "output": output})
        return items


def _refusal(status: int, body: bytes) -> _Refused:
    try:
        said = json.loads(body)
    except ValueError:
        said = {}
    error = said.get("error") if isinstance(said, dict) else None
    if not isinstance(error, dict):
        error = {}
    return _Refused(status, str(error.get("code") or ""), str(error.get("param") or ""))


def _explain(problem: _Refused) -> Phrase:
    code = problem.code
    if problem.status == 429 or code == "subscription_sharing_usage_limit_exceeded":
        return phrases.used_up("ChatGPT")
    if problem.status == 401 or code == "subscription_sharing_invalid_user":
        return phrases.signed_out(NAME)
    if problem.status == 403 or code == "subscription_sharing_user_not_eligible":
        return phrases.NOT_ALLOWED
    return phrases.troubled(NAME)
