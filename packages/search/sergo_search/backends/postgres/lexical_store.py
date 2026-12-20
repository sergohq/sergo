"""Lexical store: one tsvector table per fingerprint of index_config.lexical.

    chunk_lexical_<fp>   chunk_id, lexical_input_fp, document_id, folder_id, tsv
                         GIN ix_chunk_lexical_<fp>_tsv, and a btree per filter column

Postgres has no Korean parser. So when an analyzer is configured, morphological analysis runs
in the app (sergo_search.analyzers). Only the morphemes to keep are joined with spaces and
passed to the text search config, which gives a tsvector without particles and endings. Without
an analyzer the store is filled directly with to_tsvector in SQL.

Even without an analyzer the tsv is stored separately, and not as an expression index on
chunks. The reason is ts_rank. A GIN index does not hold the tsvector values, so with an
expression index the text of every matched chunk is analyzed again to compute its score. The df
statistics (df_stats.py) are also faster to count from a stored tsv.

The filter columns (models.FILTER_COLUMNS) are copied from chunks, as in the dense store. When
the filter is applied through a join with chunks, the planner cannot estimate how many
candidates the GIN index returns, because the candidate tsquery is built per query. So even for
a narrow scope it picks a plan that looks up every candidate in chunks one by one (64ms with
100k chunks and a scope of 1k). With the columns in the store, it reads the scope first through
the filter btree, or combines that with the GIN index (0.5ms in the same case). fill and sync
keep the values current with pgsql.copy_filters.

The store belongs to this config, not to an index definition. Several definitions with the same
config share one table and its GIN index. Whether a row of the store is stale is decided by
comparing it with chunks.lexical_input_fp. There are two ways to fill the store.

- `fill`: fills the whole corpus outside the definition lock, committing per batch (adapter
  prepare)
- `sync`: brings only the given chunks up to date in the caller's transaction (adapter sync and
  the last step of rebuild)
"""

import json
import logging
from itertools import batched

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search import analyzers
from sergo_search.backends.postgres.config import Lexical
from sergo_search.config import dump
from sergo_search.models import FILTER_COLUMNS, IndexDef, fingerprint
from sergo_search.pgsql import (
    FP,
    LOCK_LEXICAL_STORE,
    copy_filters,
    create_filter_indexes,
    drop_tables_except,
    filter_columns_ddl,
    literal,
    store_lock,
    table_exists,
)
from sergo_search.runtime import Runtime

log = logging.getLogger(__name__)

TABLE_PREFIX = "chunk_lexical_"
TABLE_PATTERN = f"^{TABLE_PREFIX}{FP}$"

# Version of the column layout of the table, and an input of the store name. Raise it when the
# columns change. rebuild then fills a store under the new name and drops the old one. A store
# can be built again from chunks, so there is no migration code. Layout 2 added the filter
# columns
LAYOUT = 2

# (field, token kind) → ts_rank weight label. ts_rank takes its weight array in the order
# {D,C,B,A}, so the labels pair with the weight array in search. An analyzer that emits no aux
# uses only A (title) and D (body)
WEIGHT_LABELS = {
    ("title", "main"): "A",
    ("title", "aux"): "B",
    ("body", "aux"): "C",
    ("body", "main"): "D",
}

# Chunks analyzed and written at a time. The analyzer runs in parallel within this list. It is
# also the unit of commit, so an interrupted run keeps every batch it committed
BATCH = 1000


def table_name(lex: Lexical) -> str:
    """Builds the table name from the fingerprint of the config and LAYOUT.

    So a changed config gets a new table. The text search config is part of the fingerprint.
    """
    return f"{TABLE_PREFIX}{fingerprint({'lexical': dump(lex), 'layout': LAYOUT})}"


def gin_name(lex: Lexical) -> str:
    return f"ix_{table_name(lex)}_tsv"


async def query_text(lex: Lexical, query: str) -> str:
    """Returns the query text to pass to to_tsvector.

    With an analyzer it is the analyzed tokens. Without one it is the query as given.
    """
    if not lex.analyzer:
        return query
    (tokens,) = await analyzers.tokenize(lex.analyzer, [query])
    return analyzers.query_text(tokens)


async def create(conn: AsyncConnection, lex: Lexical) -> str:
    """Creates the table if it does not exist and returns its name.

    If it exists, only the name is returned and no DDL runs. This keeps rebuild from running
    DDL every time.
    """
    name = table_name(lex)
    if await table_exists(conn, name):
        return name
    await conn.execute(
        text(
            f"CREATE TABLE IF NOT EXISTS {name} (\n"
            "    chunk_id text PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,\n"
            "    lexical_input_fp text NOT NULL,\n"
            f"{filter_columns_ddl()}"
            "    tsv tsvector NOT NULL\n"
            ")"
        )
    )
    # The name is a fingerprint, so psql cannot tell which config it is. The config is
    # recorded as a COMMENT for that reason
    label = json.dumps(dump(lex), sort_keys=True, ensure_ascii=False)
    await conn.execute(text(f"COMMENT ON TABLE {name} IS {literal(label)}"))
    log.info("lexical store %s: created", name)
    return name


