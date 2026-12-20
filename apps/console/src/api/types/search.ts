/** Search results, and feedback on them. */

import type { PersonRef, Ref } from "./base";

export interface SearchPassage {
  chunk_id: string;
  excerpt: string | null;
  page: number | null;
  /** The section heading of a docx, the slide title of a pptx. */
  heading: string | null;
  /** Its page may hold a figure, chart or table the text misses. */
  view_page_may_help: boolean;
  /** The final score and the per-signal values the backend adds (lexical_rank, dense_rank…). */
  scores: Record<string, number>;
}

export interface SearchResult extends SearchPassage {
  /** pages_estimated: `page` is an estimate, for a format without pages (docx, txt). */
  document: { id: string; name: string; folder_path: string; pages_estimated: boolean };
  /**
   * The next ranked passages of the same document: the rest of what is folded into one row
   * per document.
   */
  passages: SearchPassage[];
}

export interface SearchResponse {
  results: SearchResult[];
  /** The offset of the next page. Null when the candidates the definition takes are used up. */
  next_offset: number | null;
  steps: { name: string; detail: string }[];
  /**
   * Present only when there is something to report. filter_outside_scope: the filter does not
   * overlap what the caller can see, so nothing was searched.
   */
  warnings: "filter_outside_scope"[];
  /** The search modes the index uses. Without dense, the semantic rank is not shown. */
  modes: ("lexical" | "dense")[];
}

/**
 * A verdict left on a search result or a chunk. The console reads only the user's own
 * (GET /me/feedback).
 */
export interface Feedback {
  id: string;
  query: string;
  /** The document name at the time. Null when the document has been deleted. */
  document: Ref | null;
  excerpt: string | null;
  page: number | null;
  verdict: "up" | "down";
  ranking: Record<string, unknown> | null;
  settings_fp: string | null;
  created_by: PersonRef;
  created_at: string;
}
