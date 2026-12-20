"""Pins the keys and their order in the runs format (RUN.json, results.jsonl).

The external scorer reads this format. After a change, new runs cannot be compared with old ones.
"""

from dataclasses import replace
from types import SimpleNamespace

from sergo_search.backends.postgres import config as pg_config
from sergo_search.config import build
from sergo_search.evaluation import runs
from sergo_search.models import Embedder, Hit, IndexDef, Reranker

RUN_KEYS = [
    "dataset",
    "dataset_built_at",
    "system",
    "description",
    "config",
    "retrieval",
    "created_at",
    "producer",
]
CONFIG_KEYS = [
    "index",
    "backend",
    "settings_fp",
    "applied_index_fp",
    "dense_embedder",
    "sparse_embedder",
    "index_config",
    "query_defaults",
    "chunks_dataset",
    "embed_title",
    "strip_html_comments",
]


EMBEDDER_KEYS = ["id", "model", "variant", "kind", "dim", "query_prefix", "passage_prefix"]


def _embedder() -> Embedder:
    return Embedder(
        id="e5_small",
        provider_model="intfloat/multilingual-e5-small",
        variant="",
        kind="dense",
        dim=384,
        passage_prefix="passage: ",
        query_prefix="query: ",
        api="tei",
        endpoint="http://localhost",
        batch_size=8,
        api_key="secret",
    )


def _def(dense_embedder: Embedder | None = None) -> IndexDef:
    return IndexDef(
        id="pg_default",
        backend="postgres",
        dense_embedder=dense_embedder,
        sparse_embedder=None,
        index_config=pg_config.IndexConfig(),
        query_defaults=build(pg_config.QueryDefaults, {}, "t"),
        applied_index_fp="00000000",
    )


def _meta(d: IndexDef | None = None, **kw):
    args = {
        "dataset": "retriever/x",
        "built_at": "2026-10-12T15:13:11+09:00",
        "system": "sergo-search",
        "description": "d",
        "dataset_id": "x",
        "load_options": {"embed_title": True, "strip_html_comments": False},
        "limit": None,
        "top_k": 10,
        "created_at": "2026-10-21T00:00:00+09:00",
        "producer": "sergo-search @ abc",
    }
    return runs.run_meta(d or _def(), **{**args, **kw})


def test_run_json_keys():
    meta = _meta()
    assert list(meta) == RUN_KEYS
    assert list(meta["config"]) == CONFIG_KEYS
    assert meta["retrieval"] == {"unit": "chunk", "top_k": 10}


def test_embedder_keys_leave_out_calling_fields():
    meta = _meta(_def(_embedder()))
    assert list(meta["config"]["dense_embedder"]) == EMBEDDER_KEYS
    assert meta["config"]["sparse_embedder"] is None


def test_reranker_and_overrides_only_when_set():
    r = Reranker(
        id="bge",
        provider_model="BAAI/bge-reranker-v2-m3",
        variant="",
        api="tei",
        endpoint="http://localhost",
        batch_size=32,
        api_key="secret",
    )
    meta = _meta(replace(_def(), reranker=r), overrides={"rerank": {"candidates": 50}})
    keys = list(CONFIG_KEYS)
    keys.insert(keys.index("sparse_embedder") + 1, "reranker")
    keys.insert(keys.index("query_defaults") + 1, "overrides")
    assert list(meta["config"]) == keys
    assert meta["config"]["reranker"] == {
        "id": "bge",
        "model": "BAAI/bge-reranker-v2-m3",
        "variant": "",
    }
    assert meta["config"]["overrides"] == {"rerank": {"candidates": 50}}


def test_optional_keys_only_when_set():
    meta = _meta(built_at=None, description=None, limit=5)
    assert "dataset_built_at" not in meta and "description" not in meta
    assert meta["config"]["limit"] == 5


def test_result_line_maps_ids_back():
    rows = {
        "x:1": SimpleNamespace(document_id="1", text="t1", metadata={"dataset": "x"}),
        "y:1": SimpleNamespace(document_id="1", text="t2", metadata={"dataset": "y"}),
    }
    hits = [Hit("x:1", 2.0, {"ranks": {"lexical": 1}}), Hit("y:1", 1.0), Hit("z:9", 0.5)]
    line = runs.result_line("q1", hits, rows, dataset_id="x", latency_ms=12)
    assert list(line) == ["query_id", "retrieved", "latency_ms", "extra"]
    assert [r["id"] for r in line["retrieved"]] == ["1", "y:1", "z:9"]
    assert "text" not in line["retrieved"][2]
    assert line["extra"] == {"detail": [{"ranks": {"lexical": 1}}, {}, {}]}


def test_error_line():
    line = runs.error_line("q1", ValueError("boom"))
    assert line == {"query_id": "q1", "retrieved": [], "error": "ValueError: boom"}
