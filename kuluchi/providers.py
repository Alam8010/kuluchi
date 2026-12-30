"""The online services that Kuluchi can use besides Claude and ChatGPT: Gemini, DeepSeek and OpenRouter.

Each needs your own account there. For Gemini and DeepSeek you copy a key from
their website; OpenRouter has a sign-in page. Keys are kept encrypted on this
PC (see kept.py), go to nobody but the service itself, and never into the log.
"""

from __future__ import annotations

import logging
import secrets
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx2

from . import kept
from .config import HOME
from .door import Door, SignInProblem, proof_of

log = logging.getLogger("kuluchi.providers")

KEPT = HOME / "keys"


@dataclass(frozen=True)
class Offer:
    """One model of a service."""

    id: str
    name: str
    about: str = ""


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    maker: str
    about: str
    api: str
    website: str  # where they get a key, or look after their credit
    offers: tuple[Offer, ...]  # known from the start; the first one is the one to begin with
    extras: dict[str, Any] = field(default_factory=dict)  # answering at once matters more than pondering
    signs_in: str = ""  # the address of a sign-in page, if there is one
    free: bool = False
    key_looks: str = ""  # how a key begins


GEMINI = Provider(
    "gemini", "Gemini", "Google",
    "By Google. Free with a key from Google AI Studio, within daily limits. With a free key, Google may use what you say to improve its products.",
    "https://generativelanguage.googleapis.com/v1beta/openai", "https://aistudio.google.com/apikey",
    (
        Offer("gemini-3.8-flash", "Gemini 3.8 Flash", "The cleverest free one"),
        Offer("gemini-3.6-flash", "Gemini 3.6 Flash", "Quick and clever"),
        Offer("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite", "Quicker, a little simpler"),
        Offer("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite", "Quick and simple"),
    ),
    {"reasoning_effort": "low"}, free=True,
)  # fmt: skip
DEEPSEEK = Provider(
    "deepseek", "DeepSeek", "DeepSeek",
    "By DeepSeek, in China. You put a little money on your account there first, and each question uses a tiny part of it.",
    "https://api.deepseek.com", "https://platform.deepseek.com/api_keys",
    (Offer("deepseek-flash", "DeepSeek Flash", "Quick, and can see pictures"), Offer("deepseek-v4-pro", "DeepSeek V4 Pro", "Cleverer, slower")),
    {"thinking": {"type": "disabled"}}, key_looks="sk-",
)  # fmt: skip
OPENROUTER = Provider(
    "openrouter", "OpenRouter", "OpenRouter",
    "One sign-in for hundreds of models from many makers. Some are free, up to 50 questions a day; the others use credit that you buy there.",
    "https://openrouter.ai/api/v1", "https://openrouter.ai/settings/credits",
    (
        Offer("z-ai/glm-5.3:free", "GLM 5.3 (free)", "Z.ai"),
        Offer("nvidia/nemotron-3.5-lightning:free", "Nemotron 3.5 Lightning (free)", "NVIDIA"),
        Offer("google/gemma-4-31b-it:free", "Gemma 4 31B (free)", "Google"),
        Offer("x-ai/grok-4.7", "Grok 4.7", "xAI"),
        Offer("mistralai/mistral-5-flash", "Mistral 5 Flash", "Mistral"),
        Offer("qwen/qwen4-35b-a3b", "Qwen4 35B", "Alibaba"),
    ),
    {"reasoning": {"effort": "low"}}, signs_in="https://openrouter.ai/auth",
)  # fmt: skip
ALL = {provider.id: provider for provider in (GEMINI, DEEPSEEK, OPENROUTER)}


class Key:
    """The key for one service, encrypted on this PC."""

    def __init__(self, id: str, folder: Path = KEPT) -> None:
        self._path = folder / id
        self._key: str = kept.load(self._path).get("key", "")

    @property
    def is_here(self) -> bool:
        return bool(self._key)

    def get(self) -> str:
        return self._key

    def put(self, key: str) -> None:
        self._key = key
        kept.save(self._path, {"key": key})

    def forget(self) -> None:
        self._key = ""
        self._path.unlink(missing_ok=True)


