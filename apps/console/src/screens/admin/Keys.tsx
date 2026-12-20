import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  ActionIcon, Badge, Button, Group, Modal, SegmentedControl, Stack, Table, Text, TextInput, Tooltip,
} from "@mantine/core";
import {
  IconAlertTriangle, IconFolder, IconKey, IconKeyOff, IconRobot, IconSearch, IconTrash, IconUserShare, IconX,
} from "@tabler/icons-react";
import { api } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { date as formatDate, dateTime } from "../../lib/format";
import { FileIcon } from "../../components/FileIcon";
import { KeyChip } from "../../components/KeyChip";
import { liveOld, OldValue } from "../../components/KeyRoll";
import { PrincipalSearch } from "../../components/PrincipalPicker";
import { ScreenState, type LoadState } from "../../components/ScreenState";
import { TimeAgo } from "../../components/TimeAgo";
import { toast } from "../../lib/toast";
import type { List, Person } from "../../api/types";
import { Head, InfoRow, Section } from "../../components/Details";
import { type Action, RowMenu } from "../../components/ActionMenu";
import { ListFoot } from "../../components/ListFoot";
import type { AdminAgentKey, AdminAgentKeyDetail, AdminPerson, AdminPersonalKey } from "../../api/types";
import { ConfirmModal, ContextMenu, DetailsToggle, PlainTh, useDetailsPane, type Confirm } from "./parts";
import "../../components/list.css";
import { onEmptySpace } from "../../lib/list";

const PAGE_SIZE = 50;
type Kind = "agent" | "personal";

const ACCESS: Record<AdminPersonalKey["access"], string> = { read: "Read", read_write: "Read and write" };

/**
 * Admin › Keys: every key of the installation, in the same frame as Agent keys (list header,
 * row list, details pane). A switch in the header separates agent keys and personal keys, one
 * list each. An admin does two things here: hand the agent keys of someone who left to a new
 * owner (Change owner), and revoke keys. A revoked agent key remains and its owner gets a new
 * value with roll; a revoked personal key is deleted. None of this reaches document content.
 */
