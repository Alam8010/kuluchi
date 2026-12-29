"""Signs Kuluchi in to your ChatGPT account, the official way: OpenAI's "Sign in with ChatGPT".

The page opens in your browser, so Kuluchi never sees your password. What he
gets are tokens: a short one for asking GPT, and a long one for renewing it.
They are kept under ~/.kuluchi/gpt, encrypted by Windows for your user account
alone. Tokens and the address of the sign-in page never go into the log.

How it works: https://developers.openai.com/siwc/token-sharing-open-source
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import secrets
import threading
import time
import uuid
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2
import jwt
import win32crypt

from .config import HOME

log = logging.getLogger("kuluchi.gpt")

KEPT = HOME / "gpt" / "account"
ISSUER = "https://auth.openai.com"
API = "https://api.openai.com/v1"
PLAN = "chatgpt.tokens.use.direct"  # the permission to use the ChatGPT plan
SCOPES = f"openid profile email offline_access resource.invoke {PLAN}"
# With these answers, trying again is pointless: they have to sign in once more.
OVER = {
    "invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired", "refresh_token_invalidated",
    "refresh_token_reused",
}  # fmt: skip


class SignInProblem(Exception):
    """Something the person should read; it is shown next to GPT."""


class SignedOut(Exception):
    """There is no sign-in, or it isn't valid any more."""


