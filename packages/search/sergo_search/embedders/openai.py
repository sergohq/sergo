"""Client for the OpenAI-compatible `/embeddings` API: OpenAI, Azure OpenAI and gateways.

`model` is the name sent in the request, as is. A gateway can answer with the upstream name in
the response's model (`azure/openai/text-embedding-3-large` comes back as
`text-embedding-3-large`), so the check compares against the `/models` list and not the response.

Unlike TEI, the API does not truncate input over the length limit. It rejects the whole batch
with 400, so input is truncated by token count before sending. Requests to a remote API are
independent of each other, so sending several at once is what makes it fast.
"""

import logging
from functools import cache

import httpx
import tiktoken

from sergo_search import retry
from sergo_search.embedders import BATCH_TIMEOUT, QUERY_TIMEOUT, check_dims
from sergo_search.errors import EmbedderMismatch
from sergo_search.models import Embedder

log = logging.getLogger(__name__)

# Measured against a gateway: no 429 up to 16. If a 429 does come, the retry (sergo_search.retry)
# handles it
CONCURRENCY = 16

# The input limit and tokenizer of text-embedding-3 and ada-002. Changing the truncation rule
# changes the vectors of long chunks
MAX_TOKENS = 8191
_ENCODING = "cl100k_base"


@cache
def _encoder() -> tiktoken.Encoding:
    return tiktoken.get_encoding(_ENCODING)


def _truncate(text: str) -> str:
    # encode raises ValueError when the text contains a special-token string such as
    # "<|endoftext|>". Document content is counted as ordinary text. Without special tokens the
    # two functions give the same result
    tokens = _encoder().encode_ordinary(text)
    if len(tokens) <= MAX_TOKENS:
        return text
    return _encoder().decode(tokens[:MAX_TOKENS])


def _headers(e: Embedder) -> dict[str, str]:
    # Some OpenAI-compatible servers (vLLM and others) run without a key. A server that needs
    # one answers 401
    return {"Authorization": f"Bearer {e.api_key}"} if e.api_key else {}


async def _send(
    http: httpx.AsyncClient,
    e: Embedder,
    method: str,
    path: str,
    timeout: httpx.Timeout,
    **kw,
) -> httpx.Response:
    # The retry rules are in sergo_search.retry
    return await retry.request(
        http, method, f"{e.endpoint}{path}", headers=_headers(e), timeout=timeout, **kw
    )


async def check(http: httpx.AsyncClient, e: Embedder) -> None:
    """Checks that the registered model is in the `/models` list of the endpoint."""
    r = await _send(http, e, "GET", "/models", QUERY_TIMEOUT)
    served = {m["id"] for m in r.json().get("data", [])}
    if e.provider_model not in served:
        raise EmbedderMismatch(
            f"embedder {e.id}: {e.provider_model!r} is not served at {e.endpoint}"
        )
    log.info("embedder %s: %s at %s", e.id, e.provider_model, e.endpoint)


async def _embed(
    http: httpx.AsyncClient, e: Embedder, texts: list[str], prefix: str, timeout: httpx.Timeout
) -> list[list[float]]:
    r = await _send(
        http,
        e,
        "POST",
        "/embeddings",
        timeout,
        json={"model": e.provider_model, "input": [_truncate(prefix + t) for t in texts]},
    )
    # The response order is not guaranteed, so sort by index. The vectors already come at unit
    # length
    data = sorted(r.json()["data"], key=lambda d: d["index"])
    vectors = [d["embedding"] for d in data]
    if len(vectors) != len(texts):
        raise EmbedderMismatch(f"embedder {e.id}: sent {len(texts)} inputs, got {len(vectors)}")
    check_dims(e, vectors)
    return vectors


async def embed_passages(
    http: httpx.AsyncClient, e: Embedder, texts: list[str]
) -> list[list[float]]:
    return await _embed(http, e, texts, e.passage_prefix, BATCH_TIMEOUT)


async def embed_query(http: httpx.AsyncClient, e: Embedder, texts: list[str]) -> list[list[float]]:
    return await _embed(http, e, texts, e.query_prefix, QUERY_TIMEOUT)