export default function AdminKeys() {
  const [params, setParams] = useSearchParams();
  const kind: Kind = params.get("kind") === "personal" ? "personal" : "agent";
  const leftOnly = params.get("filter") === "owner-left";
  // Keys of one person only: the link from the details pane in Users (username)
  const owner = params.get("owner");
  const selected = params.get("select");
  const [agents, setAgents] = useState<AdminAgentKey[]>([]);
  const [personal, setPersonal] = useState<AdminPersonalKey[]>([]);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [detail, setDetail] = useState<AdminAgentKeyDetail | null>(null);
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [owning, setOwning] = useState<AdminAgentKey | null>(null);
  const [confirming, setConfirming] = useState<Confirm | null>(null);
  const [ctx, setCtx] = useState<{ x: number; y: number; actions: Action[] } | null>(null);
  const [detailsOpen, setDetailsOpen] = useDetailsPane();

  const load = () => {
    setState("loading");
    return Promise.all([
      api<List<AdminAgentKey>>("/admin/agent-keys"),
      api<List<AdminPersonalKey>>("/admin/personal-keys"),
    ])
      .then(([a, p]) => { setAgents(a.items); setPersonal(p.items); setState("ready"); })
      .catch((e) => { setError(messageFor(e)); setState("error"); });
  };
  useEffect(() => { load(); }, []);

  const loadDetail = (id: string) =>
    api<AdminAgentKeyDetail>(`/admin/agent-keys/${id}`).then(setDetail).catch(() => setDetail(null));
  useEffect(() => {
    setDetail(null);
    if (kind === "agent" && selected) loadDetail(selected);
  }, [kind, selected]);

  useEffect(() => { setPage(1); }, [kind, leftOnly, owner, q]);

  /** The URL is the source of truth for the switch, the filter and the selected row. Fields not
   *  passed stay as they are. */
  const nav = (next: { kind?: Kind; filter?: string | null; select?: string | null; owner?: string | null }) => {
    const p = new URLSearchParams(params);
    const set = (k: string, v: string | null | undefined) => {
      if (v === undefined) return;
      if (v) p.set(k, v); else p.delete(k);
    };
    if (next.kind) {
      set("kind", next.kind === "personal" ? "personal" : null);
      p.delete("select"); p.delete("filter");
    }
    set("filter", next.filter);
    set("select", next.select);
    set("owner", next.owner);
    setParams(p, { replace: true });
  };
  const pick = (id: string | null) => nav({ select: id });

  const needle = q.trim().toLowerCase();
  const matches = (...fields: (string | null | undefined)[]) =>
    !needle || fields.some((f) => f?.toLowerCase().includes(needle));
  const ownerText = (o: AdminPerson) => `${o.name} ${o.username}`;
  const leftCount = agents.filter((a) => a.manager_left).length;
  const shownAgents = useMemo(() => agents.filter((a) =>
    (!leftOnly || a.manager_left) && (!owner || a.managers.some((o) => o.username === owner))
    && matches(a.name, a.description, a.masked, ...a.managers.map(ownerText))),
  [agents, leftOnly, owner, needle]);
  const shownPersonal = useMemo(() => personal.filter((k) =>
    (!owner || k.owner.username === owner) && matches(k.masked, ownerText(k.owner))), [personal, owner, needle]);

  const rowCount = kind === "agent" ? shownAgents.length : shownPersonal.length;
  const pageCount = Math.max(1, Math.ceil(rowCount / PAGE_SIZE));
  const from = (Math.min(page, pageCount) - 1) * PAGE_SIZE;
  const pageAgents = shownAgents.slice(from, from + PAGE_SIZE);
  const pagePersonal = shownPersonal.slice(from, from + PAGE_SIZE);

  async function revokePersonal(k: AdminPersonalKey) {
    try {
      await api(`/admin/personal-keys/${k.id}`, { method: "DELETE" });
      toast(`Revoked ${k.masked}.`, "ok");
      if (selected === k.id) pick(null);
      await load();
    } catch (e) {
      toast(messageFor(e));
    }
  }
  const confirmRevokePersonal = (k: AdminPersonalKey) => setConfirming({
    title: "Revoke this key?", action: "Revoke",
    body: `Anything using ${k.masked} (${ownerName(k.owner)}) stops working right away, and the key is `
      + "deleted. Its owner isn't told. This can't be undone.",
    run: () => revokePersonal(k),
  });

  /** Revoking an agent key ends only its value. Name, what it reads and owner remain, and it
   *  works again once its owner rolls it. */
  async function revokeAgent(a: AdminAgentKey) {
    try {
      const d = await api<AdminAgentKeyDetail>(`/admin/agent-keys/${a.id}/revoke`, { method: "POST" });
      toast(`Revoked ${a.name}'s value.`, "ok");
      if (selected === a.id) setDetail(d);
      await load();
    } catch (e) {
      toast(messageFor(e));
    }
  }
  const confirmRevokeAgent = (a: AdminAgentKey) => setConfirming({
    title: `Revoke ${a.name}?`, action: "Revoke",
    body: `Anything using its value${a.masked ? ` (${a.masked})` : ""} stops working right away — an old `
      + "value still on from a roll too. The key stays: its owner can roll it to get a new value. "
      + "Its owner isn't told.",
    run: () => revokeAgent(a),
  });

  async function changeOwner(a: AdminAgentKey, to: Person) {
    try {
      const d = await api<AdminAgentKeyDetail>(`/admin/agent-keys/${a.id}/change-owner`, {
        method: "POST", body: JSON.stringify({ username: to.username }),
      });
      toast(`${to.name || to.username} now owns ${a.name}.`, "ok");
      setOwning(null);
      if (selected === a.id) setDetail(d);
      await load();
    } catch (e) {
      toast(messageFor(e));
    }
  }

  const agentActions = (a: AdminAgentKey): Action[] => [
    { key: "owner", label: "Change owner…", icon: <IconUserShare size={16} stroke={1.7} />,
      run: () => setOwning(a) },
    // The list cannot tell when only the old value of a key is alive: do not block a key that
    // looks valueless, let the server decide
    { key: "revoke", label: "Revoke", icon: <IconTrash size={16} stroke={1.7} />, danger: true, divide: true,
      run: () => confirmRevokeAgent(a) },
  ];
  const personalActions = (k: AdminPersonalKey): Action[] => [
    { key: "revoke", label: "Revoke", icon: <IconTrash size={16} stroke={1.7} />, danger: true,
      run: () => confirmRevokePersonal(k) },
  ];
  const openCtx = (e: React.MouseEvent, id: string, actions: Action[]) => {
    e.preventDefault();
    pick(id);
    setCtx({ x: e.clientX, y: e.clientY, actions });
  };

  const agent = kind === "agent" && selected ? agents.find((a) => a.id === selected) : undefined;
  const pkey = kind === "personal" && selected ? personal.find((k) => k.id === selected) : undefined;
  const noun = kind === "agent" ? "agent key" : "personal key";
  const footText = state !== "ready" ? "" : rowCount === 0 ? "Nothing here"
    : `${from + 1}–${Math.min(from + PAGE_SIZE, rowCount)} of ${rowCount} ${noun}${rowCount === 1 ? "" : "s"}`;
  const cols = 4;

  return (
    <>
      <div className="drive">
        <section className="list-pane">
          <div className="list-head">
            <h1 className="list-title">Keys</h1>
            <div style={{ flex: 1 }} />
            <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen(!detailsOpen)} />
          </div>
          {/* One header line would cut the title off when narrow: choices go on a line below */}
          <div className="keys-toolbar">
            <SegmentedControl size="xs" radius="xl" value={kind}
              onChange={(v) => nav({ kind: v as Kind })}
              data={[
                { value: "agent", label: `Agent keys${state === "ready" ? ` · ${agents.length}` : ""}` },
                { value: "personal", label: `Personal keys${state === "ready" ? ` · ${personal.length}` : ""}` },
              ]} />
            {/* Only keys of people who left: deactivation handed these to the admin, and they
                need a new owner */}
            {/* The button stays while on, even at 0 (the last key was handed over), so it can
                be turned off */}
            {kind === "agent" && (leftCount > 0 || leftOnly) && (
              <Button size="compact-xs" radius="xl" color="orange" variant={leftOnly ? "filled" : "light"}
                leftSection={<IconAlertTriangle size={13} />} aria-pressed={leftOnly}
                onClick={() => nav({ filter: leftOnly ? null : "owner-left" })}>
                Owner left · {leftCount}
              </Button>
            )}
            {owner && (
              <Button size="compact-xs" radius="xl" variant="light" rightSection={<IconX size={13} />}
                aria-label={`Showing ${owner}'s keys — show everyone's`} onClick={() => nav({ owner: null })}>
                Owner: {owner}
              </Button>
            )}
            <TextInput size="xs" radius="xl" placeholder="Filter by name or owner" aria-label="Filter keys"
              leftSection={<IconSearch size={13} stroke={1.6} />} value={q}
              onChange={(e) => setQ(e.currentTarget.value)} className="keys-filter" />
          </div>

          <div className="list-scroll"
            onClick={onEmptySpace(() => pick(null))}>
            <Table verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
              className="drive-table keys-table" role="grid">
              <Table.Thead>
                {kind === "agent" ? (
                  <Table.Tr>
                    <Table.Th style={{ width: 32 }} />
                    <PlainTh label="Name" />
                    <PlainTh label="Owner" w={180} className="col-owner" />
                    <PlainTh label="Last used" w={120} className="col-used" />
                    <Table.Th style={{ width: 44 }} />
                  </Table.Tr>
                ) : (
                  <Table.Tr>
                    <Table.Th style={{ width: 32 }} />
                    {/* A masked key is text that cannot shrink: its width is fixed and the owner
                        column takes the rest. Write access is a badge by the key: most keys are
                        read-only, so a column for it would only use up width. */}
                    <PlainTh label="Key" w={280} />
                    <PlainTh label="Owner" className="col-owner" />
                    <PlainTh label="Last used" w={120} className="col-used" />
                    <Table.Th style={{ width: 44 }} />
                  </Table.Tr>
                )}
              </Table.Thead>
              <Table.Tbody>
                {state === "ready" && kind === "agent" && pageAgents.map((a) => (
                  <Table.Tr key={a.id} className={"drive-row" + (selected === a.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === a.id} aria-label={`Agent key ${a.name}`}
                    onClick={() => pick(a.id)} onContextMenu={(e) => openCtx(e, a.id, agentActions(a))}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconRobot size={20} stroke={1.6} className="row-icon" />
                        <Text size="sm" fw={500} truncate>{a.name}</Text>
                        {a.read_count === 0 && <ReadsNothing />}
                        {!a.masked && <NoValue />}
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner"><OwnerCell owners={a.managers} left={a.manager_left} /></Table.Td>
                    <Table.Td className="col-used">
                      <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}><TimeAgo iso={a.last_used_at} /></Text>
                    </Table.Td>
                    <Table.Td onClick={(e) => e.stopPropagation()}>
                      <RowMenu label={`Actions for ${a.name}`} onOpen={() => pick(a.id)} actions={agentActions(a)} />
                    </Table.Td>
                  </Table.Tr>
                ))}
                {state === "ready" && kind === "personal" && pagePersonal.map((k) => (
                  <Table.Tr key={k.id} className={"drive-row" + (selected === k.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === k.id} aria-label={`Personal key ${k.masked}`}
                    onClick={() => pick(k.id)} onContextMenu={(e) => openCtx(e, k.id, personalActions(k))}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconKey size={20} stroke={1.6} className="row-icon" />
                        <KeyChip value={k.masked} />
                        {k.access === "read_write" && <WritesBadge />}
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner"><OwnerCell owners={[k.owner]} /></Table.Td>
                    <Table.Td className="col-used">
                      <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}><TimeAgo iso={k.last_used_at} /></Text>
                    </Table.Td>
                    <Table.Td onClick={(e) => e.stopPropagation()}>
                      <RowMenu label={`Actions for ${k.masked}`} onOpen={() => pick(k.id)} actions={personalActions(k)} />
                    </Table.Td>
                  </Table.Tr>
                ))}
                {(state !== "ready" || rowCount === 0) && (
                  <Table.Tr className="state-row">
                    <Table.Td />
                    <Table.Td colSpan={cols}>
                      {state === "loading" ? (
                        <ScreenState status="loading" />
                      ) : state === "error" ? (
                        <ScreenState status="error" title="Couldn't load keys" hint={error} onRetry={load} />
                      ) : needle || leftOnly ? (
                        <ScreenState status="empty" plain title="No keys match"
                          hint={leftOnly ? "Every agent key has an owner who's still here." : "Try another name."} />
                      ) : (
                        <ScreenState status="empty" plain
                          icon={kind === "agent"
                            ? <IconRobot size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />
                            : <IconKey size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                          title={kind === "agent" ? "No agent keys yet" : "No personal keys"}
                          hint="People make keys in Agent keys. They show up here." />
                      )}
                    </Table.Td>
                  </Table.Tr>
                )}
              </Table.Tbody>
            </Table>
          </div>

          <ListFoot text={footText} page={page} pageCount={pageCount} onPage={setPage} />
        </section>

        {detailsOpen && (
          <aside className="details-pane" aria-label="Details">
            {agent ? (
              <AgentDetails a={agent} detail={detail?.id === agent.id ? detail : null}
                onOwner={() => setOwning(agent)}
                onRevoke={() => confirmRevokeAgent(agent)}
                onClose={() => setDetailsOpen(false)} />
            ) : pkey ? (
              <PersonalDetails k={pkey} onRevoke={() => confirmRevokePersonal(pkey)}
                onClose={() => setDetailsOpen(false)} />
            ) : (
              <AboutAllKeys agents={agents.length} personal={personal.length} left={leftCount}
                onClose={() => setDetailsOpen(false)} />
            )}
          </aside>
        )}
      </div>

      <ContextMenu at={ctx} onClose={() => setCtx(null)} />
      <ConfirmModal c={confirming} onClose={() => setConfirming(null)} />

      <ChangeOwnerModal a={owning} onClose={() => setOwning(null)} onPick={changeOwner} />
    </>
  );
}

