"""Runtime: the DB engine, HTTP client and OpenSearch client that one process shares.

A new client per query means a new TCP and TLS connection every time. That mixes connection cost
into the latency, and in a service it exhausts the connection pool. So library functions take a
Runtime, not an engine, and borrow the clients from it. A FastAPI host creates one in its
lifespan, and the CLI creates one per command.

Clients are created on first use, so an install that does not use OpenSearch does not need
opensearch-py. The OpenSearch address is read from the environment, and the host application
can change it with use_opensearch.

The api_key of an embedder or reranker row may hold a reference (the name of an entry in a
secret store, say) in place of the key. The host application plugs in resolve_key to resolve it.
Without one the value is used as it is. A resolved key only ever lives in the copy made for one
call (with_key).
"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any, Protocol, TypeVar

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from sergo_search.tables import check_identifier

# Takes the api_key value and returns the key to send, or None for a server without a key
KeyResolver = Callable[[str], Awaitable[str | None]]


class _Keyed(Protocol):
    api_key: str | None


Row = TypeVar("Row", bound=_Keyed)


class Runtime:
    """The clients one process shares, and what it has already verified.

    The module docstring says how to create one and why.
    """

    def __init__(self, db: AsyncEngine, *, resolve_key: KeyResolver | None = None) -> None:
        self.db = db
        self.resolve_key = resolve_key
        self._http: Any = None
        self._opensearch: Any = None
        # OpenSearch address and basic auth set by the host application. None: the address
        # from the environment
        self._opensearch_target: tuple[str, tuple[str, str] | None] | None = None
        self._db_name: str | None = None
        # What this process has already verified: the query-time embedder and reranker checks,
        # and the OpenSearch search pipelines
        self.checked_embedders: set[tuple] = set()
        self.checked_rerankers: set[tuple] = set()
        self.search_pipelines: set[str] = set()

    @classmethod
    @asynccontextmanager
    async def open(
        cls, dsn: str, *, resolve_key: KeyResolver | None = None, **engine_kw: Any
    ) -> AsyncGenerator["Runtime"]:
        """Creates a Runtime together with its engine, and closes both on exit.

        A caller that has its own engine uses Runtime(db) and calls close() when done. Bind
        values are kept out of SQL error messages, because a failed write to an embedders or
        rerankers row would print the api_key. A caller that creates its own engine should pass
        hide_parameters=True too.
        """
        db = create_async_engine(dsn, **{"hide_parameters": True, **engine_kw})
        rt = cls(db, resolve_key=resolve_key)
        try:
            yield rt
        finally:
            await rt.close()
            await db.dispose()

    @property
    def http(self):
        """The HTTP client for embedders and rerankers.

        Timeouts are set per request, because a batch of documents and a single query need
        different limits.
        """
        if self._http is None:
            import httpx

            self._http = httpx.AsyncClient()
        return self._http

    @property
    def opensearch(self):
        """The OpenSearch client, for the address set with use_opensearch or the environment."""
        if self._opensearch is None:
            from sergo_search.backends.opensearch.client import connect

            self._opensearch = connect(*self._opensearch_target or ())
        return self._opensearch

    async def use_opensearch(
        self, address: str | None, http_auth: tuple[str, str] | None = None
    ) -> None:
        """Sets the OpenSearch address, overriding the environment. None goes back to it.

        This is for a host application that lets the address be changed in its settings. The
        open client is closed and the next use creates one for the new address. Search pipelines
        live in the cluster, so the set of verified ones is cleared as well. A rebuild or sync
        in progress fails on the closed client, so the caller must not call this during one.
        """
        if self._opensearch is not None:
            await self._opensearch.close()
            self._opensearch = None
        self._opensearch_target = (address, http_auth) if address else None
        self.search_pipelines.clear()

    async def db_name(self) -> str:
        """Returns the name of the connected database. It never changes, so it is read once.

        The OpenSearch backend puts it into remote index names (backends/opensearch/names.py).
        It is therefore checked against the identifier rule here, and the code that uses it does
        not check again. The server is asked, and the DSN is not trusted, because the two can
        differ, as with a PgBouncer alias. Processes on the same database would then use
        different remote names.
        """
        if self._db_name is None:
            async with self.db.connect() as conn:
                name = await conn.scalar(text("SELECT current_database()"))
            check_identifier(name, "database")
            self._db_name = name
        return self._db_name

    async def close(self) -> None:
        """Closes the clients that were opened. The engine belongs to whoever created it."""
        if self._http is not None:
            await self._http.aclose()
            self._http = None
        if self._opensearch is not None:
            await self._opensearch.close()
            self._opensearch = None


async def with_key(rt: Runtime, row: Row) -> Row:
    """Returns a copy of the row with its api_key resolved.

    Make it right before calling the server and use it for that call only. The object read from
    the row keeps the reference, so the key never stays in an IndexDef or in the check caches.
    Resolving on every call means a key the host application rotates is used from the next call.
    """
    if rt.resolve_key is None or row.api_key is None:
        return row
    return replace(row, api_key=await rt.resolve_key(row.api_key))
