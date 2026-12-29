"""Signs Kuluchi in to your Claude plan, using Claude's own sign-in page.

Kuluchi never sees your password: Claude Code opens the page in your browser and
keeps the sign-in under ~/.kuluchi/claude, separate from any other Claude app.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path

from .config import HOME

CLAUDE_HOME = HOME / "claude"


def claude_program() -> Path:
    import claude_agent_sdk

    return Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude.exe"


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