const ownerName = (o: AdminPerson) => o.name || o.username;

/** One current owner and the count of the rest. If someone left, an orange mark goes in front
 *  so it does not push the name column. */
function OwnerCell({ owners, left = false }: { owners: AdminPerson[]; left?: boolean }) {
  const all = owners.map((o) => ownerName(o) + (o.status === "active" ? "" : " (left)")).join(", ");
  const [first, ...rest] = owners;
  return (
    <Group gap={6} wrap="nowrap">
      {left && (
        <Tooltip withArrow multiline maw={260}
          label="Its owner was deactivated. The key keeps working — hand it to someone with Change owner.">
          <IconAlertTriangle size={15} stroke={1.8} color="var(--mantine-color-orange-6)"
            aria-label="Owner left" style={{ flex: "none" }} />
        </Tooltip>
      )}
      <Text size="sm" c="dimmed" truncate title={all || undefined}>
        {!first ? "—" : (
          <>
            <span style={first.status === "active" ? { color: "var(--mantine-color-text)" } : undefined}>{ownerName(first)}</span>
            {first.status !== "active" && " (left)"}
            {rest.length > 0 && ` +${rest.length}`}
          </>
        )}
      </Text>
    </Group>
  );
}

function WritesBadge() {
  return (
    <Tooltip withArrow label="Read and write — can upload files to folders its owner manages">
      <Badge size="sm" variant="light" color="gray" style={{ flex: "none" }}>Writes</Badge>
    </Tooltip>
  );
}

