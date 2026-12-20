/**
 * Starting processing: the presets and models a person picks from, what measuring found, and what
 * a batch started.
 */

import type { CreditUnit } from "./accounts";
import type { List, ProcessingStatus, Ref } from "./base";

/**
 * One input of an AI estimate. While queued or running (the rendition is being made), it is
 * fetched again.
 */
export interface Measurement {
  id: string;
  status: "queued" | "running" | "done" | "failed";
  page_count: number | null;
  reason: string | null;
}

/** One group of preset rules as users see it: the formats processed the same way. */
export interface Rule {
  formats: string[];
  /** Null: the original. Otherwise the rendition of that format. */
  read_as: string | null;
  processor: Ref;
  /** Files under this rule go through a model, page measuring, an estimate and credits. */
  uses_model: boolean;
  /**
   * Only the values that override the processor's defaults. An admin's options for a single
   * file go on top of these.
   */
  options: Record<string, unknown>;
  missing: boolean;
  not_running: boolean;
}

/**
 * A preset available to the user (GET /presets). Chosen in the Process dialog and by
 * uploads through the API.
 */
export interface Preset {
  id: string;
  name: string;
  description: string;
  /** admins: visible to admins only. The Process dialog labels it "Admins only". */
  availability: "admins" | "all";
  uses_model: boolean;
  rules: Rule[];
}

export interface PresetList extends List<Preset> {
  /** The preset last used for processing. Null when it is no longer available. */
  last_used_id: string | null;
}

/**
 * Tokens per page for (this model, a processor). The same values the server uses to hold
 * credits.
 */
export interface ModelEstimate {
  processor_id: string;
  input_tokens_per_page: number;
  output_tokens_per_page: number;
  /**
   * observed (the average of recent pages), manual (set by an admin) or default (the
   * processor's). The estimate tooltip names it.
   */
  source: "observed" | "manual" | "default" | "none";
  /** The number of pages available for the observed value. */
  sample_count: number;
}

/** A model available to the user (GET /models). Billing prices are per 1M tokens. */
export interface AiModel {
  id: string;
  name: string;
  provider: Ref;
  /** Whether document content leaves the install for an outside provider. */
  external: boolean;
  vision: boolean;
  input_price: number;
  output_price: number;
  estimates: ModelEstimate[];
}

export interface AiModelList extends List<AiModel> {
  /** What to preselect when there is no last choice. */
  default_id: string | null;
  last_used_id: string | null;
}

/**
 * What the Process dialog reads. The console loads /presets, /models, /me/credits and
 * /settings together and combines them (loadProcessOptions).
 */
export interface ProcessOptions {
  presets: Preset[];
  models: AiModel[];
  credits: { unit: CreditUnit; balance: number; available: number };
  /** The last choices, or null. For the model: the last choice, then the default model. */
  last: { preset: string | null; model: string | null };
  original_on_demand: boolean;
}

export type ProcessSort = "name" | "estimate";

/** One row of the Process dialog. The server expands selected folders into files. */
export interface ProcessTarget {
  id: string;
  name: string;
  /** The extension. Null when unknown. */
  format: string | null;
  size_bytes: number | null;
  /** The processing status now. A queued or running document cannot be approved again. */
  status: ProcessingStatus;
}

/**
 * POST /batch/process. With dry_run: the files after expanding folders, with their current
 * status. Otherwise: the files that were queued.
 */
export interface ProcessResult {
  count: number;
  documents: ProcessTarget[];
}
