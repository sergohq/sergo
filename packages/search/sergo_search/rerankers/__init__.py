"""Calls rerankers: picks the client module, checks it against the server and scores candidates.

Each api of a reranker row (models.Reranker) has one client module, which provides these names.

    CONCURRENCY                              number of requests sent at once
    async check(http, r)                     checks that the server serves the registered model
    async rerank(http, r, query, texts)      scores in the same order as texts

Choosing which candidates to score and reordering them belong to retrieval. This package only
knows how to call a reranker.
"""

import asyncio
import importlib
from collections.abc import Iterable
from dataclasses import asdict
from itertools import batched
from typing import Protocol, cast

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search.errors import AlreadyExists, ConfigError, NotFound, RerankerMismatch
from sergo_search.models import RERANKER_COLUMNS, Reranker
from sergo_search.pgsql import insert_unless_exists
from sergo_search.runtime import Runtime, with_key
from sergo_search.tables import check_identifier, rerankers

# The client module for each api value of a row. A new api goes here, in tables.RERANKER_APIS
# and in the type of models.Reranker.api (tests/test_rerankers.py checks that the three agree)
APIS = {"tei": "sergo_search.rerankers.tei", "cohere": "sergo_search.rerankers.cohere"}

# One request scores the candidates of one query. A cross-encoder on CPU took close to 28 seconds
# for a request of 30 candidates, so this is longer than the query embedding timeout (30 seconds)
TIMEOUT = httpx.Timeout(60, connect=10)


class Client(Protocol):
    """What a client module provides (see the module docstring)."""

    CONCURRENCY: int

    async def check(self, http: httpx.AsyncClient, r: Reranker) -> None: ...

    async def rerank(
        self, http: httpx.AsyncClient, r: Reranker, query: str, texts: list[str]
    ) -> list[float]: ...


def _check_api(api: str) -> None:
    if api not in APIS:
        raise ConfigError(f"unknown reranker api {api!r}; known: {', '.join(APIS)}")


def module(api: str) -> Client:
    """Returns the client module for an api value. Raises ConfigError for an unknown one."""
    _check_api(api)
    return cast(Client, importlib.import_module(APIS[api]))


def ordered(r: Reranker, n: int, scored: Iterable[tuple[int, float]]) -> list[float]:
    """Turns (input index, score) pairs into a list of scores in input order.

    Both APIs answer in score order. With a missing or repeated index there is no telling which
    candidate a score belongs to, so this raises.
    """
    scores: list[float | None] = [None] * n
    for i, score in scored:
        if not 0 <= i < n or scores[i] is not None:
            raise RerankerMismatch(f"reranker {r.id}: unexpected result index {i} for {n} inputs")
        scores[i] = float(score)
    if any(s is None for s in scores):
        raise RerankerMismatch(f"reranker {r.id}: sent {n} inputs, some got no score")
    return cast(list[float], scores)


async def checked(rt: Runtime, r: Reranker) -> Client:
    """Returns the client module after checking it against the server.

    Checks once per process, because a check on every query would add latency. Scores are not
    stored, so a model change on the server does not pile up wrong values.
    """
    mod = module(r.api)
    key = (r.api, r.endpoint, r.provider_model, r.batch_size)
    if key not in rt.checked_rerankers:
        await mod.check(rt.http, await with_key(rt, r))
        rt.checked_rerankers.add(key)
    return mod


async def score(rt: Runtime, r: Reranker, query: str, texts: list[str]) -> list[float]:
    """Returns the score of each text against the query, in the order of texts.

    Sends batch_size texts per request. Both apis score each query and document pair on its own,
    so scores from different batches are comparable. When one batch fails, the remaining batches
    are cancelled. Otherwise the requests of a failed query keep going out in the background, and
    on a CPU server the next query queues up behind them.
    """
    if not texts:
        return []
    mod = await checked(rt, r)
    keyed = await with_key(rt, r)
    limit = asyncio.Semaphore(mod.CONCURRENCY)
    failed = False

    async def one(batch: tuple[str, ...]) -> list[float]:
        nonlocal failed
        async with limit:
            # When a failed batch releases the semaphore, a waiting batch wakes before the
            # cancellation reaches it, so check once more right before sending. The empty list
            # returned here is never used, because gather raises the failure
            if failed:
                return []
            try:
                return await mod.rerank(rt.http, keyed, query, list(batch))
            except BaseException:
                failed = True
                raise

    # TaskGroup wraps exceptions in an ExceptionGroup, which hides types such as RerankerMismatch.
    # So gather is used, and the batches in flight (up to 4 for cohere) are cancelled by hand
    tasks = [asyncio.ensure_future(one(b)) for b in batched(texts, r.batch_size)]
    try:
        parts = await asyncio.gather(*tasks)
    except BaseException:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    return [s for part in parts for s in part]


async def add(conn: AsyncConnection, r: Reranker) -> None:
    """Inserts a reranker row.

    Raises AlreadyExists if the id exists. Overwriting model or variant would silently change the
    scores of the definitions that use the reranker, so a row is never overwritten. To change
    only how the server is called (endpoint, api_key, batch_size), edit the row directly.
    """
    check_identifier(r.id, "reranker id")
    # Rejected here, ahead of a NOT NULL violation: the exception of a failed INSERT carries
    # api_key among its bind values
    for name in ("provider_model", "variant", "api", "endpoint"):
        if not isinstance(getattr(r, name), str):
            raise ConfigError(f"reranker {r.id}: {name} must be a string")
    _check_api(r.api)
    if r.batch_size < 1:
        raise ConfigError(f"reranker {r.id}: batch_size must be at least 1")
    if not await insert_unless_exists(conn, rerankers, asdict(r)):
        raise AlreadyExists(f"reranker {r.id} already exists")


async def load(conn: AsyncConnection, reranker_id: str) -> Reranker:
    """Reads one reranker row. Raises NotFound when no row has that id."""
    stmt = select(*(rerankers.c[c] for c in RERANKER_COLUMNS)).where(rerankers.c.id == reranker_id)
    row = (await conn.execute(stmt)).mappings().first()
    if row is None:
        raise NotFound(f"no reranker named {reranker_id}")
    return Reranker(**row)
