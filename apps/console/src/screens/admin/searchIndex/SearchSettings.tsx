import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Badge, Button, Group, Stack, Table, Text, Tooltip } from "@mantine/core";
import {
  IconArrowsLeftRight, IconDatabase, IconPlus, IconRefresh, IconSwitchHorizontal, IconTrash,
} from "@tabler/icons-react";
import { api } from "../../../api/client";
import { messageFor } from "../../../lib/messages";
import { ScreenState, type LoadState } from "../../../components/ScreenState";
import { toast } from "../../../lib/toast";
import { Head, Section } from "../../../components/Details";
import { RowMenu, type Action } from "../../../components/ActionMenu";
import { ListFoot } from "../../../components/ListFoot";
import {
  ConfirmModal, ContextMenu, DetailsToggle, PlainTh, StateRow, useDetailsPane, type Confirm,
} from "../parts";
import type {
  EmbeddingModel, IndexDef, IndexDefList, List, OpenSearchConnection, RerankerModel,
} from "../../../api/types";
import { onEmptySpace } from "../../../lib/list";
import { Compare } from "./Compare";
import { ConnectOpenSearch, OpenSearchState } from "./OpenSearch";
import { IndexDetails, IndexState } from "./IndexDetails";
import { NewDefinition } from "./NewDefinition";
import { errorText } from "./errorText";
import "../../../components/list.css";

/**
 * Admin › Search index: what search runs on (the index definition) and how to change it.
 * Query-time settings (weights, reranker) are edited in place in the definition's details.
 * Build-time settings (backend, embedding model, index settings) need a new definition copied
 * from the current one: it is built in the background, compared, then switched to. The old
 * definition stays until deleted, so the switch can be undone.
 */
