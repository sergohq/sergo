"""Checks the pure functions of search.

They cover ts_rank weights, min_max fusion, filters, per-query settings and rerank order.
"""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from sergo_search import retrieval
from sergo_search.backends.postgres import config as pg_config
from sergo_search.backends.postgres.search import MIN_SCORE, fuse, rank_weights
from sergo_search.config import build
from sergo_search.errors import ConfigError, NotFound
from sergo_search.models import Filters, Hit, IndexDef, Query, Reranker


def _weights(s: str) -> list[float]:
    return [float(x) for x in s.strip("{}").split(",")]


def test_rank_weights_stay_within_ts_rank_range():
    for title_weight in (0, 0.5, 1, 3):
        assert all(0 <= w <= 1 for w in _weights(rank_weights(title_weight, 0.6)))


def test_rank_weights_ratio():
    d, c, b, a = _weights(rank_weights(2, 0.5))
    assert a == 1.0 and d == 0.5 and b == 0.5 and c == 0.25
    d, c, b, a = _weights(rank_weights(0.5, 1.0))
    assert a == 0.5 and d == 1.0
    assert _weights(rank_weights(0, 0.6)) == [1.0, 0.6, 0.0, 0.0]


def test_min_max_fusion():
    params = build(
        pg_config.QueryDefaults, {"lexical": {"weight": 0.5}, "dense": {"weight": 0.5}}, "t"
    )
    fused = fuse(
        {
            "lexical": [Hit("a", 3.0), Hit("b", 2.0), Hit("c", 1.0)],
            "dense": [Hit("b", 9.0), Hit("a", 1.0)],
        },
        params,
    )
    scores = {h.chunk_id: h.score for h in fused}
    assert scores["a"] == 0.5 * 1.0 + 0.5 * MIN_SCORE
    assert scores["b"] == 0.5 * 0.5 + 0.5 * 1.0
    assert scores["c"] == 0.5 * MIN_SCORE
    assert [h.chunk_id for h in fused] == ["b", "a", "c"]
    assert fused[0].detail == {"ranks": {"lexical": 2, "dense": 1}}


def test_fusion_keeps_signal_order_for_ties():
    # The SQL of a signal already broke its ties (c, b, a here). That order must survive fusion
    lexical_only = build(pg_config.QueryDefaults, {"lexical": {"weight": 0.5}}, "t")
    fused = fuse(
        {"lexical": [Hit("z", 9.0), Hit("c", 5.0), Hit("b", 5.0), Hit("a", 5.0)]}, lexical_only
    )
    assert [h.chunk_id for h in fused] == ["z", "c", "b", "a"]
    # With several signals, a tie follows the rank in the signal fused first
    params = build(
        pg_config.QueryDefaults, {"lexical": {"weight": 0.5}, "dense": {"weight": 0.5}}, "t"
    )
    fused = fuse(
        {"lexical": [Hit("y", 2.0), Hit("x", 1.0)], "dense": [Hit("x", 2.0), Hit("y", 1.0)]},
        params,
    )
    assert fused[0].score == fused[1].score
    assert [h.chunk_id for h in fused] == ["y", "x"]
    # The SIGNALS order (lexical first) applies, whatever the order of the dict passed in
    fused = fuse(
        {"dense": [Hit("x", 2.0), Hit("y", 1.0)], "lexical": [Hit("y", 2.0), Hit("x", 1.0)]},
        params,
    )
    assert [h.chunk_id for h in fused] == ["y", "x"]


def test_filters():
    assert not Filters().matches_nothing()
    assert Filters(document_ids=[]).matches_nothing()
    assert Filters(document_ids=[], folder_ids=["f"]).matches_nothing()
    assert not Filters(document_ids=[], folder_ids=["f"], match="any").matches_nothing()
    assert Filters(folder_ids=["f"]).columns() == {"folder_id": ["f"]}


def test_query_params_cannot_turn_on_dense_without_embedder():
    d = IndexDef(
        id="pg_default",
        backend="postgres",
        dense_embedder=None,
        sparse_embedder=None,
        index_config=pg_config.IndexConfig(),
        query_defaults=build(pg_config.QueryDefaults, {}, "t"),
        applied_index_fp=None,
    )
    assert retrieval.query_params(d, {"lexical": {"weight": 0.2}}).lexical.weight == 0.2
    with pytest.raises(ConfigError, match="no dense embedder"):
        retrieval.query_params(d, {"dense": {"weight": 0.5}})


