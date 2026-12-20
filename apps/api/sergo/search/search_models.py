"""Links search models (embedders and rerankers) to providers: resolving key references, keeping
endpoints in step, and counting uses.

`embedders` and `rerankers` of sergo_search are the source of truth, and the api stores
`provider:<id>` in their `api_key` instead of a key. The reference is the link, so there is no
join table. That is why this module does the work of keeping things consistent when a provider
is deleted or its endpoint changes.
"""

import re

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor import sealed
from sergo_search.errors import ConfigError
from sergo_search.tables import embedders, index_defs, rerankers

from ..core.db import async_engine, model_providers
from ..processing import ai_models

PREFIX = "provider:"
CHECK_TIMEOUT = 15


def ref(provider_id: str) -> str:
    return f"{PREFIX}{provider_id}"


async def resolve(value: str) -> str | None:
    """Returns the provider's key, unsealed. This is the hook sergo_search calls right before a
    model call (Runtime.resolve_key).

    A plaintext key is refused, so that no key sits in the DB in plaintext. The key is read on
    every call, so a changed key is used from the next call on.
    """
    if not value.startswith(PREFIX):
        raise ConfigError(
            "A search model's key must point at a provider — add it in Admin › Models")
    provider_id = value.removeprefix(PREFIX)
    async with async_engine().connect() as conn:
        row = (await conn.execute(select(model_providers.c.api_key)
                                  .where(model_providers.c.id == provider_id))).first()
    if row is None:
        raise ConfigError(f"Provider {provider_id} is gone — the search model can't be called")
    if row.api_key is None:
        return None
    try:
        return sealed.unseal(row.api_key)
    except sealed.NoMasterKey:
        raise ConfigError(
            f"Provider {provider_id}'s key can't be read any more — enter it again") from None


async def users(conn: AsyncConnection, provider_id: str) -> dict[str, int]:
    """Counts the embedders and rerankers that use the provider."""
    out = {}
    for use, table in (("embedding", embedders), ("rerank", rerankers)):
        out[use] = await conn.scalar(select(func.count()).select_from(table)
                                     .where(table.c.api_key == ref(provider_id)))
    return out


async def follow_endpoint(conn: AsyncConnection, provider_id: str, kind: str,
                          endpoint: str | None) -> None:
    """Updates the endpoint of the rows that use a provider whose endpoint changed.

    It runs in the caller's transaction. The endpoint is not part of the fingerprint, so nothing
    is reindexed.
    """
    for table, used in ((embedders, ai_models.KINDS[kind].embedder),
                        (rerankers, ai_models.KINDS[kind].reranker)):
        if used:
            await conn.execute(update(table).where(table.c.api_key == ref(provider_id))
                               .values(endpoint=ai_models.search_endpoint(kind, endpoint)))


async def index_users(conn: AsyncConnection) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Returns, for each embedder and each reranker, the index definitions that use it.

    A reranker is referenced only by name in query_defaults, without an FK.
    """
    by_embedder: dict[str, list[str]] = {}
    by_reranker: dict[str, list[str]] = {}
    rows = await conn.execute(select(index_defs.c.id, index_defs.c.dense_embedder_id,
                                     index_defs.c.sparse_embedder_id, index_defs.c.query_defaults))
    for name, dense, sparse, q in rows:
        for e in {dense, sparse} - {None}:
            by_embedder.setdefault(e, []).append(name)
        reranker = ((q or {}).get("rerank") or {}).get("reranker")
        if reranker:
            by_reranker.setdefault(reranker, []).append(name)
    return by_embedder, by_reranker


async def tei_info(endpoint: str) -> dict:
    """Asks a TEI server what it serves.

    This is both the check when a provider is saved and where the model name comes from.
    """
    url = f"{endpoint.rstrip('/')}/info"
    try:
        async with httpx.AsyncClient(timeout=CHECK_TIMEOUT) as client:
            res = await client.get(url)
            res.raise_for_status()
            info = res.json()
    except httpx.HTTPError as exc:
        raise ConfigError(f"Couldn't reach {url} — {exc.__class__.__name__}") from None
    except ValueError:
        raise ConfigError(f"{url} didn't answer like a TEI server") from None
    if not isinstance(info, dict) or "model_id" not in info:
        raise ConfigError(f"{url} didn't answer like a TEI server")
    return info


def tei_serves(info: dict) -> str | None:
    """Returns "embedding" or "rerank" from a TEI model_type, or None when it is neither."""
    kinds = info.get("model_type") or {}
    if "embedding" in kinds:
        return "embedding"
    if "reranker" in kinds:
        return "rerank"
    return None


# Prefixes of known models: the strings they were trained to see before a query and a passage.
# Empty for unknown models
_PREFIXES = (
    (re.compile(r"(^|/)(multilingual-)?e5-", re.IGNORECASE), "query: ", "passage: "),
)


def known_prefixes(model: str) -> tuple[str, str]:
    for pattern, query, passage in _PREFIXES:
        if pattern.search(model):
            return query, passage
    return "", ""


def suggest_id(model: str) -> str:
    """Suggests an id from the last segment of a model name.

    It follows the id rule of sergo_search: starts with a lowercase letter, then lowercase
    letters, digits and _, at most 32 characters.
    """
    tail = model.rsplit("/", 1)[-1].lower()
    base = re.sub(r"[^a-z0-9]+", "_", tail).strip("_")
    if not base or not base[0].isalpha():
        base = f"m_{base}".rstrip("_")
    return base[:32].rstrip("_")
