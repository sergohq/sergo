import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Group, SegmentedControl, Stack, Table, Text, TextInput } from "@mantine/core";
import { IconHistory, IconKey, IconSearch, IconUser } from "@tabler/icons-react";
import { api } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { dateTime } from "../../lib/format";
import { KeyChip } from "../../components/KeyChip";
import { ScreenState, type LoadState } from "../../components/ScreenState";
import type { AuditEntry, AuditPage } from "../../api/types";
import { Head, InfoRow, Section } from "../../components/Details";
import { ListFoot } from "../../components/ListFoot";
import { DetailsToggle, PAGE_SIZE, PlainTh, StateRow, footText, useDetailsPane } from "./parts";
import "../../components/list.css";
import { onEmptySpace } from "../../lib/list";

type Who = "all" | "people" | "keys";
const isKey = (actor: string) => actor.startsWith("sgk_");

/**
 * Admin › Audit: who did what. Everything is here: changes by people, what keys searched and
 * read, and admin actions. The server filters and pages (one page arrives however long the log
 * grows). Only this screen shows absolute times: an audit wants the moment itself, not "how
 * long ago".
 */
export default function AdminAudit() {
  const [params, setParams] = useSearchParams();
  const who = (["people", "keys"].includes(params.get("who") ?? "") ? params.get("who") : "all") as Who;
  const [q, setQ] = useState(params.get("q") ?? "");
  const [query, setQuery] = useState(q.trim());
  // Cursors of the pages passed so far; the first page is null. Back drops one, forward pushes
  // the next_cursor received. A cursor is useless once the filter changes, so they are stored
  // together with the filter.
  const filter = `${who}\n${query}`;
  const [stack, setStack] = useState<{ filter: string; cursors: (string | null)[] }>(
    { filter, cursors: [null] });
  const cursors = stack.filter === filter ? stack.cursors : [null];
  const page = cursors.length;
  const cursor = cursors[page - 1];
  const [data, setData] = useState<AuditPage | null>(null);
  const asked = useRef(0);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [detailsOpen, setDetailsOpen] = useDetailsPane();

  // Do not query on every keystroke: wait for a short pause
  useEffect(() => {
    const t = setTimeout(() => setQuery(q.trim()), 300);
    return () => clearTimeout(t);
  }, [q]);

  const load = () => {
    setState("loading");
    const p = new URLSearchParams({ who, limit: String(PAGE_SIZE) });
    if (cursor) p.set("cursor", cursor);
    if (query) p.set("q", query);
    // So a late answer to an earlier request does not overwrite the current page
    const n = ++asked.current;
    api<AuditPage>(`/admin/audit?${p}`)
      .then((d) => { if (n === asked.current) { setData(d); setState("ready"); } })
      .catch((e) => { if (n === asked.current) { setError(messageFor(e)); setState("error"); } });
  };
  useEffect(load, [who, query, page, cursor]);
  useEffect(() => {
    const p = new URLSearchParams(params);
    if (query) p.set("q", query); else p.delete("q");
    setParams(p, { replace: true });
  }, [query]);

  const setWho = (v: Who) => {
    const p = new URLSearchParams(params);
    if (v === "all") p.delete("who"); else p.set("who", v);
    setParams(p, { replace: true });
  };

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  // One more page if there is a next one. Only the previous and next buttons show, so the
  // total page count is not used.
  const next = data?.next_cursor ?? null;
  const pageCount = page + (next ? 1 : 0);
  const from = (page - 1) * PAGE_SIZE;
  const turn = (to: number) => {
    // While loading, next still belongs to the previous page: do not push the same page twice
    if (state !== "ready") return;
    if (to < page) setStack({ filter, cursors: cursors.slice(0, Math.max(1, to)) });
    else if (next) setStack({ filter, cursors: [...cursors, next] });
  };
  const picked = items.find((e) => e.id === selected);

  return (
    <div className="drive">
      <section className="list-pane">
        <div className="list-head">
          <h1 className="list-title">Audit</h1>
          <div style={{ flex: 1 }} />
          <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen(!detailsOpen)} />
        </div>
        <div className="keys-toolbar">
          <SegmentedControl size="xs" radius="xl" value={who} onChange={(v) => setWho(v as Who)}
            data={[{ value: "all", label: "Everything" }, { value: "people", label: "People" }, { value: "keys", label: "Keys" }]} />
          <TextInput size="xs" radius="xl" placeholder="Filter by who, key name, action or target" aria-label="Filter audit entries"
            leftSection={<IconSearch size={13} stroke={1.6} />} value={q}
            onChange={(e) => setQ(e.currentTarget.value)} className="keys-filter" />
        </div>

        <div className="list-scroll"
          onClick={onEmptySpace(() => setSelected(null))}>
          <Table verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
            className="drive-table keys-table audit-table" role="grid">
            <Table.Thead>
              <Table.Tr>
                <Table.Th style={{ width: 32 }} />
                {/* One dense line per entry. When narrow, Who and then When give way, and the
                    details pane shows them. */}
                <PlainTh label="When" w={180} className="col-when" />
                <PlainTh label="Who" w={180} className="col-who" />
                <PlainTh label="Action" w={180} />
                <PlainTh label="Target" />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {state === "ready" && items.map((e) => (
                <Table.Tr key={e.id} className={"drive-row" + (selected === e.id ? " checked" : "")}
                  tabIndex={0} aria-selected={selected === e.id} aria-label={`${e.action} by ${e.actor}`}
                  onClick={() => setSelected(e.id)}>
                  <Table.Td />
                  <Table.Td className="col-when">
                    <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>{dateTime(e.created_at)}</Text>
                  </Table.Td>
                  <Table.Td className="col-who"><Actor e={e} /></Table.Td>
                  <Table.Td><Text size="sm" truncate>{e.action}</Text></Table.Td>
                  <Table.Td>
                    <Text size="sm" c="dimmed" truncate title={e.target}>{e.target}</Text>
                  </Table.Td>
                </Table.Tr>
              ))}
              {(state !== "ready" || items.length === 0) && (
                <StateRow cols={4} state={state} error={error} onRetry={load} errorTitle="Couldn't load the audit log"
                  empty={<ScreenState status="empty" plain
                    icon={<IconHistory size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                    title={query || who !== "all" ? "Nothing matches" : "Nothing recorded yet"} />} />
              )}
            </Table.Tbody>
          </Table>
        </div>

        <ListFoot text={footText(state, from, items.length, total, "entry", "entries")}
          page={page} pageCount={pageCount} onPage={turn} stepOnly />
      </section>

      {detailsOpen && (
        <aside className="details-pane" aria-label="Details">
          {picked ? <EntryDetails e={picked} onClose={() => setDetailsOpen(false)} />
            : <AboutAudit onClose={() => setDetailsOpen(false)} />}
        </aside>
      )}
    </div>
  );
}

