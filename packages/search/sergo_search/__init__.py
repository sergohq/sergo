"""sergo-search builds, maintains and searches physical indexes from index definitions.

The public names are exactly those in _EXPORTS below. Each one imports its module on first use
(PEP 562), so a base install (sqlalchemy, psycopg) that only uses `sergo_search.chunks` and
`tables` does not pull in the engine dependencies (httpx, pydantic and so on). Every other module
is internal.
"""

import importlib

# Public name -> the module that holds it
_EXPORTS = {
    # Schema and loading. Usable with the base install alone
    "metadata": "sergo_search.tables",
    "Chunk": "sergo_search.models",
    "upsert_chunks": "sergo_search.chunks",
    # Types
    "Embedder": "sergo_search.models",
    "Reranker": "sergo_search.models",
    "IndexDef": "sergo_search.models",
    "Filters": "sergo_search.models",
    "Query": "sergo_search.models",
    "Hit": "sergo_search.models",
    # Running
    "Runtime": "sergo_search.runtime",
    "indexes": "sergo_search.indexes",
    "retrieval": "sergo_search.retrieval",
    "sync": "sergo_search.sync",
    "embedders": "sergo_search.embedders",
    "rerankers": "sergo_search.rerankers",
    # Errors
    "SearchError": "sergo_search.errors",
    "NotFound": "sergo_search.errors",
    "AlreadyExists": "sergo_search.errors",
    "ConfigError": "sergo_search.errors",
    "NotBuilt": "sergo_search.errors",
    "EmbedderMismatch": "sergo_search.errors",
    "RerankerMismatch": "sergo_search.errors",
    "AnalyzerMismatch": "sergo_search.errors",
}

__all__ = [
    "AlreadyExists",
    "AnalyzerMismatch",
    "Chunk",
    "ConfigError",
    "Embedder",
    "EmbedderMismatch",
    "Filters",
    "Hit",
    "IndexDef",
    "NotBuilt",
    "NotFound",
    "Query",
    "Reranker",
    "RerankerMismatch",
    "Runtime",
    "SearchError",
    "embedders",
    "indexes",
    "metadata",
    "rerankers",
    "retrieval",
    "sync",
    "upsert_chunks",
]


def __getattr__(name: str):
    if name not in _EXPORTS:
        raise AttributeError(f"module 'sergo_search' has no attribute {name!r}")
    module = importlib.import_module(_EXPORTS[name])
    # Some names export the module itself (indexes), others a name inside it (Chunk)
    return module if module.__name__.endswith(f".{name}") else getattr(module, name)
