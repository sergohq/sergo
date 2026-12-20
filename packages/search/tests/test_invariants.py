"""Pins the values whose change would make backed-up vectors that cost money unusable.

They are the dense store table name, the fingerprint of the embedding input and the BEIR load
format. Vectors live in chunk_dense_<Embedder.fingerprint>, and a row counts as fresh while
chunks.embed_input_fp matches. If any of these values changes, the table is not found or every
row has to be embedded again.
"""

from sergo_search import dense_store
from sergo_search.evaluation import beir
from sergo_search.models import Embedder, fingerprint
from sergo_search.tables import chunks


def _embedder(**kw) -> Embedder:
    base = {
        "id": "x",
        "provider_model": "m",
        "variant": "",
        "kind": "dense",
        "dim": 8,
        "passage_prefix": "",
        "query_prefix": "",
        "api": "tei",
        "endpoint": "http://localhost",
        "batch_size": 8,
    }
    return Embedder(**{**base, **kw})


def test_oai_3_large_table_name():
    e = _embedder(
        id="oai_3_large",
        provider_model="azure/openai/text-embedding-3-large-adot",
        dim=3072,
        api="openai",
        endpoint="https://example.com/v1",
        batch_size=256,
    )
    assert dense_store.table_name(e) == "chunk_dense_3adafb93"
    assert dense_store.vector_type(e) == "halfvec"


def test_e5_small_table_name():
    e = _embedder(
        id="e5_small",
        provider_model="intfloat/multilingual-e5-small",
        dim=384,
        passage_prefix="passage: ",
        query_prefix="query: ",
    )
    assert dense_store.table_name(e) == "chunk_dense_fca10646"
    assert dense_store.vector_type(e) == "vector"


def test_calling_fields_stay_out_of_the_fingerprint():
    a = _embedder()
    b = _embedder(
        id="y", api="openai", endpoint="https://other", batch_size=1, query_prefix="q"
    )
    assert a.fingerprint == b.fingerprint


def test_fingerprint_function():
    # sha1, sort_keys, ensure_ascii=False, first 8 characters. The expected value was computed
    # with an earlier implementation
    assert fingerprint({"b": 1, "a": "가"}) == "7fd940a8"
    assert fingerprint({"a": "가", "b": 1}) == "7fd940a8"


def test_embed_input_fp_expression():
    assert chunks.c.embed_input_fp.computed.sqltext.text == "md5(coalesce(embed_text, text))"


def test_beir_chunk_format():
    (row,) = beir.to_chunks(
        [{"_id": "317339#6", "title": " 제목 ", "text": "본문"}],
        dataset_id="miracl-ko-10k",
        folder_id=None,
        embed_title=True,
        strip_html_comments=False,
    )
    assert row.id == "miracl-ko-10k:317339#6"
    assert row.document_id == "317339#6"
    assert row.title == "제목"
    assert row.embed_text == "제목\n본문"


def test_beir_keeps_body_whitespace():
    # Only the title is stripped and the text is kept as is. A change here changes every
    # embed_input_fp
    (row,) = beir.to_chunks(
        [{"_id": "1", "title": "제목", "text": " 본문\n"}],
        dataset_id="d",
        folder_id=None,
        embed_title=True,
        strip_html_comments=False,
    )
    assert row.text == " 본문\n"
    assert row.embed_text == "제목\n 본문\n"


def test_beir_empty_text_is_skipped_by_every_signal():
    # ViDoRe page markdown has empty pages. Sent to an API embedder, one empty input fails the
    # whole batch
    empty, blank, prose = beir.to_chunks(
        [
            {"_id": "1", "title": "", "text": ""},
            {"_id": "2", "title": "제목", "text": " \n"},
            {"_id": "3", "title": "", "text": "본문"},
        ],
        dataset_id="d",
        folder_id=None,
        embed_title=True,
        strip_html_comments=False,
    )
    for row in (empty, blank):
        assert row.skip_lexical and row.skip_dense and row.skip_sparse
    assert not (prose.skip_lexical or prose.skip_dense or prose.skip_sparse)


def test_beir_without_title_keeps_text_as_embedding_input():
    (row,) = beir.to_chunks(
        [{"_id": "1", "title": "", "text": "본문"}],
        dataset_id="d",
        folder_id="f",
        embed_title=True,
        strip_html_comments=False,
    )
    assert row.title is None and row.embed_text is None
