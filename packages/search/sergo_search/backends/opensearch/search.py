"""OpenSearch search: one hybrid query, and the engine fuses the signals.

Querying each signal separately and fusing outside would double the requests and would differ
from how this engine is used in practice. With a single hybrid query, the
normalization-processor of the search pipeline scales the scores of each sub-query with min_max
and combines them by weighted average. The pipeline name is the fingerprint of its body. So a
change of weight changes the name, and an old setting is never left in use.

query_defaults.lexical.query selects the type of the lexical query.

- best_fields: uses only the higher of the two field scores. Evidence spread over title and body
  does not add up
- most_fields: adds the scores, but each field gets its own BM25. A document that matches only
  in a short title gets an inflated score
- combined_fields: counts the two fields as one (BM25F). It has the effect of a field that
  merges title and body, without a reindex

Filters (Query.filters) attach the same terms to every sub-query: as the filter of a bool for
lexical, and as knn.filter for knn. The lucene engine applies knn.filter during the HNSW search,
so it still returns k hits.

The detail of a Hit carries the per-signal ranks in the same shape as Postgres
({"ranks": {"lexical": 3, "dense": 1}}). A hybrid query does not return ranks per sub-query. So
each sub-query is named after its signal (`_name`), and the ranks are counted from the sub-query
scores that the engine returns with each hit (matched_queries). The engine recomputes these
scores in the fetch phase, only for the hits it returns, so there are no extra requests. size is
set to the whole union of the sub-query candidates, so that no candidate is cut after fusion.
Only then is a rank within the candidate depth the same as when that sub-query runs alone. fuse
in Postgres also returns the whole union, and retrieval does the cutting.
"""

import logging
from typing import NamedTuple

from opensearchpy import NotFoundError

from sergo_search.backends.opensearch import names
from sergo_search.backends.opensearch.client import SEARCH_TIMEOUT
from sergo_search.backends.opensearch.config import DenseQuery, LexicalQuery, QueryDefaults
from sergo_search.models import Hit, IndexDef, Query, fingerprint
from sergo_search.runtime import Runtime

log = logging.getLogger(__name__)


def _pipeline_body(weights: list[float]) -> dict:
    """Builds the body of the search pipeline that fuses the hybrid scores.

    Sub-query scores are scaled to 0..1 with min_max and then combined by weighted average.
    BM25 and cosine similarity differ in both magnitude and distribution, so a weight means
    something only after scaling. The engine requires the weights to sum to 1, so they are
    normalized here.
    """
    total = sum(weights)
    normalized = [round(w / total, 6) for w in weights]
    return {
        "description": "sergo-search hybrid normalization",
        "phase_results_processors": [
            {
                "normalization-processor": {
                    "normalization": {"technique": "min_max"},
                    "combination": {
                        "technique": "arithmetic_mean",
                        "parameters": {"weights": normalized},
                    },
                }
            }
        ],
    }


async def _ensure_pipeline(rt: Runtime, weights: list[float]) -> str:
    """Returns the name of the search pipeline for these weights, creating it on first use."""
    body = _pipeline_body(weights)
    name = f"hybrid_{fingerprint(body)}"
    # PUT is idempotent, but there is no reason to call it on every query
    if name not in rt.search_pipelines:
        await rt.opensearch.search_pipeline.put(id=name, body=body)
        rt.search_pipelines.add(name)
        log.debug("search pipeline %s ensured", name)
    return name


def _filters(q: Query) -> list[dict]:
    """Converts Filters to a list of terms clauses.

    The list goes into bool.filter, which ANDs its items. So for match = any the terms are
    wrapped in a single should clause.
    """
    terms = [{"terms": {col: values}} for col, values in q.filters.columns().items()]
    if q.filters.match == "any" and len(terms) > 1:
        return [{"bool": {"should": terms, "minimum_should_match": 1}}]
    return terms


def _lexical_query(q: Query, cfg: LexicalQuery) -> dict:
    """Builds the lexical query over title and body.

    title_weight is the weight of the title, and 0 removes the title from the query.
    """
    fields = [f"title^{cfg.title_weight}", "body"] if cfg.title_weight else ["body"]
    if cfg.query == "combined_fields":
        match = {"combined_fields": {"query": q.text, "fields": fields, "_name": "lexical"}}
    else:
        multi_match = {"query": q.text, "fields": fields, "type": cfg.query, "_name": "lexical"}
        match = {"multi_match": multi_match}
    filters = _filters(q)
    if not filters:
        return match
    # A filter clause does not count toward the score, so the BM25 score is the same as without
    # filters
    return {"bool": {"must": [match], "filter": filters}}


