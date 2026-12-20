"""The incremental path: applies chunks queued in `unsynced_chunks` to stores and indexes.

A row means "look at this chunk again" (tables.unsynced_chunks). What changed is found by
reading the current state of chunks: a chunk that is gone is deleted, one that exists is
overwritten. Each batch goes through three steps.

    1. dense_store.sync for every dense embedder the definitions refer to. Only chunks whose
       input fingerprint differs are embedded
    2. For every definition, try the definition lock. With the lock: reload the definition and,
       if it has been built, run the adapter's sync. Without it: hold the chunks for that
       definition in held_chunks
    3. Delete only the rows whose seq is still the one that was read (ack)

An exception in any step ends the batch without an ack. The rows stay, so the next run tries
again. The work of step 1 stays in the store and is skipped next time, and step 2 is idempotent,
so writing again gives the same result. That is why there is no state column.

Step 1 runs outside the lock so that it does not block a rebuild. In exchange, step 2 reloads
the definition. If a rebuild with changed settings finished while step 1 ran, the settings read
earlier are already stale. The embedder may have changed too, so dense_store.sync is called once
more (a few queries when everything is already in place).

Step 2 does not wait for the lock, because a rebuild holds it for its whole bulk load. Waiting
would stop the batch there and stall sync for every other definition as well. The held chunks
are handled by the next sync that gets the lock. By then the rebuild has finished and the new
generation answers, so changes to chunks that the load had already passed still reach the new
generation. Held chunks are handled whenever the lock is acquired, and once more after the queue
is empty.

The batch size is only the unit of ack. Embedding is split by embedders.batch_size and
OpenSearch bulk by 500 anyway. One worker is assumed. Two overlapping workers give the same
result, since the writes are idempotent, and only waste work. No state marks a chunk that keeps
failing, so such a row shows up as a row that stays in the queue.
"""

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search import backends, dense_store, indexes
from sergo_search.errors import NotFound
from sergo_search.pgsql import try_lock_index_def
from sergo_search.runtime import Runtime

log = logging.getLogger(__name__)

# Rows handled per round: queue rows per batch, and held rows per definition
BATCH = 128

# A (chunk_id, seq) pair as read from unsynced_chunks or held_chunks
ChunkSeq = tuple[str, int]


async def pending(conn: AsyncConnection, limit: int) -> list[ChunkSeq]:
    """Returns the oldest `limit` (chunk_id, seq) pairs, skipping rows another transaction locked.

    A locked row is one whose seq was bumped by the trigger of a load transaction that has not
    committed yet. If such rows were picked, ack could not delete them, and the next round would
    pick the same batch again and repeat the work until the load commits. The locks taken here
    are released when the caller's transaction ends.
    """
    rows = await conn.execute(
        text(
            "SELECT chunk_id, seq FROM unsynced_chunks ORDER BY seq LIMIT :n FOR UPDATE SKIP LOCKED"
        ),
        {"n": limit},
    )
    return [(r.chunk_id, r.seq) for r in rows]


def _chunk_ids(pairs: list[ChunkSeq]) -> list[str]:
    return [chunk_id for chunk_id, _ in pairs]


def _bind_values(pairs: list[ChunkSeq]) -> dict:
    """Returns the pairs as the two parallel arrays that the statements below unnest."""
    return {"ids": _chunk_ids(pairs), "seqs": [seq for _, seq in pairs]}


async def _ack(conn: AsyncConnection, seen: list[ChunkSeq]) -> int:
    """Deletes only the rows that still have the (chunk_id, seq) that was read. Returns the count.

    A row whose seq changed was modified again during processing, so it stays. SKIP LOCKED skips
    locked rows for the same reason: a locked row is one whose seq the trigger of a load
    transaction is bumping right now. Not waiting also keeps ack from being tied to a long load.
    """
    result = await conn.execute(
        text(
            "DELETE FROM unsynced_chunks u USING ("
            "  SELECT chunk_id FROM unsynced_chunks"
            "  WHERE (chunk_id, seq) IN (SELECT * FROM unnest(CAST(:ids AS text[]), "
            "                                                CAST(:seqs AS bigint[])))"
            "  FOR UPDATE SKIP LOCKED) s "
            "WHERE u.chunk_id = s.chunk_id"
        ),
        _bind_values(seen),
    )
    return result.rowcount


async def _hold(conn: AsyncConnection, index_name: str, seen: list[ChunkSeq]) -> None:
    """Holds the chunks that could not be applied to this definition.

    A chunk that is already held keeps the larger seq. Nothing is stored if the definition was
    dropped in the meantime.
    """
    await conn.execute(
        text(
            "INSERT INTO held_chunks (index_id, chunk_id, seq) "
            "SELECT :index, u.chunk_id, u.seq "
            "FROM unnest(CAST(:ids AS text[]), CAST(:seqs AS bigint[])) AS u(chunk_id, seq) "
            "WHERE EXISTS (SELECT 1 FROM index_defs WHERE id = :index) "
            "ON CONFLICT (index_id, chunk_id) DO UPDATE "
            "SET seq = greatest(held_chunks.seq, EXCLUDED.seq)"
        ),
        {"index": index_name, **_bind_values(seen)},
    )


