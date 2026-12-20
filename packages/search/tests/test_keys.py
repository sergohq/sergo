"""Checks that an api_key reference is resolved right before each call.

Covers the Runtime.resolve_key hook and servers without a key. The servers are faked with
httpx.MockTransport, which collects the Authorization headers that were sent.
"""

import asyncio
from types import SimpleNamespace

import httpx

from sergo_search import embedders, rerankers
from sergo_search.models import Embedder, Reranker


def _embedder(**kw) -> Embedder:
    base = {
        "id": "oai",
        "provider_model": "text-embedding-3-small",
        "variant": "",
        "kind": "dense",
        "dim": 2,
        "passage_prefix": "",
        "query_prefix": "",
        "api": "openai",
        "endpoint": "http://oai/v1",
        "batch_size": 8,
        "api_key": "provider:oai",
    }
    return Embedder(**{**base, **kw})


def _reranker(**kw) -> Reranker:
    base = {
        "id": "rr",
        "provider_model": "rerank-v3.5",
        "variant": "",
        "api": "cohere",
        "endpoint": "http://cohere/v2",
        "batch_size": 4,
        "api_key": "provider:cohere",
    }
    return Reranker(**{**base, **kw})


def _server(seen: list) -> httpx.MockTransport:
    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.headers.get("authorization"))
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "text-embedding-3-small"}]})
        if req.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.6, 0.8]}]})
        return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": 0.5}]})

    return httpx.MockTransport(handler)


def _runtime(seen: list, resolve_key=None) -> SimpleNamespace:
    return SimpleNamespace(
        http=httpx.AsyncClient(transport=_server(seen)),
        checked_embedders=set(),
        checked_rerankers=set(),
        resolve_key=resolve_key,
    )


async def _secret(ref: str) -> str:
    return {"provider:oai": "sk-oai", "provider:cohere": "co-key"}[ref]


def test_reference_is_resolved_for_each_call_and_not_kept():
    seen = []
    rt = _runtime(seen, _secret)
    e, r = _embedder(), _reranker()
    assert asyncio.run(embedders.embed_query(rt, e, "q")) == [0.6, 0.8]
    assert asyncio.run(rerankers.score(rt, r, "q", ["t"])) == [0.5]
    # /models check, /embeddings, /rerank check, /rerank
    assert seen == ["Bearer sk-oai", "Bearer sk-oai", "Bearer co-key", "Bearer co-key"]
    # The objects read from the rows still hold only the reference
    assert (e.api_key, r.api_key) == ("provider:oai", "provider:cohere")


def test_without_a_resolver_the_value_is_sent_as_is():
    seen = []
    rt = _runtime(seen)
    asyncio.run(embedders.embed_query(rt, _embedder(api_key="sk-plain"), "q"))
    assert seen == ["Bearer sk-plain", "Bearer sk-plain"]


def test_a_server_without_a_key_gets_no_authorization():
    # An OpenAI-compatible server run without a key (vLLM and others). The same holds when the
    # hook returns None
    seen = []

    async def none(ref: str) -> None:
        return None

    asyncio.run(embedders.embed_query(_runtime(seen), _embedder(api_key=None), "q"))
    asyncio.run(embedders.embed_query(_runtime(seen, none), _embedder(), "q"))
    assert seen == [None, None, None, None]
