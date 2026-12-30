"""The three kinds of brain, signing in, downloading, and the Models page.

Nothing here reaches the internet or a real account: OpenAI, the model on this
PC and the download pages are played by a small web server on this PC.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import threading
import time
import zipfile
from collections import deque
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from kuluchi import brain, choices, cloud, config, door, gpt, gpt_signin, library, offline, phrases, providers, talker
from kuluchi.config import Settings
from kuluchi.events import NewBrain
from kuluchi.pc import PC
from kuluchi.talker import BrainProblem


class Web:
    """Answers requests with what a test has prepared: path -> function(request) giving (status, body) or (status, body, headers)."""

    def __init__(self) -> None:
        self.answers, self.asked = {}, []
        web = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                self.body = self.rfile.read(length)
                web.asked.append(self)
                status, body, *more = web.answers[urlsplit(self.path).path](self)
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for name, value in {"Content-Length": len(body), **(more[0] if more else {})}.items():
                    self.send_header(name, str(value))
                self.end_headers()
                with contextlib.suppress(OSError):
                    self.wfile.write(body)

            do_POST = do_GET

            def log_message(self, *_) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def web():
    web = Web()
    yield web
    web.close()


@pytest.fixture(autouse=True)
def nothing_is_saved(monkeypatch, tmp_path):
    """The real settings, sign-ins and models stay as they are."""
    saved = {}
    monkeypatch.setattr(config, "save", lambda name, value: saved.__setitem__(name, value))
    monkeypatch.setattr(choices.webbrowser, "open", lambda *_: pytest.fail("a test was about to open a web page"))
    for owner, name, value in (
        (library, "MODELS", tmp_path / "models"), (library, "ENGINE", tmp_path / "engine"), (library, "LOCAL", tmp_path),
        (library, "PROGRAM", tmp_path / "engine" / "llama-server.exe"),
    ):  # fmt: skip
        monkeypatch.setattr(owner, name, value)
    return saved


async def reply_of(mind, message: str, urdu: bool = False) -> str:
    return "".join([piece async for piece in mind.ask(message, urdu)])


def pretend_tools(mind, **results) -> list:
    """The tools report something, but do nothing."""
    used = []

    def pretend(name):
        async def run(arguments):
            used.append((name, arguments))
            result = results.get(name, "Done.")
            return {"content": result if isinstance(result, list) else [{"type": "text", "text": result}]}

        return run

    for name, tool in mind._tools.items():
        tool.handler = pretend(name)
    return used


# ---- the switch ----


def test_without_a_model_he_says_how_to_get_one(tmp_path):
    mind = brain.Brain(Settings(), PC(data=tmp_path))
    with pytest.raises(BrainProblem) as problem:
        asyncio.run(reply_of(mind, "hello"))
    assert problem.value.phrase is phrases.NO_MODEL


def test_a_deleted_model_is_no_brain(tmp_path):
    assert brain.Brain(Settings(brain="local:gemma-4-e2b"), PC(data=tmp_path))._mind is None
    assert brain.Brain(Settings(brain="local:never heard of it"), PC(data=tmp_path))._mind is None


def test_what_was_said_stays_when_the_brain_changes(tmp_path, monkeypatch):
    class Mind:
        def __init__(self, settings, pc, recent):
            self.recent, self.stopped = recent, False

        async def start(self): ...

        async def stop(self):
            self.stopped = True

        async def ask(self, message, urdu):
            self.recent += [f"They said: {message}", "You said: yes"]
            yield "yes"

    monkeypatch.setattr("kuluchi.claude.Claude", Mind)
    monkeypatch.setattr("kuluchi.gpt.Gpt", Mind)

    async def scene():
        mind = brain.Brain(Settings(brain="claude"), PC(data=tmp_path))
        first = mind._mind
        assert await reply_of(mind, "is it Monday?") == "yes"
        await mind.use("gpt")
        assert first.stopped and mind._mind is not first
        assert list(mind._mind.recent) == ["They said: is it Monday?", "You said: yes"]

    asyncio.run(scene())


# ---- the common conversation loop ----


SCHEMA = {
    "properties": {"name": {"type": "string"}, "level": {"type": "integer"}, "on": {"type": "boolean"}, "how": {"type": "string", "enum": ["shut down", "lock"]}},
    "required": ["name"],
}  # fmt: skip


def test_wrong_arguments_are_put_right_or_refused():
    good = {"name": 7, "level": "30", "on": "true", "how": "shut_down"}
    talker._check(good, SCHEMA)
    assert good == {"name": "7", "level": 30, "on": True, "how": "shut down"}
    empty = {"name": "x", "level": None}
    talker._check(empty, SCHEMA)
    assert empty == {"name": "x"}
    for bad in ({}, {"name": "x", "colour": "red"}, {"name": "x", "level": "loud"}, {"name": "x", "how": "explode"}, {"name": ["x"]}, ["name"]):
        with pytest.raises(ValueError):
            talker._check(bad, SCHEMA)


# ---- signing in to ChatGPT ----


class OpenAI:
    """Plays OpenAI's sign-in page, its tokens and its models."""

    def __init__(self, web: Web) -> None:
        self.web, self.key = web, rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.scope, self.refreshed, self.refuses, self.nonce, self.revoked = gpt_signin.SCOPES, 0, "", None, []
        self.pages: list[dict[str, str]] = []
        self.fails, self.exchanged = 0, []  # how often it refuses to hand out tokens, and what it was asked
        web.answers["/api/accounts/authorize"] = self._page
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        web.answers |= {
            "/.well-known/jwks.json": lambda _: (200, {"keys": [public | {"kid": "k1", "use": "sig", "alg": "RS256"}]}),
            "/api/accounts/oauth/token": self._token,
            "/api/accounts/oauth/revoke": lambda r: (self.revoked.append(dict(parse_qsl(r.body.decode()))), (200, {}))[1],
            "/v1/models": lambda _: (200, {"models": [
                {"slug": "gpt-a", "display_name": "GPT A", "visibility": "list"}, {"slug": "secret", "visibility": "hide"},
                {"slug": "gpt-b", "display_name": "GPT B", "visibility": "list"},
            ]}),
        }  # fmt: skip

    def browser(self, address: str, **answer: str) -> None:
        """What happens in the browser: they sign in, and the page goes back to Kuluchi."""
        assert address.startswith(f"{self.web.url}/api/accounts/authorize?")
        asks = {name: values[0] for name, values in parse_qs(urlsplit(address).query).items()}
        self.pages.append(asks)
        back = answer or {"code": "the-code", "client_id": "oaiapp_1"}

        def go() -> None:
            wrong = httpx2.get(asks["redirect_uri"] + "?" + urlencode({"code": "evil", "client_id": "evil", "state": "guessed"}))
            assert wrong.status_code == 200
            self.shown = httpx2.get(asks["redirect_uri"] + "?" + urlencode(back | {"state": asks["state"]}), follow_redirects=True, timeout=20).text

        self.thread = threading.Thread(target=go, daemon=True)
        self.thread.start()

    def _page(self, request):
        """The browser was sent here once more, and they are still signed in."""
        asks = {name: values[0] for name, values in parse_qs(urlsplit(request.path).query).items()}
        self.pages.append(asks)
        back = {"code": "the-code", "client_id": "oaiapp_1", "state": asks["state"]}
        return 302, b"", {"Location": asks["redirect_uri"] + "?" + urlencode(back)}

    def _token(self, request):
        form = dict(parse_qsl(request.body.decode()))
        if form["grant_type"] == "refresh_token":
            if self.refuses:
                return 400, {"error": self.refuses}
            self.refreshed += 1
            return 200, {"access_token": f"access-{self.refreshed}", "refresh_token": f"refresh-{self.refreshed}", "expires_in": 3600}
        self.exchanged.append(form)
        if self.fails:
            self.fails -= 1
            return 400, {"error": {"code": "invalid_grant", "message": "not today"}}
        asks = self.pages[-1]
        proof = door.proof_of(form["code_verifier"])
        assert (form["code"], form["client_id"], form["redirect_uri"], proof) == ("the-code", "oaiapp_1", asks["redirect_uri"], asks["code_challenge"])
        now = int(time.time())
        claims = {"iss": self.web.url, "aud": "oaiapp_1", "sub": "u1", "email": "a@example.com", "iat": now, "exp": now + 600, "nonce": self.nonce or asks["nonce"]}
        id_token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "k1"})
        return 200, {"access_token": "access-0", "refresh_token": "refresh-0", "id_token": id_token, "expires_in": 3600, "scope": self.scope}


