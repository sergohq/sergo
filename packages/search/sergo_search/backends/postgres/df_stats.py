"""df statistics of the lexical store.

BM25 (lexical scoring bm25) computes IDF from these statistics, and lexical uses them to leave
common morphemes out of the candidates.

    lexical_df_<fp>         lexeme, df             (one per store, with the fp of the store)
    lexical_stats           store, chunk_count, lexeme_count, df_total, built_at
                            (a table in tables, one row per store)

df is the number of chunks that contain the morpheme. df_total, the sum of df, counts every distinct lexeme of every chunk once, so df_total /
chunk_count is the average length of a tsvector in lexemes (length(tsv)). BM25 normalizes by it.

The statistics are not updated on each sync. They are recounted as a whole. Nearly every batch
touches the rows of the common morphemes, so updating on each sync would make writers wait on
each other. IDF also changes slowly, so slightly stale statistics leave the ranking almost
unchanged. A morpheme that appears while the statistics are stale is missing from them and is
treated as rare. Such a morpheme is not left out of the candidates, so a query can get slower
but does not lose results.

rebuild (prepare) counts in three cases only: there are no statistics, that rebuild filled the
store, or force is set. On a large corpus counting takes minutes, so a rebuild that leaves the
store unchanged does not count again. Changes that accumulate through sync are counted
separately with `index build-df-stats` (recount). status shows the age of the statistics.

    count_store   counts one store. Called by prepare
    recount       checks the definitions it is given, then calls count_store once per store

A count fills a table on the side and then renames it into place. So queries read the old
statistics while the count is running.
"""

import logging

from sqlalchemy import Select, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search.backends.postgres import lexical_store
from sergo_search.backends.postgres.config import Lexical
from sergo_search.errors import ConfigError, NotBuilt
from sergo_search.models import IndexDef
from sergo_search.pgsql import (
    FP,
    LOCK_LEXICAL_STORE,
    drop_tables_except,
    store_lock,
    table_exists,
)
from sergo_search.runtime import Runtime
from sergo_search.tables import lexical_stats

log = logging.getLogger(__name__)

# The rows are morphemes, not chunks, so the name does not take the chunk_ prefix of the stores
# and sits in the same family as lexical_stats
TABLE_PREFIX = "lexical_df_"
TABLE_PATTERN = f"^{TABLE_PREFIX}{FP}$"


def table_name(lex: Lexical) -> str:
    """Returns the name of the df table of the lexical store of this config."""
    return _df_table_name(lexical_store.table_name(lex))


def _df_table_name(store: str) -> str:
    """Returns the name of the df table of a lexical store: the same fingerprint, other prefix."""
    return f"{TABLE_PREFIX}{store.removeprefix(lexical_store.TABLE_PREFIX)}"


async def _count_into(conn: AsyncConnection, store: str, table: str) -> None:
    """Creates table and fills it with the df of every lexeme of the store."""
    await conn.execute(text(f"DROP TABLE IF EXISTS {table}"))
    # The ndoc of ts_stat is the df
    await conn.execute(
        text(
            f"CREATE TABLE {table} AS SELECT word AS lexeme, ndoc AS df "
            f"FROM ts_stat('SELECT tsv FROM {store}')"
        )
    )
    await conn.execute(
        text(f"ALTER TABLE {table} ADD CONSTRAINT {table}_pkey PRIMARY KEY (lexeme)")
    )


async def _replace(conn: AsyncConnection, name: str, new: str) -> None:
    """Puts the table new in the place of name, together with its primary key index."""
    await conn.execute(text(f"DROP TABLE IF EXISTS {name}"))
    await conn.execute(text(f"ALTER TABLE {new} RENAME TO {name}"))
    await conn.execute(text(f"ALTER INDEX {new}_pkey RENAME TO {name}_pkey"))


async def _record(
    conn: AsyncConnection, store: str, chunk_count: int, lexeme_count: int, df_total: int
) -> None:
    """Writes the row of the store in lexical_stats. built_at becomes the time of this count."""
    stmt = insert(lexical_stats).values(
        store=store, chunk_count=chunk_count, lexeme_count=lexeme_count, df_total=df_total
    )
    await conn.execute(
        stmt.on_conflict_do_update(
            index_elements=[lexical_stats.c.store],
            set_={
                "chunk_count": stmt.excluded.chunk_count,
                "lexeme_count": stmt.excluded.lexeme_count,
                "df_total": stmt.excluded.df_total,
                "built_at": stmt.excluded.built_at,
            },
        )
    )


