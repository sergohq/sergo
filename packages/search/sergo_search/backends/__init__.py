"""Backend adapters. Each backend is one package, and two of its modules share the contract.

    config.py    config models IndexConfig and QueryDefaults. No client dependency, so an
                 install without opensearch-py can still create definitions
    adapter.py   the functions of Backend below

indexes decides whether to rebuild and whether to record the fingerprint, so an adapter does not
need to know why it was called. Fusing the signals is the adapter's job, because each engine
fuses in a different place: OpenSearch has native fusion and Postgres has none. Adapters do not
compute dense vectors. indexes.rebuild fills the dense store first, and the adapter only reads
it or builds an index on top of it.

The common layer passes no names. It passes the definition and its current config, and the
adapter decides what answers queries. OpenSearch swaps the generation behind an alias that is
fixed per definition. Postgres keeps no copy and answers straight from the store of the current
config.
"""

import importlib
from types import ModuleType
from typing import Protocol, cast

from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search.errors import ConfigError
from sergo_search.models import Hit, IndexDef, Query
from sergo_search.runtime import Runtime

BACKENDS = ("opensearch", "postgres")


class Backend(Protocol):
    async def prepare(self, rt: Runtime, d: IndexDef, *, force: bool) -> None:
        """Does the slow preparation outside the definition lock.

        Commits per batch, so an interrupted run can resume. Left empty when there is nothing
        to do.
        """

    async def rebuild(
        self, rt: Runtime, conn: AsyncConnection, d: IndexDef, *, force: bool
    ) -> None:
        """Applies the current config of d and the current chunks.

        When it returns, queries must answer with the current config. Called inside the
        definition lock. The adapter decides how to apply the config (a full load, or a copy
        with only the settings changed). force means build from scratch with no shortcuts. It
        is for when adapter code changed the shape of the index but the fingerprint did not
        change.
        """

    async def sync(
        self, rt: Runtime, conn: AsyncConnection, d: IndexDef, chunk_ids: list[str]
    ) -> None:
        """Brings only the given chunks up to date in the index that answers queries now.

        An id that is not in chunks means the chunk is to be deleted.
        """

    async def drop_stale(
        self, rt: Runtime, conn: AsyncConnection, d: IndexDef, defs: list[IndexDef]
    ) -> None:
        """Drops the physical indexes of d that do not answer queries now.

        If d is not in defs (the remaining definitions), the definition was dropped, so
        everything of d is dropped. Stores that no definition in defs uses are dropped too.
        Called inside the definition lock.
        """

    async def search(self, rt: Runtime, d: IndexDef, q: Query) -> list[Hit]:
        """Returns the ranking that fuses the active signals.

        The adapter decides the number of results from the fetch of each signal. Reranking and
        cutting to top_k happen afterwards in retrieval.
        """


def module(backend: str) -> Backend:
    """Returns the adapter module of the backend, which has the functions of Backend."""
    _check_known(backend)
    return cast(Backend, importlib.import_module(f"sergo_search.backends.{backend}.adapter"))


def config(backend: str) -> ModuleType:
    """Returns the config module of the backend, which has IndexConfig and QueryDefaults.

    It imports without the client library.
    """
    _check_known(backend)
    return importlib.import_module(f"sergo_search.backends.{backend}.config")


def _check_known(backend: str) -> None:
    if backend not in BACKENDS:
        raise ConfigError(f"unknown backend {backend!r}; known: {', '.join(BACKENDS)}")
