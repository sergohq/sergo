/**
 * An index definition's settings as a tree of values: reading one, changing one, listing what
 * differs from the defaults, and the rows the details pane shows.
 */

import { plural } from "../../../lib/format";
import type { IndexDef } from "../../../api/types";

export type Cfg = Record<string, unknown>;

export const isCfg = (v: unknown): v is Cfg => typeof v === "object" && v !== null && !Array.isArray(v);

export const at = (cfg: Cfg, path: string): unknown =>
  path.split(".").reduce<unknown>((o, k) => (isCfg(o) ? o[k] : undefined), cfg);

export const withValue = (cfg: Cfg, path: string, value: unknown): Cfg => {
  const [k, ...rest] = path.split(".");
  return { ...cfg, [k]: rest.length ? withValue(isCfg(cfg[k]) ? cfg[k] : {}, rest.join("."), value) : value };
};

/** Only the values of cfg that differ from base. The server merges over the copied settings,
 *  so only changed keys are sent. */
export function changes(base: Cfg, cfg: Cfg): Cfg {
  const out: Cfg = {};
  for (const [k, v] of Object.entries(cfg)) {
    const was = base[k];
    if (isCfg(v) && isCfg(was)) {
      const c = changes(was, v);
      if (Object.keys(c).length) out[k] = c;
    } else if (JSON.stringify(v) !== JSON.stringify(was)) out[k] = v;
  }
  return out;
}

export const leaves = (c: Cfg): number => Object.values(c).reduce<number>((n, v) => n + (isCfg(v) ? leaves(v) : 1), 0);

/** The server rejects it too, but say so before Create: on pgvector ef_construction must be at
 *  least twice m. */
export const indexError = (backend: string, cfg: Cfg, meaning: boolean) =>
  backend === "postgres" && meaning && Number(at(cfg, "dense.ef_construction")) < 2 * Number(at(cfg, "dense.m"))
    ? "At least twice m" : undefined;

export const STEMMERS = [
  { value: "porter2", label: "porter2 — Snowball English" },
  { value: "english", label: "english — Porter" },
  { value: "light_english", label: "light_english — KStem, milder" },
  { value: "minimal_english", label: "minimal_english — plurals only" },
];

export const SPACES = [
  { value: "cosine", label: "cosine" },
  { value: "ip", label: "inner product (ip)" },
  { value: "l2", label: "Euclidean (l2)" },
];

const stopLabel = (v: unknown) =>
  Array.isArray(v) ? `${plural(v.length, "stop word")}` : v === "_none_" ? "no stop words" : "English stop words";

/** Index settings shown in the details. Changing them takes a new definition. */
export function indexRows(d: IndexDef): [string, string][] {
  const c = d.index_config;
  const rows: [string, string][] = [];
  if (d.backend === "opensearch") {
    const type = at(c, "lexical.type");
    rows.push(["Analyzer", type === "english"
      ? `english · ${at(c, "lexical.stemmer")} · ${stopLabel(at(c, "lexical.stopwords"))}` : String(type)]);
    rows.push(["Keyword scoring", `BM25 k1 ${at(c, "lexical.similarity.k1")} · b ${at(c, "lexical.similarity.b")}`]);
    const syn = at(c, "lexical.synonyms");
    rows.push(["Synonyms", Array.isArray(syn) && syn.length ? plural(syn.length, "rule") : "None"]);
  } else {
    const analyzer = at(c, "lexical.analyzer");
    rows.push(["Language", `${at(c, "lexical.config")}`
      + (isCfg(analyzer) ? ` · ${analyzer.name} analyzer` : "")]);
  }
  if (d.dense_embedder_id) {
    rows.push(["Vector distance", d.backend === "postgres"
      ? `${at(c, "dense.space")} · HNSW m ${at(c, "dense.m")} · ef_construction ${at(c, "dense.ef_construction")}`
      : String(at(c, "dense.space"))]);
  }
  return rows;
}
