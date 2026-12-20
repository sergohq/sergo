"""Admin › Search: embedding and reranker models, index definitions, the OpenSearch connection."""

from typing import Literal

from .base import Model, Ref


class EmbeddingModel(Model):
    """An embedding model: an embedders row of sergo_search.

    The fields that determine the vectors cannot change after it is created.
    """

    id: str
    provider: Ref
    provider_model: str  # the provider's name for the model
    dim: int  # measured on save by embedding one sentence
    query_prefix: str
    passage_prefix: str
    batch_size: int
    external: bool  # whether chunk content leaves the install at indexing
    used_by: list[str]  # the index definitions that use this model


class EmbeddingModelList(Model):
    items: list[EmbeddingModel]


class RerankerModel(Model):
    """A reranker: a rerankers row of sergo_search.

    Nothing computed with it is stored, so even the model name can be changed.
    """

    id: str
    provider: Ref
    provider_model: str
    batch_size: int
    external: bool  # whether every query and its candidate chunks leave the install
    used_by: list[str]


class RerankerModelList(Model):
    items: list[RerankerModel]


class DfStats(Model):
    chunk_count: int  # chunks at the time of the count
    built_at: str


class RebuildStarted(Model):
    id: str  # the index whose rebuild started


Backend = Literal["postgres", "opensearch"]


class VectorProgress(Model):
    done: int  # vectors filled
    total: int  # chunks to embed


class IndexDef(Model):
    id: str
    backend: Backend
    dense_embedder_id: str | None
    sparse_embedder_id: str | None
    reranker_id: str | None  # query_defaults.rerank.reranker, None when rerank is off
    # ready: built with the current settings. needs_rebuild: the build-time settings changed
    # after the build (Rebuild in place). not_built: never fully built, which is what a new
    # definition is while it builds.
    status: Literal["ready", "needs_rebuild", "not_built"]
    building: bool  # whether this api process is building it now
    build_error: str | None  # why the last build failed; cleared by building again
    vectors: VectorProgress | None  # with an embedder: progress during the build
    # Fingerprint of the settings of the last finished build. None when it was never built.
    applied_index_fp: str | None
    in_use: bool  # whether search uses this definition
    df_stats: DfStats | None  # postgres only: when the statistics for BM25 were counted
    query_defaults: dict
    index_config: dict


class IndexDefList(Model):
    items: list[IndexDef]
    backends: list[Backend]  # backends a new definition can pick; opensearch only when connected
    chunk_count: int  # chunks to embed: the estimate for a new definition
    # Why search by meaning cannot run on Postgres (pgvector is missing, for example). null means
    # it can. It does not concern opensearch.
    pgvector_problem: str | None
    # The index_config a new definition starts from, per backend, for when its backend differs
    # from that of the definition it is copied from.
    index_config_defaults: dict[str, dict]
    text_search_configs: list[str]  # names lexical.config can take on Postgres


class OpenSearchConnection(Model):
    """The OpenSearch connection (opensearch.py). A null url means not connected."""

    url: str | None
    username: str | None
    masked: str | None  # the sealed password, masked; the password itself is never shown again
    # env: from SEARCH_OPENSEARCH_URL. A connection made on this screen wins over it.
    source: Literal["settings", "env"] | None
    problem: str | None  # why it cannot connect; null when it can
    # Built OpenSearch definitions whose index is missing on this cluster. They need a Rebuild.
    missing: list[str]
