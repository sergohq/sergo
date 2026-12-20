"""Fake provider for tests: OpenAI-style /v1/chat/completions (pictures) and /v1/responses (PDFs).
Scenarios can be repeated at no cost.

The model name selects the behavior:

    fake            A fixed text and usage (1000 input tokens, 200 output tokens)
    fake-slow       2 seconds per call. Checks that a cancellation is noticed between pages
    fake-429        Every other call gets a 429 (retry-after: 1)
    fake-500        Always 500: the job fails after its retries
    fake-no-credit  Always 429 insufficient_quota, like OpenAI with no credits left: the job
                    fails without waiting
    fake-png        A compatible server without /responses: a PDF gets a 404. Checks that the
                    page is sent again as a picture
    fake-embed      /embeddings: word counts hashed into a vector of 16 slots. Texts that share
                    words are close (search scenarios)
    fake-rerank     /rerank (Cohere style): the share of the query's words found in the document

The API key selects a behavior too, for checking key validation and a refused key. A missing key is
accepted:

    bad             401 on every request: caught by the check when the key is saved
    revoked         GET /models succeeds and calls get a 401: a key revoked after it was saved

In the dev stack it runs as the fake-llm service in compose.override.example.yaml (copy that file to
enable it):

    python -m processor_baseline.llm.fake --port 8080
"""

import argparse
import hashlib
import json
import logging
import math
import re
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger("fake-llm")
calls: Counter[str] = Counter()


MODELS = ["fake", "fake-slow", "fake-429", "fake-500", "fake-png", "fake-no-credit", "fake-embed",
          "fake-rerank"]
DIM = 16


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _vector(text: str) -> list[float]:
    v = [0.0] * DIM
    for w in _words(text):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]


def _score(query: str, doc: str) -> float:
    q, d = set(_words(query)), set(_words(doc))
    return len(q & d) / len(q) if q else 0.0


class Handler(BaseHTTPRequestHandler):
    def _key(self) -> str:
        return self.headers.get("authorization", "").removeprefix("Bearer ").strip()

    def do_GET(self) -> None:
        if not self.path.endswith("/models"):
            return self._send(404, {"error": {"message": "not found"}})
        if self._key() == "bad":
            return self._send(401, {"error": {"message": "invalid api key"}})
        self._send(200, {"object": "list", "data": [{"id": m, "object": "model"} for m in MODELS]})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        model = body.get("model", "fake")
        if self._key() in ("bad", "revoked"):
            return self._send(401, {"error": {"message": "invalid api key"}})
        calls[model] += 1
        log.info("%s call %d", model, calls[model])
        if self.path.endswith("/embeddings"):
            texts = body.get("input") or []
            texts = [texts] if isinstance(texts, str) else texts
            data = [{"object": "embedding", "index": i, "embedding": _vector(t)}
                    for i, t in enumerate(texts)]
            return self._send(200, {"object": "list", "model": model, "data": data})
        if self.path.endswith("/rerank"):
            if model != "fake-rerank":
                return self._send(404, {"error": {"message": f"unknown model {model}"}})
            docs = body.get("documents", [])
            scored = sorted(((i, _score(body.get("query", ""), d)) for i, d in enumerate(docs)),
                            key=lambda x: -x[1])
            return self._send(200, {"results": [{"index": i, "relevance_score": s}
                                                for i, s in scored]})
        responses = self.path.endswith("/responses")
        chat = self.path.endswith("/chat/completions")
        if not (responses or chat) or (responses and model == "fake-png"):
            return self._send(404, {"error": {"message": "not found"}})
        if model == "fake-500":
            return self._send(500, {"error": {"message": "fake upstream error"}})
        if model == "fake-no-credit":
            return self._send(429, {"error": {"message": "You have no credits remaining.",
                                              "type": "insufficient_quota",
                                              "code": "credit_balance_exhausted"}})
        if model == "fake-429" and calls[model] % 2 == 1:
            return self._send(429, {"error": {"message": "slow down"}}, {"retry-after": "1"})
        if model == "fake-slow":
            time.sleep(2)
        text = f"Text read by the fake model ({model})."
        if responses:
            return self._send(200, {
                "id": f"fake-{calls[model]}", "object": "response", "created_at": int(time.time()),
                "model": model, "status": "completed",
                "output": [{"type": "message", "id": f"msg-{calls[model]}", "role": "assistant",
                            "status": "completed",
                            "content": [{"type": "output_text", "text": text, "annotations": []}]}],
                "usage": {"input_tokens": 1000, "output_tokens": 200, "total_tokens": 1200,
                          "input_tokens_details": {"cached_tokens": 0},
                          "output_tokens_details": {"reasoning_tokens": 0}},
            })
        self._send(200, {
            "id": f"fake-{calls[model]}", "object": "chat.completion", "created": int(time.time()),
            "model": model,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200},
        })

    def _send(self, status: int, payload: dict, headers: dict | None = None) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Fake OpenAI-compatible model for scenarios")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    logging.basicConfig(level="INFO")
    log.info("serving on :%d", args.port)
    ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
