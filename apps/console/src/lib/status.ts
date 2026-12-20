import { useEffect, useState } from "react";
import { api } from "../api/client";
import { extOf } from "./format";
import type { Doc, PresetList } from "../api/types";

/**
  * The value of the status column in lists. What a user wants to know is whether search can find
  * the document, so the processing status (derived from processor_jobs) and whether it is in the
  * index (`indexed`) fold into one badge. Lists, the details pane and the document screen use it.
 */
export type DriveStatus =
  | "searchable" | "queued" | "retrying" | "processing" | "syncing" | "not_processed" | "unsupported" | "no_text"
  | "failed";

/**
 * Whether processing is under way (queued or running). Such a document cannot be approved again,
 * and "Cancel processing" is shown.
 */
export const isBusy = (p: { status?: string | null }) => p.status === "queued" || p.status === "running";

/**
  * `readable` holds the formats that at least one preset available to the viewer can read. With
  * it, an unprocessed file that no preset reads is "unsupported" instead of "not_processed", so
  * that "Process…" is not suggested. Omit it while it is unknown (still loading).
 */
export function driveStatus(d: Doc, readable?: Set<string>): DriveStatus {
  const p = d.processing;
  // Waiting for the retry time after a failure differs from waiting for a turn, so it has its own
  // status. The reason is in the tooltip (busyText).
  if (p.status === "queued" && p.waiting_for === "retry") return "retrying";
  if (p.status === "queued") return "queued";
  if (p.status === "running") return "processing";
  if (p.status === "failed") return "failed";
  if (d.indexed) return "searchable";
  if (d.chunk_count > 0) return "syncing";
  if (p.status === "none") {
    return readable && !readable.has(formatOf(d)) ? "unsupported" : "not_processed";
  }
  return "no_text";
}

/** Progress of page-by-page processing: "8 of 50 pages read". Null when unknown. */
const progressText = (d: Doc): string | null =>
  d.processing.done_page_count
    ? `${d.processing.done_page_count}${d.page_count ? ` of ${d.page_count}` : ""} pages read` : null;

/** Shown when no processor that could take the job is running. Used by lists and the document. */
export const STALLED =
  "No processor for this is running right now. It carries on by itself when one starts.";

/** Says where a document under processing is waiting, so a seemingly stuck one explains itself. */
export function busyText(doc: Doc): string {
  const p = doc.processing;
  if (p.stalled) return `${p.status === "running" ? "Stopped" : "Queued"} — ${STALLED}`;
  if (p.status === "running") {
    const progress = progressText(doc);
    return `Running${p.processor ? ` (${p.processor.id})` : ""}${progress ? ` — ${progress}` : ""}`;
  }
  if (p.waiting_for === "conversion") return "Queued — waiting for the PDF conversion";
  if (p.waiting_for === "retry" && p.retry_at) {
    const at = new Date(p.retry_at);
    const clock = at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const when = at > new Date() ? ` at ${clock}` : "";
    return `Retrying${when} after: ${p.error ?? "an error"}`;
  }
  return "Queued — waiting for its turn";
}

/**
  * Text specific to one document, added to the badge tooltip and the details pane: progress, the
  * failure reason, or why an AI request made with a key was rejected. It shows why the document is
  * in its status without opening the document screen.
 */
export function statusNote(d: Doc): string | null {
  if (d.deferred_approval?.status === "rejected") return `A key asked for AI processing, but it wasn't approved: ${d.deferred_approval.reason ?? ""}`;
  if (d.deferred_approval?.status === "measuring") return "A key asked for AI processing — waiting for a page count";
  if (isBusy(d.processing)) return busyText(d);
  return d.processing.error ?? null;
}

/** Statuses the server will change soon. While any is present, lists and the document refetch. */
export const needsPolling = (s: DriveStatus) =>
  s === "queued" || s === "retrying" || s === "processing" || s === "syncing";

/** The format the server determined, or else the extension of the name. */
const formatOf = (d: Doc) => d.format ?? extOf(d.name);

/**
  * Badge appearance. Most rows in a list are searchable, so that one must be the quietest for the
  * others to stand out. Running (processing, syncing) is blue; waiting (queued) is a blue outline
  * and retrying an orange outline; those that need attention (no text, failed) are orange and red;
  * those merely left out of search (not processed, unsupported) are a gray outline.
 */
export const STATUS: Record<DriveStatus, {
  label: string; color: string; variant: "light" | "outline"; hint: string; order: number;
}> = {
  searchable: { label: "Searchable", color: "gray", variant: "light", order: 0,
    hint: "Processed and in the index" },
  queued: { label: "Queued", color: "accent", variant: "outline", order: 1,
    hint: "Waiting to start" },
  retrying: { label: "Retrying", color: "orange", variant: "outline", order: 1.5,
    hint: "The last try failed — it tries again by itself" },
  processing: { label: "Processing", color: "accent", variant: "light", order: 2,
    hint: "Running now" },
  syncing: { label: "Syncing", color: "accent", variant: "light", order: 3,
    hint: "Chunks are ready — the index is catching up" },
  not_processed: { label: "Not processed", color: "gray", variant: "outline", order: 4,
    hint: "Not in search — process it to get chunks" },
  unsupported: { label: "Can't process", color: "gray", variant: "outline", order: 5,
    hint: "No processing preset reads this type of file — it stays out of search" },
  no_text: { label: "No text", color: "orange", variant: "light", order: 6,
    hint: "Processed, but no text came out of it" },
  failed: { label: "Failed", color: "red", variant: "light", order: 7,
    hint: "Processing failed — the reason is in the details" },
};

let readableOnce: Promise<Set<string>> | null = null;

/**
 * Formats that at least one preset reads. Loaded once per page load, since admins change presets
 * rarely.
 */
export function useReadableFormats(): Set<string> | undefined {
  const [formats, setFormats] = useState<Set<string>>();
  useEffect(() => {
    readableOnce ??= api<PresetList>("/presets")
      .then((o) => new Set(o.items.flatMap((p) => p.rules.flatMap((r) => r.formats))))
      .catch((e) => { readableOnce = null; throw e; });
    let live = true;
    readableOnce.then((f) => { if (live) setFormats(f); }).catch(() => {});
    return () => { live = false; };
  }, []);
  return formats;
}
