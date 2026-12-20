"""Checks that config models merge over defaults, reject unknown keys and keep backend rules."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from sergo_search import indexes
from sergo_search.backends.opensearch import config as os_config
from sergo_search.backends.opensearch import lexical, mapping
from sergo_search.backends.opensearch.lexical import nori
from sergo_search.backends.postgres import config as pg_config
from sergo_search.config import build, dump, merge, parse
from sergo_search.errors import ConfigError
from sergo_search.models import IndexDef, Reranker


def test_merge_is_deep():
    assert merge({"a": {"x": 1, "y": 2}, "b": 1}, {"a": {"y": 3}}) == {
        "a": {"x": 1, "y": 3},
        "b": 1,
    }


def test_merge_replaces_dict_of_other_type():
    merged = merge(
        {"lexical": {"type": "english", "stemmer": "porter2"}}, {"lexical": {"type": "nori"}}
    )
    assert merged == {"lexical": {"type": "nori"}}


def test_partial_override_keeps_defaults():
    p = build(pg_config.QueryDefaults, {"dense": {"weight": 0.4}}, "t")
    assert p.dense.weight == 0.4 and p.dense.active
    assert p.lexical.title_weight == 1.0 and p.lexical.scoring == "bm25"
    assert p.lexical.active and not hasattr(p, "idf")


def test_unknown_key_is_rejected():
    with pytest.raises(ConfigError, match="titel_weight"):
        build(pg_config.QueryDefaults, {"lexical": {"titel_weight": 2}}, "t")


def test_bad_value_is_rejected():
    with pytest.raises(ConfigError, match="space"):
        build(pg_config.IndexConfig, {"dense": {"space": "cos"}}, "t")
    with pytest.raises(ConfigError, match="ef_construction"):
        build(pg_config.IndexConfig, {"dense": {"m": 48, "ef_construction": 64}}, "t")


def test_opensearch_nori_starts_from_nori_defaults():
    cfg = build(os_config.IndexConfig, {"lexical": {"type": "nori"}}, "t")
    assert isinstance(cfg.lexical, lexical.Nori)
    assert cfg.lexical.decompound_mode == "discard" and cfg.lexical.stoptags == nori.STOPTAGS


def test_combined_fields_rejects_title_weight_below_one():
    with pytest.raises(ConfigError, match="combined_fields"):
        build(os_config.QueryDefaults, {"lexical": {"title_weight": 0.5}}, "t")
    p = build(
        os_config.QueryDefaults, {"lexical": {"title_weight": 0.5, "query": "best_fields"}}, "t"
    )
    assert p.lexical.title_weight == 0.5


def test_dump_is_stable_for_fingerprints():
    a = dump(build(os_config.IndexConfig, {"lexical": {"similarity": {"k1": 1}}}, "t"))
    b = dump(build(os_config.IndexConfig, {"lexical": {"similarity": {"k1": 1.0}}}, "t"))
    assert a == b


def test_analyzer_is_filled_from_its_defaults():
    pytest.importorskip("kiwipiepy")
    cfg = build(pg_config.IndexConfig, {"lexical": {"analyzer": {"name": "kiwi"}}}, "t")
    assert cfg.lexical.analyzer["model_type"] == "cong"
    assert cfg.lexical.analyzer["version"]
    with pytest.raises(ConfigError, match="unknown keys"):
        build(pg_config.IndexConfig, {"lexical": {"analyzer": {"name": "kiwi", "x": 1}}}, "t")


def test_stored_analyzer_is_read_without_the_module():
    # Listing definitions must work on an install without the analyzer. The version is checked
    # when the analyzer is used
    stored = dump(pg_config.IndexConfig())
    stored["lexical"]["analyzer"] = {"name": "kiwi", "version": "0.0.0", "model_type": "x"}
    cfg = parse(pg_config.IndexConfig, stored, "t")
    assert cfg.lexical.analyzer["version"] == "0.0.0"
    stored["lexical"]["analyzer"] = {"name": "nope"}
    with pytest.raises(ConfigError, match="analyzer"):
        parse(pg_config.IndexConfig, stored, "t")


def test_stored_analyzer_keys_are_checked_on_use():
    pytest.importorskip("kiwipiepy")
    from sergo_search import analyzers

    cfg = analyzers.config("kiwi")
    with pytest.raises(ConfigError, match="unknown keys poss"):
        asyncio.run(analyzers.tokenize({**cfg, "poss": ["NNG"]}, ["x"]))
    with pytest.raises(ConfigError, match="missing keys pos"):
        asyncio.run(analyzers.tokenize({k: v for k, v in cfg.items() if k != "pos"}, ["x"]))


def test_non_object_is_rejected():
    with pytest.raises(ConfigError, match="expected an object"):
        build(pg_config.QueryDefaults, [1], "t")
    with pytest.raises(ConfigError, match="expected an object"):
        parse(pg_config.QueryDefaults, "x", "t")


@pytest.mark.parametrize("cfg", [pg_config, os_config])
def test_unimplemented_sparse_cannot_be_turned_on(cfg):
    with pytest.raises(ConfigError, match="sparse.*not implemented"):
        build(cfg.QueryDefaults, {"sparse": {"weight": 0.5}}, "t")


@pytest.mark.parametrize("cfg", [pg_config, os_config])
def test_rerank_is_off_by_default_and_checked(cfg):
    p = build(cfg.QueryDefaults, {}, "t")
    assert not p.rerank.active and p.rerank.candidates == 30
    assert build(cfg.QueryDefaults, {"rerank": {"reranker": "bge"}}, "t").rerank.active
    with pytest.raises(ConfigError, match="rerank.candidates"):
        build(cfg.QueryDefaults, {"rerank": {"candidates": 0}}, "t")
    with pytest.raises(ConfigError, match="rerank.reranker"):
        build(cfg.QueryDefaults, {"rerank": {"reranker": "Bad-Id"}}, "t")


def _os_def(index_config: dict) -> IndexDef:
    return IndexDef(
        id="os_default",
        backend="opensearch",
        dense_embedder=None,
        sparse_embedder=None,
        index_config=build(os_config.IndexConfig, index_config, "t"),
        query_defaults=os_config.QueryDefaults(),
        applied_index_fp=None,
    )


def test_state_follows_the_index_fingerprint():
    d = _os_def({})
    assert d.status == "unbuilt"
    built = replace(d, applied_index_fp=d.desired_index_fp)
    assert built.status == "ready"
    k1 = _os_def({"lexical": {"similarity": {"k1": 0.9}}}).index_config
    assert replace(built, index_config=k1).status == "needs_rebuild"


def test_rerank_changes_settings_fp_but_not_the_index():
    d = _os_def({})
    bge = Reranker(
        id="bge", provider_model="m", variant="", api="tei", endpoint="http://a", batch_size=32
    )
    on = replace(
        d,
        query_defaults=build(os_config.QueryDefaults, {"rerank": {"reranker": "bge"}}, "t"),
        reranker=bge,
    )
    assert on.desired_index_fp == d.desired_index_fp
    assert on.settings_fp != d.settings_fp
    moved = replace(on, reranker=replace(bge, endpoint="http://b", api_key="k", batch_size=8))
    assert moved.settings_fp == on.settings_fp
    assert replace(on, reranker=replace(bge, provider_model="other")).settings_fp != on.settings_fp


def test_opensearch_build_fp_ignores_only_similarity():
    base = _os_def({})
    k1 = _os_def({"lexical": {"similarity": {"k1": 0.9, "b": 0.4}}})
    synonyms = _os_def({"lexical": {"synonyms": ["laptop, notebook"]}})
    nori = _os_def({"lexical": {"type": "nori"}})
    assert mapping.build_fp(base) == mapping.build_fp(k1)
    assert base.desired_index_fp != k1.desired_index_fp
    assert mapping.build_fp(base) != mapping.build_fp(synonyms)
    assert mapping.build_fp(base) != mapping.build_fp(nori)


def test_switching_analyzer_type_keeps_explicit_similarity():
    d = _os_def({"lexical": {"type": "nori", "similarity": {"k1": 0.9}}})
    assert d.index_config.lexical.similarity.k1 == 0.9
    assert d.index_config.lexical.similarity.b == 0.75


class _Rows:
    """Returns the index_defs rows (no embedder or reranker join) that the indexes lookup reads."""

    def __init__(self, rows):
        self.rows = rows

    async def execute(self, stmt):
        return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: self.rows))


def _row(name: str, **kw) -> dict:
    return {
        "id": name,
        "backend": "postgres",
        "index_config": dump(pg_config.IndexConfig()),
        "query_defaults": dump(pg_config.QueryDefaults()),
        "applied_index_fp": None,
        "dense_id": None,
        "sparse_id": None,
        "reranker_id": None,
        **kw,
    }


def test_unreadable_definition_is_reported_apart():
    # A row from when the result count key was top. The current model rejects unknown keys
    old = _row("pg_old", query_defaults={**dump(pg_config.QueryDefaults()), "top": 10})
    rows = [_row("pg_ok"), old]
    defs, unreadable = asyncio.run(indexes.load_readable(_Rows(rows)))
    assert [d.id for d in defs] == ["pg_ok"]
    assert list(unreadable) == ["pg_old"]
    with pytest.raises(ConfigError, match="pg_old.query_defaults: top"):
        asyncio.run(indexes.load_all(_Rows(rows)))


def test_opensearch_names_keep_definitions_apart():
    names = pytest.importorskip("sergo_search.backends.opensearch.names")
    pattern = names.generation_pattern("db", "a")
    assert names.alias("db", "a") == "phys-db-a"
    assert pattern.match(names.generation("db", "a", "0123abcd", 3)).groups() == ("0123abcd", "3")
    assert not pattern.match(names.generation("db", "a_b", "0123abcd", 3))
    assert not pattern.match(names.alias("db", "a"))
