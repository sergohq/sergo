"""Shared data types and fingerprints. Imports no other module of the package.

A backend adapter only needs the types here. It does not know indexes or retrieval, which read
the definitions. So dependencies flow one way only.

    models <- stores, backends <- indexes, sync, retrieval <- evaluation, cli

A fingerprint is 8 hex characters hashed from settings. Each kind answers a different question.

    Embedder.fingerprint       the vectors produced. Names the vector table chunk_dense_<fp>
    IndexDef.desired_index_fp  the index for the current settings. Rebuild when it differs from
                               applied_index_fp
    IndexDef.settings_fp       every setting that affects search results. Labels experiment runs

Do not change what goes into Embedder.fingerprint, or fingerprint() itself. Backed-up tables of
vectors that cost money to compute are named by this value: change one key and the tables are no
longer found, and everything is embedded again. tests/test_invariants.py pins the value.
"""

import hashlib
import json
from dataclasses import dataclass, field, fields
from typing import Any, Literal

# The chunks columns that scope a search. They are copied into the dense store and into
# OpenSearch documents, because HNSW returns an approximate top-k: filtering by a join with
# chunks afterwards would leave too few results. When adding a column, also change tables.chunks
# and Filters
FILTER_COLUMNS = ("document_id", "folder_id")


def fingerprint(payload: object) -> str:
    """Returns the 8-character hash of a payload.

    Keys are sorted before hashing, so dict order does not matter and the same settings always
    give the same value.
    """
    return hashlib.sha1(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:8]


def _dump(settings_model: Any) -> dict:
    """Returns the JSON form of a settings model, as config.dump does.

    config.dump is not imported: config needs pydantic, and this module must import on the base
    install.
    """
    return settings_model.model_dump(mode="json")


@dataclass(frozen=True)
class Embedder:
    """One row of the `embedders` table. Field names match the column names.

    provider_model, variant, kind, dim and passage_prefix determine the vectors produced, and
    they are what the fingerprint is made of. query_prefix only affects queries. api, endpoint,
    api_key and batch_size are only how the server is called.
    """

    id: str
    provider_model: str
    variant: str
    kind: Literal["dense", "sparse"]
    dim: int | None  # None for sparse
    passage_prefix: str
    query_prefix: str
    # How the server is called, that is, which client module of embedders makes the call
    api: Literal["tei", "openai"]
    endpoint: str
    batch_size: int
    # Left out of repr so that it never shows up in logs or exceptions
    api_key: str | None = field(default=None, repr=False)

    def fingerprint_payload(self) -> dict:
        """Returns the values that determine the vectors: what the fingerprint is made of.

        Do not change the keys or the values (see the module docstring).
        """
        return {
            "model": self.provider_model,
            "variant": self.variant,
            "kind": self.kind,
            "dim": self.dim,
            "passage_prefix": self.passage_prefix,
        }

    @property
    def fingerprint(self) -> str:
        """Fingerprint of the vectors produced. Used in the name of the vector table."""
        return fingerprint(self.fingerprint_payload())

    def settings(self) -> dict:
        """Returns the values that affect search results, for settings_fp and RUN.json.

        How the server is called is left out. The key order is written to RUN.json as it is, so
        keep it stable.
        """
        return {
            "model": self.provider_model,
            "variant": self.variant,
            "kind": self.kind,
            "dim": self.dim,
            "query_prefix": self.query_prefix,
            "passage_prefix": self.passage_prefix,
        }


EMBEDDER_COLUMNS = tuple(f.name for f in fields(Embedder))


@dataclass(frozen=True)
class Reranker:
    """One row of the `rerankers` table. Field names match the column names.

    provider_model and variant determine the scores produced, and they are what settings() is
    made of. api, endpoint, api_key and batch_size are only how the server is called. Nothing a
    reranker produces is stored, so unlike Embedder it has no fingerprint.
    """

    id: str
    provider_model: str
    variant: str
    # How the server is called, that is, which client module of rerankers makes the call
    api: Literal["tei", "cohere"]
    endpoint: str
    batch_size: int
    # Left out of repr so that it never shows up in logs or exceptions
    api_key: str | None = field(default=None, repr=False)

    def settings(self) -> dict:
        """Returns the values that determine the scores, for settings_fp and RUN.json.

        How the server is called is left out.
        """
        return {"model": self.provider_model, "variant": self.variant}


RERANKER_COLUMNS = tuple(f.name for f in fields(Reranker))


