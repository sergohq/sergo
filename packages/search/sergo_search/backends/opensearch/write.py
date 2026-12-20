"""OpenSearch physical index: one fixed alias per definition, kept in step with chunks.

The index is remote, so it needs a copy. It cannot be joined with Postgres, so the text and the
filter values have to be in each document. Only the vectors are not computed again: they are
read from the dense store (chunk_dense_<fp>) and loaded as they are. So loading everything
again after a mapping change does not call the embedder.

Queries and sync go to the alias. The actual index is the generation behind it (names.py), and
each rebuild prepares a new generation and then moves the alias. A backend that keeps a copy
cannot answer queries while one index is emptied and filled again, which is why the alias sits
in between. A new generation is prepared in one of two ways.

    clone       when build_fp equals that of the current generation and only similarity differs.
                Documents are not loaded again: the new similarity is set on a copy that reuses
                the segments
    full load   every other case. A new index is created and all chunks are loaded

clone is limited to the BM25 values, because a change of analyzer, synonyms or mapping changes
the indexed tokens or the query analysis. similarity and analyzers cannot be changed on an open
index, so nothing is edited in place. Whether to clone is decided from the name (build_fp) and
the settings (similarity) of the actual generation. The applied_index_fp recorded in the DB is
not consulted.

mapping.py builds the body of a generation (analyzers and mapping) and build_fp.

rebuild is called inside a pg transaction, but it writes to the remote. If the pg side rolls
back, an index that was already created stays. An index that the alias was never moved to gets
no queries, and the next drop_stale deletes it.
"""

import logging
from typing import NamedTuple

from opensearchpy.helpers import async_bulk
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search import dense_store
from sergo_search.backends.opensearch import names
from sergo_search.backends.opensearch.client import ADMIN_TIMEOUT
from sergo_search.backends.opensearch.lexical import Similarity
from sergo_search.backends.opensearch.mapping import body, build_fp
from sergo_search.config import dump
from sergo_search.models import FILTER_COLUMNS, IndexDef
from sergo_search.runtime import Runtime

log = logging.getLogger(__name__)

# Documents per bulk request. Each document carries a vector, so a request gets large quickly
BULK_SIZE = 500


class _Generation(NamedTuple):
    """One generation of a definition, as the cluster lists it."""

    # Index name: phys-<db>-<name>-<build_fp>-<n> (names.py)
    name: str
    build_fp: str
    n: int
    # Aliases attached to the index. The generation that answers queries carries the alias
    # of the definition
    aliases: list[str]


def _page_sql(d: IndexDef, *, scoped: bool) -> str:
    """Builds the statement that reads one page of chunks after :last, each with its vector.

    The vector comes from the dense store and is NULL for a chunk with no row there
    (skip_dense). A chunk with skip_lexical gets no title and body. With scoped, only the
    chunks in :ids are read.
    """
    cols = ", ".join(f"c.{col}" for col in FILTER_COLUMNS)
    if d.dense_embedder:
        store = dense_store.table_name(d.dense_embedder)
        vec_select = "v.vec::real[] AS vec"
        vec_join = f"LEFT JOIN {store} v ON v.chunk_id = c.id"
    else:
        vec_select, vec_join = "NULL::real[] AS vec", ""
    scope = "c.id = ANY(:ids) AND " if scoped else ""
    return (
        f"SELECT c.id, {cols}, {vec_select}, "
        "CASE WHEN c.skip_lexical THEN NULL ELSE c.title END AS title, "
        "CASE WHEN c.skip_lexical THEN NULL "
        "     ELSE coalesce(c.lexical_text, c.text) END AS body "
        f"FROM chunks c {vec_join} "
        f"WHERE {scope}c.id > :last ORDER BY c.id LIMIT :n"
    )


def _index_action(row, target: str) -> dict:
    """Builds the bulk action that indexes one chunk into target.

    A missing vector and a zero vector are both left out. An embedder returns a zero vector
    for a chunk with no characters. It has no direction, so a knn_vector in cosine space
    rejects it, and that one document fails the whole bulk request. The cosine HNSW of
    pgvector does not index zero vectors either.
    """
    source = {"title": row.title, "body": row.body}
    source.update({col: getattr(row, col) for col in FILTER_COLUMNS})
    if row.vec is not None and any(row.vec):
        source["vec"] = row.vec
    return {"_index": target, "_id": row.id, "_source": source}


