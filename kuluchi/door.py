"""The way back from a sign-in page: the browser comes to a small web page on this PC, which only Kuluchi can answer.

The page waits until the sign-in has been checked, so what it says is how it really went.
"""

from __future__ import annotations

import base64
import hashlib
import html
import secrets
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

PAGE = (
    "<!doctype html><meta charset=utf-8><title>Kuluchi</title><body style='background:#0b0f16;color:#e9eff8;"
    "font:20px Segoe UI,sans-serif;text-align:center;padding:20vh 8vw'><p style='font-size:60px'>&#128036;</p><p>{}</p>"
)


class SignInProblem(Exception):
    """Something the person should read; it is shown next to the model."""


class Elsewhere(Exception):
    """The browser should go on to this address, and come back once more."""

    def __init__(self, address: str) -> None:
        super().__init__("another page comes first")
        self.address = address


def short(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def proof_of(verifier: str) -> str:
    """The sign-in page gets this. Only who knows the verifier can use what comes back (that is called PKCE)."""
    return short(hashlib.sha256(verifier.encode()).digest())


class Door:
    def __init__(self, path: str) -> None:
        self._path = path

    def __enter__(self) -> Door:
        door = self

        class Visit(BaseHTTPRequestHandler):
            timeout = 10

            def do_GET(self) -> None:
                address = urlsplit(self.path)
                status, text, goes_to = 404, "Nothing here.", ""
                if address.path == door._path:
                    status = 200
                    text, goes_to = door._let_in({name: values[0] for name, values in parse_qs(address.query).items()})
                page = PAGE.format(html.escape(text)).encode()
                self.send_response(302 if goes_to else status)
                for name, value in (
                    ("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(page))),
                    ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"), *((("Location", goes_to),) if goes_to else ()),
                ):  # fmt: skip
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(page)

            def log_message(self, *_: object) -> None:
                """The address holds the code for signing in, so it must not be written down anywhere."""

        self._server = HTTPServer(("127.0.0.1", 0), Visit)
        self._server.timeout = 0.3
        self.port = self._server.server_address[1]
        self.state = secrets.token_urlsafe(48)
        self._finish: Callable[[dict[str, str]], None] = lambda answer: None
        self._over, self._problem = False, None
        return self

    def __exit__(self, *_: object) -> None:
        self._server.server_close()

    def _let_in(self, answer: dict[str, str]) -> tuple[str, str]:
        """What the page says, and where the browser goes next. Answers that don't belong to this sign-in are ignored."""
        declined = "error" in answer and "state" not in answer
        if self._over or not declined and not secrets.compare_digest(answer.get("state", "").encode(), self.state.encode()):
            return "This page doesn't belong to a sign-in that is going on.", ""
        try:
            self._finish(answer)  # it may change the state, for another visit
        except Elsewhere as next_page:
            return "One more page…", next_page.address
        except Exception as problem:
            self._over, self._problem = True, problem
            said = str(problem) if isinstance(problem, SignInProblem) else "Something went wrong. Kuluchi's log has the details."
            return f"The sign-in didn't work. {said}", ""
        self._over = True
        return "You are signed in. You can close this page and go back to Kuluchi.", ""

    def wait_for(self, finish: Callable[[dict[str, str]], None], cancelled: threading.Event, seconds: float) -> bool:
        """Lets `finish` check what the page answers. False if they cancelled."""
        self._finish = finish
        end = time.monotonic() + seconds
        while not self._over:
            if cancelled.is_set():
                return False
            if time.monotonic() > end:
                raise SignInProblem("Nobody signed in for ten minutes. Press the button when you're ready.")
            self._server.handle_request()
        if self._problem:
            raise self._problem
        return True
