"""Signs Kuluchi in to your ChatGPT account, the official way: OpenAI's "Sign in with ChatGPT".

The page opens in your browser, so Kuluchi never sees your password. What he
gets are tokens: a short one for asking GPT, and a long one for renewing it.
They are kept under ~/.kuluchi/gpt, encrypted by Windows for your user account
alone. Tokens and the address of the sign-in page never go into the log.

How it works: https://developers.openai.com/siwc/token-sharing-open-source
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
import uuid
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx2
import jwt

from . import kept
from .config import HOME
from .door import Door, Elsewhere, SignInProblem, proof_of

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


REFUSED = (
    "You signed in, but then OpenAI refused to connect me to your account. OpenAI's own guide names only ChatGPT Plus and Pro "
    "for this, so a free account may not be enough. Gemini and OpenRouter have free models."
)


class SignedOut(Exception):
    """There is no sign-in, or it isn't valid any more."""


class Account:
    def __init__(self, kept_in: Path = KEPT, issuer: str = ISSUER, api: str = API) -> None:
        self._kept, self._issuer, self.api = kept_in, issuer, api
        self._lock = threading.RLock()  # the long token changes with every renewal, so there must never be two at a time
        self._data: dict[str, Any] = kept.load(kept_in)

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

    def _save(self) -> None:
        kept.save(self._kept, self._data)

    # ---- signing in ----

    def sign_in(self, cancelled: threading.Event, open_page: Callable[[str], object] = webbrowser.open, wait: float = 600) -> None:
        """Opens OpenAI's page, and waits until they are done there.

        If OpenAI refuses what its own page has just handed out, the browser goes there once more by itself.
        """
        with self._lock:
            self._data.setdefault("host_id", f"urn:uuid:{uuid.uuid4()}")
            self._save()
        with Door("/auth/callback") as door:
            page = _Page(self, door)

            def finish(answer: dict[str, str]) -> None:
                try:
                    self._finish(answer, page)
                except _TokensRefused:
                    if page.number == 2:
                        raise SignInProblem(REFUSED) from None
                    raise Elsewhere(page.new()) from None

            open_page(page.new())
            door.wait_for(finish, cancelled, wait)

    def _finish(self, answer: dict[str, str], page: _Page) -> None:
        client = answer.get("client_id") or page.client
        if answer.get("error") == "access_denied" or "error" in answer and "state" not in answer:
            raise SignInProblem("ChatGPT wasn't connected, because the page was declined.")
        if answer.get("error") or not answer.get("code") or not client or page.client not in ("", client):
            log.warning("signing in to ChatGPT failed: %s, %s", answer.get("error", "no code"), answer.get("error_description", "")[:200])
            raise SignInProblem("ChatGPT didn't accept the sign-in. Please try again.")
        with self._lock:  # OpenAI wants the next try to use the same identity, even if this one fails
            self._data["client_id"] = client
            self._save()
        try:
            got = self._ask_for_tokens({
                "grant_type": "authorization_code", "code": answer["code"], "redirect_uri": page.back, "client_id": client,
                "code_verifier": page.verifier, "resource": API,
            })  # fmt: skip
        except SignedOut:
            raise _TokensRefused from None
        who = self._check(got.get("id_token", ""), client, page.nonce)
        allowed = PLAN in got.get("scope", "").split()
        with self._lock:
            self._data["declined"] = not allowed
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
        why = problem.get("message") if isinstance(problem, dict) else got.get("error_description") if isinstance(got, dict) else ""
        log.warning("no tokens from ChatGPT: %s %s, %s", reply.status_code, code, str(why or "no reason given")[:200])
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


class _TokensRefused(Exception):
    """They signed in and agreed, but OpenAI didn't hand out what it had promised."""


class _Page:
    """OpenAI's sign-in page, with everything that has to be new for each visit."""

    def __init__(self, account: Account, door: Door) -> None:
        self._account, self._door = account, door
        self.back = f"http://127.0.0.1:{door.port}/auth/callback"
        self.number = 0
        self.client = self.nonce = self.verifier = ""

    def new(self) -> str:
        self.number += 1
        known = self._account._data
        self.client = known.get("client_id", "")
        self._door.state, self.nonce, self.verifier = (secrets.token_urlsafe(48) for _ in range(3))
        asks = {
            "client_id": self.client or "dynamic_agent_client", "ext_agent_host_id": known["host_id"], "response_type": "code",
            "redirect_uri": self.back, "scope": SCOPES, "resource": API, "state": self._door.state, "nonce": self.nonce,
            "code_challenge": proof_of(self.verifier), "code_challenge_method": "S256",
        }  # fmt: skip
        if not self.client:
            asks["agent_name_hint"] = "Kuluchi"
        if known.get("declined"):
            asks["prompt"] = "consent"
        return f"{self._account._issuer}/api/accounts/authorize?{urlencode(asks)}"