def tidy(typed: str, provider_name: str, looks: str = "") -> str:
    """The key as it was pasted, without what may have come along. A mistake is explained."""
    key = typed.strip().strip("\"'")
    if not key:
        raise SignInProblem("The box is empty. Copy the key on the website, click in the box and press Ctrl and V.")
    if any(letter.isspace() for letter in key) or len(key) < 16 or not key.isascii() or not key.startswith(looks):
        raise SignInProblem(f"That doesn't look like a key from {provider_name}. Please copy it again.")
    return key


def models(provider: Provider, key: str) -> list[Offer]:
    """The models that can be used with this key. It also shows whether the key is right."""
    path = "/models?supported_parameters=tools" if provider is OPENROUTER else "/models"
    try:
        if provider is OPENROUTER:  # its list is public, so it says nothing about the key
            _checked(httpx2.get(f"{provider.api}/key", headers={"Authorization": f"Bearer {key}"}, timeout=20), provider)
        reply = _checked(httpx2.get(f"{provider.api}{path}", headers={"Authorization": f"Bearer {key}"}, timeout=30), provider)
        listed = [one for one in reply.json()["data"] if isinstance(one.get("id"), str)]
    except (httpx2.HTTPError, ValueError, KeyError, TypeError, AttributeError) as error:
        log.warning("couldn't get the models of %s: %s", provider.id, type(error).__name__)
        raise SignInProblem(f"{provider.name} can't be reached. Check the internet connection.") from error
    if provider is OPENROUTER:
        first = {offer.id: number for number, offer in enumerate(provider.offers)}
        found = [_from_openrouter(one) for one in listed]
        return sorted(found, key=lambda offer: (first.get(offer.id, 99), ":free" not in offer.id, offer.name.lower()))
    here = {one["id"].removeprefix("models/") for one in listed}
    return [offer for offer in provider.offers if offer.id in here] or list(provider.offers)


def _checked(reply: httpx2.Response, provider: Provider) -> httpx2.Response:
    if reply.status_code in (400, 401, 403):
        raise SignInProblem(f"{provider.name} doesn't accept this key. Please copy it again, or make a new one there.")
    return reply.raise_for_status()


def _from_openrouter(one: dict[str, Any]) -> Offer:
    maker, _, name = str(one.get("name") or one["id"]).rpartition(": ")
    try:
        prices = [1_000_000 * float(one["pricing"][part]) for part in ("prompt", "completion")]
    except (KeyError, TypeError, ValueError):
        prices = []
    price = "" if not prices or min(prices) < 0 else "free" if not any(prices) else f"${prices[0]:.2f} in, ${prices[1]:.2f} out per million tokens"
    return Offer(one["id"], name, " · ".join(part for part in (maker or one["id"].partition("/")[0], price) if part))


def sign_in_to_openrouter(
    key: Key, cancelled: threading.Event, open_page: Callable[[str], object] = webbrowser.open, wait: float = 600, provider: Provider = OPENROUTER
) -> None:
    """Opens OpenRouter's page. When they agree there, OpenRouter makes a key for Kuluchi alone."""
    verifier = secrets.token_urlsafe(48)

    def finish(answer: dict[str, str]) -> None:
        if not answer.get("code"):
            raise SignInProblem("OpenRouter wasn't connected, because the page was declined.")
        try:
            reply = httpx2.post(
                f"{provider.api}/auth/keys", timeout=30,
                json={"code": answer["code"], "code_verifier": verifier, "code_challenge_method": "S256"},
            )  # fmt: skip
            got = reply.json()
        except (httpx2.HTTPError, ValueError) as error:
            raise SignInProblem("OpenRouter can't be reached. Check the internet connection.") from error
        if reply.status_code != 200 or not isinstance(got, dict) or not got.get("key"):
            log.warning("no key from OpenRouter: %s", reply.status_code)
            raise SignInProblem("OpenRouter didn't accept the sign-in. Please try again.")
        key.put(got["key"])
        log.info("signed in to OpenRouter")

    with Door("/callback") as door:
        asks = {
            "callback_url": f"http://localhost:{door.port}/callback", "code_challenge": proof_of(verifier),
            "code_challenge_method": "S256", "key_label": "Kuluchi", "state": door.state,
        }  # fmt: skip
        open_page(f"{provider.signs_in}?{urlencode(asks)}")
        door.wait_for(finish, cancelled, wait)