async def _documents(conn: AsyncConnection, d: IndexDef, target: str, ids: list[str] | None = None):
    """Yields the documents for a bulk request, one at a time.

    Joins chunks with the dense store to build each whole document. Keyset paging is used so
    that no cursor stays open.

    With ids, only those chunks are yielded. An id that is not in chunks yields nothing, so the
    caller treats that id as deleted.
    """
    sql = text(_page_sql(d, scoped=ids is not None))
    scope_params = {} if ids is None else {"ids": ids}
    last = ""
    while True:
        page = await conn.execute(sql, {"last": last, "n": BULK_SIZE, **scope_params})
        rows = page.all()
        if not rows:
            return
        for row in rows:
            yield _index_action(row, target)
        last = rows[-1].id


async def _generations(os_client, db: str, index_name: str) -> list[_Generation]:
    """Lists the generations of this definition that exist in the cluster."""
    pattern = names.generation_pattern(db, index_name)
    found = await os_client.indices.get(
        index=f"{names.alias(db, index_name)}-*", expand_wildcards="all"
    )
    generations = []
    for name, info in found.items():
        if m := pattern.match(name):
            generations.append(_Generation(name, m[1], int(m[2]), list(info["aliases"])))
    return generations


async def _similarity(os_client, generation: str) -> Similarity | None:
    """Reads the similarity that is actually set on the generation.

    Returns None when it is not in the shape this module sets.
    """
    res = await os_client.indices.get_settings(index=generation)
    raw = res[generation]["settings"]["index"].get("similarity", {}).get("default")
    try:
        # The engine returns the numbers as strings. The model parses them to float
        return Similarity.model_validate(raw)
    except ValidationError:
        return None


async def _only_similarity_differs(
    os_client, source: _Generation, fp: str, similarity: Similarity
) -> bool:
    """Returns True if source differs from the wanted config (fp, similarity) in similarity only.

    That is the one case a clone covers. An equal similarity returns False as well: the config
    is unchanged, and rebuild then loads everything again to catch up with chunks.
    """
    if source.build_fp != fp:
        return False
    current = await _similarity(os_client, source.name)
    return current is not None and current != similarity


async def _full_load(os_client, conn: AsyncConnection, d: IndexDef, generation: str) -> int:
    """Creates the new generation and loads all chunks into it. Returns the number loaded.

    The index starts empty, so deletions are applied without extra work.
    """
    await os_client.indices.create(index=generation, body=body(d), request_timeout=ADMIN_TIMEOUT)
    ok, _ = await async_bulk(
        os_client,
        _documents(conn, d, generation),
        chunk_size=BULK_SIZE,
        raise_on_error=True,
        request_timeout=ADMIN_TIMEOUT,
    )
    await os_client.indices.refresh(index=generation, request_timeout=ADMIN_TIMEOUT)
    return ok


async def _clone(os_client, source: str, target: str, similarity: Similarity) -> None:
    """Clones source with the new similarity. source keeps answering queries meanwhile.

    A clone needs a write block on source, and target inherits that block. So the block is
    removed on target, and the block on source is removed whether the clone succeeds or fails.
    Nothing writes to source meanwhile: sync cannot take the definition lock and holds the
    chunks of this definition (held_chunks). flush commits the documents that were only
    refreshed, so the copy misses none of them.
    """
    await os_client.indices.add_block(index=source, block="write")
    try:
        await os_client.indices.flush(index=source, request_timeout=ADMIN_TIMEOUT)
        settings = {
            "index.similarity.default": dump(similarity),
            "index.number_of_replicas": 0,
            "index.blocks.write": None,
        }
        await os_client.indices.clone(
            index=source,
            target=target,
            body={"settings": settings},
            wait_for_active_shards="all",
            request_timeout=ADMIN_TIMEOUT,
        )
    finally:
        await os_client.indices.put_settings(
            index=source, body={"index.blocks.write": None}, request_timeout=ADMIN_TIMEOUT
        )


async def _move_alias(os_client, alias: str, generation: str) -> None:
    """Moves the alias to generation.

    Remove and add go in one request, so there is no moment when the alias is empty and
    queries fail.
    """
    actions = [{"add": {"index": generation, "alias": alias}}]
    if await os_client.indices.exists_alias(name=alias):
        current = await os_client.indices.get_alias(name=alias)
        actions = [{"remove": {"index": i, "alias": alias}} for i in current] + actions
    await os_client.indices.update_aliases(body={"actions": actions})


async def _require_alias(os_client, alias: str) -> None:
    """Raises NotBuilt if the alias does not exist.

    A write to a missing name makes OpenSearch create an index automatically, and what was
    written is lost without any error. This check stops such a write beforehand.
    """
    if not await os_client.indices.exists_alias(name=alias):
        raise names.alias_missing(alias)


async def prepare(rt: Runtime, d: IndexDef, *, force: bool) -> None:
    """Does nothing: analysis happens inside the engine."""


