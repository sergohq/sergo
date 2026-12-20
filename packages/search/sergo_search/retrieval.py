"""The search entry point: loads the definition, embeds the query, calls the adapter, reranks.

Signals are not combined here. The adapter does that. This module does the parts around it that
do not depend on the backend. Before: loading the definition, warning about a stale index,
merging per-query settings, embedding the query. After: rerank and the cut to top_k. Rerank
lives here because the two backends are only comparable when they go through the same reranker.

Callers normally use `search` alone. An evaluation that runs one query against several
definitions splits the first half off: it makes the vector with `query_vector` and passes it to
`search_prepared`.
"""

import logging
import time
from dataclasses import replace
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search import backends, chunks, embedders, indexes, rerankers
from sergo_search.config import dump, merge, parse
from sergo_search.errors import ConfigError, NotBuilt, NotFound
from sergo_search.models import Filters, Hit, IndexDef, Query, Reranker
from sergo_search.runtime import Runtime

log = logging.getLogger(__name__)


def query_params(d: IndexDef, overrides: dict | None = None) -> Any:
    """Returns the per-query settings: overrides merged over the definition's query_defaults.

    The result is the backend's QueryDefaults model, the value that goes into Query.params. It
    goes through the same checks as when a definition is created, even without overrides,
    because a definition edited with SQL never went through those checks.
    """
    params = d.query_defaults
    if overrides:
        cls = backends.config(d.backend).QueryDefaults
        params = parse(cls, merge(dump(params), overrides), f"{d.id} query params")
    if params.dense.active and d.dense_embedder is None:
        # Dropping dense silently would make an experiment with dense on report lexical results
        raise ConfigError(f"{d.id}: dense has weight > 0 but the index has no dense embedder")
    return params


async def apply_overrides(
    conn: AsyncConnection, d: IndexDef, overrides: dict | None = None
) -> IndexDef:
    """Returns the definition with overrides merged in and the reranker those settings name.

    These are the settings a query actually uses. Evaluation writes this definition to RUN.json,
    so the settings_fp of a run with overrides points at its real settings too. Call it without
    overrides as well: it runs the checks of query_params and makes sure the reranker is loaded.
    """
    params = query_params(d, overrides)
    reranker = await _reranker_named(conn, d, params.rerank.reranker)
    return replace(d, query_defaults=params, reranker=reranker)


async def _reranker_named(
    conn: AsyncConnection, d: IndexDef, reranker_id: str | None
) -> Reranker | None:
    """Returns the reranker row with that id, or None for an id of None (rerank is off).

    The reranker comes with the definition when it is loaded, so the row is read again only
    when the overrides pick a different one.
    """
    if reranker_id is None:
        return None
    if d.reranker and d.reranker.id == reranker_id:
        return d.reranker
    try:
        return await rerankers.load(conn, reranker_id)
    except NotFound:
        # The definition was edited with SQL, or the row was deleted. Turning rerank off
        # silently would make an experiment with rerank on report first-stage results
        raise NotFound(
            f"{d.id}: rerank.reranker {reranker_id} is not a registered reranker"
        ) from None


def warn_if_stale(d: IndexDef) -> None:
    """Warns, without refusing, when the serving index no longer matches the changed settings."""
    if d.status == "needs_rebuild":
        log.warning(
            "index %s is stale: applied %s, desired %s",
            d.id,
            d.applied_index_fp,
            d.desired_index_fp,
        )


def require_built(d: IndexDef) -> None:
    """Raises NotBuilt when no physical index has been built for the definition yet."""
    if d.applied_index_fp is None:
        raise NotBuilt(f"index {d.id} has not been built; run index rebuild first")


async def query_vector(rt: Runtime, d: IndexDef, text: str) -> list[float] | None:
    """Returns the query vector this definition needs, or None if dense is off or has no embedder.

    Whether dense is on is read from d.query_defaults, so with overrides pass the definition
    apply_overrides returns. A zero vector also gives None. An embedder returns one for a query
    with no letters, and then OpenSearch cosine rejects the query and pgvector returns results
    in no order. Such a query is searched by lexical alone.
    """
    if not d.query_defaults.dense.active or d.dense_embedder is None:
        return None
    vector = await embedders.embed_query(rt, d.dense_embedder, text)
    return vector if any(vector) else None


