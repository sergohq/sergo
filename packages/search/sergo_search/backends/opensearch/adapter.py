"""OpenSearch adapter: re-exports the names that backends.Backend requires.

This backend is a remote index that uses in-engine analyzers (english, nori) and knn_vector.

    config.py    config models. lexical is one module per language in lexical/ (english, nori)
    mapping.py   body of a generation (analyzers and mapping) and build_fp
    client.py    cluster connection. The address comes from the environment, so it is not part
                 of the fingerprint
    names.py     remote index names
    write.py     preparing a generation (full load or clone), moving the alias, syncing
                 documents. Vectors are read from the dense store and loaded as they are
    search.py    hybrid query. The engine's search pipeline fuses the signals
"""

from sergo_search.backends.opensearch.search import search
from sergo_search.backends.opensearch.write import drop_stale, prepare, rebuild, sync

__all__ = ["drop_stale", "prepare", "rebuild", "search", "sync"]
