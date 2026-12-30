"""Which models there are, how things are with each, and what the buttons for them do.

The Models page is drawn in models_page.py, and the two lists on the main
screen in picker.py. Everything here that takes time (signing
in, downloading) runs in the background, so several things can go on at once.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from . import config, library, providers, signin
from .brain import LOCAL
from .config import INSTALLED, Settings, model_setting
from .door import SignInProblem
from .events import NewBrain
from .gpt_signin import Account, SignedOut
from .providers import Key, Offer, Provider

log = logging.getLogger("kuluchi.choices")

CLAUDE_MODELS = (("sonnet", "Sonnet: quick and clever"), ("haiku", "Haiku: uses less of your plan"), ("opus", "Opus: the cleverest"))
USAGE_PAGE = "https://chatgpt.com/settings/usage"
WAITING = "Waiting for you to sign in on the page in your browser…"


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
    asks: str = ""  # there is a box for typing something in, and this is what belongs there


@dataclass(frozen=True)
class Entry:
    """One model in the lists on the main screen."""

    id: str  # "claude", "gpt", "gemini"..., or "local:" and a name; that is how the settings call a brain
    model: str  # which one of theirs; empty for local ones
    name: str
    where: str
    status: str
    ready: bool = False  # it can be used right now
    in_use: bool = False
    progress: float | None = None

    @property
    def group(self) -> str:
        return "Ready to use" if self.ready else "Can be downloaded" if self.id.startswith(LOCAL) else "Need a sign-in or a key"


@dataclass
class _Work:
    """Something that is going on in the background for one of the cards."""

    cancelled: threading.Event = field(default_factory=threading.Event)
    progress: float | None = None


class Choices:
    def __init__(
        self, settings: Settings, changed: Callable[[], None], claude: Any = signin, gpt: Account | None = None,
        keys: dict[str, Key] | None = None, with_plan: bool = not INSTALLED,
    ) -> None:  # fmt: skip
        """`changed` is called, from any thread, whenever the page should be drawn again."""
        self._settings, self._changed = settings, changed
        self._claude, self._gpt = claude, gpt or Account()
        self.post: Callable[[object], None] = lambda event: None  # to the conversation, once that has loaded
        self._claude_in: bool | None = None  # None: not known yet
        self._gpt_models: list[tuple[str, str]] = []
        self._with_plan = with_plan  # whether Claude is used with a plan, or with a key
        self._keys = keys or {id: Key(id) for id in providers.ALL} | {"claude": signin.KEY}
        self._offers: dict[str, list[Offer]] = {id: list(provider.offers) for id, provider in providers.ALL.items()}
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
        claude = self._claude_card() if self._with_plan else self._claude_key_card()
        return [claude, self._gpt_card(), *(self._provider_card(provider) for provider in providers.ALL.values())]

    def on_this_pc(self) -> list[Card]:
        return [self._local_card(model) for model in library.CATALOGUE if model.is_here]

    def to_download(self) -> list[Card]:
        return [self._local_card(model) for model in library.CATALOGUE if not model.is_here]

    @property
    def in_use(self) -> str:
        """The name of the model that he thinks with, such as "Claude Sonnet" or "Gemma 4 E2B"."""
        return self._name(self._settings.brain)

    @property
    def in_use_where(self) -> str:
        return self._where(self._settings.brain) if self._settings.brain else ""

    def _where(self, id: str) -> str:
        if id.startswith(LOCAL):
            return "on this PC"
        if id == "claude":
            return "your Claude plan" if self._with_plan else "your Claude key"
        return "your ChatGPT plan" if id == "gpt" else "OpenRouter" if id == "openrouter" else "free key" if providers.ALL[id].free else "your key"

    def _name(self, id: str) -> str:
        """What a brain is called, with the model that is chosen for it."""
        if id.startswith(LOCAL):
            model = library.find(id.removeprefix(LOCAL))
            return model.name if model else ""
        if not id:
            return ""
        chosen = getattr(self._settings, model_setting(id))
        if id == "claude":
            return f"Claude {chosen.capitalize()}" if chosen in dict(CLAUDE_MODELS) else "Claude"
        named = dict(self._gpt_models) if id == "gpt" else {offer.id: offer.name for offer in self._offers[id]}
        return named.get(chosen) or chosen or ("GPT" if id == "gpt" else self._offers[id][0].name)

    # ---- the lists on the main screen ----

    def everything(self, wanted: str = "", only_ready: bool = False) -> list[Entry]:
        """All models that have the `wanted` words in their name or status: first those that can be used now."""
        asked = wanted.lower().split()
        found = [
            entry for entry in self._entries()
            if (entry.ready or not only_ready) and all(word in f"{entry.name} {entry.where} {entry.status}".lower() for word in asked)
        ]  # fmt: skip
        order = {"Ready to use": 0, "Need a sign-in or a key": 1, "Can be downloaded": 2}
        return sorted(found, key=lambda entry: (order[entry.group], not entry.in_use))

    def _entries(self) -> list[Entry]:
        entries = []

        def add(id: str, model: str, name: str, about: str, ready: bool, status: str, progress: float | None = None) -> None:
            chosen = self._settings.brain == id and (not model or getattr(self._settings, model_setting(id)) == model)
            entries.append(Entry(id, model, name, about, "In use" if chosen and ready else status, ready, chosen and ready, progress))

        claude = bool(self._claude_in) if self._with_plan else self._keys["claude"].is_here and signin.claude_program().exists()
        for model, about in CLAUDE_MODELS:
            add("claude", model, f"Claude {model.capitalize()}", f"Anthropic · {self._where('claude')}", claude, self._status("claude", claude))
        gpt = self._gpt.is_signed_in
        for model, name in self._gpt_models or [("", "GPT")]:
            add("gpt", model, name, "OpenAI · your ChatGPT plan", gpt, self._status("gpt", gpt))
        for provider in providers.ALL.values():
            here = self._keys[provider.id].is_here
            for offer in self._offers[provider.id]:
                about = f"OpenRouter · {offer.about}" if provider is providers.OPENROUTER else f"{provider.maker} · {self._where(provider.id)}"
                add(provider.id, offer.id, offer.name, about, here, self._status(provider.id, here))
        for model in library.CATALOGUE:
            id, size = LOCAL + model.id, f"{model.file.size / 1e9:.1f} GB"
            if work := self._work.get(id):
                add(id, "", model.name, f"On this PC · {size}", False, f"Downloading {work.progress or 0:.0%}", work.progress or 0.0)
            else:
                add(id, "", model.name, f"On this PC · {size}", model.is_here, "Downloaded" if model.is_here else "Download")
        return entries

    def _status(self, id: str, ready: bool) -> str:
        if ready:
            return "Signed in" if self._signs_in(id) else "Key added"
        if id == "claude" and self._with_plan and self._claude_in is None:
            return "Checking…"
        return "Waiting…" if id in self._work else "Sign in" if self._signs_in(id) else "Add a key"

    def _signs_in(self, id: str) -> bool:
        return id in ("gpt", "openrouter") or id == "claude" and self._with_plan

    def pick(self, entry: Entry) -> bool:
        """They clicked on a model in a list. False if there is more to do on the Models page first."""
        if entry.ready:
            if entry.model:
                self._remember(entry.id, entry.model)
            if not entry.in_use:
                self._use(entry.id)
        elif entry.id.startswith(LOCAL):
            self.press(entry.id, "cancel" if entry.progress is not None else "download")
        else:
            if entry.status == "Sign in":
                self.press(entry.id, "sign in")
            return False
        return True

    # ---- the cards on the Models page ----

    def _claude_card(self) -> Card:
        about = "By Anthropic. Uses your Claude plan. Needs the internet."
        if "claude" in self._work:
            return Card("claude", "Claude", about, WAITING, buttons=(("cancel", "Cancel"),))
        if self._claude_in is None:
            return Card("claude", "Claude", about, "Checking your sign-in…")
        note = self._notes.get("claude", "")
        if not self._claude_in:
            return Card("claude", "Claude", about, note, buttons=(("sign in", "Sign in to Claude"),))
        in_use = self._settings.brain == "claude"
        buttons = (() if in_use else (("use", "Use Claude"),)) + (("sign out", "Sign out"),)
        return Card("claude", "Claude", about, note or "Signed in", in_use, None, buttons, CLAUDE_MODELS, self._settings.everyday_model)

    def _claude_key_card(self) -> Card:
        """For the installed version."""
        about = "By Anthropic. Needs a key for Claude's API, where you pay for what you use. A Claude plan doesn't include that."
        if work := self._work.get("claude"):
            return Card("claude", "Claude", about, "Getting Claude's program (0.2 GB)…", False, work.progress or 0.0, (("cancel", "Cancel"),))
        note, key = self._notes.get("claude", ""), self._keys["claude"]
        if not key.is_here or not signin.claude_program().exists():
            return self._asks_for_key(Card("claude", "Claude", about, note), "Get a key")
        in_use = self._settings.brain == "claude"
        buttons = (() if in_use else (("use", "Use Claude"),)) + (("website", "Your credit"), ("sign out", "Remove the key"))
        note = note or "Key added. It is tried out with your first question."
        return Card("claude", "Claude", about, note, in_use, None, buttons, CLAUDE_MODELS, self._settings.everyday_model)

    def _provider_card(self, provider: Provider) -> Card:
        id, name, note = provider.id, provider.name, self._notes.get(provider.id, "")
        about = f"{provider.about} Needs the internet."
        if id in self._work:
            waiting = WAITING if provider.signs_in else "Trying the key…"
            return Card(id, name, about, waiting, buttons=(("cancel", "Cancel"),) if provider.signs_in else ())
        if not self._keys[id].is_here:
            if provider.signs_in:
                return Card(id, name, about, note, buttons=(("sign in", f"Sign in to {name}"),))
            return self._asks_for_key(Card(id, name, about, note), "Get a free key" if provider.free else "Get a key")
        in_use = self._settings.brain == id
        buttons = (() if in_use else (("use", f"Use {name}"),)) + (("website", "Your credit" if not provider.free else "Your keys"),)
        buttons += (("sign out", "Sign out" if provider.signs_in else "Remove the key"),)
        offers = self._offers[id]
        chosen = getattr(self._settings, model_setting(id)) or offers[0].id
        models = tuple((offer.id, f"{offer.name}: {offer.about}" if offer.about else offer.name) for offer in offers)
        return Card(id, name, about, note or ("Signed in" if provider.signs_in else "Key added"), in_use, None, buttons, models, chosen)

    @staticmethod
    def _asks_for_key(card: Card, get: str) -> Card:
        return replace(card, buttons=(("website", f"1. {get} on the website"), ("add key", "2. Save the key")), asks="Paste your key here")

    def _gpt_card(self) -> Card:
        about = "By OpenAI. Uses your ChatGPT plan. Needs the internet."
        if "gpt" in self._work:
            return Card("gpt", "GPT", about, WAITING, buttons=(("cancel", "Cancel"),))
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
        for id in providers.ALL:
            if self._keys[id].is_here:
                self._in_background(f"look at {id}", lambda id=id: self._look_at_provider(id))

    def press(self, id: str, button: str, typed: str = "") -> None:
        log.info("models page: %s, %s", id, button)
        self._notes.pop(id, None)
        match button:
            case "use":
                self._use(id)
            case "cancel":
                if work := self._work.get(id):
                    work.cancelled.set()
            case "sign in":
                ways = {"claude": self._sign_in_to_claude, "gpt": self._sign_in_to_gpt, "openrouter": self._sign_in_to_openrouter}
                self._begin(id, ways[id])
            case "add key":
                self._begin(id, lambda work: self._add_key(id, typed, work))
            case "website":
                webbrowser.open(signin.KEY_PAGE if id == "claude" else providers.ALL[id].website)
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
        """Another model of Claude, GPT or another service."""
        if self._remember(id, model) and self._settings.brain == id:
            self.post(NewBrain(id, self._name(id)))
        self._changed()

    def _remember(self, id: str, model: str) -> bool:
        name = model_setting(id)
        if getattr(self._settings, name) == model:
            return False
        setattr(self._settings, name, model)
        config.save(name, model)
        return True

    def _use(self, id: str) -> None:
        if id in providers.ALL and not getattr(self._settings, model_setting(id)):
            self._remember(id, self._offers[id][0].id)
        self._settings.brain = id
        config.save("brain", id)
        self.post(NewBrain(id, self._name(id)))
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
        if not self._with_plan:
            return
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

    def _look_at_provider(self, id: str) -> None:
        try:
            self._offers[id] = providers.models(providers.ALL[id], self._keys[id].get())
        except SignInProblem as problem:
            self._notes[id] = str(problem)

    def _add_key(self, id: str, typed: str, work: _Work) -> None:
        if id == "claude":
            key = providers.tidy(typed, "Claude", "sk-ant-")
            signin.get_program(self._shows_progress(work), work.cancelled)
        else:
            provider = providers.ALL[id]
            key = providers.tidy(typed, provider.name, provider.key_looks)
            self._offers[id] = providers.models(provider, key)
        self._keys[id].put(key)
        self._use_if_first(id)

    def _sign_in_to_openrouter(self, work: _Work) -> None:
        providers.sign_in_to_openrouter(self._keys["openrouter"], work.cancelled)
        if self._keys["openrouter"].is_here:
            self._look_at_provider("openrouter")
            self._use_if_first("openrouter")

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
        if id in providers.ALL or not self._with_plan and id == "claude":
            self._keys[id].forget()
            if id == "openrouter":
                self._notes[id] = "Signed out here. On OpenRouter's website, under Keys, you can also delete the key that was made for me."
        elif id == "claude":
            self._claude.sign_out()
            self._claude_in = bool(self._claude.status().get("loggedIn"))
        else:
            self._gpt_models = []
            if not self._gpt.sign_out():
                self._notes[id] = "Signed out here, but OpenAI didn't confirm it. You can disconnect Kuluchi in ChatGPT's settings."

    def _shows_progress(self, work: _Work) -> Callable[[float], None]:
        def progress(share: float) -> None:
            if work.progress is None or share - work.progress > 0.002 or share == 1:
                work.progress = share
                self._changed()

        return progress

    def _download(self, id: str, work: _Work) -> None:
        library.download(library.find(id.removeprefix(LOCAL)), self._shows_progress(work), work.cancelled)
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

