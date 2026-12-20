"""Writes and reads chunks. The loader passes finished rows and they are upserted in batches.

This is the other end of sync. Rows written here go through the triggers into `unsynced_chunks`,
and sync carries them to the dense store and the physical indexes. The module knows nothing about
source formats: the caller decides what goes in each column (models.Chunk).

It must run on the base install (sqlalchemy, psycopg), so it imports nothing from the package
except tables and models.
"""

import logging
from collections.abc import Iterable
from itertools import batched
from typing import Any

from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search.models import CHUNK_COLUMNS, Chunk
from sergo_search.tables import TRACK_UNSYNCED_SETTING, chunks

log = logging.getLogger(__name__)

BATCH = 500


async def upsert_chunks(
    conn: AsyncConnection,
    rows: Iterable[Chunk],
    *,
    no_sync: bool = False,
    batch_size: int = BATCH,
) -> int:
    """Upserts chunks in batches and returns how many rows were inserted or changed.

    A row with an existing id is overwritten. Rows whose values are unchanged are left alone, so
    loading the same corpus again only queues the chunks that changed for sync. With `no_sync`,
    this transaction leaves no rows in `unsynced_chunks`. Use it when an index rebuild will
    bring everything in line afterwards: until that rebuild the data is not searchable.
    """
    if no_sync:
        # SET LOCAL: off for this transaction only. The triggers' WHEN reads this value (tables)
        await conn.execute(text(f"SET LOCAL {TRACK_UNSYNCED_SETTING} = 'off'"))
        log.warning("change tracking is off for this transaction: run `index rebuild` afterwards")

    key = [c.name for c in chunks.primary_key]
    update = [name for name in CHUNK_COLUMNS if name not in key]
    changed = 0
    for batch in batched(rows, batch_size):
        # Not asdict: it deep-copies recursively, so every row would copy its whole metadata.
        # That is too costly for a bulk load
        values = [{name: getattr(row, name) for name in CHUNK_COLUMNS} for row in batch]
        stmt = insert(chunks).values(values)
        stmt = stmt.on_conflict_do_update(
            index_elements=key,
            set_={name: stmt.excluded[name] for name in update},
            where=or_(*(chunks.c[n].is_distinct_from(stmt.excluded[n]) for n in update)),
        ).returning(chunks.c.id)
        changed += len((await conn.execute(stmt)).all())
        log.info("chunks: %d written or changed", changed)
    return changed


async def fetch(conn: AsyncConnection, ids: list[str]) -> dict[str, Any]:
    """Returns `{chunk_id: row}`, leaving out ids that do not exist.

    Used to attach the text and citation fields to search results.
    """
    if not ids:
        return {}
    stmt = select(
        chunks.c.id,
        chunks.c.document_id,
        chunks.c.folder_id,
        chunks.c.title,
        chunks.c.text,
        chunks.c.metadata,
    ).where(chunks.c.id.in_(ids))
    return {r.id: r for r in await conn.execute(stmt)}
