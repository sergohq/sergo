"""Loads, creates and drops index definitions, and runs the steps around an adapter's rebuild.

Settings live only in the database. Whether a rebuild is needed follows from comparing two
fingerprints: desired_index_fp is that of the current settings, and applied_index_fp is that of
the settings the last finished rebuild used.

Nothing records what was changed and when, so there is no record that can drift from reality.
Change a setting and change it back, and the fingerprint is back too, so there is nothing left
to do. The fingerprints are listed in models.

What answers queries and how settings are applied is up to the adapter. This module only tells
the adapter to apply the current settings and records their fingerprint.

A function that takes `rt` opens its own transactions, and one that takes `conn` runs inside the
caller's transaction. The `rt` functions use several transactions per call (a commit per batch,
locks), so they cannot be wrapped in one transaction.
"""

import json
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.orm import aliased

from sergo_search import backends, dense_store, rerankers
from sergo_search.config import build, dump, merge, parse
from sergo_search.errors import AlreadyExists, ConfigError, NotFound, SearchError
from sergo_search.models import EMBEDDER_COLUMNS, RERANKER_COLUMNS, Embedder, IndexDef, Reranker
from sergo_search.pgsql import insert_unless_exists, lock_index_def, pgvector_problem
from sergo_search.runtime import Runtime
from sergo_search.tables import check_identifier, embedders, index_defs
from sergo_search.tables import rerankers as rerankers_table

log = logging.getLogger(__name__)

# Keeps every later search from queueing up while a DROP waits for a long query. Past this
# time, rebuild leaves the cleanup to the next rebuild, and drop fails without dropping anything
DROP_LOCK_TIMEOUT = "5s"

# embedders is joined twice, as dense and as sparse, so it needs aliases
_dense = aliased(embedders, name="dense")
_sparse = aliased(embedders, name="sparse")
# The reranker has no FK: an id inside query_defaults names it. It is read in the same query
# that loads the definition
_reranker_id = index_defs.c.query_defaults[("rerank", "reranker")].astext


def defaults(backend: str) -> dict:
    """Returns the defaults of a new definition: index_config and query_defaults."""
    cfg = backends.config(backend)
    return {
        "index_config": dump(cfg.IndexConfig()),
        "query_defaults": dump(cfg.QueryDefaults()),
    }


def _select_definitions() -> Select:
    """Returns the query that reads definitions together with their embedder and reranker rows.

    The columns of a joined row are labeled <prefix>_<column>, with the prefix dense, sparse or
    reranker. All of them are NULL when the definition has no such row.
    """
    labeled = [
        alias.c[col].label(f"{alias.name}_{col}")
        for alias in (_dense, _sparse)
        for col in EMBEDDER_COLUMNS
    ]
    labeled += [rerankers_table.c[col].label(f"reranker_{col}") for col in RERANKER_COLUMNS]
    return select(index_defs, *labeled).select_from(
        index_defs.outerjoin(_dense, _dense.c.id == index_defs.c.dense_embedder_id)
        .outerjoin(_sparse, _sparse.c.id == index_defs.c.sparse_embedder_id)
        .outerjoin(rerankers_table, rerankers_table.c.id == _reranker_id)
    )


def _embedder_from_row(row, prefix: str) -> Embedder | None:
    if row[f"{prefix}_id"] is None:
        return None
    return Embedder(**{k: row[f"{prefix}_{k}"] for k in EMBEDDER_COLUMNS})


def _reranker_from_row(row) -> Reranker | None:
    if row["reranker_id"] is None:
        return None
    return Reranker(**{k: row[f"reranker_{k}"] for k in RERANKER_COLUMNS})


def _definition_from_row(row) -> IndexDef:
    """Builds an IndexDef from a row of _select_definitions.

    Raises ConfigError when the current settings models cannot read the stored settings.
    """
    index_name, cfg = row["id"], backends.config(row["backend"])
    return IndexDef(
        id=index_name,
        backend=row["backend"],
        dense_embedder=_embedder_from_row(row, "dense"),
        sparse_embedder=_embedder_from_row(row, "sparse"),
        index_config=parse(cfg.IndexConfig, row["index_config"], f"{index_name}.index_config"),
        query_defaults=parse(
            cfg.QueryDefaults, row["query_defaults"], f"{index_name}.query_defaults"
        ),
        applied_index_fp=row["applied_index_fp"],
        reranker=_reranker_from_row(row),
    )


