"""Connects Kuluchi with Claude.

Your own copy, started from its folder, signs in to your Claude plan. Kuluchi
never sees your password: Claude Code opens the page in your browser and keeps
the sign-in under ~/.kuluchi/claude, separate from any other Claude app.

The version that anybody can install uses a key for Claude's API instead,
because Anthropic doesn't allow other people's programs to offer that sign-in.
Claude Code is big, so there it is only downloaded when somebody adds a key.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

from . import library
from .config import HOME, INSTALLED
from .providers import Key

CLAUDE_HOME = HOME / "claude"
DOWNLOADED = CLAUDE_HOME / "program" / "claude.exe"
KEY = Key("claude")
KEY_PAGE = "https://platform.claude.com/settings/keys"
# Anthropic's own package, as it is on PyPI. Kuluchi needs only the program that is inside.
PACKAGE = library.File(
    "https://files.pythonhosted.org/packages/54/cf/5a823d875e46949a3c747f464f119ed9cdd9aeec9e261cdbf5ebcef1e48d/"
    "claude_agent_sdk-0.2.204-py3-none-win_amd64.whl",
    161073260, "d00a70221784678dc3dc8a0a6a1f288f36abd6906d28813ef4982a9e21372560",
)  # fmt: skip


def claude_program() -> Path:
    if INSTALLED:
        return DOWNLOADED
    import claude_agent_sdk

    return Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude.exe"


def get_program(progress: Callable[[float], None], cancelled: threading.Event) -> None:
    """Downloads Claude Code for the installed version, unless it is there already."""
    if DOWNLOADED.exists():
        return
    packed = DOWNLOADED.with_name("package.zip")
    library.fetch(PACKAGE, packed, progress, cancelled)
    unfinished = DOWNLOADED.with_suffix(".new")
    with zipfile.ZipFile(packed) as archive, archive.open("claude_agent_sdk/_bundled/claude.exe") as inside, unfinished.open("wb") as out:
        while block := inside.read(1 << 22):
            out.write(block)
    unfinished.replace(DOWNLOADED)
    packed.unlink()


def use_only_kuluchi_sign_in() -> None:
    """Makes Claude use Kuluchi's own sign-in and nothing else.

    A leftover ANTHROPIC_API_KEY, for example, would silently switch Kuluchi
    from your plan to paid API billing.
    """
    for name in list(os.environ):
        if name.upper().startswith(("ANTHROPIC", "CLAUDE")):
            os.environ.pop(name, None)
    CLAUDE_HOME.mkdir(parents=True, exist_ok=True)
    os.environ["CLAUDE_CONFIG_DIR"] = str(CLAUDE_HOME)


def status() -> dict:
    """Claude Code's own report: whether it is signed in, how, and on which plan."""
    result = subprocess.run(
        [claude_program(), "auth", "status"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"loggedIn": False, "detail": (result.stdout + result.stderr).strip()}


def sign_in(cancelled: threading.Event, wait: float = 600) -> None:
    """Opens Claude's sign-in page in the browser, and waits until they are done there."""
    program = subprocess.Popen(
        [claude_program(), "auth", "login", "--claudeai"],
        stdin=subprocess.PIPE,  # kept open: it would give up if there were nobody to talk to
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
    )  # fmt: skip
    end = time.monotonic() + wait
    try:
        while program.poll() is None and not cancelled.wait(0.3) and time.monotonic() < end:
            pass
    finally:
        if program.poll() is None:
            program.kill()
        program.stdin.close()


def sign_out() -> None:
    subprocess.run(
        [claude_program(), "auth", "logout"], capture_output=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW
    )