def test_stored_params_are_checked_without_overrides():
    # A definition whose dense weight alone was turned on through SQL, so it skipped the checks
    # made at creation
    d = IndexDef(
        id="pg_default",
        backend="postgres",
        dense_embedder=None,
        sparse_embedder=None,
        index_config=pg_config.IndexConfig(),
        query_defaults=build(pg_config.QueryDefaults, {"dense": {"weight": 0.5}}, "t"),
        applied_index_fp=None,
    )
    with pytest.raises(ConfigError, match="no dense embedder"):
        retrieval.query_params(d)


def _reranker(reranker_id: str) -> Reranker:
    return Reranker(
        id=reranker_id,
        provider_model="m",
        variant="",
        api="tei",
        endpoint="http://r",
        batch_size=32,
    )


def _reranked_def(reranker: Reranker | None) -> IndexDef:
    stored = {"rerank": {"reranker": reranker.id}} if reranker else {}
    return IndexDef(
        id="pg_default",
        backend="postgres",
        dense_embedder=None,
        sparse_embedder=None,
        index_config=pg_config.IndexConfig(),
        query_defaults=build(pg_config.QueryDefaults, stored, "t"),
        applied_index_fp="00000000",
        reranker=reranker,
    )


class _Conn:
    """Returns the rows that rerankers.load reads, one after another."""

    def __init__(self, *rows):
        self.rows = list(rows)
        self.calls = 0

    async def execute(self, stmt):
        self.calls += 1
        row = self.rows.pop(0) if self.rows else None
        return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: row))


def test_apply_overrides_reuses_the_stored_reranker_and_loads_another():
    bge = _reranker("bge")
    d = _reranked_def(bge)
    conn = _Conn(vars(_reranker("cohere")))
    assert asyncio.run(retrieval.apply_overrides(conn, d)).reranker == bge
    off = asyncio.run(retrieval.apply_overrides(conn, d, {"rerank": {"reranker": None}}))
    assert off.reranker is None and not off.query_defaults.rerank.active
    assert conn.calls == 0
    other = asyncio.run(retrieval.apply_overrides(conn, d, {"rerank": {"reranker": "cohere"}}))
    assert other.reranker.id == "cohere" and other.query_defaults.rerank.reranker == "cohere"
    assert other.settings_fp != d.settings_fp


def test_apply_overrides_rejects_a_missing_reranker():
    # A definition whose rerank.reranker was set through SQL but has no such row. The join gives
    # None when the definition is loaded
    d = replace(_reranked_def(_reranker("bge")), reranker=None)
    with pytest.raises(NotFound, match="pg_default: rerank.reranker bge"):
        asyncio.run(retrieval.apply_overrides(_Conn(), d))


def test_search_needs_the_loaded_reranker():
    d = _reranked_def(None)
    q = Query(text="q", vector=None, params=_reranked_def(_reranker("bge")).query_defaults)
    with pytest.raises(ConfigError, match="not loaded"):
        asyncio.run(retrieval.search_prepared(None, d, q))


def test_reorder_sorts_by_reranker_score_and_keeps_first_stage():
    ranked = [(1, Hit("a", 0.9, {"ranks": {"lexical": 1}})), (2, Hit("b", 0.5)), (4, Hit("c", 0.1))]
    out = retrieval.reorder(ranked, [0.2, 0.8, 0.8])
    # Ties are ordered by chunk_id
    assert [h.chunk_id for h in out] == ["b", "c", "a"]
    assert [h.score for h in out] == [0.8, 0.8, 0.2]
    assert out[2].detail == {"ranks": {"lexical": 1}, "first_stage": {"rank": 1, "score": 0.9}}
    assert out[1].detail["first_stage"]["rank"] == 4


