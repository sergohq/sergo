"""The dense store: one table per embedder fingerprint.

    chunk_dense_<fp>   chunk_id, embed_input_fp, document_id, folder_id, vec

The table belongs to the embedder, not to an index definition. When a definition changes its
analyzer or HNSW parameters the vectors stay, and several definitions with the same embedder
read one table. The table exists even when every backend is remote, because vectors cannot be
read back from a remote index: a mapping change or a rebuild loads them from here, without
embedding again.

The filter columns (models.FILTER_COLUMNS) are copied here because HNSW returns an approximate
top-k. Taking the top-k first and then filtering by a join with chunks leaves the result short
by however many rows were filtered out. The copies are kept in line separately from the
embedding (pgsql.copy_filters). A chunk whose filter values alone changed, as when its folder is
moved, still has the same embedding input, so only the values are updated and nothing is
embedded again.

A vector is stale when its embed_input_fp differs from chunks.embed_input_fp. There are two ways
in: `fill` covers the whole corpus (the rebuild path) and `sync` covers the chunks it is given
(the incremental path). Both commit after every batch, so an interrupted run keeps the vectors it
made and the next call continues from there. A store lock keeps several jobs from filling the
same store at once, so that an API that costs money is not called twice for the same chunk.

The HNSW index and the btree indexes on the filter columns are created by the Postgres adapter
(backends/postgres/write.py). They are only needed when Postgres serves from this table itself,
and building them once after all the vectors are in is faster.

The vec column is vector or halfvec when pgvector is available and real[] when it is not (stock
Postgres, or a managed Postgres where the extension cannot be created). Postgres cannot do kNN
on real[], but it is enough as the source for loading OpenSearch. The type is chosen when the
table is created, and writers read the actual column type and follow it. If pgvector appears
later and a Postgres backend starts using the store, use_pgvector changes the type without
embedding again.
"""

import asyncio
import json
import logging
from collections.abc import Iterable
from itertools import batched

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search import embedders
from sergo_search.models import FILTER_COLUMNS, Embedder
from sergo_search.pgsql import (
    FP,
    LOCK_DENSE_STORE,
    array_literal,
    check_fp,
    copy_filters,
    drop_tables_except,
    filter_columns_ddl,
    literal,
    pgvector_problem,
    store_lock,
    table_exists,
    vector_literal,
)
from sergo_search.runtime import Runtime, with_key

log = logging.getLogger(__name__)

TABLE_PREFIX = "chunk_dense_"
TABLE_PATTERN = f"^{TABLE_PREFIX}{FP}$"

# pgvector HNSW takes at most 2000 dimensions for vector and 4000 for halfvec. An embedder above
# the first limit (text-embedding-3-large at 3072, for one) is stored as halfvec. The type
# follows from the dimension, so it is not a separate part of the fingerprint
VECTOR_MAX_DIM = 2000

# Raises the row size at which TOAST starts to its maximum, so that vectors stay in the heap.
# At the default (about 2 kB) a 768-dimension vector or a 3072-dimension halfvec moves out to
# TOAST. The planner costs a seq scan from the heap alone, so depending on ef_search it picks a
# full comparison over HNSW (205 ms against 3 ms on 30,000 rows of halfvec 3072). STORAGE PLAIN
# is not used because an INSERT fails when the row does not fit in a page. Revisit this if a
# store's rows exceed 8160 bytes (dimension near the limit, long ids) or the planner starts to
# count the TOAST cost
TOAST_TUPLE_TARGET = 8160


def table_name(e: Embedder) -> str:
    """Returns the embedder's table name.

    The name is the fingerprint, so a changed fingerprint means a new table.
    """
    if e.kind != "dense" or e.dim is None:
        raise ValueError(f"embedder {e.id} is not a dense embedder with a dim")
    return f"{TABLE_PREFIX}{check_fp(e.fingerprint)}"


def vector_type(e: Embedder) -> str:
    """Returns the pgvector type for the embedder's vectors.

    A store the Postgres backend uses must have this type, and the operator class and the CAST
    in queries must follow it too, or the HNSW index is not used.
    """
    return "halfvec" if e.dim is not None and e.dim > VECTOR_MAX_DIM else "vector"


async def _comment(conn: AsyncConnection, e: Embedder, name: str, column: str) -> None:
    # The name is a fingerprint, so psql cannot tell which model the table is for. The values
    # the fingerprint was made of are therefore kept as the table comment
    label = json.dumps(
        {**e.fingerprint_payload(), "vector_type": column.split("(")[0]},
        sort_keys=True,
        ensure_ascii=False,
    )
    await conn.execute(text(f"COMMENT ON TABLE {name} IS {literal(label)}"))