async def create_indexes(conn: AsyncConnection, lex: Lexical, *, force: bool) -> None:
    """Builds the GIN index and the filter column btree indexes of the store.

    Building once, after the store is fully filled, is faster. force builds only the GIN index
    again.
    """
    name, gin = table_name(lex), gin_name(lex)
    if force:
        await conn.execute(text(f"DROP INDEX IF EXISTS {gin}"))
    await conn.execute(text(f"CREATE INDEX IF NOT EXISTS {gin} ON {name} USING gin (tsv)"))
    await create_filter_indexes(conn, name)


async def _stale_ids(conn: AsyncConnection, name: str, ids: list[str] | None) -> list[str]:
    """Finds the chunks that need to be analyzed again.

    These are the chunks that are missing from the store or whose input changed. Without ids
    the whole corpus is searched.
    """
    scope = "" if ids is None else "AND c.id = ANY(:ids) "
    rows = await conn.execute(
        text(
            f"SELECT c.id FROM chunks c LEFT JOIN {name} s ON s.chunk_id = c.id "
            f"WHERE NOT c.skip_lexical {scope}"
            "AND (s.chunk_id IS NULL OR s.lexical_input_fp <> c.lexical_input_fp) ORDER BY c.id"
        ),
        {} if ids is None else {"ids": ids},
    )
    return [r.id for r in rows]


def _tsv_from_chunks(ts_config: str) -> str:
    """Builds the tsv expression that reads title and body straight from chunks (alias c).

    For a config with no analyzer. All tokens are main.
    """
    title, body = WEIGHT_LABELS["title", "main"], WEIGHT_LABELS["body", "main"]
    return (
        f"setweight(to_tsvector('{ts_config}', coalesce(c.title, '')), '{title}') "
        f"|| setweight(to_tsvector('{ts_config}', coalesce(c.lexical_text, c.text)), '{body}')"
    )


def _tsv_from_tokens(ts_config: str) -> str:
    """Builds the tsv expression from analyzed tokens, bound as :title_main, :body_aux and so on.

    The tokens of each field and kind get their label from WEIGHT_LABELS.
    """
    return " || ".join(
        f"setweight(to_tsvector('{ts_config}', :{field}_{kind}), '{label}')"
        for (field, kind), label in WEIGHT_LABELS.items()
    )


def _upsert_sql(name: str, rows: str) -> str:
    """Builds the statement that upserts rows into the store.

    rows is the SELECT or VALUES that yields chunk_id, lexical_input_fp, the filter columns and
    tsv, in that order.
    """
    cols = ", ".join(FILTER_COLUMNS)
    filter_updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in FILTER_COLUMNS)
    return (
        f"INSERT INTO {name} (chunk_id, lexical_input_fp, {cols}, tsv) {rows} "
        "ON CONFLICT (chunk_id) DO UPDATE SET "
        f"lexical_input_fp = EXCLUDED.lexical_input_fp, tsv = EXCLUDED.tsv, {filter_updates}"
    )


async def _upsert_in_sql(conn: AsyncConnection, lex: Lexical, ids: tuple[str, ...]) -> None:
    """Upserts the chunks with a tsv built inside SQL, without fetching the text into the app."""
    filter_values = ", ".join(f"c.{c}" for c in FILTER_COLUMNS)
    rows = (
        f"SELECT c.id, c.lexical_input_fp, {filter_values}, "
        f"{_tsv_from_chunks(lex.config)} FROM chunks c WHERE c.id = ANY(:ids)"
    )
    await conn.execute(text(_upsert_sql(table_name(lex), rows)), {"ids": list(ids)})


async def _analyzer_inputs(conn: AsyncConnection, ids: tuple[str, ...]) -> list:
    """Reads the title and body of the chunks, with the values that are stored beside the tsv."""
    rows = await conn.execute(
        text(
            f"SELECT c.id, c.lexical_input_fp, {', '.join(f'c.{c}' for c in FILTER_COLUMNS)}, "
            "coalesce(c.title, '') AS title, coalesce(c.lexical_text, c.text) AS body "
            "FROM chunks c WHERE c.id = ANY(:ids) ORDER BY c.id"
        ),
        {"ids": list(ids)},
    )
    return rows.all()


