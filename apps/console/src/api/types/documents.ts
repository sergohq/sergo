/**
 * Documents: the document with its derived status, its processing history, its chunks and
 * renditions.
 */

import type { PersonRef, ProcessingStatus, Ref } from "./base";

/**
 * The processing status. The server does not store it: it is derived from the latest
 * processor_jobs row on read.
 */
export interface Processing {
  status: ProcessingStatus;
  /** What a queued job waits for: the PDF conversion, its turn, or a retry. */
  waiting_for: "conversion" | "turn" | "retry" | null;
  /**
   * No processor that could take the job (the converter, when waiting for a conversion) is
   * running. It carries on when one starts.
   */
  stalled: boolean;
  /** When the job is retried after a failure or a 429. The reason is in `error`. */
  retry_at: string | null;
  /** The preset and processor of that job. `name` is null for a deleted preset. */
  preset: Ref | null;
  processor: Ref | null;
  /**
   * Why it failed. A missing rule or mismatched options are reported here too. While waiting
   * for a retry, the failure just before.
   */
  error: string | null;
  warnings: string[];
  /** When the status last changed. */
  changed_at: string | null;
  /**
   * What the job read: null is the original, otherwise the rendition of that format. Chunk
   * pages refer to that file.
   */
  rendition_format: string | null;
  /**
   * Pages finished so far while running. Only processors that read page by page (models)
   * report it. The total is Doc.page_count.
   */
  done_page_count: number | null;
}

export interface Doc {
  id: string;
  name: string;
  folder_id: string;
  /** The format as processing sees it. Null when unknown. */
  format: string | null;
  size_bytes: number | null;
  /**
   * The page count of the PDF (the original or the rendition). Without one, the page count the
   * chunks give, which is an estimate for formats without pages.
   */
  page_count: number | null;
  /**
   * Chunk pages are estimates: the format has no pages (docx, txt). False once they are matched
   * to the PDF copy.
   */
  pages_estimated: boolean;
  chunk_count: number;
  /** Has chunks and all of them are in the index. */
  indexed: boolean;
  processing: Processing;
  /**
   * The pending approval of a file uploaded with an API key that asked for processing with a
   * model: waiting for the page count, or the reason it was rejected.
   */
  deferred_approval: { status: "measuring" | "rejected"; reason: string | null; estimate: number | null } | null;
  /**
   * People this file is shared with directly. Managers inherited from folders are fetched
   * separately.
   */
  shared_with: PersonRef[];
  uploaded_by: PersonRef;
  /** ISO 8601. lib/format.ts renders it in the reader's locale. */
  uploaded_at: string;
}

/**
 * One processor_jobs row: the processing history of a document. The latest process job that
 * is not cancelled or removed gives the current status.
 */
export interface ProcessingJob {
  id: number;
  /** render makes a rendition (in rendition_format); process produces chunks. */
  kind: "render" | "process";
  /** The processor and the version that ran (filled in when the job finishes). */
  processor: Ref | null;
  processor_version: string | null;
  /** process jobs only: the preset at the time the job was queued. */
  preset: Ref | null;
  /**
   * For a render job the format to make, for a process job the format it read. Null is the
   * original as it is.
   */
  rendition_format: string | null;
  /** All options actually used: the processor's defaults with the rule's overrides on top. */
  options: Record<string, unknown> | null;
  /** Only for jobs that used a model: the model chosen. */
  model: Ref | null;
  /**
   * Options that differ from the processor's defaults. Null when they cannot be compared (the
   * job ran a version other than the processor's current one).
   */
  changed_options: string[] | null;
  status: "waiting" | "queued" | "running" | "done" | "failed" | "cancelled" | "removed";
  attempts: number;
  /**
   * Only for jobs paid with credits: the estimate that was held, and usage × billing price
   * (the cost so far until settled).
   */
  estimate: number | null;
  cost: number | null;
  settled: boolean;
  error: string | null;
  warnings: string[];
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface ChunkItem {
  seq: number;
  page: number | null;
  char_count: number;
  text: string;
  /** The section heading, for formats without pages (docx). */
  heading: string | null;
}

/**
 * A rendition (for now, the PDF of an office file). The document screen shows it when the
 * browser cannot show the original.
 */
export interface Rendition {
  status: ProcessingStatus;
  reason: string | null;
  page_count: number | null;
}

export interface Chunks {
  page: number;
  page_count: number;
  /** The number of chunks in the whole document. */
  chunk_count: number;
  /** The index of the first chunk on this page within the whole document (from 0). */
  offset: number;
  /** Pages are estimates and may differ from those of the original (or its PDF copy). */
  pages_estimated: boolean;
  items: ChunkItem[];
}
