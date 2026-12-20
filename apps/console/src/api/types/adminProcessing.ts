/**
 * Admin › Processing: processors and their queue, presets and their rules, language models and
 * their providers.
 */

import type { List, PersonRef, Ref } from "./base";

/** One property of a JSON Schema, with only what the console needs to draw a form. */
export interface OptionSchema {
  type?: string | string[];
  properties?: Record<string, OptionSchema>;
  default?: unknown;
  description?: string;
  minimum?: number;
  maximum?: number;
  enum?: unknown[];
  additionalProperties?: boolean;
}

/**
 * What a processor announces about itself. The container writes it at startup, and every
 * field comes from code. Whether it is alive is derived from its instances.
 */
export interface Processor {
  id: string; // task.method, for example read-pdf.pypdfium2
  version: string;
  /** read turns input_formats into chunks; convert produces output_format. */
  kind: "read" | "convert";
  name: string;
  description: string;
  input_formats: string[];
  output_format: string | null;
  /** The JSON Schema of the options, defaults included. */
  options_schema: OptionSchema;
  /**
   * Whether it calls a model. That decides whether a model, page measuring, an estimate and
   * credits are involved.
   */
  uses_model: boolean;
  /** Default tokens per page when a model is used. */
  default_input_tokens_per_page: number | null;
  default_output_tokens_per_page: number | null;
  alive: boolean;
  /** The latest heartbeat of its instances. Null when there is none. */
  last_seen_at: string | null;
  /** The image that last announced it. Tells what to start even when nothing is running. */
  image: string | null;
}

/** One running process. It sends a heartbeat every 60 seconds. */
export interface ProcessorInstance {
  id: string; // hostname:pid
  image: string;
  processor_ids: string[];
  slots: number;
  /** The number of jobs it holds now. */
  running_count: number;
  alive: boolean;
  started_at: string;
  last_seen_at: string;
}

/**
 * The processing queue: status counts per processor, running jobs and recent failures (not
 * those whose work was queued again afterwards).
 */
export interface JobQueue {
  counts: Record<string, Record<string, number>>;
  /** A document's name is null once it was deleted. */
  running: { id: number; processor_id: string | null; document: Ref; attempts: number;
    claimed_by: string | null; started_at: string | null; lease_expired: boolean }[];
  failures: { id: number; processor_id: string | null; kind: "process" | "render"; rendition_format: string | null;
    document: Ref; folder_id: string | null; uploaded_by: PersonRef | null;
    failed_at: string | null; error: string }[];
}

export interface ProcessorList {
  processors: Processor[];
  instances: ProcessorInstance[];
  queue: JobQueue;
}

/**
 * One group of preset rules: the formats that are processed the same way (what is read, the
 * processor, the options). They are stored as one row per format.
 */
export interface PresetRule {
  formats: string[];
  /** Null: the original. Otherwise the rendition of that format (the system picks a converter). */
  read_as: string | null;
  processor: Ref;
  /** Files under this rule go through a model, page measuring, an estimate and credits. */
  uses_model: boolean;
  /** Only the values that override the processor's defaults. */
  options: Record<string, unknown>;
  /** The processor has not announced itself yet. Processing waits until it starts. */
  missing: boolean;
  /** No live instance runs the processor. Processing waits until one starts. */
  not_running: boolean;
  /**
   * default: as the install suggests. changed: edited by an admin. custom: in a preset an
   * admin created.
   */
  source: "default" | "changed" | "custom";
  /** When changed: the rule the install suggests. */
  default: DefaultRule | null;
}

/**
 * A rule the install suggests. Shown next to a changed rule, or as a format an admin removed
 * (dropped).
 */
export interface DefaultRule {
  formats: string[];
  read_as: string | null;
  processor: Ref;
  options: Record<string, unknown>;
}

export type Availability = "off" | "admins" | "all";

/**
 * A processing preset as the admin screen sees it: what users choose in the Process dialog.
 * One rule per format.
 */
export interface AdminPreset {
  id: string;
  name: string;
  description: string;
  position: number;
  /**
   * off: nobody can use it. admins: only admins see it and can approve with it (a place to
   * try a new preset out of sight).
   */
  availability: Availability;
  /** Whether any rule uses a model. The Process dialog uses it to tell free presets apart. */
  uses_model: boolean;
  rules: PresetRule[];
  /**
   * A preset the install suggests. Only the changes are stored in the DB, and "Use the
   * default" reverts them.
   */
  builtin: boolean;
  /** Suggested by the install but deleted by an admin. Visible on the admin screen only. */
  removed: boolean;
  /** The fields that differ from the default (name, availability…). */
  changed: string[];
  /** Formats the install suggests that an admin removed. */
  dropped: DefaultRule[];
}

export interface TokenCounts { input_tokens_per_page: number; output_tokens_per_page: number }

/**
 * Tokens per page for a (model, processor) pair. Estimates use `used` (observed, then
 * manual, then default).
 */
export interface TokenEstimate {
  model: Ref;
  processor: Ref;
  /** Set when there are samples. Used only above min_sample_count. */
  observed: (TokenCounts & { sample_count: number }) | null;
  manual: TokenCounts | null;
  default: TokenCounts | null;
  used: TokenCounts;
  source: "observed" | "manual" | "default" | "none";
  min_sample_count: number;
}

/**
 * A model registered by an admin. Prices are per 1M tokens: cost is what the install pays,
 * price is what is billed.
 */
export interface AdminModel {
  id: string;
  provider: Ref;
  /** Whether document content leaves the install for an outside provider. */
  external: boolean;
  /** The name people see when choosing. */
  name: string;
  /** The name the provider uses. */
  provider_model: string;
  /** The cost per 1M tokens, in the display unit. */
  input_cost: number;
  output_cost: number;
  /** Null: the install's margin_percent. */
  margin_percent: number | null;
  /** The billing price (cost + margin). Estimates use it. */
  input_price: number;
  output_price: number;
  max_concurrency: number;
  retry_seconds: number;
  vision: boolean;
  enabled: boolean;
  /** The Process dialog preselects it when there is no last choice. Only one model has it. */
  is_default: boolean;
}

export type ProviderKind = "openai" | "anthropic" | "gemini" | "openai-compatible" | "cohere" | "tei";

/** What a model is used for. It belongs to each registered model, not to the provider. */
export type ModelUse = "language" | "embedding" | "rerank";

export interface ModelProvider {
  id: string;
  name: string;
  kind: ProviderKind;
  endpoint: string | null;
  external: boolean;
  masked: string | null;
  /** The number of models registered with this provider, per use. */
  used_for: Record<ModelUse, number>;
}

/** One provider kind: what it can do and which fields it takes. */
export interface ProviderKindInfo {
  kind: ProviderKind;
  name: string;
  uses: ModelUse[];
  key_required: boolean;
  endpoint: "none" | "optional" | "required";
}

/** The provider list. `kinds` are the kinds this install can connect to. */
export interface ModelProviderList extends List<ModelProvider> {
  kinds: ProviderKindInfo[];
}