@pytest.fixture
def openai(web):
    return OpenAI(web)


@pytest.fixture
def account(openai, web, tmp_path):
    return gpt_signin.Account(tmp_path / "gpt" / "account", issuer=web.url, api=f"{web.url}/v1")


def signed_in(account, openai):
    account.sign_in(threading.Event(), openai.browser)
    openai.thread.join(5)
    return account


def test_signing_in_to_chatgpt(account, openai, tmp_path, web):
    signed_in(account, openai)
    asks = openai.pages[0]
    assert asks["client_id"] == "dynamic_agent_client" and asks["agent_name_hint"] == "Kuluchi"
    assert asks["redirect_uri"].startswith("http://127.0.0.1:") and asks["redirect_uri"].endswith("/auth/callback")
    assert asks["ext_agent_host_id"].startswith("urn:uuid:") and asks["resource"] == gpt_signin.API
    assert "You are signed in" in openai.shown
    assert account.is_signed_in and account.token() == "access-0" and account.email == "a@example.com"
    assert account.models() == [("gpt-a", "GPT A"), ("gpt-b", "GPT B")]
    # It is still there after a restart, and nobody can read it in the file.
    kept = tmp_path / "gpt" / "account"
    assert b"refresh-0" not in kept.read_bytes() and b"access-0" not in kept.read_bytes()
    again = gpt_signin.Account(kept, issuer=web.url, api=f"{web.url}/v1")
    assert again.token() == "access-0"
    # The next sign-in uses the same identity again.
    signed_in(again, openai)
    assert openai.pages[1]["client_id"] == "oaiapp_1" and "agent_name_hint" not in openai.pages[1]
    assert openai.pages[1]["ext_agent_host_id"] == asks["ext_agent_host_id"]


def test_openai_refuses_once_and_then_agrees(account, openai):
    """The browser goes to OpenAI's page again by itself, with the identity that it got the first time."""
    openai.fails = 1
    signed_in(account, openai)
    assert account.is_signed_in and "You are signed in" in openai.shown
    first, second = openai.pages
    assert first["client_id"] == "dynamic_agent_client" and second["client_id"] == "oaiapp_1" and "agent_name_hint" not in second
    assert first["state"] != second["state"] and first["code_challenge"] != second["code_challenge"] and first["nonce"] != second["nonce"]


def test_openai_keeps_refusing(account, openai):
    openai.fails = 9
    with pytest.raises(door.SignInProblem, match="Plus and Pro"):
        account.sign_in(threading.Event(), openai.browser)
    openai.thread.join(5)
    assert len(openai.pages) == 2 and not account.is_signed_in
    assert "OpenAI refused" in openai.shown  # the page in the browser says so too
    assert account._data["client_id"] == "oaiapp_1"  # for the next try


def test_another_identity_is_refused(account, openai):
    account._data["client_id"] = "oaiapp_9"
    with pytest.raises(door.SignInProblem, match="didn't accept"):
        account.sign_in(threading.Event(), openai.browser)
    assert not openai.exchanged and account._data["client_id"] == "oaiapp_9"


def test_tokens_are_renewed_one_at_a_time(account, openai):
    signed_in(account, openai)
    account._data["good_until"] = time.time() + 10
    found = []
    threads = [threading.Thread(target=lambda: found.append(account.token())) for _ in range(6)]
    [t.start() for t in threads], [t.join(10) for t in threads]
    assert found == ["access-1"] * 6 and openai.refreshed == 1
    assert account.token(fresh=True) == "access-2" and account._data["refresh_token"] == "refresh-2"


def test_a_sign_in_that_has_ended(account, openai):
    signed_in(account, openai)
    openai.refuses = "refresh_token_expired"
    with pytest.raises(gpt_signin.SignedOut):
        account.token(fresh=True)
    assert not account.is_signed_in and account._data["client_id"] == "oaiapp_1"


def test_no_internet_doesnt_sign_them_out(account, openai, web):
    signed_in(account, openai)
    account._issuer = "http://127.0.0.1:9"
    with pytest.raises(door.SignInProblem, match="internet"):
        account.token(fresh=True)
    assert account.is_signed_in


def test_sign_ins_that_must_not_count(account, openai):
    with pytest.raises(door.SignInProblem, match="declined"):
        account.sign_in(threading.Event(), lambda page: openai.browser(page, error="access_denied"))
    openai.nonce = "of another sign-in"
    with pytest.raises(door.SignInProblem, match="belong"):
        account.sign_in(threading.Event(), openai.browser)
    openai.nonce, openai.scope = None, "openid"
    with pytest.raises(door.SignInProblem, match="permission"):
        account.sign_in(threading.Event(), openai.browser)
    assert not account.is_signed_in
    openai.scope = gpt_signin.SCOPES
    signed_in(account, openai)
    assert openai.pages[-1]["prompt"] == "consent" and account.is_signed_in


def test_a_forged_sign_in_is_refused(account, openai):
    real, openai.key = openai.key, rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert real is not openai.key
    with pytest.raises(door.SignInProblem, match="checked"):
        account.sign_in(threading.Event(), openai.browser)
    assert not account.is_signed_in