class Account:
    def __init__(self, kept: Path = KEPT, issuer: str = ISSUER, api: str = API) -> None:
        self._kept, self._issuer, self.api = kept, issuer, api
        self._lock = threading.RLock()  # the long token changes with every renewal, so there must never be two at a time
        self._data: dict[str, Any] = self._load()

    # ---- what is known ----

    @property
    def is_signed_in(self) -> bool:
        return bool(self._data.get("refresh_token"))

    @property
    def email(self) -> str:
        return self._data.get("email", "")

    @property
    def noticed(self) -> bool:
        """Whether they have read that this uses their ChatGPT plan."""
        return bool(self._data.get("noticed"))

    def notice(self) -> None:
        with self._lock:
            self._data["noticed"] = True
            self._save()

    def _load(self) -> dict[str, Any]:
        try:
            return json.loads(win32crypt.CryptUnprotectData(self._kept.read_bytes(), None, None, None, 0)[1])
        except FileNotFoundError:
            return {}
        except Exception:  # damaged, or from another PC or user
            log.warning("the kept ChatGPT sign-in can't be read; a new one is needed")
            return {}

    def _save(self) -> None:
        secret = win32crypt.CryptProtectData(json.dumps(self._data).encode(), "Kuluchi", None, None, None, 0)
        self._kept.parent.mkdir(parents=True, exist_ok=True)
        fresh = self._kept.with_suffix(".new")
        fresh.write_bytes(secret)
        fresh.replace(self._kept)

    # ---- signing in ----

    def sign_in(self, cancelled: threading.Event, open_page: Callable[[str], object] = webbrowser.open, wait: float = 600) -> None:
        """Opens OpenAI's page, and waits until they are done there."""
        with self._lock:
            self._data.setdefault("host_id", f"urn:uuid:{uuid.uuid4()}")
            self._save()
        known = self._data.get("client_id", "")
        state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
        with _Reply() as reply:
            back = f"http://127.0.0.1:{reply.port}/auth/callback"
            asks = {
                "client_id": known or "dynamic_agent_client", "ext_agent_host_id": self._data["host_id"], "response_type": "code",
                "redirect_uri": back, "scope": SCOPES, "resource": API, "state": state, "nonce": nonce,
                "code_challenge": _short(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256",
            }  # fmt: skip
            if not known:
                asks["agent_name_hint"] = "Kuluchi"
            if self._data.get("declined"):
                asks["prompt"] = "consent"
            open_page(f"{self._issuer}/api/accounts/authorize?{urlencode(asks)}")
            answer = reply.wait_for(state, cancelled, wait)
            if answer is None:
                return
        client = answer.get("client_id") or known
        if answer.get("error") == "access_denied":
            raise SignInProblem("ChatGPT wasn't connected, because the page was declined.")
        if answer.get("error") or not answer.get("code") or not client:
            log.warning("signing in to ChatGPT failed: %s", answer.get("error", "no code"))
            raise SignInProblem("ChatGPT didn't accept the sign-in. Please try again.")
        got = self._ask_for_tokens({
            "grant_type": "authorization_code", "code": answer["code"], "redirect_uri": back, "client_id": client,
            "code_verifier": verifier, "resource": API,
        })  # fmt: skip
        who = self._check(got.get("id_token", ""), client, nonce)
        allowed = PLAN in got.get("scope", "").split()
        with self._lock:
            self._data["client_id"], self._data["declined"] = client, not allowed
            if allowed:
                self._data["email"] = who.get("email", "")
                self._keep(got)
            self._save()
        if not allowed:
            raise SignInProblem("ChatGPT didn't give permission to use your plan. Sign in again and allow it.")
        log.info("signed in to ChatGPT")

    def _check(self, id_token: str, client: str, nonce: str) -> dict[str, Any]:
        """Makes sure that the answer comes from OpenAI and belongs to this sign-in."""
        try:
            keys = jwt.PyJWKSet.from_dict(self._get(f"{self._issuer}/.well-known/jwks.json"))
            key = keys[jwt.get_unverified_header(id_token)["kid"]]
            who = jwt.decode(
                id_token, key, algorithms=["RS256"], audience=client, issuer=self._issuer, leeway=5,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )  # fmt: skip
        except (jwt.PyJWTError, KeyError) as error:
            log.warning("the ChatGPT sign-in couldn't be checked: %s", type(error).__name__)
            raise SignInProblem("The sign-in couldn't be checked. Is the clock of this PC right?") from error
        if not who["sub"] or not secrets.compare_digest(str(who.get("nonce", "")), nonce):
            raise SignInProblem("The answer didn't belong to this sign-in. Please try again.")
        return who

    @staticmethod
    def _get(address: str) -> Any:
        try:
            return httpx2.get(address, timeout=20).raise_for_status().json()
        except (httpx2.HTTPError, ValueError) as error:
            raise SignInProblem("ChatGPT can't be reached. Check the internet connection.") from error

    def _ask_for_tokens(self, form: dict[str, str]) -> dict[str, Any]:
        try:
            reply = httpx2.post(f"{self._issuer}/api/accounts/oauth/token", data=form, timeout=30)
            got = reply.json()
        except (httpx2.HTTPError, ValueError) as error:
            raise SignInProblem("ChatGPT can't be reached. Check the internet connection.") from error
        if reply.status_code == 200 and got.get("access_token"):
            return got
        problem = got.get("error") if isinstance(got, dict) else None
        code = problem.get("code") if isinstance(problem, dict) else problem
        log.warning("no tokens from ChatGPT: %s %s", reply.status_code, code)
        if code in OVER:
            raise SignedOut
        raise SignInProblem("ChatGPT didn't accept the sign-in. Please try again.")

    def _keep(self, got: dict[str, Any]) -> None:
        self._data["access_token"] = got["access_token"]
        self._data["refresh_token"] = got.get("refresh_token") or self._data.get("refresh_token")
        self._data["good_until"] = time.time() + float(got.get("expires_in", 3600))

    # ---- being signed in ----

    def token(self, fresh: bool = False) -> str:
        """The token for asking GPT; renewed when it runs out, or when `fresh` says that it was refused."""
        with self._lock:
            if not self.is_signed_in:
                raise SignedOut
            if fresh or time.time() > self._data["good_until"] - 120:
                try:
                    self._keep(self._ask_for_tokens({
                        "grant_type": "refresh_token", "client_id": self._data["client_id"],
                        "refresh_token": self._data["refresh_token"], "resource": API,
                    }))  # fmt: skip
                except SignedOut:
                    self._forget()
                    raise
                self._save()
            return self._data["access_token"]

    def models(self) -> list[tuple[str, str]]:
        """The models that this account can use, as (name for the computer, name for people)."""
        try:
            reply = httpx2.get(f"{self.api}/models", headers={"Authorization": f"Bearer {self.token()}"}, timeout=20)
            offered = reply.raise_for_status().json()["models"]
        except (httpx2.HTTPError, ValueError, KeyError) as error:
            log.warning("couldn't get the list of GPT models: %r", error)
            raise SignInProblem("ChatGPT didn't say which models you can use. Try again in a minute.") from error
        return [(one["slug"], one.get("display_name") or one["slug"]) for one in offered if one.get("visibility") == "list"]

    def sign_out(self) -> bool:
        """Forgets the sign-in here, and tells OpenAI to end it. False if they didn't confirm that."""
        with self._lock:
            token, client = self._data.get("refresh_token"), self._data.get("client_id")
            self._forget()
        if not token:
            return True
        form = {"token": token, "token_type_hint": "refresh_token", "client_id": client}
        try:
            return httpx2.post(f"{self._issuer}/api/accounts/oauth/revoke", data=form, timeout=15).status_code == 200
        except httpx2.HTTPError:
            return False

    def _forget(self) -> None:
        for name in ("access_token", "refresh_token", "good_until", "email", "noticed"):
            self._data.pop(name, None)
        self._save()


def _short(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class _Reply:
    """Waits on this PC for the browser to come back from OpenAI's page."""

    PAGE = (
        "<!doctype html><meta charset=utf-8><title>Kuluchi</title><body style='background:#0b0f16;color:#e9eff8;"
        "font:20px Segoe UI,sans-serif;text-align:center;padding-top:20vh'><p style='font-size:60px'>&#128036;</p><p>{}</p>"
    )

    def __enter__(self) -> _Reply:
        got: list[dict[str, str]] = []

        class Door(BaseHTTPRequestHandler):
            timeout = 10

            def do_GET(self) -> None:
                address = urlsplit(self.path)
                ours = address.path == "/auth/callback"
                if ours:
                    got.append({name: values[0] for name, values in parse_qs(address.query).items()})
                text = "You can close this page and go back to Kuluchi." if ours else "Nothing here."
                page = _Reply.PAGE.format(html.escape(text)).encode()
                self.send_response(200 if ours else 404)
                for name, value in (
                    ("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(page))),
                    ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                ):  # fmt: skip
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(page)

            def log_message(self, *_: object) -> None:
                """The address holds the code for signing in, so it must not be written down anywhere."""

        self._got = got
        self._server = HTTPServer(("127.0.0.1", 0), Door)
        self._server.timeout = 0.3
        self.port = self._server.server_address[1]
        return self

    def __exit__(self, *_: object) -> None:
        self._server.server_close()

    def wait_for(self, state: str, cancelled: threading.Event, seconds: float) -> dict[str, str] | None:
        """What the page answered, or None if they cancelled. Answers that don't belong to this sign-in are ignored."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if cancelled.is_set():
                return None
            self._server.handle_request()
            while self._got:
                answer = self._got.pop(0)
                if secrets.compare_digest(answer.get("state", "").encode(), state.encode()):
                    return answer
        raise SignInProblem("Nobody signed in for ten minutes. Press the button when you're ready.")
