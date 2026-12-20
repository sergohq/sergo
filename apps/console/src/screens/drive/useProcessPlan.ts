import { useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import { isBusy } from "../../lib/status";
import { money as fmtMoney, plural } from "../../lib/format";
import type {
  List, Measurement, ModelEstimate, Preset, ProcessOptions, ProcessSort, ProcessTarget, Rule,
} from "../../api/types";

/** One row of the dialog. A file still uploading has no docId yet. */
export interface ProcessRow {
  key: string;
  name: string;
  format: string | null;
  size: number | null;
  docId: string | null;
  /** Upload rows only: 0..1, or error on failure */
  upload?: { progress: number; error?: string };
  status?: ProcessTarget["status"];
}

/** The rule of that preset that reads that format. */
export const ruleFor = (p: Preset | undefined, fmt: string | null): Rule | undefined =>
  p && fmt ? p.rules.find((r) => r.formats.includes(fmt)) : undefined;

/**
 * The calculations behind the process dialog: which preset and rule each row goes to (or why it
 * cannot), page counting and estimates for rows that use a model, the outlook per preset, the
 * skipped rows, and what blocks Process. The dialog passes in the choices (preset, row
 * overrides, model, sort order) and only renders. Pages are counted here while the dialog is
 * open.
 */
export function useProcessPlan({ opened, rows, options, presetId, overrides, modelId, sort }: {
  opened: boolean;
  rows: ProcessRow[] | null;
  options: ProcessOptions | null;
  presetId: string | null;
  /** Row overrides: row key → preset id */
  overrides: Record<string, string>;
  modelId: string | null;
  sort: ProcessSort;
}) {
  const presets = options?.presets ?? [];
  const models = options?.models ?? [];
  const [measured, setMeasured] = useState<Record<string, Measurement>>({});
  useEffect(() => { if (opened) setMeasured({}); }, [opened, options]);

  const model = models.find((m) => m.id === modelId);
  const credits = options?.credits;
  const money = (n: number) => fmtMoney(n, credits?.unit ?? "$");

  const preset = presets.find((p) => p.id === presetId);
  const byId = useMemo(() => new Map(presets.map((p) => [p.id, p])), [presets]);
  /** Presets that read that format: the choices for a row override. */
  const takers = (fmt: string | null) => presets.filter((p) => ruleFor(p, fmt));
  /** Tokens per page for each (model, processor): the same value the server reserves with. */
  const perPage = useMemo(() => {
    const out = new Map<string, ModelEstimate>();
    for (const m of options?.models ?? []) for (const e of m.estimates) out.set(`${m.id} ${e.processor_id}`, e);
    return out;
  }, [options]);

  /** Why a row cannot go to any preset. */
  const blocked = (r: ProcessRow): string | null =>
    r.upload?.error ? `Upload failed — ${r.upload.error}` : isBusy(r) ? "Already processing" : null;

  /** The rule used when processing with that preset, or why the row cannot be sent. */
  const planWith = (r: ProcessRow, pid: string | null)
    : { presetId: string | null; rule: Rule | undefined; why: string | null } => {
    const b = blocked(r);
    if (b) return { presetId: null, rule: undefined, why: b };
    const p = pid ? byId.get(pid) : undefined;
    if (!p) return { presetId: pid, rule: undefined, why: null };
    const rule = ruleFor(p, r.format);
    if (!rule) return { presetId: pid, rule, why: r.format ? `${p.name} can't read .${r.format}` : "Unknown file type" };
    const m = r.docId ? measured[r.docId] : undefined;
    if (rule.uses_model && m?.status === "failed") return { presetId: pid, rule, why: m.reason ?? "Couldn't measure" };
    return { presetId: pid, rule, why: null };
  };
  /** The preset a row will use. A row override wins over the preset chosen above. */
  const plan = (r: ProcessRow) => planWith(r, overrides[r.key] ?? presetId);
  const paid = (r: ProcessRow) => !!plan(r).rule?.uses_model;

  /**
   * Estimate for a rule that uses a model: pages × tokens per page for (model, processor) ×
   * billing rate. null while not known yet.
   */
  const costWith = (r: ProcessRow, rule: Rule | undefined): number | null => {
    const m = r.docId ? measured[r.docId] : undefined;
    if (!rule?.uses_model || !model || m?.status !== "done" || m.page_count === null) return null;
    const t = perPage.get(`${model.id} ${rule.processor.id}`);
    const inTok = t?.input_tokens_per_page ?? 0, outTok = t?.output_tokens_per_page ?? 0;
    return (m.page_count * (inTok * model.input_price + outTok * model.output_price)) / 1_000_000;
  };
  const estimate = (r: ProcessRow) => costWith(r, plan(r).rule);

  const list = rows ?? [];
  const sorted = [...list].sort((a, b) => {
    // Free rows are all 0 and tie-break by name. Expensive rows go on top.
    if (sort === "estimate") {
      const cost = (r: ProcessRow) => estimate(r) ?? (paid(r) ? 0.000001 : 0);
      const d = cost(b) - cost(a);
      if (d) return d;
    }
    return a.name.localeCompare(b.name);
  });
  const pending = list.filter((r) => r.upload && r.upload.progress < 1 && !r.upload.error);
  const uploading = pending.length > 0;

  /**
   * Whether to count the pages of a row. If the preset the row will use reads with a model, the
   * estimate needs it. Otherwise it only serves to show the other presets' estimates side by
   * side, so count only when counting is not a conversion (a PDF original is only counted) or
   * the conversion happens whichever preset is chosen (every preset reads the format from its
   * PDF copy). A docx that Basic reads from the original is not converted until AI is chosen.
   */
  const worthMeasuring = (r: ProcessRow): boolean => {
    if (plan(r).rule?.uses_model) return true;
    const rules = takers(r.format).map((p) => ruleFor(p, r.format)!);
    if (!rules.some((rule) => rule.uses_model)) return false;
    return r.format === "pdf" || rules.every((rule) => rule.read_as === "pdf");
  };

  /**
   * What if that preset were used for everything: the estimates shown side by side on the cards.
   * Row overrides are not counted. Among rows the preset cannot read, only those another preset
   * reads are counted: rows nobody reads do not help tell the cards apart and show in the skipped
   * line below. waiting means still counting; unmeasured is the number of rows that are counted
   * only once that preset is chosen.
   */
  const outlook = (p: Preset) => {
    let read = 0, charged = 0, sum = 0, waiting = false, unmeasured = 0, cant = 0;
    for (const r of list) {
      if (blocked(r)) continue;
      const q = planWith(r, p.id);
      if (q.why) { if (takers(r.format).length) cant++; continue; }
      read++;
      if (!q.rule?.uses_model) continue;
      charged++;
      const c = costWith(r, q.rule);
      if (c !== null) sum += c;
      else if (worthMeasuring(r)) waiting = true;
      else unmeasured++;
    }
    return { read, paid: charged, sum, waiting, unmeasured, cant };
  };

  /**
   * What the estimate is based on: one line per processor of the rows the model would read with
   * that preset (same order as estimates.py).
   */
  const basis = (p: Preset | undefined): string => {
    if (!p || !model) return "";
    const procs = [...new Set(list.map((r) => planWith(r, p.id).rule)
      .filter((rule) => rule?.uses_model).map((rule) => rule!.processor.id))];
    return procs.map((proc) => {
      const e = perPage.get(`${model.id} ${proc}`);
      const n = e?.sample_count ?? 0;
      return e?.source === "observed" ? `Average of the last ${plural(n, "page")} ${model.name} read`
        : e?.source === "manual" ? `An admin's value — ${model.name} has read ${n ? `only ${plural(n, "page")}` : "no pages"} yet`
        : e?.source === "default" ? `Default value — ${model.name} has read ${n ? `only ${plural(n, "page")}` : "no pages"} yet`
        : "No estimate yet";
    }).join("\n");
  };

  // Counting pages also makes the PDF copy, so only rows that are worthMeasuring. While any are
  // pending, ask again every 2 seconds.
  const toMeasure = list.filter((r) => r.docId && !blocked(r) && worthMeasuring(r)
    && !["done", "failed"].includes(measured[r.docId]?.status ?? ""))
    .map((r) => r.docId!);
  const measureKey = toMeasure.join(",");
  useEffect(() => {
    if (!opened || !measureKey) return;
    let live = true;
    const ask = () => api<List<Measurement>>("/batch/measure", {
      method: "POST", body: JSON.stringify({ document_ids: measureKey.split(",") }),
    }).then(({ items }) => {
      if (live) setMeasured((old) => ({ ...old, ...Object.fromEntries(items.map((m) => [m.id, m])) }));
    }).catch(() => {});
    ask();
    const t = setInterval(ask, 2000);
    return () => { live = false; clearInterval(t); };
  }, [opened, measureKey]);

  const ready = list.filter((r) => { const p = plan(r); return !p.why && p.rule && r.docId; });
  const paidRows = ready.filter(paid);
  const measuring = paidRows.some((r) => measured[r.docId!]?.status !== "done");
  // If counting has a reason attached (the converter is not running), show it in place of
  // "Counting pages…": waiting would never end.
  const stuck = paidRows.map((r) => measured[r.docId!])
    .find((m) => (m?.status === "queued" || m?.status === "running") && m.reason)?.reason;
  const total = paidRows.reduce((sum, r) => sum + (estimate(r) ?? 0), 0);
  // With a negative balance, or not enough available balance, rows that use a model cannot be
  // approved. The user fixes it by giving rows another preset.
  const short = paidRows.length > 0 && !!credits && (credits.balance < 0 || total > credits.available);
  const freePresets = presets.filter((p) => !p.uses_model).map((p) => p.name).join(" or ") || "a free preset";

  // Group skipped rows by reason, using the leading part of ones like "Upload failed — 413"
  const skips = new Map<string, number>();
  for (const r of list) {
    // Even before a preset is chosen: rows that no preset reads
    const why = plan(r).why ?? (!blocked(r) && !takers(r.format).length
      ? (r.format ? `No preset reads .${r.format}` : "Unknown file type") : null);
    if (why) skips.set(why.split(" — ")[0], (skips.get(why.split(" — ")[0]) ?? 0) + 1);
  }
  const skipped = [...skips.values()].reduce((a, b) => a + b, 0);
  // Rows the chosen preset cannot read but another preset can: something to fix in the table
  const fixable = preset ? list.filter((r) => !blocked(r) && !ruleFor(preset, r.format)
    && !overrides[r.key] && takers(r.format).length > 0).length : 0;

  // What blocks the button, shown above it together with a way to fix it
  const stop = !preset || uploading ? null
    : paidRows.length && models.length === 0 ? "No model is set up — ask an admin, or pick " + freePresets + "."
    : paidRows.length && !model ? "Pick a model."
    : short && credits && credits.balance < 0
      ? `Your balance is ${money(credits.balance)}, so files read by a model can't be processed. `
        + `Set them to ${freePresets}, or ask an admin for credits.`
    : short && credits
      ? `This needs about ${money(total)} and you have ${money(credits.available)} available. `
        + `Set some files to ${freePresets}, or ask an admin for credits.`
    : null;

  return {
    presets, models, model, credits, money, preset, byId, measured,
    takers, blocked, plan, paid, estimate, outlook, basis,
    list, sorted, pending, uploading, ready, paidRows, measuring, stuck, total, short,
    skips, skipped, fixable, stop,
  };
}
