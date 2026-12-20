"""Postgres physical index: no copy of chunks, only indexes on top of the stores.

    ix_chunk_lexical_<lfp>_tsv          GIN index of the lexical store
    ix_chunk_lexical_<lfp>_<col>        filter column btree index of the lexical store
    ix_chunk_dense_<efp>_hnsw_<pfp>     HNSW index of the dense store
                                        (pfp is the fingerprint of space, m, ef_construction)
    ix_chunk_dense_<efp>_<col>          filter column btree index of the dense store

Every index belongs to a store, so definitions with the same config share one index. For
example, two definitions with the same embedder and HNSW parameters do not build the HNSW index
twice. A definition owns no objects, so queries always answer from the store of the current
config.

The indexes are created in prepare, under the store lock. Creating them in the rebuild
transaction (definition lock) can deadlock: the rebuilds of two definitions that share a store
wait for each other's write lock (RowExclusive) and index build lock (Share). At this point all
the vectors are already there (indexes.rebuild fills the dense store first), so the HNSW index
is built in one pass. That is much faster than inserting into the graph row by row, and the
index does not bloat.
"""

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search import dense_store
from sergo_search.backends.postgres import df_stats, lexical_store
from sergo_search.backends.postgres.config import Lexical
from sergo_search.config import dump
from sergo_search.models import IndexDef, fingerprint
from sergo_search.pgsql import (
    FP,
    LOCK_DENSE_STORE,
    LOCK_LEXICAL_STORE,
    create_filter_indexes,
    drop_indexes_except,
    store_lock,
)
from sergo_search.runtime import Runtime

log = logging.getLogger(__name__)

# Suffix of the operator class. The pgvector vector type (vector, halfvec) goes in front
_OPS = {"cosine": "cosine_ops", "l2": "l2_ops", "ip": "ip_ops"}

HNSW_PATTERN = f"^ix_{dense_store.TABLE_PREFIX}{FP}_hnsw_{FP}$"


def hnsw_name(d: IndexDef) -> str:
    store = dense_store.table_name(d.dense_embedder)
    return f"ix_{store}_hnsw_{fingerprint(dump(d.index_config.dense))}"


async def _refresh_df_stats(rt: Runtime, lex: Lexical, *, stale: bool) -> None:
    """Counts the df statistics of the lexical store when they are stale or missing.

    Otherwise they are kept, because counting takes minutes on a large corpus (df_stats.py).
    Every definition on the store is counted: BM25 reads the IDF from the statistics, and both
    scorings read them to leave out common morphemes.
    """
    async with rt.db.connect() as conn:
        counted = await df_stats.status(conn, lex)
    if stale or counted is None:
        await df_stats.count_store(rt, lex)
        return
    log.info(
        "df stats %s: kept (counted %s); run `index build-df-stats` to recount",
        df_stats.table_name(lex),
        counted["built_at"],
    )


async def _prepare_lexical_store(rt: Runtime, lex: Lexical, *, force: bool) -> None:
    """Fills the lexical store, then builds its indexes and the df statistics."""
    analyzed = await lexical_store.fill(rt, lex)
    store = lexical_store.table_name(lex)
    async with store_lock(rt.db, LOCK_LEXICAL_STORE, store), rt.db.begin() as conn:
        await lexical_store.create_indexes(conn, lex, force=force)
    await _refresh_df_stats(rt, lex, stale=force or analyzed > 0)


async def _build_dense_indexes(rt: Runtime, d: IndexDef, *, force: bool) -> None:
    """Builds the HNSW index and the filter indexes on the dense store.

    The store itself is already filled (indexes.rebuild fills it before prepare).
    """
    e, hnsw = d.dense_embedder, d.index_config.dense
    store = dense_store.table_name(e)
    name = hnsw_name(d)
    ops = f"{dense_store.vector_type(e)}_{_OPS[hnsw.space]}"
    async with store_lock(rt.db, LOCK_DENSE_STORE, store), rt.db.begin() as conn:
        # A store that was created without pgvector gets its type changed before the HNSW
        # index is built on it
        await dense_store.use_pgvector(conn, e)
        await create_filter_indexes(conn, store)
        if force:
            await conn.execute(text(f"DROP INDEX IF EXISTS {name}"))
        await conn.execute(
            text(
                f"CREATE INDEX IF NOT EXISTS {name} ON {store} USING hnsw (vec {ops}) "
                f"WITH (m = {hnsw.m}, ef_construction = {hnsw.ef_construction})"
            )
        )
    log.info(
        "index %s: %s ready (m=%d, ef_construction=%d)", d.id, name, hnsw.m, hnsw.ef_construction
    )


async def prepare(rt: Runtime, d: IndexDef, *, force: bool) -> None:
    """Fills the lexical store outside the definition lock, then builds the indexes on the stores.

    With force, the indexes this definition uses are dropped and built again. It is for when
    adapter code changed the shape of an index but the fingerprint did not change. The lock
    that DROP INDEX takes is held until the index is built again, so searches on that store
    block meanwhile.

    The df statistics are counted again only when they are missing, when this call filled the
    store, or with force.
    """
    await _prepare_lexical_store(rt, d.index_config.lexical, force=force)
    if d.dense_embedder:
        await _build_dense_indexes(rt, d, force=force)


async def rebuild(rt: Runtime, conn: AsyncConnection, d: IndexDef, *, force: bool) -> None:
    """Brings the lexical store up to date with the chunks that changed after prepare filled it.

    There is no copy, so there are no documents to move. When chunks are added, the engine
    updates the indexes at write time. So a vector is searchable from the moment it is in the
    dense store.
    """
    changed = await lexical_store.sync(conn, d.index_config.lexical, None)
    log.info("index %s: %d lexical rows caught up", d.id, changed)


async def sync(rt: Runtime, conn: AsyncConnection, d: IndexDef, chunk_ids: list[str]) -> None:
    """Syncs the lexical store only.

    Nothing else is a copy. chunks and the dense store are the physical index, and the engine
    updates the GIN and HNSW indexes on them at write time. The vectors are filled by the
    earlier step of sync (dense_store.sync).
    """
    await lexical_store.sync(conn, d.index_config.lexical, chunk_ids)


async def drop_stale(rt: Runtime, conn: AsyncConnection, d: IndexDef, defs: list[IndexDef]) -> None:
    """Drops the lexical stores and HNSW indexes that no Postgres definition uses.

    A definition owns no objects, so d is not looked at. The dense store is not dropped: it
    belongs to the embedder, so another definition may be using it, and its vectors cost money
    to compute.
    """
    pg = [x for x in defs if x.backend == "postgres"]
    # Follows the order in which a query (search.py) locks the tables: lexical store and df
    # statistics, then dense store. The reverse order would deadlock with a running query
    stores = lexical_store.used_stores(pg)
    await lexical_store.drop_unused(conn, stores)
    await df_stats.drop_unused(conn, stores)
    await drop_indexes_except(
        conn, HNSW_PATTERN, {hnsw_name(x) for x in pg if x.dense_embedder}, "hnsw"
    )
