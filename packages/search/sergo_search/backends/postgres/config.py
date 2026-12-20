"""Postgres config models. Defaults and allowed ranges for a new definition are set only here.

A created definition holds the full config with the defaults merged in, so changing a default
does not change existing definitions. When adding or removing a field, see the docstring of
sergo_search.config. The keys are explained in docs/config.md.
"""

from typing import Any, ClassVar, Literal

from pydantic import Field, ValidationInfo, field_validator, model_validator

from sergo_search import analyzers
from sergo_search.config import FILL, Model, Rerank, Signal, Unimplemented

# Name of a text search config. It goes into SQL as a literal, so only the shape of an
# identifier is accepted
_TS_CONFIG = r"^[a-z_][a-z0-9_]*$"


class Lexical(Model):
    """How the tsvector is built.

    The fingerprint of this config becomes the name of the lexical store, so definitions with
    the same config share a store.
    """

    # english stems English words and removes stopwords, and leaves Hangul tokens as they are.
    # Analyzer output goes through this config too, so English mixed into the text is
    # normalized as well
    config: str = Field("english", pattern=_TS_CONFIG)
    # Morphological analyzer that runs in the app: Postgres has no Korean parser. None fills
    # the store with to_tsvector in SQL. Given only {"name": "kiwi"}, the other keys are filled
    # with the defaults of that analyzer and the installed version
    analyzer: dict[str, Any] | None = None

    @field_validator("analyzer", mode="before")
    @classmethod
    def _fill_analyzer(cls, v: Any, info: ValidationInfo) -> Any:
        """Fills in the analyzer defaults and installed version, and checks the keys, on create.

        Reading a stored row does not import the analyzer module, because the list of
        definitions has to be readable in an install without the analyzer. The version is
        compared when the analyzer is used.
        """
        if v is None:
            return None
        if not isinstance(v, dict) or v.get("name") not in analyzers.ANALYZERS:
            raise ValueError(f"analyzer needs a name among {', '.join(analyzers.ANALYZERS)}")
        if not (info.context or {}).get(FILL):
            return v
        filled = {**analyzers.config(v["name"]), **v}
        analyzers.validate(filled)
        return filled


class Dense(Model):
    space: Literal["cosine", "l2", "ip"] = "cosine"
    # Same as the pgvector defaults
    m: int = Field(16, ge=2, le=100)
    ef_construction: int = Field(64, ge=4, le=1000)

    @model_validator(mode="after")
    def _ef_construction(self) -> "Dense":
        if self.ef_construction < 2 * self.m:
            raise ValueError("ef_construction must be at least 2 * m")
        return self


class Sparse(Model):
    """Placeholder config. No code reads it yet."""

    kind: str = "sparsevec"


class IndexConfig(Model):
    """Index config, with no BM25 parameters.

    Synonyms and dictionaries are set at deployment time, through the text search config.
    """

    lexical: Lexical = Lexical()
    dense: Dense = Dense()
    sparse: Sparse = Sparse()


class LexicalQuery(Signal):
    weight: float = Field(1.0, ge=0)
    # How the candidates are scored. bm25 is Okapi BM25 with the IDF of the df statistics, the
    # term frequency from the stored tsvector and its number of distinct lexemes as the length
    # (search.py). ts_rank counts matches and divides by the length, with no IDF: the scoring
    # before bm25, kept for comparison (docs/config.md gives the numbers)
    scoring: Literal["bm25", "ts_rank"] = "bm25"
    # BM25 term frequency saturation and length normalization, used only with bm25. The same as
    # the OpenSearch definitions, so that switching backends changes the engine and not the
    # parameters. Short passages score higher with 0.9 and 0.4 (docs/config.md)
    k1: float = Field(1.2, ge=0, le=3)
    b: float = Field(0.75, ge=0, le=1)
    # Ratio of title to body. 0 removes the title from the score. At 3.0 a chunk that matches a
    # little, and only in the title, pushes out chunks whose body matches
    title_weight: float = Field(1.0, ge=0)
    # ts_rank normalization bitmask, used only with ts_rank. 1 divides the score by
    # 1 + log(document length). ts_rank has no IDF, so long chunks full of common morphemes rise
    # to the top. This pushes them down
    normalization: int = Field(1, ge=0, le=63)
    # Operator that joins the query lexemes. None means and for simple without an analyzer,
    # and or otherwise (search.py)
    operator: Literal["or", "and"] | None = None
    # Weight of a match on an aux token, relative to main. Applies only to analyzers that emit
    # aux
    aux_weight: float = Field(0.6, ge=0, le=1)
    # Morphemes found in more chunks than this ratio or this count (the smaller) are left out
    # when the OR candidates are collected, because one common morpheme decides the latency.
    # The score still uses the whole query: bm25 adds those morphemes for the best candidates in
    # a second pass (search.py). The ratio matters on a small corpus of long chunks, where no
    # morpheme reaches the count; null leaves the count alone
    max_df: float | None = Field(0.2, gt=0, le=1)
    max_df_docs: int = Field(50_000, ge=1)


class DenseQuery(Signal):
    # hnsw.ef_search (pgvector range 1 to 1000). Set with SET LOCAL, for the query transaction
    # only. A value below fetch cannot return the wanted number of hits
    ef_search: int = Field(100, ge=1, le=1000)


class SparseQuery(Unimplemented):
    pass


class QueryDefaults(Model):
    """Per-signal query defaults: lexical (BM25) is on, and dense is off.

    The default definition is lexical-only and runs without an embedder. With dense on, the
    recommended weights are lexical 0.6 and dense 0.4.
    """

    top_k: int = Field(10, ge=1)
    lexical: LexicalQuery = LexicalQuery()
    dense: DenseQuery = DenseQuery()
    sparse: SparseQuery = SparseQuery()
    rerank: Rerank = Rerank()

    # Signal names. Fusion and the per-signal ranks in RUN.json follow this order
    SIGNALS: ClassVar[tuple[str, ...]] = ("lexical", "dense", "sparse")