/** A key shows as the key: what the key did, not the person who created it. */
function Actor({ e }: { e: AuditEntry }) {
  return isKey(e.actor) ? (
    <Group gap={6} wrap="nowrap">
      <KeyChip value={e.actor} size="xs" />
      {e.key_name && <Text size="sm" truncate>{e.key_name}</Text>}
    </Group>
  ) : (
    <Text size="sm" truncate>{e.actor}</Text>
  );
}

function AboutAudit({ onClose }: { onClose: () => void }) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconHistory size={20} stroke={1.6} />} name="Audit" onClose={onClose} />
      <Section rule={false}>
        <Text size="sm" c="dimmed">
          Who did what — every change people make, every search and read a key does, and what admins do
          here. Some of it can't be prevented; all of it can be seen.
        </Text>
      </Section>
      <Section title="What a key reads">
        <Text size="sm" c="dimmed">
          search · listing · details read (a document's info) · text read (its text) · original read (the
          file itself). Through MCP the action starts with "mcp".
        </Text>
      </Section>
      <Section title="Kept">
        <Text size="sm" c="dimmed">Everything, until someone decides otherwise.</Text>
      </Section>
    </Stack>
  );
}

function EntryDetails({ e, onClose }: { e: AuditEntry; onClose: () => void }) {
  const key = isKey(e.actor);
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={key ? <IconKey size={20} stroke={1.6} /> : <IconUser size={20} stroke={1.6} />} name={e.action} onClose={onClose} />
      <Section title="Details" rule={false}>
        <Stack gap={12}>
          <InfoRow label="When"><Text size="sm">{dateTime(e.created_at)}</Text></InfoRow>
          <InfoRow label={key ? "Key" : "Who"}>{key ? <KeyChip value={e.actor} size="xs" /> : <Text size="sm">{e.actor}</Text>}</InfoRow>
          {key && (
            <InfoRow label="Whose">
              <Text size="sm" c={e.key_name ? undefined : "dimmed"}>{e.key_name ?? "Revoked since — not known"}</Text>
            </InfoRow>
          )}
          {e.end_user && (
            <InfoRow label="For" hint={["The agent said it acted for this person (X-Sergo-End-User).", "Not checked."]}>
              <Text size="sm">{e.end_user}</Text>
            </InfoRow>
          )}
          <InfoRow label="Target"><Text size="sm" style={{ wordBreak: "break-word" }}>{e.target}</Text></InfoRow>
        </Stack>
      </Section>
    </Stack>
  );
}