/** A badge would push the name out when narrow: one icon with a tooltip. */
function ReadsNothing() {
  return (
    <Tooltip withArrow label="Reads nothing — what it could read was deleted, so its searches fail">
      <IconAlertTriangle size={15} stroke={1.8} color="var(--mantine-color-red-6)"
        aria-label="Reads nothing" style={{ flex: "none" }} />
    </Tooltip>
  );
}

/** The value was revoked. The key remains and works again once its owner rolls it. An icon,
 *  like ReadsNothing, so it does not push the name. */
function NoValue() {
  return (
    <Tooltip withArrow label="No value — revoked. Its owner can roll it to get a new one">
      <IconKeyOff size={15} stroke={1.8} color="var(--mantine-color-gray-6)"
        aria-label="No value" style={{ flex: "none" }} />
    </Tooltip>
  );
}

// ── Details pane ─────────────────────────────────────────────

function AboutAllKeys({ agents, personal, left, onClose }: {
  agents: number; personal: number; left: number; onClose: () => void;
}) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconKey size={20} stroke={1.6} />} name="Keys" onClose={onClose} />
      <Section rule={false}>
        <Text size="sm" c="dimmed">
          Every key in this install — metadata only. This screen never touches document content.
        </Text>
      </Section>
      <Section title="Agent keys">
        <Text size="sm" c="dimmed">
          {agents} in all. Each reads only what its owner picked and keeps working when people leave.
          When an owner is deactivated, you take it over automatically — hand it to someone with
          Change owner. Revoking one stops its value but keeps the key; its owner rolls it for a new one.
        </Text>
        {left > 0 && <Text size="sm" c="orange" mt={8}>{left} need a new owner.</Text>}
      </Section>
      <Section title="Personal keys">
        <Text size="sm" c="dimmed">
          {personal} in all. Each reads what its owner can read, and is deleted when they're deactivated.
        </Text>
      </Section>
    </Stack>
  );
}

