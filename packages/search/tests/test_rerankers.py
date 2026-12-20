"""Checks that reranker clients restore input order, send in batches and check the server.

The servers are faked with httpx.MockTransport.
"""

import asyncio
import json
from types import SimpleNamespace
from typing import get_args, get_type_hints

import httpx
import pytest

from sergo_search import rerankers, tables
from sergo_search.errors import ConfigError, RerankerMismatch
from sergo_search.models import Reranker
from sergo_search.rerankers import cohere, tei


def _reranker(**kw) -> Reranker:
    base = {
        "id": "bge",
        "provider_model": "BAAI/bge-reranker-v2-m3",
        "variant": "",
        "api": "tei",
        "endpoint": "http://reranker",
        "batch_size": 2,
    }
    return Reranker(**{**base, **kw})


def _runtime(handler) -> SimpleNamespace:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return SimpleNamespace(http=http, checked_rerankers=set(), resolve_key=None)


def _tei_info(**kw) -> dict:
    return {
        "model_id": "BAAI/bge-reranker-v2-m3",
        "model_type": {"reranker": {"id2label": {"0": "LABEL_0"}}},
        "max_client_batch_size": 32,
        **kw,
    }


def _tei_server(info: dict, calls: list):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/info":
            return httpx.Response(200, json=info)
        body = json.loads(request.content)
        calls.append(body["texts"])
        # Answers in score order, like a real server. The score is the length of the text
        scored = sorted(enumerate(body["texts"]), key=lambda p: -len(p[1]))
        return httpx.Response(200, json=[{"index": i, "score": len(t)} for i, t in scored])

    return handler


def test_tei_scores_follow_input_order_across_batches():
    calls: list = []
    rt = _runtime(_tei_server(_tei_info(), calls))
    texts = ["a", "ccc", "bb", "dddd", "e"]
    scores = asyncio.run(rerankers.score(rt, _reranker(), "q", texts))
    assert scores == [1.0, 3.0, 2.0, 4.0, 1.0]
    assert calls == [["a", "ccc"], ["bb", "dddd"], ["e"]]


def test_failed_batch_cancels_the_rest():
    calls: list = []
    info = _tei_info()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/info":
            return httpx.Response(200, json=info)
        calls.append(json.loads(request.content)["texts"])
        return httpx.Response(413, json={"error": "too large"})

    async def go() -> None:
        rt = _runtime(handler)
        with pytest.raises(httpx.HTTPStatusError):
            await rerankers.score(rt, _reranker(), "q", ["a", "b", "c", "d", "e"])
        # Spins the event loop a few times to see that no remaining batch goes out afterwards
        for _ in range(5):
            await asyncio.sleep(0)

    asyncio.run(go())
    assert calls == [["a", "b"]]


def test_tei_check_runs_once_per_process():
    requests: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        return _tei_server(_tei_info(), [])(request)

    rt = _runtime(handler)
    for _ in range(2):
        asyncio.run(rerankers.score(rt, _reranker(), "q", ["a"]))
    assert requests == ["/info", "/rerank", "/rerank"]


def test_tei_check_rejects_an_embedding_server():
    rt = _runtime(_tei_server(_tei_info(model_type={"embedding": {"pooling": "cls"}}), []))
    with pytest.raises(RerankerMismatch, match="embedding model, not a reranker"):
        asyncio.run(tei.check(rt.http, _reranker()))


def test_tei_check_rejects_another_model():
    rt = _runtime(_tei_server(_tei_info(model_id="other"), []))
    with pytest.raises(RerankerMismatch, match="serves 'other'"):
        asyncio.run(tei.check(rt.http, _reranker()))


def test_tei_check_rejects_batch_size_over_server_cap():
    rt = _runtime(_tei_server(_tei_info(max_client_batch_size=1), []))
    with pytest.raises(ConfigError, match="max_client_batch_size 1"):
        asyncio.run(tei.check(rt.http, _reranker()))


def test_missing_or_repeated_index_is_rejected():
    r = _reranker()
    assert rerankers.ordered(r, 2, [(1, 0.2), (0, 0.9)]) == [0.9, 0.2]
    with pytest.raises(RerankerMismatch, match="some got no score"):
        rerankers.ordered(r, 2, [(1, 0.2)])
    with pytest.raises(RerankerMismatch, match="unexpected result index 1"):
        rerankers.ordered(r, 2, [(1, 0.2), (1, 0.3)])


def test_cohere_request_and_order():
    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.headers.get("authorization"), json.loads(request.content)))
        docs = json.loads(request.content)["documents"]
        results = [{"index": i, "relevance_score": 1 / (i + 1)} for i in reversed(range(len(docs)))]
        return httpx.Response(200, json={"id": "x", "results": results})

    r = _reranker(api="cohere", provider_model="rerank-v3.5", api_key="secret", batch_size=10)
    scores = asyncio.run(rerankers.score(_runtime(handler), r, "q", ["a", "b"]))
    assert scores == [1.0, 0.5]
    # The first request is the check
    assert seen[0][1] == {"model": "rerank-v3.5", "query": "check", "documents": ["check"]}
    assert seen[1] == (
        "Bearer secret",
        {"model": "rerank-v3.5", "query": "q", "documents": ["a", "b"]},
    )


def test_cohere_sends_no_key_when_unset_and_retries_429():
    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        if len(seen) == 1:
            return httpx.Response(429, headers={"retry-after": "0"})
        return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": 0.7}]})

    r = _reranker(api="cohere", provider_model="m")
    assert asyncio.run(cohere.rerank(_runtime(handler).http, r, "q", ["a"])) == [0.7]
    assert seen == [None, None]


def test_cohere_check_reports_an_unknown_model():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "model not found"})

    r = _reranker(api="cohere", provider_model="nope")
    with pytest.raises(RerankerMismatch, match="rejected model 'nope': 404"):
        asyncio.run(cohere.check(_runtime(handler).http, r))


def test_calling_fields_stay_out_of_settings():
    r = _reranker(api_key="secret")
    assert r.settings() == {"model": "BAAI/bge-reranker-v2-m3", "variant": ""}
    assert "secret" not in repr(r)


class _NoDb:
    """Fails if execute is called. Shows that validation ends before anything reaches the DB."""

    async def execute(self, stmt):
        raise AssertionError("reached the database")


def test_add_rejects_null_text_before_the_insert():
    r = _reranker(variant=None, api_key="secret")
    with pytest.raises(ConfigError, match="variant must be a string"):
        asyncio.run(rerankers.add(_NoDb(), r))


def test_add_rejects_an_unknown_api_before_the_insert():
    with pytest.raises(ConfigError, match="unknown reranker api 'nope'; known: tei, cohere"):
        asyncio.run(rerankers.add(_NoDb(), _reranker(api="nope")))


def test_api_lists_agree():
    # The client modules, the CHECK constraint and the type of the field each list the apis
    in_type = get_args(get_type_hints(Reranker)["api"])
    assert set(rerankers.APIS) == set(tables.RERANKER_APIS) == set(in_type)