export default function AdminSearchSettings() {
  const [params, setParams] = useSearchParams();
  const selected = params.get("select");
  const [list, setList] = useState<IndexDefList | null>(null);
  const [embedding, setEmbedding] = useState<EmbeddingModel[]>([]);
  const [rerankers, setRerankers] = useState<RerankerModel[]>([]);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [ctx, setCtx] = useState<{ x: number; y: number; actions: Action[] } | null>(null);
  const [detailsOpen, setDetailsOpen] = useDetailsPane();
  // New definition dialog. from copies that definition (the "Change…" of the index settings in
  // the details); settings opens the dialog with that section expanded.
  const [creating, setCreating] = useState<{ from?: string; settings?: boolean } | null>(null);
  const [comparing, setComparing] = useState<IndexDef | null>(null);
  const [confirming, setConfirming] = useState<Confirm | null>(null);
  // The OpenSearch connection loads separately: the server tries to connect, which can take
  // seconds, and the list should not wait for it
  const [os, setOs] = useState<OpenSearchConnection | null>(null);
  const [connecting, setConnecting] = useState(false);

  const defs = list?.items ?? [];
  const inUse = defs.find((d) => d.in_use);
  const load = () =>
    Promise.all([
      api<IndexDefList>("/admin/indexes"), api<List<EmbeddingModel>>("/admin/embedding-models"),
      api<List<RerankerModel>>("/admin/rerankers"),
    ]).then(([l, e, r]) => { setList(l); setEmbedding(e.items); setRerankers(r.items); setState("ready"); })
      .catch((e) => { setError(messageFor(e)); setState("error"); });
  const loadOs = () => api<OpenSearchConnection>("/admin/opensearch").then(setOs).catch(() => setOs(null));
  useEffect(() => { load(); loadOs(); }, []);
  // Poll while building, so progress (vector count) and completion show
  const working = defs.some((d) => d.building || (d.status === "not_built" && !d.build_error));
  const loadRef = useRef(load);
  loadRef.current = load;
  useEffect(() => {
    if (!working) return;
    const t = setInterval(() => { loadRef.current(); }, 3000);
    return () => clearInterval(t);
  }, [working]);

  const pick = (name: string | null) => {
    const p = new URLSearchParams(params);
    if (name) p.set("select", name); else p.delete("select");
    setParams(p, { replace: true });
  };

  /** Runs one action. A failure shows the server's message as is (it says how to fix it). */
  async function run(key: string, call: () => Promise<unknown>, done?: string): Promise<boolean> {
    setBusy(key);
    try {
      await call();
      if (done) toast(done, "ok");
      await load();
      return true;
    } catch (e) {
      toast(errorText(e));
      return false;
    } finally {
      setBusy(null);
    }
  }
  const rebuild = (d: IndexDef) => run(`${d.id}:rebuild`,
    () => api(`/admin/indexes/${d.id}/rebuild`, { method: "POST" }),
    d.status === "not_built" ? "Building again." : "Rebuild started. Search keeps answering from the current index until the new one is full.");
  const switchTo = (d: IndexDef) => {
    const before = inUse;
    return run(`${d.id}:use`, () => api(`/admin/indexes/${d.id}`, {
      method: "PATCH", body: JSON.stringify({ in_use: true }),
    }), `Search uses ${d.id} now.`).then((ok) => {
      if (ok && before && before.id !== d.id) {
        setConfirming({
          title: `Remove ${before.id}?`, action: "Remove",
          body: <>Search no longer uses it. Kept, it stays up to date — with another embedding model, every new
            chunk is embedded twice. Keep it if you might switch back.</>,
          run: () => remove(before),
        });
      }
    });
  };
  const remove = (d: IndexDef) => run(`${d.id}:remove`,
    () => api(`/admin/indexes/${d.id}`, { method: "DELETE" }), `${d.id} removed.`)
    .then((ok) => { if (ok && selected === d.id) pick(null); });
  const actions = (d: IndexDef): Action[] => [
    { key: "use", label: "Use this one", icon: <IconSwitchHorizontal size={16} stroke={1.7} />,
      disabled: d.in_use ? "Search uses it already" : d.status === "not_built" ? "Not built yet" : false,
      run: () => switchTo(d) },
    { key: "compare", label: `Compare with ${inUse?.id ?? "the one in use"}`, icon: <IconArrowsLeftRight size={16} stroke={1.7} />,
      disabled: d.in_use ? "This is the one in use" : d.status === "not_built" ? "Not built yet" : false,
      run: () => setComparing(d) },
    { key: "rebuild", label: d.status === "not_built" ? "Build" : "Rebuild", icon: <IconRefresh size={16} stroke={1.7} />,
      disabled: d.building ? "Building now" : false, run: () => rebuild(d), divide: true },
    { key: "remove", label: "Remove", icon: <IconTrash size={16} stroke={1.7} />, danger: true,
      disabled: d.in_use ? "Switch to another first" : d.building ? "Building now" : false,
      run: () => setConfirming({ title: `Remove ${d.id}?`, action: "Remove",
        body: "Its index goes. Vectors stay with the embedding model, so building with it again doesn't re-embed.",
        run: () => remove(d) }) },
  ];

  const picked = selected ? defs.find((d) => d.id === selected) : undefined;
  const onOpenSearch = defs.filter((d) => d.backend === "opensearch").map((d) => d.id);
  const disconnect = () => setConfirming({
    title: "Disconnect OpenSearch?", action: "Disconnect",
    body: "New definitions can't use it any more. The OpenSearch service itself keeps running.",
    run: () => run("opensearch", () => api("/admin/opensearch", { method: "DELETE" }), "OpenSearch disconnected.")
      .then(() => loadOs()),
  });

  return (
    <>
      <div className="drive">
        <section className="list-pane">
          <div className="list-head">
            <h1 className="list-title">Search index</h1>
            <div style={{ flex: 1 }} />
            <Button radius="xl" leftSection={<IconPlus size={18} stroke={2.2} />} className="new-button"
              disabled={state !== "ready" || !defs.length} onClick={() => setCreating({})}>
              New
            </Button>
            <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen(!detailsOpen)} />
          </div>

          <div className="list-scroll"
            onClick={onEmptySpace(() => pick(null))}>
            <Table verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
              className="drive-table keys-table" role="grid">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th style={{ width: 32 }} />
                  <PlainTh label="Name" />
                  <PlainTh label="Runs on" w={220} className="col-owner" />
                  <PlainTh label="State" w={170} className="col-used" />
                  <Table.Th style={{ width: 44 }} />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {state === "ready" && defs.map((d) => (
                  <Table.Tr key={d.id} className={"drive-row" + (selected === d.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === d.id} aria-label={`Index ${d.id}`}
                    onClick={() => pick(d.id)}
                    onContextMenu={(e) => { e.preventDefault(); pick(d.id); setCtx({ x: e.clientX, y: e.clientY, actions: actions(d) }); }}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconDatabase size={20} stroke={1.6} className="row-icon" />
                        <Text size="sm" fw={500} truncate>{d.id}</Text>
                        {d.in_use && (
                          <Tooltip withArrow label="Search answers from this one">
                            <Badge size="sm" variant="light" color="accent" style={{ flex: "none" }}>In use</Badge>
                          </Tooltip>
                        )}
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner">
                      <Text size="sm" c="dimmed" truncate>{runsOn(d)}</Text>
                    </Table.Td>
                    <Table.Td className="col-used"><IndexState d={d} /></Table.Td>
                    <Table.Td onClick={(e) => e.stopPropagation()}>
                      <RowMenu label={`Actions for ${d.id}`} onOpen={() => pick(d.id)} actions={actions(d)} />
                    </Table.Td>
                  </Table.Tr>
                ))}
                {(state !== "ready" || defs.length === 0) && (
                  <StateRow cols={4} state={state} error={error} onRetry={load} errorTitle="Couldn't load the search index"
                    empty={<ScreenState status="empty" plain title="No index yet"
                      hint="The api makes a default one when it starts — check docker compose logs api." />} />
                )}
              </Table.Tbody>
            </Table>
          </div>

          <ListFoot text={state === "ready" ? `${defs.length} definition${defs.length === 1 ? "" : "s"}` : ""} />
        </section>

        {detailsOpen && (
          <aside className="details-pane" aria-label="Details">
            {picked ? (
              <IndexDetails key={picked.id} d={picked} inUse={inUse} rerankers={rerankers} busy={busy}
                onUse={() => switchTo(picked)} onCompare={() => setComparing(picked)} onRebuild={() => rebuild(picked)}
                onChangeIndex={() => setCreating({ from: picked.id, settings: true })}
                onSave={(changes) => run(`${picked.id}:settings`, () => api(`/admin/indexes/${picked.id}`, {
                  method: "PATCH", body: JSON.stringify({ query_defaults: changes }),
                }), "Saved. The next search uses it.")}
                onClose={() => setDetailsOpen(false)} />
            ) : (
              <AboutIndex os={os} onOpenSearch={onOpenSearch} busy={busy === "opensearch"}
                onConnect={() => setConnecting(true)} onDisconnect={disconnect}
                onClose={() => setDetailsOpen(false)} />
            )}
          </aside>
        )}
      </div>
      <ContextMenu at={ctx} onClose={() => setCtx(null)} />
      <ConfirmModal c={confirming} onClose={() => setConfirming(null)} />
      <NewDefinition opened={!!creating} startFrom={creating?.from} showSettings={!!creating?.settings}
        onClose={() => setCreating(null)} defs={defs} inUse={inUse}
        backends={list?.backends ?? ["postgres"]} chunks={list?.chunk_count ?? 0} embedding={embedding}
        pgvectorProblem={list?.pgvector_problem ?? null} indexDefaults={list?.index_config_defaults ?? {}}
        textSearchConfigs={list?.text_search_configs ?? []} onConnectOpenSearch={() => setConnecting(true)}
        onCreated={(name) => { setCreating(null); load(); pick(name); }} />
      <Compare a={inUse} b={comparing} rerankers={rerankers} onClose={() => setComparing(null)} />
      <ConnectOpenSearch opened={connecting} current={os} onClose={() => setConnecting(false)}
        onConnected={(c) => { setConnecting(false); setOs(c); load(); }} />
    </>
  );
}