def _dense_query(q: Query, cfg: DenseQuery) -> dict:
    """Builds the knn query on vec that returns the fetch nearest vectors."""
    knn: dict = {"vector": q.vector, "k": cfg.fetch, "_name": "dense"}
    if cfg.ef_search:
        # The lucene engine takes ef_search per query, so the index settings need no change
        knn["method_parameters"] = {"ef_search": cfg.ef_search}
    filters = _filters(q)
    if filters:
        knn["filter"] = {"bool": {"filter": filters}}
    return {"knn": {"vec": knn}}


def _ranks(hits: list[dict], depth: int) -> dict[str, dict[str, int]]:
    """Ranks each hit per signal. Ties are ordered by chunk_id, as in Postgres.

    matched_queries re-checks whether the sub-query matches the document. For lexical, a
    document outside the candidate depth still gets a score when its words match. So only the
    ranks within the depth are kept, which gives them the Postgres meaning: "was the chunk
    among the candidates of that signal". For dense, only documents within the k of knn match.
    """
    scored: dict[str, list[tuple[float, str]]] = {}
    for h in hits:
        for signal, score in (h.get("matched_queries") or {}).items():
            scored.setdefault(signal, []).append((score, h["_id"]))
    ranks: dict[str, dict[str, int]] = {}
    for signal, pairs in scored.items():
        pairs.sort(key=lambda x: (-x[0], x[1]))
        for rank, (_, chunk_id) in enumerate(pairs[:depth], 1):
            ranks.setdefault(chunk_id, {})[signal] = rank
    return ranks


class _SubQuery(NamedTuple):
    """The sub-query of one signal, with the settings of that signal the hybrid query needs."""

    query: dict
    weight: float
    fetch: int


def _sub_queries(d: IndexDef, q: Query) -> list[_SubQuery]:
    """Builds the sub-query of each active signal.

    The weights of the pipeline pair with the sub-queries by position, so each sub-query
    carries its weight.
    """
    params: QueryDefaults = q.params
    subs = []
    if params.lexical.active:
        lexical = params.lexical
        subs.append(_SubQuery(_lexical_query(q, lexical), lexical.weight, lexical.fetch))
    if params.dense.active and d.dense_embedder and q.vector:
        dense = params.dense
        subs.append(_SubQuery(_dense_query(q, dense), dense.weight, dense.fetch))
    return subs


def _hybrid_body(queries: list[dict], depth: int) -> dict:
    """Builds the search request that fuses the sub-queries, each to a depth of depth hits."""
    return {
        # The engine collects pagination_depth hits per sub-query and fuses them. size is the
        # largest that union can be, so nothing is cut (see the module docstring)
        "size": depth * len(queries),
        "query": {"hybrid": {"pagination_depth": depth, "queries": queries}},
        "_source": False,
    }


async def _raw_hits(rt: Runtime, alias: str, body: dict, pipeline: str) -> list[dict]:
    """Sends the request to the alias and returns the hits as the engine gives them.

    Raises NotBuilt if the alias does not exist.
    """
    try:
        res = await rt.opensearch.search(
            index=alias,
            body=body,
            search_pipeline=pipeline,
            include_named_queries_score=True,
            request_timeout=SEARCH_TIMEOUT,
        )
    except NotFoundError as e:
        # applied_index_fp is set but the alias is missing: the remote index was deleted, or
        # the DB was moved
        if e.error != "index_not_found_exception":
            raise
        raise names.alias_missing(alias) from None
    return res["hits"]["hits"]


async def search(rt: Runtime, d: IndexDef, q: Query) -> list[Hit]:
    """Sends the active signals as one hybrid query and returns the engine's fused ranking.

    No Postgres transaction is opened: holding a connection during the remote call would
    exhaust the connection pool of the service.
    """
    subs = _sub_queries(d, q)
    if not subs:
        return []
    depth = max(sub.fetch for sub in subs)
    body = _hybrid_body([sub.query for sub in subs], depth)
    alias = names.alias(await rt.db_name(), d.id)
    pipeline = await _ensure_pipeline(rt, [sub.weight for sub in subs])
    hits = await _raw_hits(rt, alias, body, pipeline)
    ranks = _ranks(hits, depth)
    return [Hit(h["_id"], float(h["_score"]), {"ranks": ranks.get(h["_id"], {})}) for h in hits]
