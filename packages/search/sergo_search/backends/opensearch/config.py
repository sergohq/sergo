"""OpenSearch config models.

Defaults and allowed ranges for a new definition are set only here and in the lexical package.
lexical is split into one module per language under lexical/, which also holds the BM25 values
(similarity) and the synonyms. A created definition carries the full merged config, so changing
a default does not change existing definitions (when adding or removing a field, see the
docstring of sergo_search.config). The keys are explained in docs/config.md.
"""

from typing import ClassVar, Literal

from pydantic import Field, model_validator

from sergo_search.backends.opensearch.lexical import English, LexicalConfig
from sergo_search.config import Model, Rerank, Signal, Unimplemented


class Dense(Model):
    method: Literal["hnsw"] = "hnsw"
    # ef_search is sent with each query, which is how the lucene engine takes it
    engine: Literal["lucene"] = "lucene"
    space: Literal["cosine", "l2", "ip"] = "cosine"


class Sparse(Model):
    """Placeholder. No code reads it yet."""

    kind: str = "rank_features"


class IndexConfig(Model):
    lexical: LexicalConfig = Field(default_factory=English)
    dense: Dense = Dense()
    sparse: Sparse = Sparse()


class LexicalQuery(Signal):
    weight: float = Field(0.5, ge=0)
    # Weight of the title field. 0 removes the title from the query. Raising it lets documents
    # that match only in the title push out documents whose body matches
    title_weight: float = Field(1.0, ge=0)
    # How title and body are scored together. combined_fields treats the two fields as one
    # field when it counts tf, length and IDF (BM25F)
    query: Literal["best_fields", "most_fields", "cross_fields", "combined_fields"] = (
        "combined_fields"
    )

    @model_validator(mode="after")
    def _combined_weight(self) -> "LexicalQuery":
        # The engine rejects a field weight below 1 with combined_fields. Reported here, before
        # the remote error
        if self.query == "combined_fields" and 0 < self.title_weight < 1:
            raise ValueError("title_weight must be 0 or >= 1 for combined_fields")
        return self


class DenseQuery(Signal):
    # HNSW search width. None uses the engine default. A value below fetch cannot return the
    # wanted number of hits
    ef_search: int | None = Field(100, ge=1)


class SparseQuery(Unimplemented):
    pass


class QueryDefaults(Model):
    """Per-signal query defaults. Only lexical (BM25) is on.

    The default definition runs without an embedder. A hybrid definition gives dense a weight.
    """

    top_k: int = Field(10, ge=1)
    lexical: LexicalQuery = LexicalQuery()
    dense: DenseQuery = DenseQuery()
    sparse: SparseQuery = SparseQuery()
    rerank: Rerank = Rerank()

    SIGNALS: ClassVar[tuple[str, ...]] = ("lexical", "dense", "sparse")
