/**
 * Timestamps arrive as ISO 8601 with an offset and are turned into text here —
 * in the reader's locale and timezone, never the server's.
 *
 * The server used to send display strings (`08-14 12:00`), which meant every
 * reader saw the server's clock and the server's idea of what a date looks
 * like: no year, ambiguous digit order (`08-09` is August 9th to a US reader
 * and September 8th to most others), and no way to compute "3 days ago".
 */

const RELATIVE = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });

/** Divide down through the units rather than looking ahead for the right one. */
const DIVISIONS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["second", 60],
  ["minute", 60],
  ["hour", 24],
  ["day", 7],
  ["week", 4.34524],
  ["month", 12],
];

/** Nothing sensible to draw — a malformed timestamp shouldn't read as a date. */
export const NO_VALUE = "—";

/** "3 days ago" · "now" · "in 23 days" — how long, which is what staleness is. */
export function relative(iso: string): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return NO_VALUE;
  let delta = (t - Date.now()) / 1000; // negative = past
  for (const [unit, size] of DIVISIONS) {
    if (Math.abs(delta) < size) return RELATIVE.format(Math.round(delta), unit);
    delta /= size;
  }
  return RELATIVE.format(Math.round(delta), "year");
}

/** "Aug 14, 2026" — a day that stands on its own, like when a key was issued. */
export function date(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? NO_VALUE
    : d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

/** "Aug 14, 2026, 12:00 PM" — the exact moment, for audit rows and tooltips. */
export function dateTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? NO_VALUE
    : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** Chronological order — comparing ISO strings breaks across offsets. */
export function byTime(a: string, b: string): number {
  return (Date.parse(a) || 0) - (Date.parse(b) || 0);
}

/**
 * A credit amount in the install's display unit. ₩ has no decimals; "cr" goes after the number.
 * Very small values read "<0.01".
 */
export function money(value: number, unit: string, opts: { sign?: boolean; precise?: boolean } = {}): string {
  const sign = opts.sign && value > 0 ? "+" : value < 0 ? "−" : "";
  const v = Math.abs(value);
  const digits = unit === "₩" ? 0 : 2;
  const tiny = v > 0 && v < (unit === "₩" ? 1 : 0.01);
  // precise: for ledger-like lists where small amounts appear on every row. A repeated "<0.01"
  // says nothing there, so show two significant digits.
  const num = tiny && opts.precise ? v.toPrecision(2).replace(/0+$/, "")
    : tiny ? `<${unit === "₩" ? "1" : "0.01"}`
    : v.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return unit === "cr" ? `${sign}${num} cr` : `${sign}${unit}${num}`;
}

/** A file size, formatted the same way in lists, the details pane and dialogs. */
export function bytes(n: number | null | undefined): string {
  if (n == null) return NO_VALUE;
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}

/**
  * Strips markdown marks for display. Chunks are markdown (headings and tables from docx, pages
  * transcribed by AI), so passages and previews drop the marks only: the # of "## Title", the ** of
  * bold, the | of tables and their separator rows. MCP returns chunks unchanged, since the
  * structure means something to a model.
 */
export function plainMarkdown(text: string): string {
  return text.split("\n")
    .filter((l) => !/^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(l))
    .map((l) => {
      let x = l.replace(/^\s{0,3}#{1,6}\s+/, "").replace(/\*\*|__/g, "");
      if (/^\s*\|.*\|\s*$/.test(x)) {
        x = x.trim().slice(1, -1).split("|").map((c) => c.trim()).filter(Boolean).join(" · ");
      }
      return x;
    })
    .join("\n");
}

/** "1 file", "3 files". Only for words whose plural adds an s. */
export function plural(n: number, one: string): string {
  return `${n} ${one}${n === 1 ? "" : "s"}`;
}

/** The extension of a name: "Report.PDF" gives "pdf". "" when there is no dot. */
export const extOf = (name: string): string =>
  name.includes(".") ? name.split(".").pop()!.toLowerCase() : "";

/** Formats written as extensions: ["pdf", "docx"] gives ".pdf .docx". */
export const extList = (formats: string[]): string => formats.map((f) => `.${f}`).join(" ");

/**
  * What a document was processed with: "Basic · PDF text layer". The preset and the processor it
  * picked, joined the same way on every screen. An unknown side is left out.
 */
export const presetProcessor = (preset?: string | null, processor?: string | null): string =>
  [preset, processor].filter(Boolean).join(" · ");

/** The name of a referenced thing, or its id when it was deleted and has no name. Null if none. */
export const refName = (r: { id: string; name: string | null } | null | undefined): string | null =>
  r ? r.name ?? r.id : null;

/** presetProcessor for a processing run or job. A deleted preset has no name, so its id is used. */
export const ranWith = (r: {
  preset: { id: string; name: string | null } | null; processor: { id: string; name: string | null } | null;
}): string => presetProcessor(refName(r.preset), refName(r.processor));

/** Time elapsed since `iso`: "45s", "2m", "3h 5m", "1d 2h" (the two largest units at most). */
export function elapsed(iso: string | null): string {
  if (!iso) return NO_VALUE;
  const s = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (s < 60) return `${s}s`;
  const parts: [number, string][] = [[Math.floor(s / 86400), "d"], [Math.floor((s % 86400) / 3600), "h"],
    [Math.floor((s % 3600) / 60), "m"]];
  return parts.filter(([n]) => n).slice(0, 2).map(([n, u]) => `${n}${u}`).join(" ");
}