def test_signing_in_can_be_cancelled_or_forgotten(account):
    cancelled = threading.Event()
    threading.Timer(0.3, cancelled.set).start()
    began = time.monotonic()
    account.sign_in(cancelled, lambda page: None)
    assert time.monotonic() - began < 3 and not account.is_signed_in
    with pytest.raises(door.SignInProblem, match="Nobody"):
        account.sign_in(threading.Event(), lambda page: None, wait=0.1)


def test_signing_out(account, openai):
    signed_in(account, openai)
    assert account.sign_out() and not account.is_signed_in
    assert openai.revoked == [{"token": "refresh-0", "token_type_hint": "refresh_token", "client_id": "oaiapp_1"}]
    with pytest.raises(gpt_signin.SignedOut):
        account.token()


# ---- talking with GPT ----


def events(*news: dict) -> bytes:
    return b"".join(f"event: {one['type']}\ndata: {json.dumps(one)}\n\n".encode() for one in news)


def gpt_says(text: str = "", calls: tuple = (), searches: bool = False, end: str = "response.completed") -> bytes:
    news = [{"type": "response.created", "response": {}}]
    items = [{"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "xyz"}]
    if searches:
        news.append({"type": "response.output_item.added", "item": {"type": "web_search_call", "id": "ws_1"}})
        items.append({"type": "web_search_call", "id": "ws_1", "status": "completed"})
    news += [{"type": "response.output_text.delta", "delta": word} for word in text.split("|") if word]
    if text:
        items.append({"type": "message", "role": "assistant", "id": "msg_1", "content": [{"type": "output_text", "text": text.replace("|", "")}]})
    items += [
        {"type": "function_call", "id": f"fc_{n}", "call_id": f"call_{n}", "name": name, "namespace": "pc", "arguments": json.dumps(arguments)}
        for n, (name, arguments) in enumerate(calls)
    ]
    news += [{"type": "response.output_item.done", "item": item} for item in items]
    return events(*news, {"type": end, "response": {"usage": {"total_tokens": 900}}})


@pytest.fixture
def mind(account, openai, tmp_path, web):
    """GPT, signed in, giving the replies in `mind.replies` one after the other."""
    mind = gpt.Gpt(Settings(gpt_model="gpt-a"), PC(data=tmp_path), deque(maxlen=12), signed_in(account, openai))
    mind.replies, mind.requests = [], []

    def answer(request):
        mind.requests.append((json.loads(request.body), request.headers["Authorization"]))
        reply = mind.replies.pop(0)
        return reply if isinstance(reply, tuple) else (200, reply)

    web.answers["/v1/responses"] = answer
    return mind


def run(scene) -> None:
    asyncio.run(asyncio.wait_for(scene, 20))


def test_a_question_to_gpt(mind):
    async def scene():
        mind.replies = [gpt_says("The capital| is Paris.")]
        assert (await reply_of(mind, "capital of France?")).strip() == "The capital is Paris."
        await mind.stop()

    run(scene())
    [(asks, key)] = mind.requests
    assert key == "Bearer access-0" and asks["model"] == "gpt-a" and asks["store"] is False and asks["stream"] is True
    assert asks["input"][0]["content"][0]["text"].endswith("] capital of France?")
    [ours, search] = asks["tools"]
    assert search == {"type": "web_search"} and ours["type"] == "namespace"
    assert {"open_app", "click", "type_text", "look_at_screen"} <= {tool["name"] for tool in ours["tools"]}
    assert "Kuluchi" in asks["instructions"] and "expert" not in asks["instructions"] and "{" not in asks["instructions"]
    forbidden = "background conversation max_output_tokens max_tool_calls metadata temperature top_p truncation user previous_response_id"
    assert not set(forbidden.split()) & set(asks)
    assert list(mind._recent) == ["They said: capital of France?", "You said: The capital is Paris."]


def test_gpt_uses_tools_and_pictures(mind):
    used = pretend_tools(mind, look_at_screen=[{"type": "text", "text": "The screen."}, {"type": "image", "data": "QUJD", "mimeType": "image/jpeg"}])

    async def scene():
        mind.replies = [gpt_says(calls=[("look_at_screen", {}), ("open_app", {"name": "Chrome"})]), gpt_says("It's open.")]
        said = await reply_of(mind, "open Chrome if it isn't on my screen")
        assert said.split("\n")[0] in {p.english for p in phrases.BEFORE_SLOW_THINGS["mcp__pc__look_at_screen"]} and "It's open." in said
        await mind.stop()

    run(scene())
    assert used == [("look_at_screen", {}), ("open_app", {"name": "Chrome"})]
    sent = mind.requests[1][0]["input"]
    assert [item["type"] for item in sent[1:]] == ["reasoning", "function_call", "function_call", "function_call_output", "function_call_output"]
    assert sent[2]["namespace"] == "pc" and sent[4]["call_id"] == sent[2]["call_id"] and sent[5]["output"] == "Done."
    assert sent[4]["output"][1] == {"type": "input_image", "image_url": "data:image/jpeg;base64,QUJD", "detail": "auto"}


def test_he_says_something_before_gpt_searches(mind):
    async def scene():
        mind.replies = [gpt_says("Sunny.", searches=True), gpt_says("دھوپ۔", searches=True)]
        assert (await reply_of(mind, "weather?")).split("\n")[0] in {p.english for p in phrases.BEFORE_SLOW_THINGS["WebSearch"]}
        assert (await reply_of(mind, "موسم؟", urdu=True)).split("\n")[0] in {p.urdu for p in phrases.BEFORE_SLOW_THINGS["WebSearch"]}
        await mind.stop()

    run(scene())


def refusal(status: int, code: str = "", param: str = "") -> tuple:
    return status, {"error": {"code": code, "param": param, "message": "no"}}


def test_what_he_says_when_gpt_refuses(mind):
    async def scene():
        for answer, phrase in (
            (refusal(429, "subscription_sharing_usage_limit_exceeded"), phrases.used_up("ChatGPT")),
            (refusal(403, "subscription_sharing_user_not_eligible"), phrases.NOT_ALLOWED),
            (refusal(503, "subscription_sharing_usage_unavailable"), phrases.troubled("GPT")),
            ((400, {"detail": "strange"}), phrases.troubled("GPT")),
            (gpt_says("Half a", end="response.failed"), phrases.troubled("GPT")),
            (events({"type": "response.output_text.delta", "delta": "Half a"}), phrases.lost("GPT")),
        ):
            mind.replies = [answer]
            with pytest.raises(BrainProblem) as problem:
                await reply_of(mind, "hello")
            assert problem.value.phrase == phrase
        mind.replies = [gpt_says("Fine again.")]
        assert "Fine again." in await reply_of(mind, "and now?")
        await mind.stop()

    run(scene())


def test_a_refused_token_is_renewed_once(mind, openai):
    async def scene():
        mind.replies = [refusal(401), gpt_says("Hello.")]
        assert "Hello." in await reply_of(mind, "hello")
        mind.replies = [refusal(401), refusal(401)]
        with pytest.raises(BrainProblem) as problem:
            await reply_of(mind, "hello")
        assert problem.value.phrase == phrases.signed_out("GPT")
        await mind.stop()

    run(scene())
    assert [key for _, key in mind.requests[:2]] == ["Bearer access-0", "Bearer access-1"]


def test_a_model_that_cant_search_or_ponder_is_used_without_that(mind):
    async def scene():
        code = "subscription_sharing_unsupported_capability"
        mind.replies = [refusal(400, code, "reasoning.effort"), refusal(400, code, "tools[1]"), gpt_says("Hello.")]
        assert "Hello." in await reply_of(mind, "hello")
        await mind.stop()

    run(scene())
    last = mind.requests[-1][0]
    assert "reasoning" not in last and [tool["type"] for tool in last["tools"]] == ["namespace"]


def test_being_cut_off_leaves_no_loose_ends(mind):
    async def slowly(_):
        await asyncio.sleep(30)

    async def scene():
        for tool in mind._tools.values():
            tool.handler = slowly
        mind.replies = [gpt_says("Opening it.", calls=[("open_app", {"name": "Chrome"})])]
        asking = asyncio.create_task(reply_of(mind, "open Chrome"))
        while not (len(mind._history) == 2 and mind._history[1].calls):
            await asyncio.sleep(0.02)
        asking.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asking
        mind.replies = [gpt_says("All right.")]
        assert "All right." in await reply_of(mind, "never mind")
        await mind.stop()

    run(scene())
    sent = mind.requests[-1][0]["input"]
    calls = [item["call_id"] for item in sent if item.get("type") == "function_call"]
    assert calls == [item["call_id"] for item in sent if item.get("type") == "function_call_output"] == ["call_0"]


def test_signed_out_of_gpt(tmp_path):
    mind = gpt.Gpt(Settings(), PC(data=tmp_path), deque(), gpt_signin.Account(tmp_path / "none"))
    with pytest.raises(BrainProblem) as problem:
        asyncio.run(reply_of(mind, "hello"))
    assert problem.value.phrase == phrases.signed_out("GPT")


# ---- the model on this PC ----


class PretendEngine:
    is_running = True

    def __init__(self, web: Web) -> None:
        self.http = httpx2.AsyncClient(base_url=web.url)

    async def stop(self) -> None:
        self.is_running = False


def small_says(text: str = "", call: tuple | None = None) -> bytes:
    deltas = [{"content": word} for word in text.split("|") if word]
    if call:
        name, arguments = call
        deltas += [
            {"tool_calls": [{"index": 0, "id": "x", "function": {"name": name, "arguments": ""}}]},
            {"tool_calls": [{"index": 0, "function": {"arguments": json.dumps(arguments)}}]},
        ]
    lines = [{"choices": [{"delta": delta}]} for delta in deltas] + [{"choices": [], "timings": {"cache_n": 1700, "prompt_n": 20, "predicted_n": 9}}]
    return b"".join(f"data: {json.dumps(line)}\n\n".encode() for line in lines) + b"data: [DONE]\n\n"


@pytest.fixture
def small(web, tmp_path):
    def make(**settings):
        mind = offline.Offline(Settings(**settings), PC(data=tmp_path), deque(maxlen=12), library.CATALOGUE[0])
        mind._engine, mind.replies, mind.requests = PretendEngine(web), [], []

        def answer(request):
            mind.requests.append(json.loads(request.body))
            return 200, mind.replies.pop(0)

        web.answers["/v1/chat/completions"] = answer
        return mind

    return make


def last_words(request: dict) -> str:
    return request["messages"][-1]["content"]


def test_a_command_makes_the_small_model_use_a_tool(small):
    mind = small()
    used = pretend_tools(mind, open_app="Opened Chrome.")

    async def scene():
        mind.replies = [small_says(call=("open_app", {"name": "Chrome"})), small_says("Chrome is| open.")]
        assert await reply_of(mind, "(Your wake word was unclear.) Open Chrome.") == "Chrome is open."

    run(scene())
    assert used == [("open_app", {"name": "Chrome"})]
    first, second = mind.requests
    assert first["tool_choice"] == "required" and second["tool_choice"] == "auto"
    assert last_words(first) == "Open Chrome.\n\nCall the right tool."
    assert last_words(second).startswith("Opened Chrome.") and last_words(second).endswith("in English.")
    assert first["messages"][0] == second["messages"][0]  # otherwise it would have to read everything again


def test_the_small_model_cant_claim_what_it_didnt_do(small):
    mind = small()
    used = pretend_tools(mind, power="Locked.")

    async def scene():
        mind.replies = [small_says("I have |locked |your PC."), small_says(call=("power", {"action": "lock"})), small_says("It's locked.")]
        assert await reply_of(mind, "I'm leaving, so secure my computer") == "It's locked."
        assert used == [("power", {"action": "lock"})]
        mind.replies = [small_says("I will |open |the door."), small_says(call=("just_talk", {})), small_says("I can't do that.")]
        assert await reply_of(mind, "the door, please") == "I can't do that."

    run(scene())


def test_the_small_model_just_talks(small):
    mind = small()

    async def scene():
        mind.replies = [small_says(call=("just_talk", {})), small_says("I like| music.")]
        assert await reply_of(mind, "Do you play the piano?") == "I like music."
        mind.replies = [small_says("I am| a |small |yellow |chicken, |of |course.")]
        assert await reply_of(mind, "Who are you?") == "I am a small yellow chicken, of course."
        mind.replies = [small_says("پیرس۔")]
        assert await reply_of(mind, '(To an English ear it was: "france kya") فرانس کا دارالحکومت؟', urdu=True) == "پیرس۔"

    run(scene())
    assert [r["tool_choice"] for r in mind.requests] == ["required", "none", "auto", "auto"]
    assert last_words(mind.requests[-1]) == "فرانس کا دارالحکومت؟\n\nAnswer in Urdu."


def test_the_small_model_waits_for_a_yes(small):
    mind = small()
    pretend_tools(mind, power="Not done yet: this needs their spoken yes.")

    async def scene():
        mind.replies = [small_says(call=("power", {"action": "restart"})), small_says("Shall I restart the PC?")]
        assert await reply_of(mind, "Restart the computer.") == "Shall I restart the PC?"
        mind.replies = [small_says(call=("just_talk", {})), small_says("All right, I won't.")]
        assert await reply_of(mind, "Better not.") == "All right, I won't."

    run(scene())
    assert "Ask them now" in last_words(mind.requests[1])
    assert mind.requests[2]["tool_choice"] == "required" and "If that was a yes" in last_words(mind.requests[2])


def test_the_small_model_always_says_something(small):
    mind = small()
    pretend_tools(mind, volume="The volume is 30%.")

    async def scene():
        mind.replies = [small_says(call=("volume", {"change": -10})), small_says()]
        assert await reply_of(mind, "Turn it down.") == "The volume is 30%."
        mind.replies = [small_says(call=("volume", {"change": -10})), small_says()]
        assert await reply_of(mind, "آواز تھوڑی کم کرو۔", urdu=True) == phrases.DONE.urdu
        assert await reply_of(mind, "(You have just been started. Greet them in one short sentence.)") == phrases.HELLO.english

    run(scene())
    assert "change -10" in last_words(mind.requests[2])


def test_a_long_conversation_loses_its_beginning(small):
    mind = small()

    async def scene():
        for n in range(5):
            mind.replies = [small_says(f"Number {n}.")]
            mind._size = 0
            await reply_of(mind, f"Question {n}?")
        mind._size = mind.TOO_LONG
        mind.replies = [small_says("Fine.")]
        await reply_of(mind, "The last question?")
        sent = json.dumps(mind.requests[-1]["messages"])
        assert "Question 4" in sent and "The last question" in sent and "Question 2" not in sent

    run(scene())


def test_the_small_model_only_gets_tools_it_can_handle(small):
    mind = small()
    assert set(mind._tools) == offline.TOOLS  # and all of them exist
    assert "Urdu" in mind._instructions() and "Urdu" not in small(urdu=False)._instructions()
    mind._pc.facts.add("Their name is Sam")
    assert "Their name is Sam" in mind._instructions()


@pytest.mark.parametrize("line", ["Open Chrome.", "Lock my PC.", "remind me to call the bank at five", "کروم کھولو۔", "آواز کم کرو", "مجھے یاد دلانا"])
def test_commands(line):
    assert offline._COMMAND.search(line)


@pytest.mark.parametrize("line", ["What is the capital of France?", "Tell me a joke.", "How are you?", "پاکستان کا دارالحکومت کیا ہے؟"])
def test_not_commands(line):
    assert not offline._COMMAND.search(line)


# ---- downloading ----


CONTENT = bytes(range(256)) * 20_000  # about 5 MB


def pretend_model(web: Web, content: bytes = CONTENT) -> library.Model:
    file = library.File(f"{web.url}/files/pretend.gguf", len(CONTENT), hashlib.sha256(CONTENT).hexdigest())

    def send(request):
        begin = int((request.headers.get("Range") or "bytes=0-").removeprefix("bytes=").rstrip("-"))
        return (206 if begin else 200), content[begin:]

    web.answers["/files/pretend.gguf"] = send
    return library.Model("pretend", "Pretend 1B", "For tests.", 1, file)


@pytest.fixture
def with_engine():
    library.PROGRAM.parent.mkdir(parents=True)
    library.PROGRAM.write_bytes(b"program")


def test_downloading_a_model(web, with_engine):
    model, shares = pretend_model(web), []
    library.download(model, shares.append, threading.Event())
    assert model.is_here and model.path.read_bytes() == CONTENT and shares == sorted(shares) and shares[-1] == 1
    library.delete(model)
    assert not model.is_here


def test_a_download_goes_on_where_it_stopped(web, with_engine):
    model, cancelled = pretend_model(web), threading.Event()
    with pytest.raises(library.Cancelled):
        library.download(model, lambda share: share > 0.3 and cancelled.set(), cancelled)
    part = library._unfinished(model.path).stat().st_size
    assert not model.is_here and 0 < part < len(CONTENT)
    library.download(model, lambda _: None, threading.Event())
    assert web.asked[-1].headers["Range"] == f"bytes={part}-" and model.path.read_bytes() == CONTENT


def test_a_damaged_download_is_thrown_away(web, with_engine):
    model = pretend_model(web, CONTENT[:-1] + b"!")
    with pytest.raises(library.LibraryProblem, match="one piece"):
        library.download(model, lambda _: None, threading.Event())
    assert not model.is_here and not library._unfinished(model.path).exists()


def test_downloading_without_internet_or_room(web, with_engine, monkeypatch):
    lost = library.Model("x", "X", "", 1, library.File("http://127.0.0.1:9/x.gguf", 10, "0"))
    with pytest.raises(library.LibraryProblem, match="internet"):
        library.download(lost, lambda _: None, threading.Event())
    monkeypatch.setattr(library, "SPARE", 10**15)
    with pytest.raises(library.LibraryProblem, match="room"):
        library.download(pretend_model(web), lambda _: None, threading.Event())


def test_the_first_download_brings_the_program_along(web, monkeypatch):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("llama-server.exe", b"program")
    data = packed.getvalue()
    web.answers["/engine.zip"] = lambda _: (200, data)
    monkeypatch.setattr(library, "ENGINE_FILE", library.File(f"{web.url}/engine.zip", len(data), hashlib.sha256(data).hexdigest()))
    model, shares = pretend_model(web), []
    library.download(model, shares.append, threading.Event())
    assert library.PROGRAM.read_bytes() == b"program" and model.is_here and shares == sorted(shares) and shares[-1] == 1


def test_the_catalogue():
    assert len({m.id for m in library.CATALOGUE}) == len(library.CATALOGUE) == len({m.path for m in library.CATALOGUE})
    for file in [m.file for m in library.CATALOGUE] + [library.ENGINE_FILE]:
        assert file.url.startswith(("https://huggingface.co/ggml-org/", "https://github.com/ggml-org/llama.cpp/"))
        assert len(file.fingerprint) == 64 and set(file.fingerprint) <= set("0123456789abcdef") and "/main/" not in file.url


# ---- the Models page ----


class PretendClaudeSignIn:
    def __init__(self) -> None:
        self.is_in, self.works = False, True

    def status(self) -> dict:
        return {"loggedIn": self.is_in}

    def sign_in(self, cancelled: threading.Event) -> None:
        cancelled.wait(0.2)
        self.is_in = self.works and not cancelled.is_set()

    def sign_out(self) -> None:
        self.is_in = False


@pytest.fixture
def page(account, monkeypatch, web, tmp_path):
    monkeypatch.setattr(library, "CATALOGUE", (pretend_model(web),))
    monkeypatch.setattr(providers, "ALL", {one.id: replace(one, api=f"{web.url}/{one.id}") for one in providers.ALL.values()})
    keys = {id: providers.Key(id, tmp_path / "keys") for id in [*providers.ALL, "claude"]}
    page = choices.Choices(Settings(), lambda: None, PretendClaudeSignIn(), account, keys, with_plan=True)
    page.events = []
    page.post = page.events.append
    return page


def wait_until(condition, seconds: float = 8) -> None:
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "that took too long"
        time.sleep(0.02)


def buttons(card: choices.Card) -> list[str]:
    return [action for action, _ in card.buttons]


def test_signing_in_to_claude_and_out_again(page, nothing_is_saved):
    page.look()
    wait_until(lambda: buttons(page.online()[0]) == ["sign in"])
    page.press("claude", "sign in")
    assert buttons(page.online()[0]) == ["cancel"]
    wait_until(lambda: page.online()[0].in_use)  # it is the first one, so it is used at once
    assert page.events == [NewBrain("claude", "Claude Sonnet")] and nothing_is_saved["brain"] == "claude" and page.in_use == "Claude Sonnet"
    page.choose_model("claude", "haiku")
    assert nothing_is_saved["everyday_model"] == "haiku" and len(page.events) == 2
    page.press("claude", "sign out")
    wait_until(lambda: buttons(page.online()[0]) == ["sign in"])
    assert page.events[-1] == NewBrain("") and page.in_use == ""


def test_a_sign_in_that_was_cancelled_or_failed(page):
    page.look()
    wait_until(lambda: buttons(page.online()[0]) == ["sign in"])
    page.press("claude", "sign in")
    page.press("claude", "cancel")
    wait_until(lambda: buttons(page.online()[0]) == ["sign in"])
    assert not page.online()[0].note
    page._claude.works = False
    page.press("claude", "sign in")
    wait_until(lambda: "try again" in page.online()[0].note)
    assert not page.events


def test_choosing_between_claude_and_gpt(page, openai, monkeypatch, nothing_is_saved):
    monkeypatch.setattr(page._gpt, "sign_in", lambda cancelled, real=page._gpt.sign_in: real(cancelled, openai.browser))
    page._claude.is_in = True
    page.look()
    wait_until(lambda: "use" in buttons(page.online()[0]))
    page.press("claude", "use")
    page.press("gpt", "sign in")
    wait_until(lambda: page.online()[1].models)
    card = page.online()[1]
    assert card.models == (("gpt-a", "GPT A"), ("gpt-b", "GPT B")) and card.model == "gpt-a"
    assert "ChatGPT plan" in card.note and "got it" in buttons(card)
    assert page.online()[0].in_use and not card.in_use  # nothing is switched behind their back
    page.press("gpt", "got it")
    assert page.online()[1].note == "Signed in. Using ChatGPT plan" and "got it" not in buttons(page.online()[1])
    page.press("gpt", "use")
    page.choose_model("gpt", "gpt-b")
    assert page.events[-1] == NewBrain("gpt", "GPT B") and nothing_is_saved == {"brain": "gpt", "gpt_model": "gpt-b"}


def test_downloading_using_and_deleting_from_the_page(page, with_engine):
    [card] = page.to_download()
    assert buttons(card) == ["download"] and not page.on_this_pc()
    page.press(card.id, "download")
    wait_until(lambda: page.on_this_pc() and page.on_this_pc()[0].in_use)
    assert not page.to_download() and page.events == [NewBrain("local:pretend", "Pretend 1B")] and page.in_use == "Pretend 1B"
    page.press(card.id, "delete")
    wait_until(lambda: page.to_download())
    assert page.events[-1] == NewBrain("") and not page.on_this_pc()


def test_a_choice_made_before_everything_has_loaded(page):
    page._claude.is_in = True
    page.press("claude", "use")
    early = []
    page.connect(early.append, using="")
    assert early == [NewBrain("claude", "Claude Sonnet")]
    page.connect(early.append, using="claude")
    assert len(early) == 1


def test_a_failed_download_says_why(page, web, with_engine):
    web.answers["/files/pretend.gguf"] = lambda _: (503, b"")
    page.press("local:pretend", "download")
    wait_until(lambda: "internet" in page.to_download()[0].note)
    pretend_model(web)
    page.press("local:pretend", "download")
    wait_until(page.on_this_pc)


def test_claudes_sign_in_program_can_be_cancelled(monkeypatch, tmp_path):
    """The program waits for them in the browser; Cancel has to end it."""
    import sys

    from kuluchi import signin

    waiting = tmp_path / "auth"  # python runs this file, with "login --claudeai" as its arguments
    waiting.write_text("import sys, time, pathlib; pathlib.Path('started').touch(); sys.stdin.read()")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(signin, "claude_program", lambda: sys.executable)
    cancelled = threading.Event()
    signing_in = threading.Thread(target=signin.sign_in, args=(cancelled,))
    signing_in.start()
    wait_until((tmp_path / "started").exists)
    time.sleep(0.5)
    assert signing_in.is_alive()
    cancelled.set()
    signing_in.join(5)
    assert not signing_in.is_alive()


# ---- Gemini, DeepSeek and OpenRouter ----


KEY = "sk-pretend-0123456789"


def chunks(*deltas: dict, end: str | None = "stop", usage: int = 700) -> bytes:
    news = [{"choices": [{"index": 0, "delta": delta}]} for delta in deltas]
    if end:
        news.append({"choices": [{"index": 0, "delta": {}, "finish_reason": end}], "usage": {"total_tokens": usage}})
    return b": still working\n\n" + b"".join(f"data: {json.dumps(one)}\n\n".encode() for one in news) + b"data: [DONE]\n\n"


def wants(number: int, name: str, arguments: dict, **more) -> dict:
    return {"tool_calls": [{"index": number, "id": f"c{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}, **more}]}


@pytest.fixture
def cloudy(web, tmp_path):
    def make(provider=providers.GEMINI, **settings):
        key = providers.Key("x", tmp_path / "keys")
        key.put(KEY)
        mind = cloud.Cloud(Settings(**settings), PC(data=tmp_path), deque(maxlen=12), replace(provider, api=web.url), key)
        mind.replies, mind.requests = [], []

        def answer(request):
            assert request.headers["Authorization"] == f"Bearer {KEY}"
            mind.requests.append(json.loads(request.body))
            reply = mind.replies.pop(0)
            return reply if isinstance(reply, tuple) else (200, reply)

        web.answers["/chat/completions"] = answer
        return mind

    return make


def test_a_question_to_gemini(cloudy):
    mind = cloudy(gemini_model="gemini-3.6-flash")

    async def scene():
        mind.replies = [chunks({"role": "assistant", "content": "The capital"}, {"content": " is Paris."})]
        assert await reply_of(mind, "capital of France?") == "The capital is Paris."
        await mind.stop()

    run(scene())
    [asks] = mind.requests
    assert asks["model"] == "gemini-3.6-flash" and asks["stream"] and asks["reasoning_effort"] == "low"
    system, question = asks["messages"]
    assert "Kuluchi" in system["content"] and "no search tool" in system["content"] and "{" not in system["content"]
    assert question["role"] == "user" and question["content"].endswith("] capital of France?")
    names = {tool["function"]["name"] for tool in asks["tools"]}
    assert {"open_app", "click", "read_screen", "stay_awake"} <= names and "additionalProperties" not in json.dumps(asks["tools"])
    assert mind._size == 700 and list(mind._recent) == ["They said: capital of France?", "You said: The capital is Paris."]


def test_tools_pictures_and_signatures(cloudy):
    """Gemini signs what it asks for, and wants the signature back. It may also give two calls the same number."""
    mind = cloudy()
    used = pretend_tools(mind, look_at_screen=[{"type": "text", "text": "The screen."}, {"type": "image", "data": "QUJD", "mimeType": "image/jpeg"}])
    signed = {"extra_content": {"google": {"thought_signature": "s1"}}}

    async def scene():
        mind.replies = [chunks(wants(0, "look_at_screen", {}, **signed), wants(0, "open_app", {"name": "Chrome"}), end="tool_calls"), chunks({"content": "It's open."})]
        assert (await reply_of(mind, "open Chrome if it isn't on my screen")).endswith("It's open.")
        await mind.stop()

    run(scene())
    assert used == [("look_at_screen", {}), ("open_app", {"name": "Chrome"})]
    asked, first, second, picture = mind.requests[1]["messages"][2:]
    assert asked["content"] is None and [call["id"] for call in asked["tool_calls"]] == ["clook_at_screen", "copen_app"]
    assert asked["tool_calls"][0]["extra_content"] == signed["extra_content"] and "index" not in asked["tool_calls"][0]
    assert first == {"role": "tool", "tool_call_id": "clook_at_screen", "content": "The screen."} and second["content"] == "Done."
    assert picture["role"] == "user" and picture["content"][1]["image_url"]["url"] == "data:image/jpeg;base64,QUJD"


def test_a_call_that_comes_in_pieces(cloudy):
    mind = cloudy(providers.DEEPSEEK)
    used = pretend_tools(mind)

    async def scene():
        pieces = [
            {"reasoning_content": "Let me"}, {"reasoning_content": " think."},
            {"tool_calls": [{"index": 0, "id": "a", "function": {"name": "open_app", "arguments": ""}}]},
            {"tool_calls": [{"index": 0, "function": {"arguments": '{"name": '}}]}, {"tool_calls": [{"index": 0, "function": {"arguments": '"Word"}'}}]},
        ]
        mind.replies = [chunks(*pieces, end="tool_calls"), chunks({"content": "Done."})]
        assert await reply_of(mind, "open Word") == "Done."
        await mind.stop()

    run(scene())
    assert used == [("open_app", {"name": "Word"})] and mind.requests[0]["thinking"] == {"type": "disabled"}
    assert mind.requests[1]["messages"][2]["reasoning_content"] == "Let me think."


def test_what_he_says_when_they_refuse(cloudy):
    mind = cloudy()
    wrong_key = [{"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT"}}]
    broken = {"error": {"code": 429, "message": "slow down"}, "choices": [{"delta": {"content": ""}, "finish_reason": "error"}]}

    async def scene():
        for answer, phrase in (
            ((400, wrong_key), phrases.bad_key("Gemini")),
            ((401, {"error": {"message": "who?"}}), phrases.bad_key("Gemini")),
            ((402, {"error": {"code": 402, "message": "Insufficient credits"}}), phrases.no_credit("Gemini")),
            ((429, b"not even JSON"), phrases.too_much("Gemini")),
            ((503, {}), phrases.troubled("Gemini")),
            (f"data: {json.dumps(broken)}\n\n".encode(), phrases.too_much("Gemini")),
            (chunks({"content": "Half a"}, end=None).replace(b"data: [DONE]\n\n", b""), phrases.lost("Gemini")),
        ):
            mind.replies = [answer]
            with pytest.raises(BrainProblem) as problem:
                await reply_of(mind, "hello")
            assert problem.value.phrase == phrase
        mind.replies = [chunks({"content": "Fine again."})]
        assert await reply_of(mind, "and now?") == "Fine again."
        await mind.stop()

    run(scene())


def test_a_model_that_cant_see_or_ponder_is_used_without_that(cloudy):
    mind = cloudy(providers.OPENROUTER)
    pretend_tools(mind, look_at_screen=[{"type": "text", "text": "The screen."}, {"type": "image", "data": "QUJD", "mimeType": "image/jpeg"}])

    async def scene():
        no = 404, {"error": {"code": 404, "message": "No endpoints found that support this"}}
        mind.replies = [no, chunks(wants(0, "look_at_screen", {}), end="tool_calls"), no, chunks({"content": "I see."})]
        assert (await reply_of(mind, "what's on my screen?")).endswith("I see.")
        await mind.stop()

    run(scene())
    assert "reasoning" in mind.requests[0] and "reasoning" not in mind.requests[1]
    assert "image_url" in json.dumps(mind.requests[2]) and "image_url" not in json.dumps(mind.requests[3])


def test_without_a_key(tmp_path):
    mind = cloud.Cloud(Settings(), PC(data=tmp_path), deque(), providers.GEMINI, providers.Key("none", tmp_path))
    with pytest.raises(BrainProblem) as problem:
        asyncio.run(reply_of(mind, "hello"))
    assert problem.value.phrase == phrases.signed_out("Gemini")


def test_a_key_is_kept_so_that_nobody_can_read_it(tmp_path):
    key = providers.Key("gemini", tmp_path)
    key.put(KEY)
    assert KEY.encode() not in (tmp_path / "gemini").read_bytes() and providers.Key("gemini", tmp_path).get() == KEY
    key.forget()
    assert not key.is_here and not (tmp_path / "gemini").exists() and not providers.Key("gemini", tmp_path).is_here


@pytest.mark.parametrize("typed", ["", "   ", "short", "two words that are long enough", "no-sk-in-front-of-this-one"])
def test_what_is_no_key(typed):
    with pytest.raises(door.SignInProblem):
        providers.tidy(typed, "DeepSeek", "sk-")
    assert providers.tidy(f'  "{KEY}"\n', "DeepSeek", "sk-") == KEY


def card_of(page, id: str) -> choices.Card:
    return next(card for card in page.online() if card.id == id)


def test_adding_a_key_on_the_page(page, web, nothing_is_saved):
    good = lambda r: (200, {"data": [{"id": "models/gemini-3.6-flash"}, {"id": "models/something-else"}]})  # noqa: E731
    web.answers["/gemini/models"] = lambda r: good(r) if r.headers["Authorization"] == f"Bearer {KEY}" else (400, [{"error": {"message": "API key not valid"}}])
    assert buttons(card_of(page, "gemini")) == ["website", "add key"] and card_of(page, "gemini").asks
    page.press("gemini", "add key", "a-wrong-key-0123456789")
    wait_until(lambda: "doesn't accept" in card_of(page, "gemini").note)
    assert not page._keys["gemini"].is_here
    page.press("gemini", "add key", f" {KEY} ")
    wait_until(lambda: card_of(page, "gemini").in_use)
    assert nothing_is_saved == {"gemini_model": "gemini-3.6-flash", "brain": "gemini"} and page.in_use == "Gemini 3.6 Flash"
    assert page.events == [NewBrain("gemini", "Gemini 3.6 Flash")]
    page.press("gemini", "sign out")
    wait_until(lambda: "add key" in buttons(card_of(page, "gemini")))
    assert page.events[-1] == NewBrain("")


OPENROUTER_MODELS = {"data": [
    {"id": "maker/paid", "name": "Maker: Paid One", "pricing": {"prompt": "0.0000003", "completion": "0.0000012"}},
    {"id": "z-ai/glm-5.3:free", "name": "Z.ai: GLM 5.3 (free)", "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "odd/one"},
]}  # fmt: skip


def test_signing_in_to_openrouter(page, web, monkeypatch, nothing_is_saved):
    exchanged = []

    def browser(address: str) -> None:
        asks = {name: values[0] for name, values in parse_qs(urlsplit(address).query).items()}
        assert address.startswith("https://openrouter.ai/auth?") and asks["callback_url"].startswith("http://localhost:")

        def exchange(request):
            form = json.loads(request.body)
            exchanged.append(form)
            return (200, {"key": KEY}) if door.proof_of(form["code_verifier"]) == asks["code_challenge"] else (403, {})

        web.answers["/openrouter/auth/keys"] = exchange
        back = asks["callback_url"].replace("localhost", "127.0.0.1")
        threading.Thread(target=lambda: [httpx2.get(back, params={"code": "c", "state": state}, timeout=20) for state in ("guessed", asks["state"])], daemon=True).start()

    real = providers.sign_in_to_openrouter
    monkeypatch.setattr(providers, "sign_in_to_openrouter", lambda key, cancelled: real(key, cancelled, browser, provider=providers.ALL["openrouter"]))
    monkeypatch.setattr(providers, "OPENROUTER", providers.ALL["openrouter"])
    web.answers["/openrouter/key"] = lambda _: (200, {"data": {}})
    web.answers["/openrouter/models"] = lambda _: (200, OPENROUTER_MODELS)
    page.press("openrouter", "sign in")
    wait_until(lambda: card_of(page, "openrouter").in_use)
    assert len(exchanged) == 1 and page._keys["openrouter"].get() == KEY and page.in_use == "GLM 5.3 (free)"
    offers = page._offers["openrouter"]
    assert [offer.name for offer in offers] == ["GLM 5.3 (free)", "odd/one", "Paid One"]
    assert offers[0].about == "Z.ai · free" and offers[2].about == "Maker · $0.30 in, $1.20 out per million tokens"


def test_the_version_for_everybody_asks_for_a_claude_key(page, monkeypatch, tmp_path):
    """Anthropic doesn't allow it to offer the sign-in to a Claude plan."""
    from kuluchi import signin

    page._with_plan = False
    monkeypatch.setattr(signin, "claude_program", lambda: tmp_path / "claude.exe")
    monkeypatch.setattr(signin, "get_program", lambda progress, cancelled: (progress(0.5), (tmp_path / "claude.exe").touch()))
    card = card_of(page, "claude")
    assert buttons(card) == ["website", "add key"] and "plan doesn't include" in card.about
    assert all(entry.status == "Add a key" for entry in page.everything("claude"))
    page.press("claude", "add key", "sk-ant-api03-0123456789")
    wait_until(lambda: card_of(page, "claude").in_use)
    assert page.in_use_where == "your Claude key"


# ---- the lists on the main screen ----


def test_every_model_with_its_status(page, with_engine):
    page._claude.is_in = True
    page.look()
    wait_until(lambda: page.everything(only_ready=True))
    listed = {entry.name: entry for entry in page.everything()}
    assert listed["Claude Haiku"].status == "Signed in" and listed["GPT"].status == "Sign in"
    assert listed["DeepSeek Flash"].status == "Add a key" and listed["Grok 4.7"].status == "Sign in" and listed["Pretend 1B"].status == "Download"
    assert [entry.name for entry in page.everything("signed in")] == ["Claude Sonnet", "Claude Haiku", "Claude Opus"]
    assert {entry.name for entry in page.everything("free gemma")} == {"Gemma 4 31B (free)"} and not page.everything("nonsense")
    # Choosing one that is ready
    assert page.pick(listed["Claude Haiku"]) and page.in_use == "Claude Haiku" and page.events == [NewBrain("claude", "Claude Haiku")]
    first = page.everything()[0]
    assert first.name == "Claude Haiku" and first.in_use and first.status == "In use"
    # downloading one
    assert page.pick(listed["Pretend 1B"])
    wait_until(page.on_this_pc)
    assert page.everything("pretend")[0].status == "Downloaded" and page.in_use == "Claude Haiku"
    # and one that needs a key first
    assert not page.pick(listed["DeepSeek Flash"]) and len(page.events) == 1


def test_claudes_program_is_downloaded_for_the_installed_version(web, monkeypatch, tmp_path):
    from kuluchi import signin

    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("claude_agent_sdk/_bundled/claude.exe", b"the program" * 1000)
        archive.writestr("claude_agent_sdk/other.py", b"")
    data = packed.getvalue()
    web.answers["/package"] = lambda _: (200, data)
    monkeypatch.setattr(signin, "PACKAGE", library.File(f"{web.url}/package", len(data), hashlib.sha256(data).hexdigest()))
    monkeypatch.setattr(signin, "DOWNLOADED", tmp_path / "program" / "claude.exe")
    heard = []
    for _ in range(2):  # the second time there is nothing to do
        signin.get_program(heard.append, threading.Event())
    assert signin.DOWNLOADED.read_bytes() == b"the program" * 1000 and heard[-1] == 1
    assert [file.name for file in signin.DOWNLOADED.parent.iterdir()] == ["claude.exe"]


def test_claude_in_the_installed_version_uses_only_the_key(monkeypatch, tmp_path):
    from kuluchi import claude, signin

    key = providers.Key("claude", tmp_path)
    monkeypatch.setattr(signin, "KEY", key)
    for owner in (claude, signin):
        monkeypatch.setattr(owner, "INSTALLED", True)
    mind = claude.Claude(Settings(), PC(data=tmp_path), deque())
    with pytest.raises(BrainProblem):  # no key yet
        asyncio.run(mind._connect())
    key.put("sk-ant-pretend")
    options = mind._options()
    assert options.env["ANTHROPIC_API_KEY"] == "sk-ant-pretend" and options.cli_path == signin.DOWNLOADED
    monkeypatch.setattr(claude, "INSTALLED", False)
    assert "ANTHROPIC_API_KEY" not in mind._options().env
