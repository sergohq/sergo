"""llm.adapters: the provider's key, and each API style against a local HTTP server. The OpenAI
style is tested with the fake provider (llm.fake), Gemini with a handler written here. There is no
server for the Anthropic style."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest
from processor_baseline.llm import adapters, fake
from processor_baseline.llm.adapters import base

from sergo_processor import sealed
from sergo_processor.processor import Model, RateLimited, Reject, Retry

PDF, PNG = adapters.Part("pdf", "JVBERg=="), adapters.Part("png", "iVBORw==")


def test_missing_key_is_a_reject():
    with pytest.raises(Reject, match="No API key"):
        adapters.key_for(Model("m", "openai", "openai", None, "gpt"))


def test_compatible_server_runs_without_a_key():
    assert adapters.key_for(Model("m", "local", "openai", "http://llm:8000/v1", "x")) == "none"


def test_sealed_key_is_opened(tmp_path, monkeypatch):
    monkeypatch.setenv("SERGO_SECRET_KEY_FILE", str(tmp_path / "master.key"))
    sealed.ensure_key()
    model = Model("m", "openai", "openai", None, "gpt", sealed.seal("sk-test"))
    assert adapters.key_for(model) == "sk-test"
    (tmp_path / "master.key").unlink()
    sealed.ensure_key()  # a different master key: the user is told to enter the key again
    with pytest.raises(Reject, match="enter it again"):
        adapters.key_for(model)


@pytest.fixture
def fake_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), fake.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


async def test_openai_adapter_sends_pdf_to_responses_and_pictures_to_chat(fake_server):
    for part in (PDF, PNG):
        model = Model("m", "fake", "openai", fake_server, "fake")
        reply = await adapters.read_page(model, part, "p", 100)
        assert (reply.text, reply.input_tokens, reply.output_tokens, reply.cut) == (
            "Text read by the fake model (fake).", 1000, 200, False)
    # A compatible server without the Responses API: it does not take a PDF, but takes a picture
    no_pdf = Model("m", "fake", "openai", fake_server, "fake-png")
    with pytest.raises(adapters.NotAccepted):
        await adapters.read_page(no_pdf, PDF, "p", 100)
    assert (await adapters.read_page(no_pdf, PNG, "p", 100)).text


async def test_a_bad_key_is_still_a_reject_for_pdf(fake_server, monkeypatch):
    # A refused key (401) is not a format problem: a picture would get the same answer
    monkeypatch.setattr(base, "key_for", lambda model: "bad")
    with pytest.raises(Reject, match="401"):
        await adapters.read_page(Model("m", "fake", "openai", fake_server, "fake"), PDF, "p", 100)


async def test_no_credits_is_a_reject_not_a_wait(fake_server, monkeypatch):
    # OpenAI also answers 429 when there are no credits left. Waiting does not fix that, so it fails
    # at once and is not RateLimited.
    monkeypatch.setenv("SERGO_AI_SDK_RETRIES", "0")
    model = Model("m", "fake", "openai", fake_server, "fake-no-credit")
    for part in (PDF, PNG):
        with pytest.raises(Reject, match=r"no credits left \(credit_balance_exhausted\)"):
            await adapters.read_page(model, part, "p", 100)


async def test_plain_429_still_waits(fake_server, monkeypatch):
    monkeypatch.setenv("SERGO_AI_SDK_RETRIES", "0")
    fake.calls["fake-429"] = 0  # odd-numbered calls get the 429
    with pytest.raises(RateLimited) as caught:
        await adapters.read_page(Model("m", "fake", "openai", fake_server, "fake-429"), PDF, "p",
                                 100)
    assert caught.value.after == 1


def _error(code: int, status: str, message: str, details: list | None = None) -> dict:
    return {"error": {"code": code, "status": status, "message": message, "details": details or []}}


class _GeminiHandler(BaseHTTPRequestHandler):
    """Answers in the Gemini format. The model name selects the behavior. fake-llm is
    OpenAI-compatible only, so this adapter is tested here."""

    hits: ClassVar[list[str]] = []  # model names of the requests received: how often the SDK sent

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        model = self.path.rsplit("/", 1)[-1].removesuffix(":generateContent")
        self.hits.append(model)
        blob = body["contents"][0]["parts"][0]["inlineData"]
        mime = blob.get("mimeType") or blob.get("mime_type")
        if self.headers.get("x-goog-api-key") == "bad":
            status, out = 400, _error(400, "INVALID_ARGUMENT", "API key not valid")
        elif model == "no-pdf" and mime == "application/pdf":
            status, out = 400, _error(400, "INVALID_ARGUMENT", "Unsupported MIME type")
        elif model == "busy":
            status, out = 429, _error(429, "RESOURCE_EXHAUSTED", "slow down", [
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "3s"}])
        elif model == "down":
            status, out = 500, _error(500, "INTERNAL", "upstream")
        elif model == "blocked":
            status, out = 200, {"candidates": [{"finishReason": "SAFETY", "index": 0}],
                                "usageMetadata": {"promptTokenCount": 1000}}
        else:
            status, out = 200, {
                "candidates": [{"content": {"role": "model", "parts": [
                    {"text": "thinking about it", "thought": True}, {"text": "page text"}]},
                    "finishReason": "STOP", "index": 0}],
                "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 150,
                                  "thoughtsTokenCount": 50}}
        data = json.dumps(out).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:
        return None


@pytest.fixture
def gemini_server(monkeypatch):
    monkeypatch.setattr(base, "key_for", lambda model: "k")
    monkeypatch.setenv("SERGO_AI_SDK_RETRIES", "0")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _GeminiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def _gemini(server: str, name: str) -> Model:
    return Model("m", "gemini", "gemini", server, name)


async def test_gemini_adapter_reads_pdf_and_pictures(gemini_server):
    for part in (PDF, PNG):
        reply = await adapters.read_page(_gemini(gemini_server, "ok"), part, "p", 100)
        # Thinking tokens count as output, and thinking text is left out of the answer
        assert (reply.text, reply.input_tokens, reply.output_tokens, reply.refused, reply.cut) == (
            "page text", 1000, 200, False, False)


async def test_gemini_failures_map_to_the_runner(gemini_server):
    with pytest.raises(adapters.NotAccepted):
        await adapters.read_page(_gemini(gemini_server, "no-pdf"), PDF, "p", 100)
    assert (await adapters.read_page(_gemini(gemini_server, "no-pdf"), PNG, "p", 100)).text
    blocked = await adapters.read_page(_gemini(gemini_server, "blocked"), PDF, "p", 100)
    assert blocked.refused and blocked.input_tokens == 1000
    with pytest.raises(RateLimited) as caught:
        await adapters.read_page(_gemini(gemini_server, "busy"), PDF, "p", 100)
    assert caught.value.after == 3
    with pytest.raises(Retry):
        await adapters.read_page(_gemini(gemini_server, "down"), PNG, "p", 100)


async def test_gemini_sdk_retries_5xx_but_hands_429_to_the_job(gemini_server, monkeypatch):
    # If the SDK resent a 429 after 1 to 2 seconds it would be sure to get another 429. The 429 goes
    # to the job at once, which waits as long as RetryInfo says.
    monkeypatch.setenv("SERGO_AI_SDK_RETRIES", "1")
    _GeminiHandler.hits.clear()
    with pytest.raises(RateLimited):
        await adapters.read_page(_gemini(gemini_server, "busy"), PDF, "p", 100)
    with pytest.raises(Retry):
        await adapters.read_page(_gemini(gemini_server, "down"), PNG, "p", 100)
    assert _GeminiHandler.hits == ["busy", "down", "down"]


async def test_gemini_bad_key_is_a_reject_for_pictures(gemini_server, monkeypatch):
    # Gemini answers a wrong key with 400. A PDF is sent again as a picture, and the picture ends in
    # a Reject.
    monkeypatch.setattr(base, "key_for", lambda model: "bad")
    with pytest.raises(Reject, match="400"):
        await adapters.read_page(_gemini(gemini_server, "ok"), PNG, "p", 100)
