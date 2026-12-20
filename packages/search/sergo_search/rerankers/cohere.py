"""Client for the Cohere-compatible `/rerank` API: Cohere, Jina, vLLM and similar servers.

The request is `{"model", "query", "documents"}`, and `results[]` in the response holds `index`
and `relevance_score`. endpoint is everything before `/rerank` (Cohere
`https://api.cohere.com/v2`, vLLM `http://host:8000/v1`).

The path and format of the model list API differ from server to server, so the model is not
checked against a list. The check sends a real request with one document to see that the server
accepts the registered model. Even on a paid API that is once per process. Servers also differ in
how they treat long input: Cohere truncates each document, and some servers reject input over
the limit. A rejection fails that query.
"""

import logging

import httpx

from sergo_search import retry
from sergo_search.errors import RerankerMismatch
from sergo_search.models import Reranker
from sergo_search.rerankers import TIMEOUT, ordered

log = logging.getLogger(__name__)

# Requests to a remote API are independent of each other, so sending concurrently is faster. The
# candidates of one query usually fit in one or two requests, so this does not need to be large
CONCURRENCY = 4

# Status codes a server answers with when it does not know the registered model. The code differs
# from server to server
_UNKNOWN_MODEL_STATUS = {400, 404, 422}


def _headers(r: Reranker) -> dict[str, str]:
    # Some servers (vLLM and others) run without a key, so the key is sent only when set
    return {"Authorization": f"Bearer {r.api_key}"} if r.api_key else {}


async def _post(http: httpx.AsyncClient, r: Reranker, body: dict) -> httpx.Response:
    # Same retry rules as the openai embedder client (sergo_search.retry)
    return await retry.request(
        http, "POST", f"{r.endpoint}/rerank", headers=_headers(r), json=body, timeout=TIMEOUT
    )


async def check(http: httpx.AsyncClient, r: Reranker) -> None:
    """Sends a one-document request to check that the endpoint scores with the registered model."""
    try:
        await rerank(http, r, "check", ["check"])
    except httpx.HTTPStatusError as err:
        if err.response.status_code not in _UNKNOWN_MODEL_STATUS:
            raise
        raise RerankerMismatch(
            f"reranker {r.id}: {r.endpoint} rejected model {r.provider_model!r}: "
            f"{err.response.status_code} {err.response.text[:200]}"
        ) from None
    log.info("reranker %s: %s at %s", r.id, r.provider_model, r.endpoint)


async def rerank(http: httpx.AsyncClient, r: Reranker, query: str, texts: list[str]) -> list[float]:
    resp = await _post(http, r, {"model": r.provider_model, "query": query, "documents": texts})
    results = resp.json().get("results", [])
    return ordered(r, len(texts), ((d["index"], d["relevance_score"]) for d in results))