def test_opensearch_missing_alias_is_not_built():
    pytest.importorskip("opensearchpy")
    from opensearchpy import NotFoundError

    from sergo_search.backends.opensearch import config as os_config
    from sergo_search.backends.opensearch import search as os_search
    from sergo_search.errors import NotBuilt

    class _Client:
        search_pipeline = SimpleNamespace(put=lambda **kw: asyncio.sleep(0))

        async def search(self, **kw):
            raise NotFoundError(404, "index_not_found_exception", {})

    async def db_name() -> str:
        return "db"

    rt = SimpleNamespace(opensearch=_Client(), search_pipelines=set(), db_name=db_name)
    d = IndexDef(
        id="os_default",
        backend="opensearch",
        dense_embedder=None,
        sparse_embedder=None,
        index_config=os_config.IndexConfig(),
        query_defaults=os_config.QueryDefaults(),
        applied_index_fp="00000000",
    )
    q = Query(text="q", vector=None, params=d.query_defaults)
    with pytest.raises(NotBuilt, match="phys-db-os_default: alias does not exist"):
        asyncio.run(os_search.search(rt, d, q))


def test_rerank_input():
    assert retrieval.rerank_input("T", "body", "title_text") == "T\nbody"
    assert retrieval.rerank_input(None, "body", "title_text") == "body"
    assert retrieval.rerank_input("T", "body", "text") == "body"


def test_opensearch_ranks_from_named_queries():
    pytest.importorskip("opensearchpy")
    from sergo_search.backends.opensearch.search import _ranks

    hits = [
        {"_id": "a", "matched_queries": {"lexical": 0.4, "dense": 1.0}},
        {"_id": "c", "matched_queries": {"lexical": 0.8}},
        {"_id": "b", "matched_queries": {"lexical": 0.4}},
        {"_id": "d", "matched_queries": {"dense": 0.9}},
        {"_id": "e"},
    ]
    ranks = _ranks(hits, depth=2)
    # Ties are ordered by chunk_id, and lexical ranks beyond the candidate depth are not kept
    assert ranks["c"] == {"lexical": 1}
    assert ranks["a"] == {"lexical": 2, "dense": 1}
    assert "b" not in ranks
    assert ranks["d"] == {"dense": 2}
    assert "e" not in ranks


def _embedder():
    from sergo_search.models import Embedder

    return Embedder(
        id="e",
        provider_model="m",
        variant="",
        kind="dense",
        dim=3,
        passage_prefix="",
        query_prefix="",
        api="tei",
        endpoint="http://e",
        batch_size=8,
    )


def _dense_def(backend_config, backend: str) -> IndexDef:
    return IndexDef(
        id="d",
        backend=backend,
        dense_embedder=_embedder(),
        sparse_embedder=None,
        index_config=backend_config.IndexConfig(),
        query_defaults=build(backend_config.QueryDefaults, {"dense": {"weight": 0.5}}, "t"),
        applied_index_fp="00000000",
    )


def test_opensearch_documents_leave_out_zero_vectors():
    pytest.importorskip("opensearchpy")
    from sergo_search.backends.opensearch import config as os_config
    from sergo_search.backends.opensearch.write import _documents

    rows = [
        SimpleNamespace(id="a", document_id="x", folder_id=None, vec=[0.0, 0.0, 0.0],
                        title=None, body="| | |"),
        SimpleNamespace(id="b", document_id="x", folder_id=None, vec=[0.1, 0.0, 0.2],
                        title=None, body="text"),
        SimpleNamespace(id="c", document_id="x", folder_id=None, vec=None,
                        title=None, body="skip_dense"),
    ]

    class _Conn:
        def __init__(self):
            self.pages = [rows, []]

        async def execute(self, *a, **kw):
            page = self.pages.pop(0)
            return SimpleNamespace(all=lambda: page)

    async def collect():
        d = _dense_def(os_config, "opensearch")
        return [doc async for doc in _documents(_Conn(), d, "gen")]

    docs = {doc["_id"]: doc["_source"] for doc in asyncio.run(collect())}
    assert "vec" not in docs["a"] and "vec" not in docs["c"]
    assert docs["b"]["vec"] == [0.1, 0.0, 0.2]


def test_zero_query_vector_searches_without_dense(monkeypatch):
    vectors = {"": [0.0, 0.0, 0.0], "q": [0.1, 0.0, 0.0]}

    async def embed_query(rt, e, text):
        return vectors[text]

    monkeypatch.setattr(retrieval.embedders, "embed_query", embed_query)
    d = _dense_def(pg_config, "postgres")
    assert asyncio.run(retrieval.query_vector(None, d, "")) is None
    assert asyncio.run(retrieval.query_vector(None, d, "q")) == [0.1, 0.0, 0.0]