async def load(conn: AsyncConnection, index_name: str) -> IndexDef:
    """Returns one index definition.

    Raises NotFound when no definition has that name, and ConfigError when its stored settings
    are unreadable.
    """
    stmt = _select_definitions().where(index_defs.c.id == index_name)
    row = (await conn.execute(stmt)).mappings().first()
    if row is None:
        raise NotFound(f"no index definition named {index_name}")
    return _definition_from_row(row)


async def load_all(conn: AsyncConnection) -> list[IndexDef]:
    """Returns every index definition in creation order. Raises ConfigError if any is unreadable.

    Used by sync and by the cleanup that decides which stores to keep. Neither may drop a store
    that an unreadable definition uses, or ack a change that such a definition still needs.
    """
    defs, unreadable = await load_readable(conn)
    if unreadable:
        raise ConfigError(next(iter(unreadable.values())))
    return defs


async def load_readable(conn: AsyncConnection) -> tuple[list[IndexDef], dict[str, str]]:
    """Returns the readable definitions in creation order, and the rest as {name: error}.

    Removing or renaming a key in a settings model makes old rows unreadable
    (sergo_search.config). One such row should not stop read-only work such as listing
    definitions or printing a warning.
    """
    stmt = _select_definitions().order_by(index_defs.c.created_at, index_defs.c.id)
    defs, unreadable = [], {}
    for row in (await conn.execute(stmt)).mappings().all():
        try:
            defs.append(_definition_from_row(row))
        except ConfigError as e:
            unreadable[row["id"]] = str(e)
    return defs, unreadable


async def _check_embedder(conn: AsyncConnection, embedder_id: str | None, kind: str) -> None:
    """Checks that the embedder a new definition names exists and is of the given kind."""
    if embedder_id is None:
        return
    found = await conn.scalar(select(embedders.c.kind).where(embedders.c.id == embedder_id))
    if found is None:
        raise NotFound(f"no embedder named {embedder_id}")
    if found != kind:
        raise ConfigError(f"embedder {embedder_id} is {found}, cannot be the {kind} embedder")


async def _require_pgvector(
    conn: AsyncConnection, index_name: str, backend: str, *, has_dense_embedder: bool
) -> None:
    """Raises ConfigError when a Postgres definition with a dense embedder has no usable pgvector.

    Dense search on the Postgres backend runs on pgvector, so this stops before a definition is
    created or anything is embedded. A remote backend only reads the dense store as a source and
    does not need pgvector (dense_store).
    """
    if backend != "postgres" or not has_dense_embedder:
        return
    if problem := await pgvector_problem(conn):
        raise ConfigError(
            f"{index_name}: dense search on Postgres needs pgvector — {problem}. "
            "The opensearch backend can search the vectors without it"
        )


async def create(
    conn: AsyncConnection,
    index_name: str,
    backend: str,
    *,
    dense_embedder: str | None = None,
    sparse_embedder: str | None = None,
    index_config: dict | None = None,
    query_defaults: dict | None = None,
) -> IndexDef:
    """Registers an index definition.

    The given settings are deep-merged over the backend defaults and the whole result is stored.
    For example, query_defaults={"dense": {"weight": 0.5}} only changes the dense weight and
    leaves everything else at its default. To compare settings, do not edit a definition: create
    another one under a different name. applied_index_fp is filled in by rebuild.
    """
    check_identifier(index_name, "index id")
    await _check_embedder(conn, dense_embedder, "dense")
    await _check_embedder(conn, sparse_embedder, "sparse")
    has_dense_embedder = dense_embedder is not None
    await _require_pgvector(conn, index_name, backend, has_dense_embedder=has_dense_embedder)
    cfg = backends.config(backend)
    index_model = build(cfg.IndexConfig, index_config, f"{index_name}.index_config")
    defaults_model = build(cfg.QueryDefaults, query_defaults, f"{index_name}.query_defaults")
    await _check_query_defaults(
        conn, index_name, defaults_model, has_dense_embedder=has_dense_embedder
    )
    if has_dense_embedder and not defaults_model.dense.active:
        # Rebuild embeds the whole corpus, yet queries do not use the vectors. Allowed, because
        # filling the vectors ahead of time is a valid use
        log.warning(
            "index %s: dense embedder %s is set but dense weight is 0", index_name, dense_embedder
        )
    settings = {"index_config": dump(index_model), "query_defaults": dump(defaults_model)}
    row = {
        "id": index_name,
        "backend": backend,
        "dense_embedder_id": dense_embedder,
        "sparse_embedder_id": sparse_embedder,
        **settings,
    }
    if not await insert_unless_exists(conn, index_defs, row):
        raise AlreadyExists(f"index definition {index_name} already exists")
    d = await load(conn, index_name)
    if backend == "postgres" and d.dense_embedder:
        await _warn_shared_hnsw(conn, d)
    log.info("index %s: created (backend=%s, dense=%s)", index_name, backend, dense_embedder)
    log.debug("index %s: %s", index_name, json.dumps(settings, sort_keys=True, ensure_ascii=False))
    return d