function OwnerRows({ owners }: { owners: AdminPerson[] }) {
  return (
    <Stack gap={6}>
      {owners.length === 0 && <Text size="sm" c="dimmed">Nobody</Text>}
      {owners.map((o) => (
        <div key={o.username}>
          <Text size="sm" c={o.status === "active" ? undefined : "dimmed"}>
            {ownerName(o)}{o.status !== "active" && " (left)"}
          </Text>
          {o.name && o.name !== o.username && <Text size="xs" c="dimmed">{o.username}</Text>}
        </div>
      ))}
    </Stack>
  );
}

function AgentDetails({ a, detail, onOwner, onRevoke, onClose }: {
  a: AdminAgentKey;
  detail: AdminAgentKeyDetail | null;
  onOwner: () => void;
  onRevoke: () => void;
  onClose: () => void;
}) {
  const old = liveOld(detail?.previous ?? null);
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconRobot size={20} stroke={1.6} />} name={a.name} onClose={onClose} />
      <Section rule={false}>
        {a.description ? (
          <Text size="sm" style={{ whiteSpace: "pre-line" }}>{a.description}</Text>
        ) : (
          <Text size="sm" c="dimmed">No description.</Text>
        )}
      </Section>

      <Section title="Owner">
        <Stack gap={10}>
          <OwnerRows owners={a.managers} />
          {a.manager_left && (
            <Text size="xs" c="orange">Its owner was deactivated. The key keeps working.</Text>
          )}
          <Button variant="default" radius="xl" size="xs" leftSection={<IconUserShare size={15} stroke={1.8} />}
            onClick={onOwner} style={{ alignSelf: "center" }}>
            Change owner
          </Button>
        </Stack>
      </Section>

      <Section title="Can read">
        {!detail ? (
          <Text size="sm" c="dimmed">…</Text>
        ) : detail.can_read.length === 0 ? (
          <Text size="sm" c="red">Nothing — what it could read was deleted, so its searches fail.</Text>
        ) : (
          <Stack gap={10}>
            {/* The folder may be someone else's that the admin cannot open: the path only, without
                a link (as the key sees it) */}
            <div className="reads-box">
              {detail.can_read.map((x) => (
                <Group key={x.id} gap={8} wrap="nowrap" className="reads-plain" title={x.path}>
                  {x.type === "folder"
                    ? <IconFolder size={16} stroke={1.6} className="key-row-icon" />
                    : <FileIcon name={x.name} size={16} className="key-row-icon" />}
                  <div style={{ minWidth: 0 }}>
                    <Text size="sm" truncate>{x.name}</Text>
                    <Text size="xs" c="dimmed" truncate>{x.type === "folder" ? parentOf(x.path) : x.path}</Text>
                  </div>
                </Group>
              ))}
            </div>
            {detail.can_read.length > 4 && <Text size="xs" c="dimmed">{detail.can_read.length} items</Text>}
            {detail.deleted_read_count > 0 && (
              <Text size="xs" c="dimmed">{detail.deleted_read_count} deleted since it was picked</Text>
            )}
          </Stack>
        )}
      </Section>

      <Section title="Key">
        {!detail ? (
          <Text size="sm" c="dimmed">…</Text>
        ) : (
          <Stack gap={10}>
            {detail.masked ? (
              <div className="manager-row">
                <KeyChip value={detail.masked} size="xs" />
                <Text size="xs" c="dimmed" mt={2}>
                  {detail.last_used_at ? <>Used <TimeAgo iso={detail.last_used_at} /></> : "Never used"}
                  {detail.issued_by && ` · issued by ${detail.issued_by.name}`}
                  {detail.issued_at && <> <TimeAgo iso={detail.issued_at} /></>}
                </Text>
              </div>
            ) : (
              <Text size="sm" c="dimmed">No value — revoked. Its owner can roll it to get a new one.</Text>
            )}
            {old && <OldValue old={old} />}
            {(detail.masked || old) && (
              <Button variant="light" color="red" radius="xl" size="xs" onClick={onRevoke}
                style={{ alignSelf: "center" }}>
                Revoke
              </Button>
            )}
          </Stack>
        )}
      </Section>

      <Section title="Details">
        <InfoRow label="Made"><Text size="sm">{dateTime(a.created_at)}</Text></InfoRow>
      </Section>
    </Stack>
  );
}