async def create(conn: AsyncConnection, e: Embedder) -> str:
    """Creates the table if it does not exist and returns its name.

    When it exists, no DDL runs. DDL on every sync would cancel autovacuum and would wait for
    its lock behind a VACUUM or an index build.
    """
    name = table_name(e)
    if await table_exists(conn, name):
        return name
    problem = await pgvector_problem(conn)
    column = f"{vector_type(e)}({int(e.dim)})" if problem is None else "real[]"
    await conn.execute(
        text(
            f"CREATE TABLE IF NOT EXISTS {name} (\n"
            "    chunk_id text PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,\n"
            "    embed_input_fp text NOT NULL,\n"
            f"{filter_columns_ddl()}"
            f"    vec {column} NOT NULL\n"
            f") WITH (toast_tuple_target = {TOAST_TUPLE_TARGET})"
        )
    )
    await _comment(conn, e, name, column)
    log.info("dense store %s: created for %s (vec %s)", name, e.id, column)
    if problem:
        log.warning("dense store %s: %s; only a remote backend can search it", name, problem)
    return name


async def column_type(conn: AsyncConnection, name: str) -> str:
    """Returns the actual type of the vec column, in the form SQL takes.

    Examples: vector(384), halfvec(3072), real[].
    """
    return await conn.scalar(
        text(
            "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
            "WHERE attrelid = CAST(:t AS regclass) AND attname = 'vec'"
        ),
        {"t": name},
    )


async def use_pgvector(conn: AsyncConnection, e: Embedder) -> None:
    """Converts a store created as real[] to the pgvector type.

    Called before the Postgres backend uses a store. A store created without pgvector holds
    real[]. The vectors are converted as they are, so nothing is embedded again. The table is
    rewritten under ACCESS EXCLUSIVE, so call this while holding the store lock.
    """
    name = table_name(e)
    if await column_type(conn, name) != "real[]":
        return
    column = f"{vector_type(e)}({int(e.dim)})"
    await conn.execute(
        text(f"ALTER TABLE {name} ALTER COLUMN vec TYPE {column} USING CAST(vec AS {column})")
    )
    await _comment(conn, e, name, column)
    log.info("dense store %s: vec real[] -> %s", name, column)


def _scope(ids: list[str] | None, column: str) -> tuple[str, dict]:
    """Returns the SQL scope: the given ids (sync), or the whole corpus when ids is None (fill)."""
    if ids is None:
        return "", {}
    return f"AND {column} = ANY(:ids) ", {"ids": ids}


async def _drop_skipped(conn: AsyncConnection, name: str, ids: list[str] | None) -> int:
    """Deletes the vectors of chunks that have skip_dense set.

    Vectors of deleted chunks are already gone through the FK CASCADE.
    """
    scope, params = _scope(ids, "v.chunk_id")
    result = await conn.execute(
        text(
            f"DELETE FROM {name} v USING chunks c WHERE v.chunk_id = c.id AND c.skip_dense {scope}"
        ),
        params,
    )
    return result.rowcount


async def _stale_ids(conn: AsyncConnection, name: str, ids: list[str] | None) -> list[str]:
    """Returns the chunks that need a new vector: missing from the store, or embed_input_fp differs.

    Only ids are fetched, so even a million chunks fit in memory. A list is used and not a
    cursor, so that the connection is not written to while a cursor is open on it.
    """
    scope, params = _scope(ids, "c.id")
    rows = await conn.execute(
        text(
            f"SELECT c.id FROM chunks c LEFT JOIN {name} v ON v.chunk_id = c.id "
            f"WHERE NOT c.skip_dense {scope}"
            "AND (v.chunk_id IS NULL OR v.embed_input_fp <> c.embed_input_fp) ORDER BY c.id"
        ),
        params,
    )
    return [r.id for r in rows]


async def _inputs(conn: AsyncConnection, name: str, ids: tuple[str, ...]) -> list:
    """Reads the embedding inputs of one batch.

    Only chunks that are still stale are read: those another writer filled in the meantime are
    left out.
    """
    rows = await conn.execute(
        text(
            "SELECT c.id, c.embed_input_fp, coalesce(c.embed_text, c.text) AS input "
            f"FROM chunks c LEFT JOIN {name} v ON v.chunk_id = c.id "
            "WHERE c.id = ANY(:ids) AND NOT c.skip_dense "
            "AND (v.chunk_id IS NULL OR v.embed_input_fp <> c.embed_input_fp) ORDER BY c.id"
        ),
        {"ids": list(ids)},
    )
    return rows.all()