async def _upsert_analyzed(conn: AsyncConnection, lex: Lexical, ids: tuple[str, ...]) -> None:
    """Analyzes the chunks in the app and upserts them with a tsv built from the tokens."""
    inputs = await _analyzer_inputs(conn, ids)
    if not inputs:
        return
    # Titles and bodies go to the analyzer in one list, because it runs in parallel within
    # a list
    tokens = await analyzers.tokenize(
        lex.analyzer, [r.title for r in inputs] + [r.body for r in inputs]
    )
    titles, bodies = tokens[: len(inputs)], tokens[len(inputs) :]
    filter_binds = ", ".join(f":{c}" for c in FILTER_COLUMNS)
    rows = f"VALUES (:id, :fp, {filter_binds}, {_tsv_from_tokens(lex.config)})"
    await conn.execute(
        text(_upsert_sql(table_name(lex), rows)),
        [
            {
                "id": r.id,
                "fp": r.lexical_input_fp,
                **{c: getattr(r, c) for c in FILTER_COLUMNS},
                **{f"title_{kind}": title[kind] for kind in analyzers.KINDS},
                **{f"body_{kind}": body[kind] for kind in analyzers.KINDS},
            }
            for r, title, body in zip(inputs, titles, bodies, strict=True)
        ],
    )


async def _upsert_batch(conn: AsyncConnection, lex: Lexical, ids: tuple[str, ...]) -> None:
    """Builds the tsv of the chunks and upserts them into the store.

    The ts_rank weight labels are set as in WEIGHT_LABELS.
    """
    if lex.analyzer:
        await _upsert_analyzed(conn, lex, ids)
    else:
        await _upsert_in_sql(conn, lex, ids)


async def _drop_skipped(conn: AsyncConnection, name: str, ids: list[str] | None) -> None:
    """Deletes the rows of chunks that have skip_lexical set.

    The rows of chunks deleted from chunks are already gone through the FK CASCADE.
    """
    scope = "" if ids is None else "AND s.chunk_id = ANY(:ids)"
    await conn.execute(
        text(
            f"DELETE FROM {name} s USING chunks c "
            f"WHERE s.chunk_id = c.id AND c.skip_lexical {scope}"
        ),
        {} if ids is None else {"ids": ids},
    )


async def _stale_after_cleanup(
    conn: AsyncConnection, name: str, ids: list[str] | None
) -> list[str]:
    """Applies the changes that need no analysis and returns the chunks that need it.

    A chunk whose filter values alone changed, as in a folder move, keeps its lexical_input_fp
    and is not analyzed again: only its filter values are copied. Without ids the whole corpus
    is covered.
    """
    await copy_filters(conn, name, ids)
    await _drop_skipped(conn, name, ids)
    return await _stale_ids(conn, name, ids)


async def _upsert_committing_per_batch(rt: Runtime, lex: Lexical, stale: list[str]) -> int:
    """Analyzes and upserts the chunks, one transaction per batch. Returns how many it did."""
    name = table_name(lex)
    done = 0
    for ids in batched(stale, BATCH):
        async with rt.db.begin() as conn:
            await _upsert_batch(conn, lex, ids)
        done += len(ids)
        log.info("lexical store %s: analyzed %d/%d", name, done, len(stale))
    return done


async def fill(rt: Runtime, lex: Lexical) -> int:
    """Brings the store up to date with the whole corpus and returns the number of chunks analyzed.

    Commits per batch. Takes the store lock so that two callers do not fill the same store at
    once. The analyzer is CPU-heavy, so this is called outside the definition lock (adapter
    prepare).
    """
    name = table_name(lex)
    async with store_lock(rt.db, LOCK_LEXICAL_STORE, name):
        # The table is created inside the lock too: of two concurrent CREATE TABLE IF NOT
        # EXISTS, one fails with a duplicate key. It gets its own transaction for the same
        # reason as dense_store._refresh: a CREATE with an FK takes a lock on chunks
        async with rt.db.begin() as conn:
            await create(conn, lex)
        async with rt.db.begin() as conn:
            stale = await _stale_after_cleanup(conn, name, None)
        if not stale:
            return 0
        log.info("lexical store %s: %d chunks to analyze", name, len(stale))
        return await _upsert_committing_per_batch(rt, lex, stale)


async def sync(conn: AsyncConnection, lex: Lexical, ids: list[str] | None) -> int:
    """Brings the store up to date in the caller's transaction.

    Returns the number of chunks analyzed. Without ids the whole corpus is synced. If the store
    does not exist, it is not created and 0 is returned: the config of the definition changed
    and it is waiting for a rebuild. Only fill creates the store, inside the store lock.
    Creating it here, with only the definition lock held, would collide with the CREATE of a
    concurrent fill.
    """
    name = table_name(lex)
    if not await table_exists(conn, name):
        log.debug("lexical store %s: missing, left to rebuild", name)
        return 0
    stale = await _stale_after_cleanup(conn, name, ids)
    for batch in batched(stale, BATCH):
        await _upsert_batch(conn, lex, batch)
    return len(stale)


def used_stores(defs: list[IndexDef]) -> set[str]:
    """Collects the names of the stores that the Postgres definitions use.

    A store belongs to a config, not to a definition. So only the full list of definitions
    tells whether a store is in use.
    """
    return {table_name(d.index_config.lexical) for d in defs if d.backend == "postgres"}


async def drop_unused(conn: AsyncConnection, keep: set[str]) -> list[str]:
    return await drop_tables_except(conn, TABLE_PATTERN, keep, "lexical store")