@dataclass(frozen=True)
class IndexDef:
    """One `index_defs` row with its embedder rows, its settings read into the backend's models.

    A change to index_config needs a rebuild. A change to query_defaults needs nothing: it
    applies from the next query. The settings models are in backends/<backend>/config.py.
    reranker is the row that rerank.reranker in query_defaults names. It has nothing to do with
    the index, so it is not part of desired_index_fp.
    """

    id: str
    backend: str
    dense_embedder: Embedder | None
    sparse_embedder: Embedder | None
    index_config: Any
    query_defaults: Any
    # desired_index_fp of the settings the last finished build used. None: nothing built yet
    applied_index_fp: str | None
    # None when rerank is off. Also None when the named row is missing, and then the query is
    # rejected
    reranker: Reranker | None = None

    @property
    def desired_index_fp(self) -> str:
        """Fingerprint of the current settings. Rebuild when it differs from applied_index_fp.

        Only the vector fingerprint of each embedder goes in, so moving an endpoint does not
        change the value.
        """
        return fingerprint(
            {
                "backend": self.backend,
                "index_config": _dump(self.index_config),
                "dense_embedder": self.dense_embedder and self.dense_embedder.fingerprint,
                "sparse_embedder": self.sparse_embedder and self.sparse_embedder.fingerprint,
            }
        )

    @property
    def settings_fp(self) -> str:
        """Fingerprint of every setting that affects search.

        Labels an experiment run with the settings that produced it.
        """
        return fingerprint(
            {
                "backend": self.backend,
                "index_config": _dump(self.index_config),
                "query_defaults": _dump(self.query_defaults),
                "dense_embedder": self.dense_embedder and self.dense_embedder.settings(),
                "sparse_embedder": self.sparse_embedder and self.sparse_embedder.settings(),
                "reranker": self.reranker and self.reranker.settings(),
            }
        )

    @property
    def status(self) -> Literal["unbuilt", "needs_rebuild", "ready"]:
        """Whether the physical index exists and was built from the current settings."""
        if self.applied_index_fp is None:
            return "unbuilt"
        if self.applied_index_fp != self.desired_index_fp:
            return "needs_rebuild"
        return "ready"


@dataclass(frozen=True, kw_only=True)
class Chunk:
    """One `chunks` row as the loader fills it.

    Field names and order match the columns. The database fills the computed columns. A `*_text`
    field replaces `text` as that signal's input (None means `text` is used). A `skip_*` field
    leaves this chunk out of that signal. These fields exist because only the loader knows
    which signals are meaningless for a given kind of source.
    """

    id: str
    document_id: str
    folder_id: str | None = None
    title: str | None = None
    text: str
    lexical_text: str | None = None
    skip_lexical: bool = False
    embed_text: str | None = None
    skip_dense: bool = False
    skip_sparse: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


CHUNK_COLUMNS = tuple(f.name for f in fields(Chunk))


@dataclass(frozen=True)
class Filters:
    """The scope of a search.

    Values in one list are ORed. `match` decides how the fields combine: AND for all, OR for
    any. None means no condition, and an empty list means nothing matches. The two are kept
    apart so that a caller whose expanded list came out empty does not get an unscoped search.
    Folders match exactly: to include subfolders, the caller expands the folder tree and passes
    the ids. `any` is for scopes such as "in these folders, or one of these documents".
    """

    document_ids: list[str] | None = None
    folder_ids: list[str] | None = None
    match: Literal["all", "any"] = "all"

    def columns(self) -> dict[str, list[str]]:
        """Returns the conditions that are set, keyed by their FILTER_COLUMNS name.

        The names go into SQL, so they are fixed here.
        """
        cols = {"document_id": self.document_ids, "folder_id": self.folder_ids}
        return {c: list(v) for c, v in cols.items() if v is not None}

    def matches_nothing(self) -> bool:
        """Returns whether an empty list rules out every chunk, so the search can be skipped."""
        empty = [not v for v in self.columns().values()]
        return bool(empty) and (all(empty) if self.match == "any" else any(empty))


@dataclass(frozen=True)
class Query:
    """A query as passed to an adapter.

    params is the definition's query_defaults with the per-query values merged in.
    """

    text: str
    # None when there is no dense embedder or the dense signal is off
    vector: list[float] | None
    params: Any
    filters: Filters = field(default_factory=Filters)


@dataclass(frozen=True)
class Hit:
    """One search result: a chunk and its score."""

    chunk_id: str
    # The reranker's score when rerank is on, otherwise the adapter's combined signal score
    score: float
    # Explanation added by the backend (rank per signal and so on). For display and debugging
    # only, never for ranking
    detail: dict = field(default_factory=dict)
