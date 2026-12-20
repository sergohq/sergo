import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Alert, Anchor, Badge, Button, Group, Select, Stack, Table, Text, Tooltip } from "@mantine/core";
import {
  IconAlertTriangle, IconArrowRight, IconRobot, IconSearch, IconThumbDown, IconThumbUp, IconUser,
} from "@tabler/icons-react";
import { api, ApiError } from "../api/client";
import { messageFor } from "../lib/messages";
import { FileIcon } from "../components/FileIcon";
import { ScopeField } from "../components/ScopePicker";
import { EMPTY_SCOPE, isEmptyScope, type Scope, scopeFromParams, withScope } from "../lib/scope";
import { ScreenState } from "../components/ScreenState";
import { useShell } from "../components/ShellContext";
import { toast } from "../lib/toast";
import type { AgentKey, Feedback, List, SearchPassage, SearchResult, SearchResponse } from "../api/types";
import { plainMarkdown } from "../lib/format";
import { Head, InfoRow, Section } from "../components/Details";
import { ListFoot } from "../components/ListFoot";
import { DetailsToggle, useDetailsPane } from "./admin/parts";
import "../components/list.css";
import { onEmptySpace } from "../lib/list";

/** Steps of "Show more". The last one is enforcement.TOP_MAX on the server. */
const TOPS = [10, 20, 50];

/**
 * Search: the same search agents get. It writes no answer (there is no LLM): the passages found
 * are the result.
 *
 * Same frame as Drive: header (the query), a row of choices (scope, search as), result list,
 * details pane. One result per document, with the best passage cut to two or three lines and
 * the query terms highlighted. The full passage, other passages of the same document, the
 * reasons for the rank and feedback are in the details pane. The query comes from the search
 * box in the top bar through the URL (?q=).
 */