async def _upsert_batch(
    conn: AsyncConnection, column: str, name: str, got: list, vectors: list[list[float]]
) -> None:
    """Writes the vectors of one batch. column is the actual type of the vec column (column_type).

    embed_input_fp is the value that was read together with the input. Computing it again at
    write time would mark the stale vector of a chunk that changed in between as current. The
    join with chunks skips chunks that were deleted in between.
    """
    to_literal = array_literal if column == "real[]" else vector_literal
    cols = ", ".join(FILTER_COLUMNS)
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in FILTER_COLUMNS)
    await conn.execute(
        text(
            f"INSERT INTO {name} (chunk_id, embed_input_fp, {cols}, vec) "
            f"SELECT b.chunk_id, b.fp, {', '.join(f'c.{c}' for c in FILTER_COLUMNS)}, "
            f"CAST(b.vec AS {column}) "
            "FROM unnest(CAST(:ids AS text[]), CAST(:fps AS text[]), CAST(:vecs AS text[])) "
            "AS b(chunk_id, fp, vec) JOIN chunks c ON c.id = b.chunk_id "
            "ON CONFLICT (chunk_id) DO UPDATE SET "
            f"embed_input_fp = EXCLUDED.embed_input_fp, vec = EXCLUDED.vec, {sets}"
        ),
        {
            "ids": [r.id for r in got],
            "fps": [r.embed_input_fp for r in got],
            "vecs": [to_literal(v) for v in vectors],
        },
    )


async def _embed_all(rt: Runtime, e: Embedder, name: str, column: str, stale: list[str]) -> int:
    """Embeds the stale chunks in batches and writes them, committing after every batch.

    The read, the embedder call and the write are separate transactions. Waiting for the
    embedder inside a transaction would hold a snapshot for seconds and delay vacuum. The number
    of concurrent requests is the client module's CONCURRENCY. One failed batch stops the rest.
    Committed batches stay, so the next call continues from there.
    """
    mod = await embedders.checked(rt, e, cached=False)
    # The key is resolved once per fill. A changed key takes effect from the next fill
    keyed = await with_key(rt, e)
    batches = iter(batched(stale, e.batch_size))
    done = 0

    async def worker() -> None:
        nonlocal done
        # The workers consume one shared iterator. Tasks only switch at an await, so no batch
        # is handed to two workers
        for ids in batches:
            async with rt.db.connect() as conn:
                got = await _inputs(conn, name, ids)
            if not got:
                continue
            vectors = await mod.embed_passages(rt.http, keyed, [r.input for r in got])
            async with rt.db.begin() as conn:
                await _upsert_batch(conn, column, name, got, vectors)
            done += len(got)
            log.info("dense store %s: embedded %d/%d", name, done, len(stale))

    async with asyncio.TaskGroup() as tg:
        for _ in range(mod.CONCURRENCY):
            tg.create_task(worker())
    return done


async def _refresh(rt: Runtime, e: Embedder, ids: list[str] | None) -> int:
    """The shared body of fill and sync. Returns the number of vectors it made.

    Copies the filter values, deletes the vectors of skipped chunks, then embeds only the stale
    chunks.
    """
    name = table_name(e)
    async with store_lock(rt.db, LOCK_DENSE_STORE, name):
        # The table is created under the lock too: two concurrent CREATE TABLE IF NOT EXISTS
        # make one of them fail on a duplicate key. It gets its own transaction, apart from the
        # planning. A CREATE with an FK takes a lock that blocks writes to chunks, and planning
        # (a query over the whole corpus) in the same transaction would hold that lock and stall
        # chunk loading for as long
        async with rt.db.begin() as conn:
            await create(conn, e)
        # Plan only after taking the lock, so that a writer that waited skips what the one
        # before it filled
        async with rt.db.begin() as conn:
            column = await column_type(conn, name)
            copied = await copy_filters(conn, name, ids)
            dropped = await _drop_skipped(conn, name, ids)
            stale = await _stale_ids(conn, name, ids)
        if copied or dropped:
            log.info(
                "dense store %s: %d filter values copied, %d skipped dropped", name, copied, dropped
            )
        if not stale:
            return 0
        log.info("dense store %s: %d chunks to embed", name, len(stale))
        return await _embed_all(rt, e, name, column, stale)


async def fill(rt: Runtime, e: Embedder) -> int:
    """Brings the store in line with the whole corpus and returns the number of vectors it made.

    When the store is already full this costs a few queries. It is the path that restores
    consistency, so it also fixes filter values and skipped chunks that sync missed.
    """
    return await _refresh(rt, e, None)


async def sync(rt: Runtime, e: Embedder, ids: list[str]) -> int:
    """Brings the store in line with the given chunks: what fill does, limited to the list.

    A chunk whose embedding input did not change (only lexical_text or folder_id was edited)
    does not reach the embedder.
    """
    return await _refresh(rt, e, ids)


async def drop_unused(conn: AsyncConnection, known: Iterable[Embedder]) -> list[str]:
    """Drops the dense stores that belong to none of the registered embedders.

    Never called automatically, because the vectors cost money to compute. The stores belong to
    embedders, and dropping them per definition would also drop one that another definition
    uses. So this takes the full list of embedders and decides from that.
    """
    keep = {table_name(e) for e in known if e.kind == "dense" and e.dim is not None}
    return await drop_tables_except(conn, TABLE_PATTERN, keep, "dense store")