async def _check_query_defaults(
    conn: AsyncConnection, index_name: str, query_defaults: Any, *, has_dense_embedder: bool
) -> None:
    """Checks parsed query_defaults against the rest of the definition, on create and on update.

    query_defaults is the backend's QueryDefaults model. Raises NotFound when it names a
    reranker that is not registered.
    """
    if query_defaults.dense.active and not has_dense_embedder:
        raise ConfigError(f"{index_name}: dense has weight > 0 but no dense embedder")
    if query_defaults.rerank.active:
        await rerankers.load(conn, query_defaults.rerank.reranker)


async def update_query_defaults(conn: AsyncConnection, index_name: str, changes: dict) -> IndexDef:
    """Changes the query-time settings. changes is deep-merged over the current values.

    query_defaults is not part of the index fingerprint, so no rebuild is needed and the change
    applies from the next query. It goes through the same checks as on create. Build-time
    settings (backend, embedders, index_config) cannot be changed here: create a definition
    under another name and build that (see README.md on changing settings).
    """
    d = await load(conn, index_name)
    cfg = backends.config(d.backend)
    merged = merge(dump(d.query_defaults), changes)
    changed = parse(cfg.QueryDefaults, merged, f"{index_name}.query_defaults")
    await _check_query_defaults(
        conn, index_name, changed, has_dense_embedder=d.dense_embedder is not None
    )
    await conn.execute(
        update(index_defs)
        .where(index_defs.c.id == index_name)
        .values(query_defaults=dump(changed))
    )
    log.info(
        "index %s: query defaults changed %s",
        index_name,
        json.dumps(changes, sort_keys=True, ensure_ascii=False),
    )
    return await load(conn, index_name)


async def _warn_shared_hnsw(conn: AsyncConnection, d: IndexDef) -> None:
    """Warns when one dense store gets HNSW indexes with different parameters.

    The planner decides which index a query uses, so this only warns and does not refuse.
    """
    from sergo_search.backends.postgres.write import hnsw_name

    mine = hnsw_name(d)
    # Only a warning, so unreadable definitions are skipped
    defs, _ = await load_readable(conn)
    for other in defs:
        same_store = (
            other.id != d.id
            and other.backend == "postgres"
            and other.dense_embedder
            and dense_store.table_name(other.dense_embedder)
            == dense_store.table_name(d.dense_embedder)
        )
        if same_store and hnsw_name(other) != mine:
            log.warning(
                "index %s: %s uses the same vector store with other HNSW parameters; "
                "the planner picks either index",
                d.id,
                other.id,
            )


async def rebuild(rt: Runtime, index_name: str, *, force: bool = False) -> str:
    """Brings a definition's physical index in line with its settings and with chunks.

    Returns the desired_index_fp it applied.

    1. Fills the dense store and runs the adapter's prepare. Every batch is committed, so an
       interrupted run can continue. Embedding and the Postgres store preparation happen here
    2. Under the definition lock, reloads the definition, applies the current settings with the
       adapter's rebuild and writes applied_index_fp. The OpenSearch bulk load is in this step
       too, so it scales with the corpus, and sync holds this definition's chunks meanwhile
       (sync.py)
    3. After the commit, drops the old physical index and unused stores in a separate
       transaction

    The adapter decides what to create and how to switch over. The old index answers while the
    new settings are applied, and if the process dies midway applied_index_fp stays as it was.

    Step 3 is separate to avoid a deadlock. Dropping the old index in the same transaction makes
    this side wait for ACCESS EXCLUSIVE on the old index while a query reading that index waits
    for ACCESS SHARE on chunks, and each blocks the other.
    """
    d = await _prepare_rebuild(rt, index_name, force=force)
    desired = d.desired_index_fp
    d = await _apply_rebuild(rt, index_name, desired, force=force)
    await _drop_stale(rt, d)
    log.info("index %s: ready (index fp %s)", index_name, desired)
    return desired