async def _held(conn: AsyncConnection, index_name: str, limit: int) -> list[ChunkSeq]:
    """Returns the oldest `limit` (chunk_id, seq) pairs held for this definition."""
    rows = await conn.execute(
        text("SELECT chunk_id, seq FROM held_chunks WHERE index_id = :index ORDER BY seq LIMIT :n"),
        {"index": index_name, "n": limit},
    )
    return [(r.chunk_id, r.seq) for r in rows]


async def _release(conn: AsyncConnection, index_name: str, held: list[ChunkSeq]) -> int:
    """Deletes held rows whose seq is still the one that was read and returns the count.

    A chunk that was held again in the meantime stays.
    """
    if not held:
        return 0
    result = await conn.execute(
        text(
            "DELETE FROM held_chunks WHERE index_id = :index AND (chunk_id, seq) IN "
            "(SELECT * FROM unnest(CAST(:ids AS text[]), CAST(:seqs AS bigint[])))"
        ),
        {"index": index_name, **_bind_values(held)},
    )
    return result.rowcount


async def _sync_dense_stores(rt: Runtime, chunk_ids: list[str]) -> None:
    """Step 1: brings the dense store of every embedder the definitions refer to up to date.

    This is slow, so it runs outside the definition lock and does not block a rebuild.
    """
    async with rt.db.connect() as conn:
        defs = await indexes.load_all(conn)
    dense_embedders = {d.dense_embedder.id: d.dense_embedder for d in defs if d.dense_embedder}
    for embedder in dense_embedders.values():
        made = await dense_store.sync(rt, embedder, chunk_ids)
        if made:
            log.info("sync: embedder %s embedded %d", embedder.id, made)


async def _apply_to_all(rt: Runtime, seen: list[ChunkSeq]) -> None:
    """Step 2: applies seen to every definition, or holds it for the ones that are busy.

    The definitions are read here, and not passed in from step 1, to include the ones created
    while step 1 ran.
    """
    async with rt.db.connect() as conn:
        index_names = [d.id for d in await indexes.load_all(conn)]
    for index_name in index_names:
        await _apply(rt, index_name, seen)


async def _apply(rt: Runtime, index_name: str, seen: list[ChunkSeq]) -> int:
    """Applies seen and the held chunks to one definition. Returns how many held rows it cleared.

    Without the lock, seen is held and 0 is returned. With the lock, the definition is reloaded:
    if a rebuild finished while step 1 ran, both the index name and the embedder may have
    changed.
    """
    async with rt.db.begin() as conn:
        if not await try_lock_index_def(conn, index_name):
            if seen:
                await _hold(conn, index_name, seen)
                log.info("sync: index %s is busy, held %d chunks", index_name, len(seen))
            return 0
        try:
            d = await indexes.load(conn, index_name)
        except NotFound:
            return 0  # dropped in the meantime. The FK already deleted its held rows
        held = await _held(conn, index_name, BATCH)
        # Nothing built yet: skip, and clear the held rows too. The first build is a rebuild,
        # which loads everything
        if d.applied_index_fp is not None:
            # dict.fromkeys drops the ids that are in both lists and keeps the order
            chunk_ids = list(dict.fromkeys(_chunk_ids(seen) + _chunk_ids(held)))
            if chunk_ids:
                if d.dense_embedder:
                    await dense_store.sync(rt, d.dense_embedder, chunk_ids)
                await backends.module(d.backend).sync(rt, conn, d, chunk_ids)
        released = await _release(conn, index_name, held)
    if released:
        log.info("sync: index %s caught up %d held chunks", index_name, released)
    return released


async def _batch(rt: Runtime, seen: list[ChunkSeq]) -> None:
    """Carries one batch of queue rows through the three steps of the module docstring."""
    await _sync_dense_stores(rt, _chunk_ids(seen))
    await _apply_to_all(rt, seen)
    # Step 3. What was held for a busy definition stays in held_chunks
    async with rt.db.begin() as conn:
        acked = await _ack(conn, seen)
    log.info("sync: %d chunks done, %d acked", len(seen), acked)


async def _catch_up(rt: Runtime) -> int:
    """Applies the held chunks of every definition and returns how many it cleared.

    A definition whose lock is busy is left for the next run.
    """
    done = 0
    while True:
        async with rt.db.connect() as conn:
            rows = await conn.execute(text("SELECT DISTINCT index_id FROM held_chunks"))
            index_names = list(rows.scalars())
        released = 0
        for index_name in index_names:
            released += await _apply(rt, index_name, [])
        if not released:
            return done
        done += released


async def run(rt: Runtime) -> int:
    """Processes `unsynced_chunks` in batches until it is empty or an exception is raised.

    The queue is read again for every batch, so rows that arrive during the run are handled
    too. Once the queue is empty the held chunks are applied.

    Returns the number of queue rows processed plus the number of held rows cleared. A chunk
    that was held for two definitions counts twice in the second number, so the total says how
    much work was done and is not a count of distinct chunks.
    """
    total = 0
    while True:
        async with rt.db.connect() as conn:
            seen = await pending(conn, BATCH)
        if not seen:
            return total + await _catch_up(rt)
        await _batch(rt, seen)
        total += len(seen)
