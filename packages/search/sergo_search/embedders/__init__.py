"""Calls embedders: picks the client module, checks it against the server and embeds queries.

Each api of an embedder row (models.Embedder) has one client module, which provides these names.

    CONCURRENCY                                number of requests sent at once
    async check(http, e)                       checks that the server serves the registered model
    async embed_passages(http, e, texts)       for documents to index. Adds passage_prefix
    async embed_query(http, e, texts)          for queries. Adds query_prefix

Choosing which chunks to embed and writing the results belong to the dense store (dense_store).
This package only knows how to call an embedder.
"""

import importlib
from dataclasses import asdict
from typing import Protocol, cast

import httpx
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search.errors import AlreadyExists, ConfigError, EmbedderMismatch
from sergo_search.models import Embedder
from sergo_search.pgsql import insert_unless_exists
from sergo_search.runtime import Runtime, with_key
from sergo_search.tables import check_identifier, embedders

# The client module for each api value of a row. A new api goes here, in tables.EMBEDDER_APIS
# and in the type of models.Embedder.api (tests/test_embedders.py checks that the three agree)
APIS = {"tei": "sergo_search.embedders.tei", "openai": "sergo_search.embedders.openai"}

# Long, because one batch of documents can take tens of seconds to embed on CPU
BATCH_TIMEOUT = httpx.Timeout(600, connect=10)
# One query takes a few seconds at most. When a gateway held a request without answering, the
# batch timeout let a single query take 10 minutes. So it is cut short and left to the client's
# retry
QUERY_TIMEOUT = httpx.Timeout(30, connect=10)


class Client(Protocol):
    """What a client module provides (see the module docstring)."""

    CONCURRENCY: int

    async def check(self, http: httpx.AsyncClient, e: Embedder) -> None: ...

    async def embed_passages(
        self, http: httpx.AsyncClient, e: Embedder, texts: list[str]
    ) -> list[list[float]]: ...

    async def embed_query(
        self, http: httpx.AsyncClient, e: Embedder, texts: list[str]
    ) -> list[list[float]]: ...


def _check_api(api: str) -> None:
    if api not in APIS:
        raise ConfigError(f"unknown embedder api {api!r}; known: {', '.join(APIS)}")


def module(api: str) -> Client:
    """Returns the client module for an api value. Raises ConfigError for an unknown one."""
    _check_api(api)
    return cast(Client, importlib.import_module(APIS[api]))


def check_dims(e: Embedder, vectors: list[list[float]]) -> None:
    """Raises EmbedderMismatch when the server's vectors do not have the registered dimension."""
    if vectors and e.dim is not None and len(vectors[0]) != e.dim:
        raise EmbedderMismatch(f"embedder {e.id}: got {len(vectors[0])} dims, registered {e.dim}")


async def checked(rt: Runtime, e: Embedder, *, cached: bool = True) -> Client:
    """Returns the client module after checking it against the server.

    Queries check once per process (cached), because a check on every query would double the
    latency. A fill of vectors checks on every call: if the server's model changes under a
    long-lived process, wrong vectors pile up in the same table, and unlike with queries that is
    hard to notice later. The check is one request per fill, so it costs little.
    """
    mod = module(e.api)
    key = (e.api, e.endpoint, e.provider_model, e.batch_size)
    if not cached or key not in rt.checked_embedders:
        await mod.check(rt.http, await with_key(rt, e))
        rt.checked_embedders.add(key)
    return mod


async def embed_query(rt: Runtime, e: Embedder, query: str) -> list[float]:
    """Embeds one query and returns the vector to search with."""
    mod = await checked(rt, e)
    return (await mod.embed_query(rt.http, await with_key(rt, e), [query]))[0]


async def add(conn: AsyncConnection, e: Embedder) -> None:
    """Inserts an embedder row.

    Raises AlreadyExists if the id exists. Changing what goes into the fingerprint changes the
    vectors, so a row is never overwritten. To change only how the server is called (endpoint,
    api_key, batch_size), edit the row directly.
    """
    check_identifier(e.id, "embedder id")
    # Rejected here, ahead of a NOT NULL violation: the exception of a failed INSERT carries
    # api_key among its bind values
    for name in ("provider_model", "variant", "passage_prefix", "query_prefix", "api", "endpoint"):
        if not isinstance(getattr(e, name), str):
            raise ConfigError(f"embedder {e.id}: {name} must be a string")
    _check_api(e.api)
    # Rejected ahead of the CHECK in the database, to give a readable message and not a
    # constraint name
    if e.kind not in ("dense", "sparse"):
        raise ConfigError(f"embedder {e.id}: kind must be dense or sparse, got {e.kind!r}")
    if e.kind == "dense" and (e.dim is None or e.dim <= 0):
        raise ConfigError(f"embedder {e.id}: a dense embedder needs a positive dim")
    if e.batch_size < 1:
        raise ConfigError(f"embedder {e.id}: batch_size must be at least 1")
    if not await insert_unless_exists(conn, embedders, asdict(e)):
        raise AlreadyExists(f"embedder {e.id} already exists")
