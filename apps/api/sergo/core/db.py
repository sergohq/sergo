"""The DB names of the api: one engine, and the tables of three packages in one place.

The api's tables (sergo.tables), the search tables the api queries (sergo_search: `chunks`,
`embedders`, `index_defs`, `unsynced_chunks`) and the processor tables it queries
(sergo_processor: `processors`, `processor_jobs`, `processor_job_parts`) live in separate
MetaData objects, so this module re-exports them together. Use it as
`from .db import documents, chunks, processor_jobs, async_engine`.
Functions of sergo_search take a Runtime instead of an engine. search_runtime() returns one that
wraps the same engine.
"""

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from sergo.core.tables import *
from sergo.core.tables import metadata  # noqa: F401
from sergo_processor.tables import processor_job_parts, processor_jobs, processors  # noqa: F401
from sergo_search import Runtime
from sergo_search.tables import chunks, embedders, index_defs, unsynced_chunks  # noqa: F401

from . import config

_engine: AsyncEngine | None = None
_runtime: Runtime | None = None


def async_engine() -> AsyncEngine:
    """Returns the engine, one per process. The pool limits come from config."""
    global _engine
    if _engine is None:
        _engine = create_async_engine(
            config.DATABASE_URL,
            pool_pre_ping=True,
            pool_size=config.DB_POOL,
            max_overflow=config.DB_POOL_OVERFLOW,
            pool_recycle=1800,
        )
    return _engine


def search_runtime() -> Runtime:
    """Returns the Runtime of the search package: the engine with its HTTP and OpenSearch clients.

    One per process, so connections are reused.
    """
    global _runtime
    if _runtime is None:
        # Embedder and reranker keys are references to a provider, resolved right before a call.
        # Imported here because search_models imports this module
        from ..search.search_models import resolve

        _runtime = Runtime(async_engine(), resolve_key=resolve)
    return _runtime


async def dispose() -> None:
    global _engine, _runtime
    if _runtime is not None:
        await _runtime.close()
        _runtime = None
    if _engine is not None:
        await _engine.dispose()
        _engine = None
