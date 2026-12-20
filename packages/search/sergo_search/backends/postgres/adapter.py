"""Postgres adapter: re-exports the names of backends.Backend.

dense is served from the dense store (chunk_dense_<fp>), and lexical from the lexical store
that holds the tsvector (chunk_lexical_<fp>). There is no copy of the text or the vectors, so
all the adapter does is fill the lexical store and build indexes on the stores.

    config.py          config models
    write.py           index creation and cleanup of unused objects
    lexical_store.py   tsvector store
    df_stats.py        df statistics of the lexical store
    search.py          per-signal queries and fusion
"""

from sergo_search.backends.postgres.search import search
from sergo_search.backends.postgres.write import drop_stale, prepare, rebuild, sync

__all__ = ["drop_stale", "prepare", "rebuild", "search", "sync"]
