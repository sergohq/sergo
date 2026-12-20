"""Body sent to create a generation (settings and mappings), and the fingerprint of its config.

    settings.analysis     built by the language model of index_config.lexical (lexical/).
                          index_config.lexical.synonyms goes on the search analyzer only
    settings.similarity   index_config.lexical.similarity (BM25)
    mappings.vec          follows index_config.dense. A knn_vector whose dimension comes from
                          the embedder
    mappings.<col>        the columns of models.FILTER_COLUMNS, as keyword

No client is used here, so build_fp can be computed in an install without opensearch-py (the
cli relies on this).
"""

from sergo_search.backends.opensearch.lexical.base import INDEX_ANALYZER, SEARCH_ANALYZER
from sergo_search.config import dump
from sergo_search.models import FILTER_COLUMNS, IndexDef, fingerprint

# Common distance name of the config → space_type of knn_vector
_SPACE_TYPES = {"cosine": "cosinesimil", "l2": "l2", "ip": "innerproduct"}


def _settings(d: IndexDef) -> dict:
    """Builds the index settings: the BM25 values, the analyzers, and knn when there are vectors."""
    lex = d.index_config.lexical
    index: dict = {
        "number_of_shards": 1,
        "number_of_replicas": 0,
        "similarity": {"default": dump(lex.similarity)},
    }
    if d.dense_embedder:
        index["knn"] = True
    return {"index": index, "analysis": lex.analysis()}


def _vec_field(d: IndexDef) -> dict:
    """Builds the mapping of the vec field: a knn_vector with the dimension of the embedder."""
    dense = d.index_config.dense
    return {
        "type": "knn_vector",
        "dimension": d.dense_embedder.dim,
        "method": {
            "name": dense.method,
            "engine": dense.engine,
            "space_type": _SPACE_TYPES[dense.space],
        },
    }


def _properties(d: IndexDef) -> dict:
    """Builds the field mappings: title and body, the filter columns, and vec when it is used."""
    text_field = {"type": "text", "analyzer": INDEX_ANALYZER, "search_analyzer": SEARCH_ANALYZER}
    properties: dict = {"title": dict(text_field), "body": dict(text_field)}
    for col in FILTER_COLUMNS:
        properties[col] = {"type": "keyword"}
    if d.dense_embedder:
        properties["vec"] = _vec_field(d)
    return properties


def body(d: IndexDef) -> dict:
    """Builds the body of the index creation request (settings and mappings)."""
    return {"settings": _settings(d), "mappings": {"properties": _properties(d)}}


def build_fp(d: IndexDef) -> str:
    """Returns the fingerprint of the config that needs a new build to change.

    Configs that differ only in similarity give the same value.
    """
    cfg = dump(d.index_config)
    del cfg["lexical"]["similarity"]
    return fingerprint(
        {
            "index_config": cfg,
            "dense_embedder": d.dense_embedder and d.dense_embedder.fingerprint,
            "sparse_embedder": d.sparse_embedder and d.sparse_embedder.fingerprint,
        }
    )
