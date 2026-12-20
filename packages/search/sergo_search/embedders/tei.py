"""Client for Hugging Face TEI: `/embed` for embeddings and `/info` for the model check.

`/embed` is used in place of `/v1/embeddings` because it takes `truncate` on each request, so a
long chunk is never rejected because of a server setting. The response carries no model name, so
the model is checked once through `/info`.
"""

import logging

import httpx

from sergo_search.embedders import BATCH_TIMEOUT, QUERY_TIMEOUT, check_dims
from sergo_search.errors import ConfigError, EmbedderMismatch
from sergo_search.models import Embedder

log = logging.getLogger(__name__)

# One request at a time. Query embedding uses the same server, and TEI is FIFO, so a query waits
# for only the one request in flight. The worst wait is the time one request of batch_size takes.
# On CPU, sending concurrently does not raise throughput. It only moves the queue to the server
CONCURRENCY = 1


async def check(http: httpx.AsyncClient, e: Embedder) -> None:
    """Checks the registered model against the server's model_id.

    Also compares batch_size with the server's cap. Over the cap the first batch fails with 413,
    and it is better to say what is wrong before that. dtype is only logged, as a hint for
    choosing variant.
    """
    r = await http.get(f"{e.endpoint}/info", timeout=QUERY_TIMEOUT)
    r.raise_for_status()
    info = r.json()
    served = info.get("model_id")
    if served != e.provider_model:
        raise EmbedderMismatch(
            f"embedder {e.id}: endpoint serves {served!r}, registered {e.provider_model!r}"
        )
    cap = info.get("max_client_batch_size")
    if cap is not None and e.batch_size > cap:
        raise ConfigError(
            f"embedder {e.id}: batch_size {e.batch_size} exceeds server max_client_batch_size {cap}"
        )
    log.info("embedder %s: %s (%s) at %s", e.id, served, info.get("model_dtype"), e.endpoint)


async def _embed(
    http: httpx.AsyncClient, e: Embedder, texts: list[str], prefix: str, timeout: httpx.Timeout
) -> list[list[float]]:
    # The server normalizes, which makes cosine and inner product rank the same
    r = await http.post(
        f"{e.endpoint}/embed",
        json={"inputs": [prefix + t for t in texts], "truncate": True, "normalize": True},
        timeout=timeout,
    )
    r.raise_for_status()
    vectors = r.json()
    check_dims(e, vectors)
    return vectors


async def embed_passages(
    http: httpx.AsyncClient, e: Embedder, texts: list[str]
) -> list[list[float]]:
    return await _embed(http, e, texts, e.passage_prefix, BATCH_TIMEOUT)


async def embed_query(http: httpx.AsyncClient, e: Embedder, texts: list[str]) -> list[list[float]]:
    return await _embed(http, e, texts, e.query_prefix, QUERY_TIMEOUT)