/** The folder path without the folder's own name, which is on the line above. */
function parentOf(path: string): string {
  const i = path.lastIndexOf("/");
  return i > 0 ? path.slice(0, i) : path;
}

function PersonalDetails({ k, onRevoke, onClose }: {
  k: AdminPersonalKey; onRevoke: () => void; onClose: () => void;
}) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconKey size={20} stroke={1.6} />} name={k.masked} onClose={onClose} />
      <Section title="Owner" rule={false}>
        <OwnerRows owners={[k.owner]} />
        <Text size="xs" c="dimmed" mt={8}>Reads what they can read. Deleted when they're deactivated.</Text>
      </Section>
      <Section title="Details">
        <Stack gap={12}>
          <InfoRow label="Access"><Text size="sm">{ACCESS[k.access]}</Text></InfoRow>
          <InfoRow label="Made"><Text size="sm">{formatDate(k.created_at)}</Text></InfoRow>
          <InfoRow label="Last used">
            <Text size="sm">{k.last_used_at ? dateTime(k.last_used_at) : "Never"}</Text>
          </InfoRow>
        </Stack>
      </Section>
      <Section>
        <Group justify="center">
          <Button variant="light" color="red" radius="xl" size="xs" onClick={onRevoke}>Revoke key</Button>
        </Group>
      </Section>
    </Stack>
  );
}