def rerank_input(title: str | None, text: str, mode: str) -> str:
    """Returns the document passed to the reranker.

    The title goes before the text, in the same format as embed_text of the BEIR loader.
    """
    return f"{title}\n{text}" if mode == "title_text" and title else text


def reorder(ranked: list[tuple[int, Hit]], scores: list[float]) -> list[Hit]:
    """Sorts (first-stage rank, Hit) pairs by reranker score.

    The first-stage rank and score are kept in detail under first_stage. Ties are broken by
    chunk_id, so every run gives the same order. Backends use the same rule when they combine
    signals.
    """
    out = [
        Hit(h.chunk_id, score, {**h.detail, "first_stage": {"rank": rank, "score": h.score}})
        for (rank, h), score in zip(ranked, scores, strict=True)
    ]
    out.sort(key=lambda h: (-h.score, h.chunk_id))
    return out


def _loaded_reranker(d: IndexDef, q: Query) -> Reranker | None:
    """Returns the reranker that q.params names, which d must carry. None when rerank is off."""
    reranker_id = q.params.rerank.reranker
    if reranker_id is None:
        return None
    if d.reranker is None or d.reranker.id != reranker_id:
        # The settings in the Query were changed, but the definition did not go through
        # apply_overrides
        raise ConfigError(
            f"{d.id}: reranker {reranker_id} is not loaded; "
            "pass the definition apply_overrides returns"
        )
    return d.reranker


async def _rerank(rt: Runtime, r: Reranker, q: Query, hits: list[Hit]) -> list[Hit]:
    """Rescores the top `candidates` hits with the reranker.

    The texts are read on a short-lived connection, which is returned before the reranker is
    called. Holding a connection during the remote call would exhaust the pool in a service.
    """
    cfg = q.params.rerank
    head = hits[: cfg.candidates]
    if not head:
        return []
    async with rt.db.connect() as conn:
        rows = await chunks.fetch(conn, [h.chunk_id for h in head])
    # An id missing from chunks is a deleted chunk that sync has not removed from the index
    # yet. There is no text to score
    ranked = [(rank, h) for rank, h in enumerate(head, 1) if h.chunk_id in rows]
    texts = [
        rerank_input(rows[h.chunk_id].title, rows[h.chunk_id].text, cfg.input) for _, h in ranked
    ]
    started = time.perf_counter()
    scores = await rerankers.score(rt, r, q.text, texts)
    log.debug(
        "reranker %s: %d candidates in %.0fms",
        r.id,
        len(texts),
        (time.perf_counter() - started) * 1000,
    )
    return reorder(ranked, scores)


async def search_prepared(
    rt: Runtime, d: IndexDef, q: Query, *, top_k: int | None = None
) -> list[Hit]:
    """Searches with a definition and a Query that is already built.

    With rerank on, d must carry the reranker that q.params names. For the stored settings the
    definition from indexes.load will do. With overrides, pass the one apply_overrides returns.
    There is no stale-index warning here: it would print the same line for every query, so the
    caller warns once.
    """
    require_built(d)
    if top_k is not None and top_k < 1:
        raise ConfigError(f"top_k must be positive: {top_k}")
    reranker = _loaded_reranker(d, q)
    if q.filters.matches_nothing():
        return []
    hits = await backends.module(d.backend).search(rt, d, q)
    if reranker:
        hits = await _rerank(rt, reranker, q, hits)
    return hits[: top_k or q.params.top_k]


async def search(
    rt: Runtime,
    index_name: str,
    text: str,
    *,
    top_k: int | None = None,
    filters: Filters | None = None,
    overrides: dict | None = None,
) -> list[Hit]:
    """Searches one index definition.

    overrides are query_defaults for this query only, and may be partial. To turn rerank off,
    pass `{"rerank": {"reranker": None}}`.
    """
    filters = filters or Filters()
    async with rt.db.connect() as conn:
        d = await apply_overrides(conn, await indexes.load(conn, index_name), overrides)
    warn_if_stale(d)
    # When there can be no results, the query is not embedded either
    vector = None if filters.matches_nothing() else await query_vector(rt, d, text)
    q = Query(text=text, vector=vector, params=d.query_defaults, filters=filters)
    return await search_prepared(rt, d, q, top_k=top_k)
