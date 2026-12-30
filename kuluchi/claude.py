"""Kuluchi's mind when it is Claude, on your own Claude plan. (The version for everybody uses a key instead; see signin.py.)

A quick everyday model holds the conversation and uses the PC tools. For hard
questions it calls in a stronger one, the "expert".
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime

from claude_agent_sdk import (
    AgentDefinition,
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ClaudeSDKError,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    create_sdk_mcp_server,
)

from . import instructions, phrases, signin
from .config import HOME, INSTALLED, Settings
from .pc import PC, tools_for
from .phrases import Phrase
from .talker import BrainProblem

log = logging.getLogger("kuluchi.brain")

@dataclass
class _Turn:
    urdu: bool
    pieces: asyncio.Queue[str | None] = field(default_factory=asyncio.Queue)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    said: str = ""
    writing: bool = False  # in the middle of a piece of text, rather than using a tool
    problem: Phrase | None = None


class Claude:
    PATIENCE = 90.0  # give up if Claude shows no sign of life for this long

    def __init__(self, settings: Settings, pc: PC, recent: deque[str]) -> None:
        self._settings = settings
        self._pc = pc
        self._client: ClaudeSDKClient | None = None
        self._connecting: asyncio.Task[None] | None = None
        self._listener: asyncio.Task[None] | None = None
        self._turn: _Turn | None = None
        self._sign_of_life = 0.0
        self._limit_resets_at: int | None = None
        self._size = 0  # how much Claude has to re-read each time, in tokens
        self._used_at = time.monotonic()
        self._recent = recent  # the last things that were said, shared by all brains; carried over into a fresh session

    # ---- talking to Claude ----

    async def ask(self, message: str, urdu: bool = False) -> AsyncIterator[str]:
        """Sends what was said, and yields the reply piece by piece while it is being written.

        `urdu` is the language it was said in. Claude notices that himself; it's for what is said without asking him.
        """
        await self.start()
        turn = self._turn = _Turn(urdu)
        self._sign_of_life = self._used_at = time.monotonic()
        try:
            await self._client.query(f"[{datetime.now():%A %d %B %Y, %I:%M %p}] {message}")
        except (ClaudeSDKError, OSError) as error:
            await self.stop()
            raise BrainProblem(phrases.lost("Claude")) from error
        while (piece := await self._next_piece(turn)) is not None:
            turn.said += piece
            yield piece
        if turn.said.strip():
            self._recent += [f"They said: {message}", f"You said: {turn.said.strip()}"]
        if turn.problem:
            raise BrainProblem(turn.problem)

    async def _next_piece(self, turn: _Turn) -> str | None:
        while True:
            try:
                return await asyncio.wait_for(turn.pieces.get(), 5)
            except TimeoutError:
                if time.monotonic() - self._sign_of_life > self.PATIENCE:
                    await self.stop()
                    raise BrainProblem(phrases.silent("Claude")) from None

    async def interrupt(self) -> None:
        """Stops the current reply, so that the next question can be asked."""
        turn = self._turn
        if not turn or turn.done.is_set() or not self._client:
            return
        if turn.said.strip():
            self._recent.append(f"You began to say: {turn.said.strip()}")
        try:
            await self._client.interrupt()
            await asyncio.wait_for(turn.done.wait(), 3)
        except (TimeoutError, ClaudeSDKError, OSError):
            log.warning("the interrupted reply didn't end; starting a fresh session")
            await self.stop()

    # ---- starting and stopping ----

    async def start(self) -> None:
        """Connects to Claude, unless that is done or already under way."""
        if self._client:
            return
        if not self._connecting or self._connecting.done():
            self._connecting = asyncio.create_task(self._connect())
        await asyncio.shield(self._connecting)  # being interrupted shouldn't leave it half connected

    async def _connect(self) -> None:
        if INSTALLED and not (signin.KEY.is_here and signin.claude_program().exists()):
            raise BrainProblem(phrases.signed_out("Claude"))
        client = ClaudeSDKClient(self._options())
        try:
            await client.connect()
        except (ClaudeSDKError, OSError) as error:
            log.exception("couldn't start Claude")
            raise BrainProblem(phrases.cant_start("Claude")) from error
        self._client = client
        self._size = 0
        self._listener = asyncio.create_task(self._listen(client))

    async def stop(self) -> None:
        client, self._client = self._client, None
        listener, self._listener = self._listener, None
        self._end_turn()
        if listener:
            listener.cancel()
        if client:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(client.disconnect(), 10)

    async def tidy_up(self) -> None:
        """Between conversations: a long or old session becomes a fresh one, which answers faster and costs less."""
        if self._client and (self._size > 40_000 or time.monotonic() - self._used_at > 3 * 3600):
            log.info("starting a fresh session (the old one was %d tokens)", self._size)
            await self.stop()
            await self.start()

    def _options(self) -> ClaudeAgentOptions:
        everyday = self._settings.everyday_model
        workplace = HOME / "claude" / "workplace"  # an empty folder, so Claude finds no project files
        workplace.mkdir(parents=True, exist_ok=True)
        return ClaudeAgentOptions(
            system_prompt=self._instructions(),
            model=everyday,
            effort="low",
            # Answering at once matters more than pondering. (Only Haiku lets thinking be turned off.)
            thinking={"type": "disabled"} if "haiku" in everyday else None,
            tools=["WebSearch", "Agent"],
            allowed_tools=["mcp__pc", "WebSearch", "Agent"],
            permission_mode="dontAsk",
            mcp_servers={"pc": create_sdk_mcp_server("pc", tools=tools_for(self._pc))},
            strict_mcp_config=True,
            setting_sources=[],
            agents={
                "expert": AgentDefinition(
                    description="A stronger thinker for hard questions: planning, maths, code, writing, comparisons.",
                    prompt=instructions.EXPERT,
                    tools=["WebSearch"],
                    model=self._settings.expert_model,
                    effort="medium",
                )
            },
            include_partial_messages=True,
            cwd=workplace,
            cli_path=signin.claude_program(),
            env=({"ANTHROPIC_API_KEY": signin.KEY.get()} if INSTALLED else {}) | {
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
                "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
                "CLAUDE_CODE_SKIP_PROMPT_HISTORY": "1",
                "CLAUDE_CODE_MAX_RETRIES": "3",
                "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
                "ENABLE_TOOL_SEARCH": "false",
            },
            stderr=lambda line: log.debug("claude: %s", line),
        )

    def _instructions(self) -> str:
        return instructions.full(self._settings, self._pc.facts.all(), self._recent, search="WebSearch", expert=True)

    # ---- hearing back from Claude ----

    async def _listen(self, client: ClaudeSDKClient) -> None:
        try:
            async for message in client.receive_messages():
                self._sign_of_life = time.monotonic()
                self._take(message)
        except (ClaudeSDKError, OSError):
            log.exception("the connection to Claude broke")
        # Only reached when Claude's program has ended.
        if self._client is client:
            self._client = None
        self._end_turn(phrases.lost("Claude"))

    def _take(self, message: object) -> None:
        turn = self._turn
        match message:
            case StreamEvent(parent_tool_use_id=None, event=event) if turn:
                if event["type"] == "content_block_start":
                    turn.writing = event["content_block"]["type"] == "text"
                    slow = phrases.BEFORE_SLOW_THINGS.get(event["content_block"].get("name"))
                    if slow and not turn.said and turn.pieces.empty():
                        turn.pieces.put_nowait(random.choice(slow).said(turn.urdu) + "\n")
                elif event["type"] == "content_block_delta" and event["delta"]["type"] == "text_delta":
                    turn.pieces.put_nowait(event["delta"]["text"])
                elif event["type"] == "content_block_stop" and turn.writing:
                    turn.pieces.put_nowait("\n")  # what follows is a new thought, maybe after using a tool
                elif event["type"] == "message_start":
                    usage = event["message"].get("usage") or {}
                    self._size = sum(v for k, v in usage.items() if k.endswith("input_tokens") and isinstance(v, int))
            case RateLimitEvent(rate_limit_info=limit):
                if limit.status != "allowed":
                    log.info("plan limit: %s, %s used", limit.status, limit.utilization)
                self._limit_resets_at = limit.resets_at if limit.status == "rejected" else None
            case AssistantMessage(error=error, parent_tool_use_id=None) if error and turn:
                log.warning("Claude reported: %s", error)
                turn.problem = self._explain(error)
            case ResultMessage():
                failed = message.is_error and not (message.terminal_reason or "").startswith("aborted")
                if failed:
                    log.warning("reply failed: %s %s %s", message.subtype, message.terminal_reason, message.errors)
                self._end_turn(phrases.troubled("Claude") if failed else None)

    def _end_turn(self, problem: Phrase | None = None) -> None:
        if self._turn and not self._turn.done.is_set():
            self._turn.problem = self._turn.problem or problem
            self._turn.done.set()
            self._turn.pieces.put_nowait(None)

    def _explain(self, error: str) -> Phrase:
        if error == "authentication_failed":
            return phrases.signed_out("Claude")
        if INSTALLED and error in {"rate_limit", "billing_error"}:
            return phrases.no_credit("Claude") if error == "billing_error" else phrases.too_much("Claude")
        if error in {"rate_limit", "billing_error"}:
            return phrases.used_up("Claude", datetime.fromtimestamp(self._limit_resets_at) if self._limit_resets_at else None)
        return phrases.out_of_reach("Claude") if error == "server_error" else phrases.troubled("Claude")
