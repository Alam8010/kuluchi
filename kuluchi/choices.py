"""What is on the Models page, and what its buttons do.

The page itself is drawn in window.py. Everything here that takes time (signing
in, downloading) runs in the background, so several things can go on at once.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import config, library, signin
from .brain import LOCAL
from .config import Settings
from .events import NewBrain
from .gpt_signin import Account, SignedOut, SignInProblem

log = logging.getLogger("kuluchi.choices")

CLAUDE_MODELS = (("sonnet", "Sonnet: quick and clever"), ("haiku", "Haiku: uses less of your plan"), ("opus", "Opus: the cleverest"))
USAGE_PAGE = "https://chatgpt.com/settings/usage"


@dataclass(frozen=True)
class Card:
    """One model on the page."""

    id: str
    name: str
    about: str
    note: str = ""  # how things are, or what went wrong
    in_use: bool = False
    progress: float | None = None  # of a download, from 0 to 1
    buttons: tuple[tuple[str, str], ...] = ()  # (what it does, what is on it); the first one is the most important
    models: tuple[tuple[str, str], ...] = ()  # to choose from, as (name for the computer, name for people)
    model: str = ""  # the chosen one


@dataclass
class _Work:
    """Something that is going on in the background for one of the cards."""

    cancelled: threading.Event = field(default_factory=threading.Event)
    progress: float | None = None


class Choices:
    def __init__(self, settings: Settings, changed: Callable[[], None], claude: Any = signin, gpt: Account | None = None) -> None:
        """`changed` is called, from any thread, whenever the page should be drawn again."""
        self._settings, self._changed = settings, changed
        self._claude, self._gpt = claude, gpt or Account()
        self.post: Callable[[object], None] = lambda event: None  # to the conversation, once that has loaded
        self._claude_in: bool | None = None  # None: not known yet
        self._gpt_models: list[tuple[str, str]] = []
        self._notes: dict[str, str] = {}
        self._work: dict[str, _Work] = {}
        self._lock = threading.RLock()

    def connect(self, post: Callable[[object], None], using: str) -> None:
        """The conversation has loaded, and is `using` a brain. They may have chosen another one in the meantime."""
        self.post = post
        if self._settings.brain != using:
            post(NewBrain(self._settings.brain, self.in_use))

    # ---- the page ----

    def online(self) -> list[Card]:
        return [self._claude_card(), self._gpt_card()]

    def on_this_pc(self) -> list[Card]:
        return [self._local_card(model) for model in library.CATALOGUE if model.is_here]

    def to_download(self) -> list[Card]:
        return [self._local_card(model) for model in library.CATALOGUE if not model.is_here]

    @property
    def in_use(self) -> str:
        """What it says at the bottom of the window, such as "Claude" or "Gemma 4 E2B"."""
        return _name(self._settings.brain)

    def _claude_card(self) -> Card:
        about = "By Anthropic. Uses your Claude plan. Needs the internet."
        if "claude" in self._work:
            return Card("claude", "Claude", about, "Waiting for you to sign in on the page in your browser…", buttons=(("cancel", "Cancel"),))
        if self._claude_in is None:
            return Card("claude", "Claude", about, "Checking your sign-in…")
        note = self._notes.get("claude", "")
        if not self._claude_in:
            return Card("claude", "Claude", about, note, buttons=(("sign in", "Sign in to Claude"),))
        in_use = self._settings.brain == "claude"
        buttons = (() if in_use else (("use", "Use Claude"),)) + (("sign out", "Sign out"),)
        return Card("claude", "Claude", about, note or "Signed in", in_use, None, buttons, CLAUDE_MODELS, self._settings.everyday_model)

    def _gpt_card(self) -> Card:
        about = "By OpenAI. Uses your ChatGPT plan. Needs the internet."
        if "gpt" in self._work:
            return Card("gpt", "GPT", about, "Waiting for you to sign in on the page in your browser…", buttons=(("cancel", "Cancel"),))
        note = self._notes.get("gpt", "")
        if not self._gpt.is_signed_in:
            return Card("gpt", "GPT", about, note, buttons=(("sign in", "Continue with ChatGPT"),))
        in_use = self._settings.brain == "gpt"
        buttons = (() if in_use else (("use", "Use GPT"),)) + (("usage", "Manage usage"), ("sign out", "Sign out"))
        if not self._gpt.noticed:
            note = note or "You're using your ChatGPT plan: what you ask me counts towards it. You can manage that in ChatGPT's settings."
            buttons = (("got it", "Got it"), ("usage", "Manage usage"))
        return Card(
            "gpt", "GPT", about, note or "Signed in. Using ChatGPT plan", in_use, None, buttons,
            tuple(self._gpt_models), self._settings.gpt_model,
        )  # fmt: skip

    def _local_card(self, model: library.Model) -> Card:
        id, note = LOCAL + model.id, self._notes.get(LOCAL + model.id, "")
        about = f"{model.about} {model.file.size / 1e9:.1f} GB on the disk, and about {model.needs} GB of memory while in use."
        if work := self._work.get(id):
            return Card(id, model.name, about, "Downloading…", False, work.progress or 0.0, (("cancel", "Cancel"),))
        if not model.is_here:
            started = model.path.with_name(model.path.name + ".part").exists()
            return Card(id, model.name, about, note, buttons=(("download", "Go on downloading" if started else "Download"),))
        in_use = self._settings.brain == id
        buttons = (() if in_use else (("use", "Use"),)) + (("delete", "Delete"),)
        return Card(id, model.name, about, note or "Works without internet", in_use, None, buttons)

    # ---- the buttons ----

    def look(self) -> None:
        """Finds out in the background who is signed in."""
        self._in_background("look at claude", self._look_at_claude)
        if self._gpt.is_signed_in and not self._gpt_models:
            self._in_background("look at gpt", self._look_at_gpt)

    def press(self, id: str, button: str) -> None:
        log.info("models page: %s, %s", id, button)
        self._notes.pop(id, None)
        match button:
            case "use":
                self._use(id)
            case "cancel":
                if work := self._work.get(id):
                    work.cancelled.set()
            case "sign in":
                self._begin(id, self._sign_in_to_claude if id == "claude" else self._sign_in_to_gpt)
            case "sign out":
                self._in_background(f"sign out of {id}", lambda: self._sign_out(id))
            case "download":
                self._begin(id, lambda work: self._download(id, work))
            case "delete":
                self._in_background(f"delete {id}", lambda: self._delete(id))
            case "usage":
                webbrowser.open(USAGE_PAGE)
            case "got it":
                self._gpt.notice()
        self._changed()

    def choose_model(self, id: str, model: str) -> None:
        """Another model of Claude or GPT."""
        name = "everyday_model" if id == "claude" else "gpt_model"
        if getattr(self._settings, name) == model:
            return
        setattr(self._settings, name, model)
        config.save(name, model)
        if self._settings.brain == id:
            self.post(NewBrain(id, _name(id)))
        self._changed()

    def _use(self, id: str) -> None:
        self._settings.brain = id
        config.save("brain", id)
        self.post(NewBrain(id, _name(id)))
        self._changed()

    def _use_if_first(self, id: str) -> None:
        """The first model that is ready is put to use at once; after that, only when they say so."""
        if not self._settings.brain:
            self._use(id)

    def _stop_using(self, id: str) -> None:
        if self._settings.brain == id:
            self._use("")

    # ---- in the background ----

    def _in_background(self, name: str, work: Callable[[], None]) -> None:
        def run() -> None:
            try:
                work()
            except Exception:
                log.exception("the models page couldn't %s", name)
            self._changed()

        threading.Thread(target=run, name=name, daemon=True).start()

    def _begin(self, id: str, do: Callable[[_Work], None]) -> None:
        """Something that shows on the card while it goes on, and can be cancelled."""
        with self._lock:
            if id in self._work:
                return
            work = self._work[id] = _Work()

        def run() -> None:
            note = ""
            try:
                do(work)
            except library.Cancelled:
                pass
            except (library.LibraryProblem, SignInProblem) as problem:
                note = str(problem)
            except SignedOut:
                note = "The sign-in didn't work. Please try again."
            except Exception as problem:
                log.exception("the work for %s failed", id)
                note = f"That didn't work: {problem}"
            with self._lock:
                self._work.pop(id, None)
                if note and not work.cancelled.is_set():
                    self._notes[id] = note
            self._changed()

        threading.Thread(target=run, name=f"work for {id}", daemon=True).start()

    def _look_at_claude(self) -> None:
        self._claude_in = False if self._claude_in is None else self._claude_in  # in case the question itself fails
        self._claude_in = bool(self._claude.status().get("loggedIn"))

    def _look_at_gpt(self) -> None:
        try:
            self._gpt_models = self._gpt.models()
        except (SignInProblem, SignedOut) as problem:
            self._notes["gpt"] = str(problem) or "You are signed out. Please sign in again."
            return
        names = [name for name, _ in self._gpt_models]
        if names and self._settings.gpt_model not in names:
            self._settings.gpt_model = names[0]
            config.save("gpt_model", names[0])

    def _sign_in_to_claude(self, work: _Work) -> None:
        self._claude.sign_in(work.cancelled)
        self._claude_in = bool(self._claude.status().get("loggedIn"))
        if self._claude_in:
            self._use_if_first("claude")
        elif not work.cancelled.is_set():
            raise SignInProblem("Claude wasn't connected. Please try again.")

    def _sign_in_to_gpt(self, work: _Work) -> None:
        self._gpt.sign_in(work.cancelled)
        if self._gpt.is_signed_in:
            self._look_at_gpt()
            if self._gpt_models:
                self._use_if_first("gpt")

    def _sign_out(self, id: str) -> None:
        self._stop_using(id)
        if id == "claude":
            self._claude.sign_out()
            self._claude_in = bool(self._claude.status().get("loggedIn"))
        else:
            self._gpt_models = []
            if not self._gpt.sign_out():
                self._notes[id] = "Signed out here, but OpenAI didn't confirm it. You can disconnect Kuluchi in ChatGPT's settings."

    def _download(self, id: str, work: _Work) -> None:
        def progress(share: float) -> None:
            if work.progress is None or share - work.progress > 0.002 or share == 1:
                work.progress = share
                self._changed()

        model = library.find(id.removeprefix(LOCAL))
        library.download(model, progress, work.cancelled)
        self._use_if_first(id)

    def _delete(self, id: str) -> None:
        self._stop_using(id)
        model = library.find(id.removeprefix(LOCAL))
        for attempt in range(20):  # the program that runs it needs a moment to let go of the file
            try:
                library.delete(model)
                return
            except library.LibraryProblem as problem:
                if attempt == 19:
                    self._notes[id] = str(problem)
            threading.Event().wait(0.5)

    def close(self) -> None:
        """Kuluchi is closing: nothing should go on in the background."""
        for work in list(self._work.values()):
            work.cancelled.set()
        with contextlib.suppress(RuntimeError):
            for thread in threading.enumerate():
                if thread.name.startswith("work for "):
                    thread.join(3)


def _name(choice: str) -> str:
    if choice.startswith(LOCAL):
        model = library.find(choice.removeprefix(LOCAL))
        return model.name if model else ""
    return {"claude": "Claude", "gpt": "GPT"}.get(choice, "")