/** Picking a person does not hand over right away. It is shown once more, because the current
 *  owner loses the key. */
function ChangeOwnerModal({ a, onClose, onPick }: {
  a: AdminAgentKey | null;
  onClose: () => void;
  onPick: (a: AdminAgentKey, to: Person) => Promise<void>;
}) {
  const [to, setTo] = useState<Person | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setTo(null); }, [a?.id]);
  const now = a?.managers.map(ownerName).join(", ") || "nobody";
  return (
    <Modal opened={!!a} onClose={onClose} title={a ? `Change owner of ${a.name}` : ""}>
      {a && (
        <Stack gap="md">
          <Text size="sm" c="dimmed">
            The key keeps working. The new owner can rename it, change what it reads — within what they
            manage — and roll it for a new value. {now} won't manage it anymore.
          </Text>
          {to ? (
            <Group gap={8} wrap="nowrap" className="manager-row">
              <div style={{ flex: 1, minWidth: 0 }}>
                <Text size="sm">{to.name || to.username}</Text>
                <Text size="xs" c="dimmed">{to.username}{to.title ? ` · ${to.title}` : ""}</Text>
              </div>
              <ActionIcon variant="subtle" color="gray" radius="xl" aria-label="Pick someone else"
                onClick={() => setTo(null)}>
                <IconX size={16} stroke={1.8} />
              </ActionIcon>
            </Group>
          ) : (
            <PrincipalSearch size="sm" ariaLabel="New owner" placeholder="Search by name or username"
              taken={a.managers.length === 1 && a.managers[0].status === "active" ? [a.managers[0].username] : []}
              takenNote="Already the owner" onPick={setTo} />
          )}
          <Group justify="flex-end" gap="xs">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button loading={busy} disabled={!to}
              onClick={async () => {
                if (!to) return;
                setBusy(true);
                try { await onPick(a, to); } finally { setBusy(false); }
              }}>
              Change owner
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}
