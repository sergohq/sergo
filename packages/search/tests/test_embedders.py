"""Checks the validation of embedder registration and the list of embedder apis."""

import asyncio
from typing import get_args, get_type_hints

import pytest

from sergo_search import embedders, tables
from sergo_search.errors import ConfigError
from sergo_search.models import Embedder


def _embedder(**kw) -> Embedder:
    base = {
        "id": "e5",
        "provider_model": "m",
        "variant": "",
        "kind": "dense",
        "dim": 8,
        "passage_prefix": "",
        "query_prefix": "",
        "api": "openai",
        "endpoint": "http://e",
        "batch_size": 8,
        "api_key": "secret",
    }
    return Embedder(**{**base, **kw})


class _NoDb:
    """Fails if execute is called. Shows that validation ends before anything reaches the DB."""

    async def execute(self, stmt):
        raise AssertionError("reached the database")


def test_add_rejects_null_text_before_the_insert():
    with pytest.raises(ConfigError, match="variant must be a string"):
        asyncio.run(embedders.add(_NoDb(), _embedder(variant=None)))


def test_add_rejects_an_unknown_api_before_the_insert():
    with pytest.raises(ConfigError, match="unknown embedder api 'nope'; known: tei, openai"):
        asyncio.run(embedders.add(_NoDb(), _embedder(api="nope")))


def test_api_lists_agree():
    # The client modules, the CHECK constraint and the type of the field each list the apis
    in_type = get_args(get_type_hints(Embedder)["api"])
    assert set(embedders.APIS) == set(tables.EMBEDDER_APIS) == set(in_type)
