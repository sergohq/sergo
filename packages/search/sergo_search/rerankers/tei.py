"""Client for Hugging Face TEI: `/rerank` for scores and `/info` for the model check.

TEI opens `/rerank` when it serves a cross-encoder (sequence classification) model. Input over
the model limit is cut with `truncate` on each request. The limit applies to the query and the
document together, so the tail of a long chunk may not count toward the score.
"""

import logging

import httpx

from sergo_search.errors import ConfigError, RerankerMismatch
from sergo_search.models import Reranker
from sergo_search.rerankers import TIMEOUT, ordered

log = logging.getLogger(__name__)

# One request at a time, for the same reason as in the TEI embedder client. On CPU, sending
# concurrently does not raise throughput. It only moves the queue to the server
CONCURRENCY = 1


async def check(http: httpx.AsyncClient, r: Reranker) -> None:
    """Checks the server's model_id, that it serves a reranker, and batch_size against the row.

    A server of an embedding model has no `/rerank`, so every query would fail. The check reports
    that up front.
    """
    resp = await http.get(f"{r.endpoint}/info", timeout=TIMEOUT)
    resp.raise_for_status()
    info = resp.json()
    served = info.get("model_id")
    if served != r.provider_model:
        raise RerankerMismatch(
            f"reranker {r.id}: endpoint serves {served!r}, registered {r.provider_model!r}"
        )
    # model_type has the kind as its key, as in {"reranker": {...}} or {"embedding": {...}}
    kind = next(iter(info.get("model_type") or {}), None)
    if kind != "reranker":
        raise RerankerMismatch(f"reranker {r.id}: endpoint serves a {kind} model, not a reranker")
    cap = info.get("max_client_batch_size")
    if cap is not None and r.batch_size > cap:
        raise ConfigError(
            f"reranker {r.id}: batch_size {r.batch_size} exceeds server max_client_batch_size {cap}"
        )
    log.info(
        "reranker %s: %s (%s, max_input_length %s) at %s",
        r.id,
        served,
        info.get("model_dtype"),
        info.get("max_input_length"),
        r.endpoint,
    )


async def rerank(http: httpx.AsyncClient, r: Reranker, query: str, texts: list[str]) -> list[float]:
    # With raw_scores off, the server applies a sigmoid to the logit and returns 0..1. The
    # ranking is the same
    resp = await http.post(
        f"{r.endpoint}/rerank",
        json={"query": query, "texts": texts, "truncate": True, "raw_scores": False},
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    return ordered(r, len(texts), ((d["index"], d["score"]) for d in resp.json()))