const runsOn = (d: IndexDef) =>
  [d.backend, d.dense_embedder_id ? `meaning ${d.dense_embedder_id}` : "keywords only", d.reranker_id && `rerank ${d.reranker_id}`]
    .filter(Boolean).join(" · ");

function AboutIndex({ os, onOpenSearch, busy, onConnect, onDisconnect, onClose }: {
  os: OpenSearchConnection | null; onOpenSearch: string[]; busy: boolean;
  onConnect: () => void; onDisconnect: () => void; onClose: () => void;
}) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconDatabase size={20} stroke={1.6} />} name="Search index" onClose={onClose} />
      <Section rule={false}>
        <Text size="sm" c="dimmed">
          What search runs on. A definition is a backend, an embedding model if any, and how chunks are indexed
          and searched. Search answers from the one in use.
        </Text>
      </Section>
      <Section title="Search settings">
        <Text size="sm" c="dimmed">
          Weights, the reranker and how many results it rescores take effect on the next search — change them in
          a definition's details.
        </Text>
      </Section>
      <Section title="Changing what it's built on">
        <Text size="sm" c="dimmed">
          To add meaning search, change the embedding model, the analyzer or keyword scoring, or move to another
          backend, make a new definition.
          It's built next to the one in use, which keeps answering. Compare the two, then switch — switching back
          is one click until you remove the old one.
        </Text>
      </Section>
      <Section title="Word statistics">
        <Text size="sm" c="dimmed">
          Keyword ranking weighs rare words above common ones using counts over all chunks. They're recounted
          about once a day, or sooner when the number of chunks moves by more than 10%.
        </Text>
      </Section>
      <Section title="OpenSearch">
        <OpenSearchState os={os} onOpenSearch={onOpenSearch} busy={busy} onConnect={onConnect}
          onDisconnect={onDisconnect} />
      </Section>
    </Stack>
  );
}