async def rebuild(rt: Runtime, conn: AsyncConnection, d: IndexDef, *, force: bool) -> None:
    """Prepares a new generation and moves the alias to it.

    While it is prepared the alias points at the old generation, so search is not interrupted.
    Everything is loaded again even when the config is unchanged, because rebuild is also how
    the index catches up with chunks after a bulk load. With force there is no clone.
    drop_stale deletes the old generation.
    """
    os_client = rt.opensearch
    db = await rt.db_name()
    alias = names.alias(db, d.id)
    fp = build_fp(d)
    similarity = d.index_config.lexical.similarity
    generations = await _generations(os_client, db, d.id)
    next_n = max((g.n for g in generations), default=0) + 1
    target = names.generation(db, d.id, fp, next_n)
    serving = [g for g in generations if alias in g.aliases]
    # A clone copies the one generation that answers queries
    source = serving[0] if len(serving) == 1 and not force else None
    if source and await _only_similarity_differs(os_client, source, fp, similarity):
        await _clone(os_client, source.name, target, similarity)
        log.info(
            "index %s: %s -> %s, cloned with k1=%s b=%s",
            d.id,
            alias,
            target,
            similarity.k1,
            similarity.b,
        )
    else:
        loaded = await _full_load(os_client, conn, d, target)
        log.info("index %s: %s -> %s, %d documents", d.id, alias, target, loaded)
    await _move_alias(os_client, alias, target)


async def _sync_actions(
    conn: AsyncConnection, d: IndexDef, alias: str, chunk_ids: list[str], indexed: set[str]
):
    """Yields the bulk actions of sync: index for a chunk that is in chunks, delete for the rest.

    The ids of the chunks it indexes are added to indexed, for the caller to count.
    """
    async for doc in _documents(conn, d, alias, ids=chunk_ids):
        indexed.add(doc["_id"])
        yield doc
    for chunk_id in chunk_ids:
        if chunk_id not in indexed:
            yield {"_op_type": "delete", "_index": alias, "_id": chunk_id}


def _failures(errors: list[dict]) -> list[dict]:
    """Returns the bulk items that really failed.

    A 404 from deleting a missing document is not a failure: the chunk was created and deleted
    without ever being indexed, so the result is already right.
    """
    return [e for e in errors if (e.get("delete") or {}).get("status") != 404]


async def sync(rt: Runtime, conn: AsyncConnection, d: IndexDef, chunk_ids: list[str]) -> None:
    """Brings the given chunks up to date in the alias.

    A chunk that is in chunks is overwritten, and one that is not is deleted. index and delete
    actions are mixed in one bulk request. The index is refreshed too, because the changes must
    be searchable when sync returns.
    """
    os_client = rt.opensearch
    alias = names.alias(await rt.db_name(), d.id)
    await _require_alias(os_client, alias)
    indexed: set[str] = set()
    _, errors = await async_bulk(
        os_client,
        _sync_actions(conn, d, alias, chunk_ids, indexed),
        chunk_size=BULK_SIZE,
        raise_on_error=False,
        stats_only=False,
        request_timeout=ADMIN_TIMEOUT,
    )
    failed = _failures(errors)
    if failed:
        raise RuntimeError(f"{alias}: {len(failed)} bulk items failed, first: {failed[0]}")
    await os_client.indices.refresh(index=alias, request_timeout=ADMIN_TIMEOUT)
    deleted = len(chunk_ids) - len(indexed)
    log.info("index %s: %d indexed, %d deleted", d.id, len(indexed), deleted)


async def drop_stale(rt: Runtime, conn: AsyncConnection, d: IndexDef, defs: list[IndexDef]) -> None:
    """Deletes the generations of this definition that the alias does not point at.

    What to keep is decided by reading the alias inside the definition lock. So the generation
    that answers now is kept even if another rebuild moved the alias in the meantime. If the
    definition is not in defs (it was dropped, or its backend changed), all of them are
    deleted. Deleting an index removes its alias too. Only names that carry this DB's name are
    looked at, so a definition of the same name in another DB is not touched. The stores live
    in Postgres, so there is nothing to look at for them here.
    """
    os_client = rt.opensearch
    db = await rt.db_name()
    alias = names.alias(db, d.id)
    alive = any(x.id == d.id and x.backend == "opensearch" for x in defs)
    for generation in await _generations(os_client, db, d.id):
        serving = alive and alias in generation.aliases
        if not serving:
            await os_client.indices.delete(index=generation.name, request_timeout=ADMIN_TIMEOUT)
            log.info("index %s: dropped %s", d.id, generation.name)