export default function Search() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q")?.trim() ?? "";
  const asAgent = params.get("as");
  const { folders } = useShell();
  // The chosen scope lives in the URL, so a reload or a shared link runs the same search
  const filter = useMemo(() => scopeFromParams(params), [params]);
  const setFilter = (s: Scope) => setParams(withScope(params, s), { replace: true });
  // A count raised by Show more belongs to that search only: a new query, search-as or filter
  // starts from the first step
  const searchKey = `${q}|${asAgent ?? ""}|${JSON.stringify(filter)}`;
  const [more, setMore] = useState({ key: "", top: TOPS[0] });
  const top = more.key === searchKey ? more.top : TOPS[0];
  const setTop = (t: number) => setMore({ key: searchKey, top: t });
  const [res, setRes] = useState<SearchResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [agents, setAgents] = useState<AgentKey[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  // The passage chosen for each result: the top passage by default, another via the details pane
  const [passageOf, setPassageOf] = useState<Record<string, string>>({});
  // `${chunk}:${verdict}` → feedback id, so a wrong click can be undone on the spot
  const [marked, setMarked] = useState<Map<string, string>>(new Map());
  const [detailsOpen, setDetailsOpen] = useDetailsPane();

  useEffect(() => {
    api<List<AgentKey>>("/agent-keys").then((r) => setAgents(r.items)).catch(() => setAgents([]));
  }, []);
  useEffect(() => {
    if (q) void run();
    else setRes(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchKey, top]);

  // When the query changes quickly an earlier request can answer late: use only the last one
  const runSeq = useRef(0);
  async function run() {
    const mine = ++runSeq.current;
    setRunning(true);
    setError(null);
    const body: Record<string, unknown> = { query: q, limit: top };
    if (!isEmptyScope(filter)) body.filter = { folder_ids: filter.folders, document_ids: filter.documents };
    if (asAgent) body.agent_key_id = asAgent;
    try {
      const r = await api<SearchResponse>("/search", { method: "POST", body: JSON.stringify(body) });
      if (mine !== runSeq.current) return;
      setRes(r);
      if (!r.results.some((x) => x.document.id === selected)) setSelected(null);
      void loadMarked(q, r, mine);
    } catch (e) {
      if (mine !== runSeq.current) return;
      setError(e instanceof ApiError ? messageFor(e) : messageFor(null));
      setRes(null);
    } finally {
      if (mine === runSeq.current) setRunning(false);
    }
  }

  const setAs = (v: string | null) => {
    // Searching again inside the key's scope gives my filter a different meaning: clear it
    const p = withScope(params, EMPTY_SCOPE);
    if (v) p.set("as", v); else p.delete("as");
    setParams(p, { replace: true });
  };

  /**
   * Loads what was marked for this query before, so Helpful still shows on coming back and is not
   * clicked twice. Passages are matched by excerpt: chunk ids change on reprocessing, so feedback
   * is stored with the excerpt.
   */
  async function loadMarked(query: string, r: SearchResponse, seq: number) {
    try {
      const mineRows = (await api<List<Feedback>>(`/me/feedback?query=${encodeURIComponent(query)}`)).items;
      if (seq !== runSeq.current) return;
      const next = new Map<string, string>();
      for (const ref of r.results) {
        for (const p of [ref, ...ref.passages]) {
          for (const f of mineRows) {
            if (f.document?.id === ref.document.id && (f.excerpt ?? "") === (p.excerpt ?? "").trim()) {
              next.set(`${p.chunk_id}:${f.verdict}`, f.id);
            }
          }
        }
      }
      setMarked(next);
    } catch { /* marking still works: the server does not store the same mark twice */ }
  }

  async function mark(r: SearchResult, p: SearchPassage, verdict: "up" | "down") {
    try {
      const item = await api<{ id: string }>("/feedback", {
        method: "POST",
        body: JSON.stringify({ query: q, document_id: r.document.id, excerpt: p.excerpt, page: p.page, verdict }),
      });
      setMarked(new Map([...marked, [`${p.chunk_id}:${verdict}`, item.id]]));
    } catch (e) {
      toast(messageFor(e));
    }
  }
  async function unmark(p: SearchPassage, verdict: "up" | "down") {
    const key = `${p.chunk_id}:${verdict}`;
    const id = marked.get(key);
    if (!id) return;
    try {
      await api(`/feedback/${id}`, { method: "DELETE" });
      const next = new Map(marked);
      next.delete(key);
      setMarked(next);
    } catch (e) {
      toast(messageFor(e));
    }
  }

  const refs = res?.results ?? [];
  // The same text in several files: a copy says "also in" on its row (the rows stay, so each
  // can still be selected)
  const twins = useMemo(() => {
    const byText = new Map<string, string[]>();
    for (const r of refs) if (r.excerpt) byText.set(r.excerpt, [...(byText.get(r.excerpt) ?? []), r.document.id]);
    return byText;
  }, [refs]);
  const picked = refs.find((r) => r.document.id === selected);
  const agent = asAgent ? agents.find((a) => a.id === asAgent) : undefined;
  const terms = useMemo(() => termsOf(q), [q]);
  const matched = res?.steps.find((a) => a.name === "Matched")?.detail;

  return (
    <div className="drive">
      <section className="list-pane">
        <div className="list-head">
          <div className="head-titles">
            <nav className="crumbs" aria-label="Search">
              <span className="crumb"><a style={{ cursor: "default" }}>Search inside documents</a></span>
            </nav>
            <div className="head-title-row">
              <h1 className="list-title">{q ? `“${q}”` : "Search"}</h1>
            </div>
          </div>
          <div style={{ flex: 1 }} />
          <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen(!detailsOpen)} />
        </div>
        <div className="keys-toolbar">
          {/* Search as: me, or the scope of an agent key I own (previews what the agent gets) */}
          <Select size="xs" radius="xl" w={220} aria-label="Search as" allowDeselect={false}
            leftSection={agent ? <IconRobot size={14} stroke={1.6} /> : <IconUser size={14} stroke={1.6} />}
            value={asAgent ?? "~me"} onChange={(v) => setAs(v === "~me" ? null : v)}
            data={[{ value: "~me", label: "As me" },
              ...agents.map((a) => ({ value: a.id, label: `As ${a.name}` }))]} />
          {!agent && (
            <div style={{ width: 240 }}>
              <ScopeField folders={folders} value={filter} onChange={setFilter} emptyLabel="Everything I can read" />
            </div>
          )}
          {agent && (
            <Text size="xs" c="dimmed">Searching what this key can read, with the paths it sees</Text>
          )}
          <Text size="xs" c="dimmed" ml="auto">
            {running ? "Searching…" : res ? `${refs.length} file${refs.length === 1 ? "" : "s"}${matched ? ` · ${matched}` : ""}` : ""}
          </Text>
        </div>

        <div className="list-scroll"
          onClick={onEmptySpace(() => setSelected(null))}>
          {error && (
            <Alert color="red" variant="light" radius="md" m="sm" icon={<IconAlertTriangle size={18} />} title="Search failed">
              <Text size="sm">{error}</Text>
              {/* As on the list and keys screens: no retyping once the connection is back */}
              <Button size="xs" radius="xl" variant="default" mt="sm" loading={running} onClick={() => void run()}>
                Try again
              </Button>
            </Alert>
          )}
          {res?.warnings.includes("filter_outside_scope") && (
            <Alert color="orange" variant="light" radius="md" m="sm" icon={<IconAlertTriangle size={18} />}
              title="You can't read anything in this scope">
              <Text size="sm">
                It may name folders you no longer have access to. Pick another scope, or search everything.
              </Text>
            </Alert>
          )}
          <Table verticalSpacing={10} horizontalSpacing="sm" highlightOnHover={false}
            className="drive-table keys-table search-table" role="grid">
            <Table.Tbody>
              {refs.map((r) => {
                const others = (r.excerpt ? twins.get(r.excerpt) ?? [] : []).filter((id) => id !== r.document.id);
                const at = where(r, r.document.pages_estimated);
                return (
                  <Table.Tr key={r.document.id} className={"drive-row" + (selected === r.document.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === r.document.id} aria-label={`Result ${r.document.name}`}
                    onClick={() => setSelected(r.document.id)}
                    onKeyDown={(e) => { if (e.key === "Enter") setSelected(r.document.id); }}>
                    <Table.Td style={{ width: 32 }} />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap" align="flex-start">
                        <FileIcon name={r.document.name} size={20} className="row-icon" />
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <Group gap={8} wrap="nowrap">
                            <Text size="sm" fw={500} truncate>{r.document.name}</Text>
                            {r.passages.length > 0 && (
                              <Badge size="sm" variant="light" color="gray" style={{ flex: "none" }}>
                                +{r.passages.length} more
                              </Badge>
                            )}
                          </Group>
                          <Text size="xs" c="dimmed" truncate>
                            {r.document.folder_path}{at && ` · ${at}`}
                            {others.length > 0 && ` · same text in ${others.length} other file${others.length === 1 ? "" : "s"}`}
                          </Text>
                          <Text size="sm" className="result-snippet" mt={4}>
                            <Marked text={snippet(r.excerpt ?? "", terms)} terms={terms} />
                          </Text>
                        </div>
                      </Group>
                    </Table.Td>
                  </Table.Tr>
                );
              })}
              {res && refs.length === 0 && (
                <Table.Tr className="state-row">
                  <Table.Td />
                  <Table.Td>
                    <ScreenState status="empty" plain
                      icon={<IconSearch size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                      title="Nothing matched"
                      hint={agent ? "This agent key's scope has nothing that matches."
                        : "Open a document you expected to see — its status badge says where it dropped out."} />
                  </Table.Td>
                </Table.Tr>
              )}
              {!res && !error && (
                <Table.Tr className="state-row">
                  <Table.Td />
                  <Table.Td>
                    {running ? <ScreenState status="loading" /> : (
                      <ScreenState status="empty" plain
                        icon={<IconSearch size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                        title="Search inside your documents from the box above"
                        hint="You get the passages an agent would get — and why each one ranked." />
                    )}
                  </Table.Td>
                </Table.Tr>
              )}
            </Table.Tbody>
          </Table>
          {/* top results after collapsing by document. More means asking the server again with a
              larger top. Hidden when there is no more (next_offset is null). */}
          {res && res.next_offset != null && top < TOPS[TOPS.length - 1] && (
            <Group justify="center" my="md">
              <Button size="xs" radius="xl" variant="default" loading={running}
                onClick={() => setTop(TOPS[TOPS.indexOf(top) + 1])}>Show more</Button>
            </Group>
          )}
        </div>

        <ListFoot text={res ? `${refs.length} file${refs.length === 1 ? "" : "s"}` : ""} />
      </section>

      {detailsOpen && (
        <aside className="details-pane" aria-label="Details">
          {picked ? (
            <ResultDetails r={picked} terms={terms}
              passage={passageOf[picked.document.id] ?? picked.chunk_id}
              onPassage={(id) => setPassageOf({ ...passageOf, [picked.document.id]: id })}
              marked={marked} onMark={mark} onUnmark={unmark} onClose={() => setDetailsOpen(false)}
              meaningSearch={res?.modes.includes("dense") ?? false} />
          ) : (
            <HowItRan res={res} agent={agent} filtered={!isEmptyScope(filter)} onClose={() => setDetailsOpen(false)} />
          )}
        </aside>
      )}
    </div>
  );
}

/** Where in the document the passage is: page ("≈" when the document's pages are estimated, for
 *  formats without pages) and heading (docx section, pptx slide title). */
function where(p: SearchPassage, estimated: boolean): string | null {
  const page = p.page !== null ? `${estimated ? "≈ " : ""}page ${p.page}` : null;
  return [page, p.heading ? `§ ${p.heading}` : null].filter(Boolean).join(" · ") || null;
}

// ── Highlighting query terms ──────────────────────────────────

/** Splits the query into words to highlight. Single Latin letters (a, I) are everywhere: skip. */
function termsOf(q: string): string[] {
  const words = q.split(/\s+/).map((w) => w.trim()).filter((w) => w && !/^[a-z]$/i.test(w));
  return [...new Set(words)].sort((a, b) => b.length - a.length);
}

/**
 * Makes the text readable. Text from a PDF is broken at every line: keep only blank lines
 * (paragraphs) and turn other line breaks into spaces.
 */
function tidy(text: string): string {
  text = plainMarkdown(text);
  return text.split(/\n[ \t]*\n\s*/).map((p) => p.replace(/\s+/g, " ").trim()).filter(Boolean).join("\n\n");
}

const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Two or three lines around the first match, or the beginning if nothing matches (a hit found
 *  by meaning). */
function snippet(text: string, terms: string[], around = 160): string {
  const flat = plainMarkdown(text).replace(/\s+/g, " ").trim();
  if (!terms.length) return flat.slice(0, around * 2);
  const m = new RegExp(terms.map(escape).join("|"), "i").exec(flat);
  if (!m) return flat.slice(0, around * 2);
  let from = Math.max(0, m.index - around / 2);
  // Do not start mid-word: back up to just after a nearby space ("…simple", not "…imple")
  const space = flat.lastIndexOf(" ", from);
  if (from > 0 && space >= 0 && from - space < 24) from = space + 1;
  return (from > 0 ? "…" : "") + flat.slice(from, from + around * 2);
}

function Marked({ text, terms }: { text: string; terms: string[] }) {
  if (!terms.length) return <>{text}</>;
  const parts = text.split(new RegExp(`(${terms.map(escape).join("|")})`, "gi"));
  return <>{parts.map((p, i) => (i % 2 === 1 ? <mark key={i}>{p}</mark> : <span key={i}>{p}</span>))}</>;
}

// ── Details pane ─────────────────────────────────────────────

function HowItRan({ res, agent, filtered, onClose }: {
  res: SearchResponse | null; agent?: AgentKey; filtered: boolean; onClose: () => void;
}) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconSearch size={20} stroke={1.6} />} name="How this search ran" onClose={onClose} />
      <Section rule={false}>
        <Text size="sm" c="dimmed">
          The same search your agents run, step by step, so you can see why a result came up. No
          answer is written — the passages are the result.
        </Text>
      </Section>
      {res && (
        <Section title="Steps">
          <Stack gap={12}>
            <InfoRow label="As"><Text size="sm">{agent ? `Agent key ${agent.name}` : "You"}{filtered && " · narrowed by your filter"}</Text></InfoRow>
            {res.steps.map((a) => (
              <InfoRow key={a.name} label={a.name}><Text size="sm">{a.detail}</Text></InfoRow>
            ))}
          </Stack>
        </Section>
      )}
      <Section title="Reading the results">
        <Text size="sm" c="dimmed">
          One line per file, with its best passage. Pick one to read the whole passage, see the
          file's other passages, and why it ranked where it did.
        </Text>
      </Section>
    </Stack>
  );
}

