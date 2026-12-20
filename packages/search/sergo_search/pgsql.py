"""Postgres helpers: the SQL fragments and advisory locks that the store modules share.

An advisory lock is taken on two integer keys, (kind, hashtext(name)). Because the kinds are
separate, a definition name and a table name that hash to the same value do not wait on each
other's lock.

When both locks are needed, always take the definition lock first and the store lock second.
Holding a store lock while waiting for a definition lock deadlocks if the holder of the
definition lock is waiting, on another connection, for that store lock. The wait is spread over
two connections, so Postgres cannot detect the deadlock.
"""

import logging
import re
from collections.abc import AsyncGenerator, Iterable
from contextlib import asynccontextmanager
from typing import Any, Literal

from sqlalchemy import Table, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from sergo_search.models import FILTER_COLUMNS
from sergo_search.tables import chunks

log = logging.getLogger(__name__)

# Lock kinds. The definition lock is taken by rebuild, drop and step 2 of sync, and only sync
# does not wait for it. A store lock is taken by whoever creates a store and fills all of it, or
# builds an index (GIN, HNSW, filter btree) or the df statistics on it. Sync of a lexical store
# only upserts the changed chunks under the definition lock, so it takes no store lock
LOCK_INDEX_DEF = 1
LOCK_DENSE_STORE = 2
LOCK_LEXICAL_STORE = 3

# An 8-character fingerprint. Goes into the regexes that select dynamic table and index names
FP = "[0-9a-f]{8}"
_FP_RE = re.compile(f"^{FP}$")


def check_fp(fp: str) -> str:
    """Checks the shape of a fingerprint that goes into SQL as part of a name.

    A fingerprint is hex, so a real one always passes.
    """
    if not _FP_RE.match(fp):
        raise ValueError(f"bad fingerprint {fp!r}")
    return fp


def literal(s: str) -> str:
    """Returns a SQL string literal, for places that take no bind parameter such as COMMENT ON."""
    return "'" + s.replace("'", "''") + "'"


def vector_literal(v: list[float]) -> str:
    return "[" + ",".join(map(str, v)) + "]"


def array_literal(v: list[float]) -> str:
    return "{" + ",".join(map(str, v)) + "}"


# The pgvector version the Postgres backend needs to serve dense search. halfvec came in 0.7,
# and hnsw.iterative_scan, used by filtered dense search, in 0.8
PGVECTOR_MIN = (0, 8)