async def count_store(rt: Runtime, lex: Lexical) -> tuple[int, int]:
    """Counts the df of one store as a whole and returns (chunk count, lexeme count).

    The store must already be filled. The count goes into a table on the side, which then
    replaces the old one in the same transaction.
    """
    store, name = lexical_store.table_name(lex), table_name(lex)
    new = f"{name}_new"
    # Filling a store and counting it share the store lock, so the two do not overlap. That
    # also keeps the name of the table on the side from colliding
    async with store_lock(rt.db, LOCK_LEXICAL_STORE, store), rt.db.begin() as conn:
        await _count_into(conn, store, new)
        chunk_count = await conn.scalar(text(f"SELECT count(*) FROM {store}"))
        lexeme_count, df_total = (
            await conn.execute(text(f"SELECT count(*), coalesce(sum(df), 0) FROM {new}"))
        ).one()
        await _replace(conn, name, new)
        await _record(conn, store, chunk_count, lexeme_count, df_total)
    log.info("df stats %s: %d chunks, %d lexemes", name, chunk_count, lexeme_count)
    return chunk_count, lexeme_count


async def _stores_to_count(rt: Runtime, defs: list[IndexDef]) -> dict[str, Lexical]:
    """Returns store name → lexical config for the stores the definitions use, each store once.

    Raises if a definition is not on Postgres or its store does not exist yet.
    """
    stores: dict[str, Lexical] = {}
    async with rt.db.connect() as conn:
        for d in defs:
            if d.backend != "postgres":
                raise ConfigError(
                    f"index {d.id}: df stats exist only for postgres, not {d.backend}"
                )
            lex = d.index_config.lexical
            store = lexical_store.table_name(lex)
            if store not in stores and not await table_exists(conn, store):
                raise NotBuilt(f"index {d.id} has no lexical store; run index rebuild first")
            stores[store] = lex
    return stores


async def recount(rt: Runtime, defs: list[IndexDef]) -> dict[str, tuple[int, int]]:
    """Recounts the df of the lexical stores that the definitions use, without a rebuild.

    Returns definition name → (chunk count, lexeme count). A count applies to every definition
    that shares the store, so each store is counted once (count_store). Counting can take
    minutes, so all definitions are checked before any counting starts.
    """
    stores = await _stores_to_count(rt, defs)
    counted = {store: await count_store(rt, lex) for store, lex in stores.items()}
    return {d.id: counted[lexical_store.table_name(d.index_config.lexical)] for d in defs}


def _stats_of(lex: Lexical, *columns) -> Select:
    """Selects the given columns of the row that lexical_stats holds for the store of lex."""
    return select(*columns).where(lexical_stats.c.store == lexical_store.table_name(lex))


async def status(conn: AsyncConnection, lex: Lexical) -> dict | None:
    """Returns the chunk count, lexeme count and time of the last count.

    Returns None if the store was never counted.
    """
    stats = lexical_stats.c
    rows = await conn.execute(_stats_of(lex, stats.chunk_count, stats.lexeme_count, stats.built_at))
    row = rows.first()
    return row and dict(row._mapping)


async def corpus_size(conn: AsyncConnection, lex: Lexical) -> int:
    """Returns the chunk count at the time the statistics were counted.

    The statistics row and the table are created in one transaction, so a row means the table
    exists. rebuild always leaves statistics behind, so a missing row means the definition has
    not been built yet.
    """
    n = await conn.scalar(_stats_of(lex, lexical_stats.c.chunk_count))
    if n is None:
        raise NotBuilt(f"no df stats for {lexical_store.table_name(lex)}; run index rebuild")
    return n


async def length_stats(conn: AsyncConnection, lex: Lexical) -> tuple[int, float]:
    """Returns the chunk count and the average tsvector length in lexemes, as BM25 needs them.

    A row counted before df_total existed sums the df table here, once per query until the next
    count fills the column (housekeeping recounts at least daily).
    """
    stats = lexical_stats.c
    row = (await conn.execute(_stats_of(lex, stats.chunk_count, stats.df_total))).first()
    if row is None:
        raise NotBuilt(f"no df stats for {lexical_store.table_name(lex)}; run index rebuild")
    n, total = row
    if total is None:
        total = await conn.scalar(text(f"SELECT coalesce(sum(df), 0) FROM {table_name(lex)}"))
    # An empty store has no length to normalize by. 1 keeps the division defined, and no
    # candidate is scored anyway
    return n, (total / n) if n and total else 1.0


async def drop_unused(conn: AsyncConnection, keep: set[str]) -> list[str]:
    """Drops the statistics of every store that is not in keep (the lexical store names to keep)."""
    dropped = await drop_tables_except(
        conn, TABLE_PATTERN, {_df_table_name(store) for store in keep}, "df stats"
    )
    await conn.execute(lexical_stats.delete().where(lexical_stats.c.store.not_in(sorted(keep))))
    return dropped