const SIGNALS: Record<string, string> = { lexical_rank: "Keywords rank", dense_rank: "Meaning rank" };

function ResultDetails({ r, terms, passage, onPassage, marked, onMark, onUnmark, onClose, meaningSearch }: {
  r: SearchResult; terms: string[]; passage: string; onPassage: (id: string) => void;
  /** If the index has no search by meaning, that rank row is not drawn: it would always say
   *  "Not found this way" and confuse. */
  meaningSearch: boolean;
  marked: Map<string, string>;
  onMark: (r: SearchResult, p: SearchPassage, v: "up" | "down") => void;
  onUnmark: (p: SearchPassage, v: "up" | "down") => void;
  onClose: () => void;
}) {
  const all: SearchPassage[] = [r, ...r.passages];
  const p = all.find((x) => x.chunk_id === passage) ?? r;
  const est = r.document.pages_estimated;
  const { score, ...signals } = p.scores;
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<FileIcon name={r.document.name} size={20} />} name={r.document.name} onClose={onClose} />
      <Section rule={false}>
        <Text size="xs" c="dimmed">{r.document.folder_path}</Text>
        <Link to={`/documents/${r.document.id}${p.page !== null ? `?page=${p.page}` : ""}`} className="key-row"
          style={{ marginTop: 6 }}>
          <Text size="sm" style={{ flex: 1 }}>Open the document{where(p, est) && ` (${where(p, est)})`}</Text>
          <IconArrowRight size={15} stroke={1.8} className="key-row-icon" />
        </Link>
      </Section>

      <Section title={all.length > 1 ? `Passage ${all.indexOf(p) + 1} of ${all.length}` : "Passage"}>
        <Text size="sm" className="passage-full"><Marked text={tidy(p.excerpt ?? "")} terms={terms} /></Text>
        <Group gap={6} mt="sm">
          {(["up", "down"] as const).map((v) => {
            const on = marked.has(`${p.chunk_id}:${v}`);
            const other = marked.has(`${p.chunk_id}:${v === "up" ? "down" : "up"}`);
            const Icon = v === "up" ? IconThumbUp : IconThumbDown;
            const label = v === "up" ? "Helpful" : "Not helpful";
            return on ? (
              <Group key={v} gap={4}>
                <Badge size="sm" variant="light" color={v === "up" ? "green" : "orange"} leftSection={<Icon size={12} />}>{label}</Badge>
                <Anchor component="button" type="button" size="xs" c="dimmed" onClick={() => onUnmark(p, v)}>Undo</Anchor>
              </Group>
            ) : (
              <Button key={v} size="compact-xs" variant="default" leftSection={<Icon size={14} stroke={1.6} />}
                disabled={other} onClick={() => onMark(r, p, v)}>{label}</Button>
            );
          })}
        </Group>
        <Text size="xs" c="dimmed" mt={6}>Kept with this query — it's how search gets measured.</Text>
      </Section>

      {all.length > 1 && (
        <Section title="In this file">
          <Stack gap={2}>
            {all.map((x, i) => (
              <button key={x.chunk_id} type="button" className={"key-row passage-pick" + (x.chunk_id === p.chunk_id ? " on" : "")}
                onClick={() => onPassage(x.chunk_id)}>
                <Text size="xs" c="dimmed" truncate style={{ flex: "none", width: 52 }}>{where(x, est) ?? `#${i + 1}`}</Text>
                <Text size="xs" truncate style={{ flex: 1, textAlign: "left" }}>{snippet(x.excerpt ?? "", terms, 60)}</Text>
              </button>
            ))}
          </Stack>
        </Section>
      )}

      <Section title="Why it ranked">
        <Stack gap={12}>
          <InfoRow label="Score" hint={meaningSearch
            ? ["Each signal's scores scaled to 0–1, then averaged by the index's weights.",
              "Only the order matters — not the number."]
            : ["From keyword matching — meaning search is off for this index.", "Only the order matters — not the number."]}>
            <Text size="sm">{score?.toFixed(4) ?? "—"}</Text>
          </InfoRow>
          {Object.entries(SIGNALS).filter(([k]) => meaningSearch || k !== "dense_rank").map(([k, label]) => (
            <InfoRow key={k} label={label}>
              {k in signals
                ? <Text size="sm">#{signals[k]}</Text>
                : <Tooltip withArrow label={k === "lexical_rank" ? "None of the words matched" : "Not among the closest in meaning"}>
                    <Text size="sm" c="dimmed">Not found this way</Text>
                  </Tooltip>}
            </InfoRow>
          ))}
        </Stack>
      </Section>
    </Stack>
  );
}