def _major_minor(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", version)[:2])


async def pgvector_problem(conn: AsyncConnection, *, create: bool = True) -> str | None:
    """Returns why pgvector cannot be used, or None when it can.

    When the extension is not created yet and `create` is set, this tries to create it. Stock
    Postgres does not ship the extension, and a managed Postgres may not grant the right to
    create it, so a failed attempt comes back as the reason. Without pgvector the dense store
    holds real[] (dense_store) and the Postgres backend does no dense search.
    """
    row = (
        await conn.execute(
            text(
                "SELECT "
                "(SELECT extversion FROM pg_extension WHERE extname = 'vector') AS installed, "
                "EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') AS available"
            )
        )
    ).one()
    version = row.installed
    if version is None:
        if not row.available:
            return "pgvector isn't installed on this Postgres server"
        if not create:
            return "pgvector is available but not created in this database"
        version, failure = await _create_pgvector(conn)
        if version is None:
            return f"pgvector couldn't be created: {failure}"
    if _major_minor(version) < PGVECTOR_MIN:
        return f"pgvector {version} is older than {'.'.join(map(str, PGVECTOR_MIN))}"
    return None


async def _create_pgvector(conn: AsyncConnection) -> tuple[str | None, str | None]:
    """Tries to create the extension. Returns (version now installed, why the attempt failed).

    The attempt runs in a savepoint, so a failure does not abort the caller's transaction. The
    version is read again afterwards even when the attempt failed: when two sessions create the
    extension at once, the later one fails on a duplicate key, yet the extension exists.
    """
    failure = None
    try:
        async with conn.begin_nested():
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    except DBAPIError as e:
        failure = str(e.orig).splitlines()[0]
    version = await conn.scalar(
        text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
    )
    if version is not None and failure is None:
        log.info("created pgvector %s", version)
    return version, failure


# The two integer keys of an advisory lock, as SQL. Binds: kind (a LOCK_* value) and name
_LOCK_KEY = "CAST(:kind AS int), hashtext(:name)"


async def lock_index_def(conn: AsyncConnection, index_name: str) -> None:
    """Takes the transaction lock of one index definition.

    If a rebuild and a sync overlap, sync writes to the old generation and acks, and that change
    is missing from the new generation. So every writer to an index reloads the definition and
    writes under this lock.
    """
    await conn.execute(
        text(f"SELECT pg_advisory_xact_lock({_LOCK_KEY})"),
        {"kind": LOCK_INDEX_DEF, "name": index_name},
    )


async def try_lock_index_def(conn: AsyncConnection, index_name: str) -> bool:
    """Tries to take the same lock as lock_index_def without waiting. Returns whether it did.

    Sync uses this. A rebuild holds the lock for its whole bulk load, and waiting for it would
    also stall sync for every other definition.
    """
    return await conn.scalar(
        text(f"SELECT pg_try_advisory_xact_lock({_LOCK_KEY})"),
        {"kind": LOCK_INDEX_DEF, "name": index_name},
    )


@asynccontextmanager
async def store_lock(db: AsyncEngine, kind: int, table: str) -> AsyncGenerator[None]:
    """Holds a session lock on one store while it is being filled.

    It keeps two writers filling the same store from embedding or analyzing the same chunk
    twice. A fill commits after every batch, so this is a session lock on a dedicated connection
    and not a transaction lock.
    """
    async with db.connect() as conn:
        params = {"kind": kind, "name": table}
        got = await conn.scalar(text(f"SELECT pg_try_advisory_lock({_LOCK_KEY})"), params)
        if not got:
            log.info("%s: waiting for another writer", table)
            await conn.execute(text(f"SELECT pg_advisory_lock({_LOCK_KEY})"), params)
        await conn.commit()
        try:
            yield
        finally:
            await conn.execute(text(f"SELECT pg_advisory_unlock({_LOCK_KEY})"), params)
            await conn.commit()


def filter_columns_ddl() -> str:
    """Returns the CREATE TABLE fragment for the filter columns a store copies.

    The columns are models.FILTER_COLUMNS, and nullability follows chunks. Every line ends with
    a comma, so another column has to follow.
    """
    return "".join(
        f"    {c} text{'' if chunks.c[c].nullable else ' NOT NULL'},\n" for c in FILTER_COLUMNS
    )


async def copy_filters(conn: AsyncConnection, table: str, ids: list[str] | None) -> int:
    """Copies the filter values of chunks into a store and returns how many rows it changed.

    A chunk whose filter values alone changed, as when its folder is moved, does not count as
    stale in the store, so the values are brought in line here. Only rows that differ are
    written, because a rewritten row is also inserted again into the indexes on the table (GIN,
    HNSW). With ids of None, the whole corpus is covered.
    """
    sets = ", ".join(f"{c} = c.{c}" for c in FILTER_COLUMNS)
    old = ", ".join(f"s.{c}" for c in FILTER_COLUMNS)
    new = ", ".join(f"c.{c}" for c in FILTER_COLUMNS)
    scope = "" if ids is None else "AND c.id = ANY(:ids) "
    result = await conn.execute(
        text(
            f"UPDATE {table} s SET {sets} FROM chunks c WHERE s.chunk_id = c.id {scope}"
            f"AND ({old}) IS DISTINCT FROM ({new})"
        ),
        {} if ids is None else {"ids": ids},
    )
    return result.rowcount


async def create_filter_indexes(conn: AsyncConnection, table: str) -> None:
    """Creates a btree index on each filter column of a store.

    The names follow the convention in tables: ix_<table>_<column>.
    """
    for col in FILTER_COLUMNS:
        await conn.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{table}_{col} ON {table} ({col})"))


async def table_exists(conn: AsyncConnection, name: str) -> bool:
    return bool(await conn.scalar(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": name}))


async def insert_unless_exists(conn: AsyncConnection, table: Table, values: dict[str, Any]) -> bool:
    """Inserts a row keyed by `id`. Returns False, writing nothing, when the id is taken.

    RETURNING tells whether the row went in: psycopg reports a rowcount of -1 for
    ON CONFLICT DO NOTHING.
    """
    stmt = (
        insert(table)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["id"])
        .returning(table.c.id)
    )
    return (await conn.execute(stmt)).first() is not None


async def drop_tables_except(
    conn: AsyncConnection, pattern: str, keep: Iterable[str], what: str
) -> list[str]:
    """Drops this schema's tables that match pattern and are not in keep. Returns their names."""
    return await _drop_except(conn, "TABLE", pattern, keep, what)


async def drop_indexes_except(
    conn: AsyncConnection, pattern: str, keep: Iterable[str], what: str
) -> list[str]:
    """Drops this schema's indexes that match pattern and are not in keep. Returns their names."""
    return await _drop_except(conn, "INDEX", pattern, keep, what)


# The catalog view that lists each kind of object, and its name column
_CATALOG = {"TABLE": ("pg_tables", "tablename"), "INDEX": ("pg_indexes", "indexname")}


async def _drop_except(
    conn: AsyncConnection,
    kind: Literal["TABLE", "INDEX"],
    pattern: str,
    keep: Iterable[str],
    what: str,
) -> list[str]:
    """Drops the tables or indexes that match pattern and are not in keep. Returns their names.

    `what` names the objects in the log line (dense store, lexical store and so on).
    """
    view, name_column = _CATALOG[kind]
    keep = set(keep)
    rows = await conn.execute(
        text(
            f"SELECT {name_column} FROM {view} "
            f"WHERE schemaname = current_schema() AND {name_column} ~ :re"
        ),
        {"re": pattern},
    )
    dropped = []
    for (name,) in rows.all():
        if name not in keep:
            await conn.execute(text(f"DROP {kind} {name}"))
            log.info("dropped unused %s %s", what, name)
            dropped.append(name)
    return dropped
