"""The api's side of the search index: choosing a definition, building, the sync loop, df stats.

sergo_search owns the index and how it works. The api does five things: decides which definition
search uses (the admin's choice, then SERGO_SEARCH_INDEX, then the only definition), builds a new
definition in the background, runs sync periodically to carry chunk changes to the vectors and
the index, updates the `folder_id` of chunks (the search scope filter) when a document moves, and
recounts now and then the df statistics that sync does not maintain.
sync runs inside the api process so that no extra worker image is needed. It is idempotent, so
several api processes waste some work but cannot produce a wrong result.
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search import IndexDef, dense_store, sync
from sergo_search import indexes as search_indexes
from sergo_search.backends.postgres import df_stats

from ..core import config
from ..core.db import async_engine, search_runtime, settings
from ..core.errors import ApiError

log = logging.getLogger(__name__)


async def follow_names(conn: AsyncConnection, document_ids: list[str]) -> None:
    """Sets the chunk titles of renamed documents to the new name.

    The title goes into the lexical index, so a document is also found by its file name. Call it
    in the transaction that changed `documents`, like follow_folders. The trigger records the
    chunks as unsynced and sync carries them over. The embedding input has no title (embed_text
    is not used), so the vectors stay as they are. If the title ever goes into embed_text, update
    that here too: the input fingerprint changes and sync embeds again.
    """
    if not document_ids:
        return
    await conn.execute(text(
        "UPDATE chunks c SET title = d.name FROM documents d "
        "WHERE d.id = c.document_id AND c.document_id = ANY(:ids) "
        "  AND c.title IS DISTINCT FROM d.name"
    ), {"ids": list(document_ids)})


async def follow_folders(conn: AsyncConnection, document_ids: list[str]) -> None:
    """Writes the new folder on the chunks of moved documents.

    Call it in the transaction that changed `documents`. Search filters by folder (enforcement),
    so a delay would show a moved document to the people of the old folder or hide it from the
    people of the new one. The trigger records the changed chunks as unsynced and sync carries
    them to the vector store and the remote index. Processors read the document row FOR SHARE
    when they write chunks, so their writes cannot interleave with this update.
    """
    if not document_ids:
        return
    await conn.execute(text(
        "UPDATE chunks c SET folder_id = d.folder_id FROM documents d "
        "WHERE d.id = c.document_id AND c.document_id = ANY(:ids) "
        "  AND c.folder_id IS DISTINCT FROM d.folder_id"
    ), {"ids": list(document_ids)})


# The definition the admin chose for search (one row in settings). Without it the env value
# applies, and without that the only definition.
IN_USE = "search_index"


async def chosen_name(conn: AsyncConnection) -> str | None:
    row = (await conn.execute(select(settings.c.value).where(settings.c.key == IN_USE))).first()
    if row is not None:
        return row[0]
    return config.SEARCH_INDEX or None


async def choose(conn: AsyncConnection, name: str) -> None:
    """Switches search to this definition, from the next query.

    The old definition stays until it is deleted, so the switch can be undone.
    """
    stmt = upsert(settings).values(key=IN_USE, value=name)
    await conn.execute(stmt.on_conflict_do_update(index_elements=[settings.c.key],
                                                  set_={"value": name}))


async def the_def(conn: AsyncConnection) -> IndexDef:
    """Returns the definition search uses: the chosen one, or else the only one."""
    name = await chosen_name(conn)
    if name:
        return await search_indexes.load(conn, name)
    defs = await search_indexes.load_all(conn)
    if len(defs) == 1:
        return defs[0]
    if not defs:
        raise ApiError(503, "no_index", "No index definition — bootstrap seeds one")
    raise ApiError(
        503, "ambiguous_index",
        f"{len(defs)} index definitions — set SERGO_SEARCH_INDEX to one of "
        + ", ".join(d.id for d in defs),
    )


# Builds run as background tasks of the api. A restart cuts them off, so housekeeping resumes
# unfinished definitions (the fill in sergo_search continues where it stopped). A failure is kept
# in this process only: starting the build again clears it.
_builds: dict[str, asyncio.Task] = {}
_errors: dict[str, str] = {}


def build(name: str) -> bool:
    """Starts a build in the background. Returns False if one is already running."""
    if name in _builds and not _builds[name].done():
        return False
    _errors.pop(name, None)
    _builds[name] = asyncio.create_task(_build(name), name=f"build-{name}")
    return True


async def _build(name: str) -> None:
    try:
        await search_indexes.rebuild(search_runtime(), name)
    except Exception as exc:
        _errors[name] = str(exc) or exc.__class__.__name__
        log.exception("index %s: build failed", name)
    finally:
        _builds.pop(name, None)


def build_state(name: str) -> tuple[bool, str | None]:
    """Returns (whether a build is running, the last failure)."""
    running = name in _builds and not _builds[name].done()
    return running, _errors.get(name)


async def resume_builds() -> list[str]:
    """Resumes the build of definitions that were never fully built. Called by housekeeping.

    A definition whose build failed in this process is left alone until someone starts it again.
    """
    async with async_engine().connect() as conn:
        defs, _ = await search_indexes.load_readable(conn)
    started = [d.id for d in defs
               if d.status == "unbuilt" and d.id not in _errors and build(d.id)]
    for name in started:
        log.info("index %s: resuming its build", name)
    return started


async def vector_progress(conn: AsyncConnection, d: IndexDef) -> tuple[int, int] | None:
    """Returns (vectors filled, chunks to embed) for a definition with an embedder.

    The admin screen shows it while the definition is being built.
    """
    if d.dense_embedder is None:
        return None
    table = dense_store.table_name(d.dense_embedder)
    exists = await conn.scalar(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table})
    done = await conn.scalar(text(f"SELECT count(*) FROM {table}")) if exists else 0
    total = await conn.scalar(text("SELECT count(*) FROM chunks WHERE NOT skip_dense"))
    return done, total


async def sync_waiting() -> None:
    """Sends the chunks that are waiting to the index. The api repeats it on a timer (app.py)."""
    n = await sync.run(search_runtime())
    if n:
        log.info("synced %d chunks", n)


async def refresh_df_stats() -> list[str]:
    """Recounts the df statistics of postgres definitions that are stale. Called by housekeeping.

    The statistics are counted only at build time and here. A first build on an empty corpus
    counts nothing, and left that way BM25 would treat every morpheme as equally rare. Stale means
    DF_STATS_HOURS have passed since the count, or the chunk count has changed by more than 10%.
    The recount reads the whole store (ts_stat); search keeps answering from the old statistics
    meanwhile.
    """
    async with async_engine().connect() as conn:
        n = await conn.scalar(text("SELECT count(*) FROM chunks"))
        stale = []
        for d in await search_indexes.load_all(conn):
            if d.backend != "postgres" or d.status == "unbuilt":
                continue
            st = await df_stats.status(conn, d.index_config.lexical)
            # No statistics yet means the build is still running; rebuild counts them.
            if st is None:
                continue
            old = datetime.now(UTC) - st["built_at"] > timedelta(hours=config.DF_STATS_HOURS)
            drift = abs(n - st["chunk_count"]) > 0.1 * max(st["chunk_count"], 1)
            if old or drift:
                stale.append(d)
    if not stale:
        return []
    counted = await df_stats.recount(search_runtime(), stale)
    for name, (chunks_n, lexemes) in counted.items():
        log.info("index %s: df stats recounted (%d chunks, %d lexemes)", name, chunks_n, lexemes)
    return list(counted)