async def _prepare_rebuild(rt: Runtime, index_name: str, *, force: bool) -> IndexDef:
    """Step 1 of rebuild: fills the dense store and runs the adapter's prepare.

    Returns the definition that was prepared for.
    """
    async with rt.db.begin() as conn:
        d = await load(conn, index_name)
        # Stop before embedding if pgvector is gone (the database was moved to another server,
        # for one)
        await _require_pgvector(
            conn, index_name, d.backend, has_dense_embedder=d.dense_embedder is not None
        )
    if d.dense_embedder:
        await dense_store.fill(rt, d.dense_embedder)
    await backends.module(d.backend).prepare(rt, d, force=force)
    return d


async def _apply_rebuild(
    rt: Runtime, index_name: str, prepared_fp: str, *, force: bool
) -> IndexDef:
    """Step 2 of rebuild: applies the settings under the definition lock and records them.

    prepared_fp is the desired_index_fp that step 1 prepared for. Raises ConfigError when the
    settings changed since. Returns the definition that was applied.
    """
    async with rt.db.begin() as conn:
        # The same lock sync takes. If the two overlapped, sync would write to the old
        # generation and ack, and that change would be missing from the new generation
        await lock_index_def(conn, index_name)
        d = await load(conn, index_name)
        if d.desired_index_fp != prepared_fp:
            raise ConfigError(f"index {index_name} changed during rebuild; run it again")
        await backends.module(d.backend).rebuild(rt, conn, d, force=force)
        await conn.execute(
            update(index_defs)
            .where(index_defs.c.id == index_name)
            .values(applied_index_fp=prepared_fp, built_at=func.now())
        )
    return d


@asynccontextmanager
async def _drop_transaction(rt: Runtime, index_name: str) -> AsyncGenerator[AsyncConnection]:
    """Opens a transaction for dropping physical indexes and stores of one definition.

    It holds the definition lock. A DROP queued behind a long query blocks every query after it,
    so a DROP in this transaction waits only DROP_LOCK_TIMEOUT for its table lock and then
    fails with an error that _lock_conflict recognizes.
    """
    async with rt.db.begin() as conn:
        await lock_index_def(conn, index_name)
        await conn.exec_driver_sql(f"SET LOCAL lock_timeout = '{DROP_LOCK_TIMEOUT}'")
        yield conn


def _lock_conflict(e: DBAPIError) -> bool:
    """Returns whether a DROP failed because a query was holding a table lock.

    The SQLSTATE is then 55P03 lock_not_available (lock_timeout) or 40P01 deadlock_detected.
    """
    return getattr(e.orig, "sqlstate", None) in ("55P03", "40P01")


async def _drop_stale(rt: Runtime, d: IndexDef) -> None:
    """Drops the old physical index and the stores nothing uses.

    The adapter decides what to keep, under the lock, by looking at what actually answers
    queries. If another rebuild switched the serving index in the meantime, what is kept is the
    one serving now, not the one this rebuild made. When the lock is not acquired within the
    timeout, the cleanup is left to the next rebuild. The same goes when a definition is
    unreadable, because there is no telling which stores it uses. The rebuild has already
    committed, so neither case makes it fail.
    """
    try:
        async with _drop_transaction(rt, d.id) as conn:
            defs, unreadable = await load_readable(conn)
            if unreadable:
                log.warning(
                    "index %s: stale indexes kept, unreadable definitions: %s",
                    d.id,
                    "; ".join(unreadable.values()),
                )
                return
            await backends.module(d.backend).drop_stale(rt, conn, d, defs)
    except DBAPIError as e:
        if not _lock_conflict(e):
            raise
        log.warning("index %s: stale indexes kept, a query held a lock: %s", d.id, e.orig)


async def drop(rt: Runtime, index_name: str) -> None:
    """Drops a definition and its physical index, then the stores no definition uses any more.

    Dense stores are kept. The row delete commits after the remote index is deleted, so if the
    commit fails and the row stays, a rebuild builds the index again. If any remaining
    definition is unreadable, nothing is dropped and ConfigError is raised, because there is no
    telling which stores that definition uses.
    """
    try:
        async with _drop_transaction(rt, index_name) as conn:
            d = await load(conn, index_name)
            await conn.execute(delete(index_defs).where(index_defs.c.id == index_name))
            rest = await load_all(conn)
            await backends.module(d.backend).drop_stale(rt, conn, d, rest)
    except DBAPIError as e:
        if not _lock_conflict(e):
            raise
        raise SearchError(
            f"index {index_name}: a query held a lock, nothing dropped; try again"
        ) from e
    log.info("index %s: dropped", index_name)
