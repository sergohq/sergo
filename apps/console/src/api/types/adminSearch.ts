/** Admin › Search: embedding and reranker models, index definitions, the OpenSearch connection. */

import type { List, Ref } from "./base";

export type Backend = "postgres" | "opensearch";

/**
 * An embedding model, used by semantic search. The fields that determine the vectors (model,
 * dimension, prefixes) cannot change after creation.
 */
export interface EmbeddingModel {
  id: string;
  provider: Ref;
  provider_model: string;
  /** Measured on save by embedding one sentence. */
  dim: number;
  query_prefix: string;
  passage_prefix: string;
  batch_size: number;
  /** Whether chunk content leaves the install when indexing. */
  external: boolean;
  /** The index definitions that use this model. */
  used_by: string[];
}

/**
 * A reranker: it reorders the top candidates of a search. Nothing is stored for it, so even
 * the model name can be edited.
 */
export interface RerankerModel {
  id: string;
  provider: Ref;
  provider_model: string;
  batch_size: number;
  /** Whether the query and the candidate chunks leave the install on every query. */
  external: boolean;
  used_by: string[];
}

/**
 * One index definition row of sergo_search: what search runs on, and what it needs right
 * now.
 */
export interface IndexDef {
  id: string;
  backend: Backend;
  dense_embedder_id: string | null;
  sparse_embedder_id: string | null;
  reranker_id: string | null;
  /**
   * ready: built with the current settings. needs_rebuild: build-time settings changed after
   * the build. not_built: not fully built yet.
   */
  status: "ready" | "needs_rebuild" | "not_built";
  /** Whether this api process is building it now. */
  building: boolean;
  /** Why the last build failed. */
  build_error: string | null;
  /** With an embedder: progress during a build. */
  vectors: { done: number; total: number } | null;
  /**
   * The fingerprint of the settings the last finished build used. Null when nothing has been
   * built yet.
   */
  applied_index_fp: string | null;
  /** Whether search uses this definition. */
  in_use: boolean;
  /**
   * When the term statistics that BM25 uses were counted, and over how many chunks. Postgres
   * only; recounted about once a day.
   */
  df_stats: { chunk_count: number; built_at: string } | null;
  query_defaults: Record<string, unknown>;
  index_config: Record<string, unknown>;
}

/** The definition list, with what the new-definition dialog can choose from. */
export type IndexDefList = List<IndexDef> & {
  backends: Backend[];
  chunk_count: number;
  pgvector_problem: string | null;
  /**
   * The index_config a new definition starts from, per backend. Used when the backend differs
   * from that of the definition being copied.
   */
  index_config_defaults: Record<string, Record<string, unknown>>;
  /** The names that can be chosen for lexical.config on Postgres. */
  text_search_configs: string[];
};

/** The OpenSearch connection. A null url means not connected. */
export interface OpenSearchConnection {
  url: string | null;
  username: string | null;
  /** The masked form of the saved password. The password itself is never returned. */
  masked: string | null;
  /**
   * env: taken from SEARCH_OPENSEARCH_URL. A connection made here takes precedence over
   * it.
   */
  source: "settings" | "env" | null;
  /** Why it cannot connect. Null when connected. */
  problem: string | null;
  /** Built OpenSearch definitions whose index is missing from this cluster. */
  missing: string[];
}
