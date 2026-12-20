import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  ActionIcon, Badge, Button, Group, Menu, Modal, Paper, Stack, Table, Text, Tooltip,
} from "@mantine/core";
import {
  IconAlertTriangle, IconArrowRight, IconFolder, IconInfoCircle, IconKey, IconPencil, IconPlus, IconRefresh,
  IconRobot, IconTrash,
} from "@tabler/icons-react";
import { api, session } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { date as formatDate, dateTime } from "../../lib/format";
import { KeyChip } from "../../components/KeyChip";
import { TimeAgo } from "../../components/TimeAgo";
import { KeyOnce } from "../../components/KeyOnce";
import { KeyUsage } from "../../components/KeyUsage";
import { RollModal, liveOld, rollBlocked, type RollTarget } from "../../components/KeyRoll";
import { ScopePicker } from "../../components/ScopePicker";
import { ScreenState, type LoadState } from "../../components/ScreenState";
import { useShell } from "../../components/ShellContext";
import { isEmptyScope, scopeOf, scopeSummary, type Scope } from "../../lib/scope";
import { toast } from "../../lib/toast";
import type {
  AgentKey, Folder, List, PersonalKey, PersonalKeyWithValue, PreviousValue,
} from "../../api/types";
import { Head, Section } from "../../components/Details";
import { ActionMenuItems, ContextMenu, RowMenu, type Action } from "../../components/ActionMenu";
import { ListFoot } from "../../components/ListFoot";
import { useDetailsOpen } from "../../hooks/useDetailsOpen";
import { DocsLink } from "../../components/DocsLink";
import { onEmptySpace } from "../../lib/list";
import { ACCESS, AgentDetails, PersonalDetails } from "./KeyDetails";
import { AddScopeModal } from "./AddScopeModal";
import { AgentNameInput, DescriptionInput, agentNameOk } from "./keyFields";
import { PlainTh } from "../../components/PlainTh";
import "../../components/list.css";

type Picked = { kind: "agent"; id: string } | { kind: "personal"; id: string } | null;

interface Confirm { title: string; body: string; action: string; run: () => Promise<void> | void }

/**
 * Agent keys. Same frame as Drive: list header (title, New, ⓘ), row list, details pane. Agent
 * keys and personal keys are two lists on one screen. There is no separate detail screen: edit,
 * roll and delete are in the row menu (⋮ or right-click) and the details pane. A key has no
 * co-managers, only its creator.
 */
export default function AgentKeys() {
  const me = session().user;
  const [params, setParams] = useSearchParams();
  const [agents, setAgents] = useState<AgentKey[]>([]);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [personalKeys, setPersonalKeys] = useState<PersonalKey[]>([]);
  const [showAdd, setShowAdd] = useState(false);
  const [issued, setIssued] = useState<string | null>(null);
  // The selected row lives in the URL: ?select=<agent key> or ?key=<personal key>. "Which keys
  // can read" on other screens opens this screen with that key selected, and coming back from a
  // folder reached through Can read finds the same row selected.
  const [picked, setPicked] = useState<Picked>(() => {
    const s = params.get("select"), k = params.get("key");
    return s ? { kind: "agent", id: s } : k ? { kind: "personal", id: k } : null;
  });
  const [editing, setEditing] = useState<{ id: string; before: Scope; scope: Scope } | null>(null);
  const [naming, setNaming] = useState<{ id: string; name: string; description: string } | null>(null);
  const [rolling, setRolling] = useState<RollTarget | null>(null);
  const [confirming, setConfirming] = useState<Confirm | null>(null);
  const [ctx, setCtx] = useState<{ x: number; y: number; actions: Action[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [detailsOpen, setDetailsOpen] = useDetailsOpen();
  const { setDetailsShown } = useShell();

  const reload = () => {
    setState("loading");
    return api<List<AgentKey>>("/agent-keys")
      .then((r) => { setAgents(r.items); setState("ready"); })
      .catch((e) => { setError(messageFor(e)); setState("error"); });
  };
  const reloadPersonal = () => api<List<PersonalKey>>("/personal-keys")
    .then((r) => setPersonalKeys(r.items)).catch(() => setPersonalKeys([]));

  useEffect(() => {
    reload();
    api<List<Folder>>("/folders").then((r) => setFolders(r.items)).catch(() => setFolders([]));
    reloadPersonal();
  }, []);
  useEffect(() => {
    setParams(picked ? { [picked.kind === "agent" ? "select" : "key"]: picked.id } : {}, { replace: true });
  }, [picked, setParams]);

  // Sidebar collapses earlier while the details pane is showing, as in Drive
  useEffect(() => { setDetailsShown(detailsOpen); }, [detailsOpen, setDetailsShown]);
  useEffect(() => () => setDetailsShown(false), [setDetailsShown]);

  async function issuePersonalKey(access: PersonalKey["access"]) {
    try {
      const r = await api<PersonalKeyWithValue>("/personal-keys", {
        method: "POST", body: JSON.stringify({ access }),
      });
      setIssued(r.value);
      reloadPersonal();
    } catch (e) {
      toast(messageFor(e));
    }
  }

  async function revokePersonal(k: PersonalKey) {
    try {
      await api(`/personal-keys/${k.id}`, { method: "DELETE" });
      toast("Key revoked.", "ok");
      if (picked?.kind === "personal" && picked.id === k.id) setPicked(null);
      await reloadPersonal();
    } catch (e) {
      toast(messageFor(e));
    }
  }

  async function deleteAgent(a: AgentKey) {
    try {
      await api(`/agent-keys/${a.id}`, { method: "DELETE" });
      toast(`Deleted ${a.name}.`, "ok");
      if (picked?.kind === "agent" && picked.id === a.id) setPicked(null);
      await reload();
    } catch (e) {
      toast(messageFor(e));
    }
  }

  /**
   * Adds in one call, then removes one at a time. Adding first keeps the key from reading nothing
   * in the middle of a change.
   */
  async function saveScope(id: string, before: Scope, next: Scope) {
    const add = {
      folder_ids: next.folders.filter((f) => !before.folders.includes(f)),
      document_ids: next.documents.filter((d) => !before.documents.includes(d)),
    };
    const remove = [
      ...before.folders.filter((f) => !next.folders.includes(f)),
      ...before.documents.filter((d) => !next.documents.includes(d)),
    ];
    if (!add.folder_ids.length && !add.document_ids.length && !remove.length) { setEditing(null); return; }
    setBusy(true);
    try {
      if (add.folder_ids.length || add.document_ids.length)
        await api(`/agent-keys/${id}/scope`, { method: "POST", body: JSON.stringify(add) });
      for (const item of remove) await api(`/agent-keys/${id}/scope/${item}`, { method: "DELETE" });
      toast("Saved. The agent sees the change right away.", "ok");
      setEditing(null);
    } catch (e) {
      toast(messageFor(e));
    } finally {
      setBusy(false);
      // Even after a partial failure, show what the server now has
      await reload();
    }
  }

  async function saveNaming(n: { id: string; name: string; description: string }) {
    setBusy(true);
    try {
      await api(`/agent-keys/${n.id}`, {
        method: "PATCH", body: JSON.stringify({ name: n.name, description: n.description }),
      });
      toast("Saved. AI apps see the new name and description the next time they connect.", "ok");
      setNaming(null);
      await reload();
    } catch (e) {
      toast(messageFor(e));
    } finally {
      setBusy(false);
    }
  }

  /** Ends the value from before the roll now, once last used shows everything has moved over. */
  const confirmEndOld = (path: string, old: PreviousValue) => setConfirming({
    title: "End the old value now?", action: "End it",
    body: `Anything still using ${old.masked} stops working right away. The new value keeps working.`,
    run: async () => {
      try {
        await api(`${path}/previous`, { method: "DELETE" });
        toast("The old value stopped working.", "ok");
      } catch (e) {
        toast(messageFor(e));
      }
      await Promise.all([reload(), reloadPersonal()]);
    },
  });

  const confirmRevoke = (k: PersonalKey) => setConfirming({
    title: "Revoke this key?", action: "Revoke",
    body: `Anything using ${k.masked} stops working right away. This can't be undone.`,
    run: () => revokePersonal(k),
  });
  const startNaming = (a: AgentKey) =>
    setNaming({ id: a.id, name: a.name, description: a.description ?? "" });
  const startEditing = (a: AgentKey) => {
    const s = scopeOf(a.scope);
    setEditing({ id: a.id, before: s, scope: s });
  };
  const rollAgent = (a: AgentKey) =>
    setRolling({ name: a.name, path: `/agent-keys/${a.id}`, revoked: !a.masked, agent: a.name });
  const rollPersonal = (k: PersonalKey) =>
    setRolling({ name: k.masked, path: `/personal-keys/${k.id}`, revoked: false });

  // Row menu: ⋮, right-click and the details pane buttons run the same actions
  const agentActions = (a: AgentKey): Action[] => [
    { key: "name", label: "Rename and describe", icon: <IconPencil size={16} stroke={1.7} />,
      run: () => startNaming(a) },
    { key: "edit", label: "Edit what it can read", icon: <IconFolder size={16} stroke={1.7} />,
      run: () => startEditing(a) },
    { key: "roll", label: "Roll key…", icon: <IconRefresh size={16} stroke={1.7} />,
      disabled: rollBlocked(a.previous), run: () => rollAgent(a) },
    { key: "delete", label: "Delete", icon: <IconTrash size={16} stroke={1.7} />, danger: true, divide: true,
      run: () => setConfirming({
        title: `Delete ${a.name}?`, action: "Delete",
        body: "Anything using its key stops working right away. This can't be undone.",
        run: () => deleteAgent(a),
      }) },
  ];
  const personalActions = (k: PersonalKey): Action[] => [
    { key: "roll", label: "Roll key…", icon: <IconRefresh size={16} stroke={1.7} />,
      disabled: rollBlocked(k.previous), run: () => rollPersonal(k) },
    { key: "revoke", label: "Revoke", icon: <IconTrash size={16} stroke={1.7} />, danger: true, divide: true,
      run: () => confirmRevoke(k) },
  ];

  const newActions: Action[] = [
    { key: "agent", label: "Key for an agent…", icon: <IconRobot size={16} stroke={1.7} />,
      run: () => setShowAdd(true) },
    { key: "read", label: "Personal key — read", icon: <IconKey size={16} stroke={1.7} />, divide: true,
      run: () => issuePersonalKey("read") },
    { key: "read_write", label: "Personal key — read and write", icon: <IconKey size={16} stroke={1.7} />,
      run: () => issuePersonalKey("read_write") },
  ];

  const agent = picked?.kind === "agent" ? agents.find((a) => a.id === picked.id) : undefined;
  const personal = picked?.kind === "personal" ? personalKeys.find((k) => k.id === picked.id) : undefined;
  const isPicked = (p: Picked) => !!p && picked?.kind === p.kind && picked.id === p.id;
  const openCtx = (e: React.MouseEvent, p: Picked, actions: Action[]) => {
    e.preventDefault();
    setPicked(p);
    setCtx({ x: e.clientX, y: e.clientY, actions });
  };

  const footText = state !== "ready" ? ""
    : `${agents.length} agent ${agents.length === 1 ? "key" : "keys"} · ${personalKeys.length} personal`;

  return (
    <>
      <div className="drive">
        <section className="list-pane">
          <div className="list-head">
            <h1 className="list-title">Agent keys</h1>
            <div style={{ flex: 1 }} />
            <Menu position="bottom-end" width={260} shadow="md">
              <Menu.Target>
                <Button radius="xl" leftSection={<IconPlus size={18} stroke={2.2} />} className="new-button">
                  New
                </Button>
              </Menu.Target>
              <Menu.Dropdown><ActionMenuItems actions={newActions} /></Menu.Dropdown>
            </Menu>
            <Tooltip label={detailsOpen ? "Hide details" : "Show details"} withArrow>
              <ActionIcon variant={detailsOpen ? "light" : "subtle"} color="gray" radius="xl" size="lg"
                aria-label="Toggle details" aria-pressed={detailsOpen} onClick={() => setDetailsOpen(!detailsOpen)}>
                <IconInfoCircle size={20} stroke={1.6} />
              </ActionIcon>
            </Tooltip>
          </div>

          {/* Clicking empty space clears the selection; the details pane shows the intro again */}
          <div className="list-scroll"
            onClick={onEmptySpace(() => setPicked(null))}>
            <Text className="list-section">For one agent · API and MCP</Text>
            <Table verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
              className="drive-table keys-table" role="grid">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th style={{ width: 32 }} />
                  <PlainTh label="Name" />
                  <PlainTh label="Description" className="col-reads" />
                  <PlainTh label="Made" w={96} className="col-keys" />
                  <PlainTh label="Last used" w={120} className="col-used" />
                  <Table.Th style={{ width: 44 }} />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {state === "ready" && agents.map((a) => {
                  const p: Picked = { kind: "agent", id: a.id };
                  return (
                    <Table.Tr key={a.id} className={"drive-row" + (isPicked(p) ? " checked" : "")}
                      tabIndex={0} aria-selected={isPicked(p)} aria-label={`Agent key ${a.name}`}
                      onClick={() => setPicked(p)} onContextMenu={(e) => openCtx(e, p, agentActions(a))}>
                      <Table.Td />
                      <Table.Td>
                        <Group gap={10} wrap="nowrap">
                          <IconRobot size={20} stroke={1.6} className="row-icon" />
                          <Text size="sm" fw={500} truncate>{a.name}</Text>
                          {/* A key whose readable items were all deleted fails every search. The
                              mark sits by the name so a squeezed description cannot hide it. */}
                          {isEmptyScope(scopeOf(a.scope)) && <ReadsNothing />}
                          {!a.masked ? <NoValue /> : <Rolling old={a.previous} />}
                        </Group>
                      </Table.Td>
                      {/* The list says what the key is for; what it reads is in the pane */}
                      <Table.Td className="col-reads">
                        <Text size="sm" c="dimmed" truncate title={a.description ?? undefined}>
                          {a.description || "—"}
                        </Text>
                      </Table.Td>
                      <Table.Td className="col-keys">
                        <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>
                          {formatDate(a.created_at)}
                        </Text>
                      </Table.Td>
                      <Table.Td className="col-used">
                        <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>
                          <TimeAgo iso={lastUsed(a.last_used_at, a.previous)} />
                        </Text>
                      </Table.Td>
                      <Table.Td onClick={(e) => e.stopPropagation()}>
                        <RowMenu label={`Actions for ${a.name}`} onOpen={() => setPicked(p)}
                          actions={agentActions(a)} />
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
                {(state !== "ready" || agents.length === 0) && (
                  <Table.Tr className="state-row">
                    <Table.Td />
                    <Table.Td colSpan={5}>
                      {state === "loading" ? (
                        <ScreenState status="loading" />
                      ) : state === "error" ? (
                        <ScreenState status="error" title="Couldn't load agent keys" hint={error} onRetry={reload} />
                      ) : (
                        <ScreenState status="empty" plain
                          icon={<IconRobot size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                          title="No agent keys yet"
                          hint="Give an agent a key that reads only what you pick. Use New." />
                      )}
                    </Table.Td>
                  </Table.Tr>
                )}
              </Table.Tbody>
            </Table>

            <Text className="list-section">Personal · API</Text>
            {issued && (
              <Stack gap="xs" className="list-note">
                <KeyOnce value={issued} onDone={() => setIssued(null)} />
                <KeyUsage keyValue={issued} />
              </Stack>
            )}
            <Table verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
              className="drive-table keys-table" role="grid">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th style={{ width: 32 }} />
                  <PlainTh label="Key" />
                  <PlainTh label="Access" className="col-reads" />
                  <PlainTh label="Made" w={96} className="col-keys" />
                  <PlainTh label="Last used" w={120} className="col-used" />
                  <Table.Th style={{ width: 44 }} />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {personalKeys.map((k) => {
                  const p: Picked = { kind: "personal", id: k.id };
                  return (
                    <Table.Tr key={k.id} className={"drive-row" + (isPicked(p) ? " checked" : "")}
                      tabIndex={0} aria-selected={isPicked(p)} aria-label={`Personal key ${k.masked}`}
                      onClick={() => setPicked(p)} onContextMenu={(e) => openCtx(e, p, personalActions(k))}>
                      <Table.Td />
                      <Table.Td>
                        <Group gap={10} wrap="nowrap">
                          <IconKey size={20} stroke={1.6} className="row-icon" />
                          <KeyChip value={k.masked} />
                          <Rolling old={k.previous} />
                        </Group>
                      </Table.Td>
                      <Table.Td className="col-reads">
                        <Text size="sm" c="dimmed">{ACCESS[k.access].label}</Text>
                      </Table.Td>
                      <Table.Td className="col-keys">
                        <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>
                          {formatDate(k.created_at)}
                        </Text>
                      </Table.Td>
                      <Table.Td className="col-used">
                        <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>
                          <TimeAgo iso={lastUsed(k.last_used_at, k.previous)} />
                        </Text>
                      </Table.Td>
                      <Table.Td onClick={(e) => e.stopPropagation()}>
                        <RowMenu label={`Actions for ${k.masked}`} onOpen={() => setPicked(p)}
                          actions={personalActions(k)} />
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
                {personalKeys.length === 0 && (
                  <Table.Tr className="state-row">
                    <Table.Td />
                    <Table.Td colSpan={5}>
                      <ScreenState status="empty" plain
                        icon={<IconKey size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                        title="No personal keys"
                        hint="The quickest way to try an agent — it reads what you can read. Use New." />
                    </Table.Td>
                  </Table.Tr>
                )}
              </Table.Tbody>
            </Table>
          </div>

          <ListFoot text={footText} />
        </section>

        {detailsOpen && (
          <aside className="details-pane" aria-label="Details">
            {agent ? (
              <AgentDetails a={agent} folders={folders}
                onEdit={() => startEditing(agent)}
                onName={() => startNaming(agent)}
                onRoll={() => rollAgent(agent)}
                onEndOld={(old) => confirmEndOld(`/agent-keys/${agent.id}`, old)}
                onClose={() => setDetailsOpen(false)} />
            ) : personal ? (
              <PersonalDetails k={personal} folders={folders}
                onRoll={() => rollPersonal(personal)}
                onEndOld={(old) => confirmEndOld(`/personal-keys/${personal.id}`, old)}
                onRevoke={() => confirmRevoke(personal)}
                onClose={() => setDetailsOpen(false)} />
            ) : (
              <AboutKeys admin={me?.role === "admin"} onClose={() => setDetailsOpen(false)} />
            )}
          </aside>
        )}
      </div>

      <ContextMenu at={ctx} onClose={() => setCtx(null)} />

      <Modal opened={!!confirming} onClose={() => setConfirming(null)} title={confirming?.title} size="sm">
        <Text size="sm" c="dimmed" mb="lg">{confirming?.body}</Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={() => setConfirming(null)}>Cancel</Button>
          <Button color="red" onClick={() => { const c = confirming; setConfirming(null); c?.run(); }}>
            {confirming?.action}
          </Button>
        </Group>
      </Modal>

      <Modal opened={!!naming} onClose={() => setNaming(null)} title="Rename and describe">
        {naming && (
          <Stack gap="md">
            <AgentNameInput value={naming.name} onChange={(v) => setNaming({ ...naming, name: v })} />
            <DescriptionInput value={naming.description}
              onChange={(v) => setNaming({ ...naming, description: v })} />
            <Text size="xs" c="dimmed">The key stays the same. AI apps pick up the change the next time they connect.</Text>
            <Group justify="flex-end" gap="xs">
              <Button variant="default" onClick={() => setNaming(null)}>Cancel</Button>
              <Button loading={busy} disabled={!agentNameOk(naming.name)} onClick={() => saveNaming(naming)}>Save</Button>
            </Group>
          </Stack>
        )}
      </Modal>

      <Modal opened={!!editing} onClose={() => setEditing(null)} size="xl" title="Edit what it can read">
        <Text size="sm" c="dimmed" mb="sm">Changes apply right away — the key stays the same.</Text>
        {editing && (
          <>
            <Paper withBorder radius="md" style={{ overflow: "hidden" }}>
              <ScopePicker folders={folders} value={editing.scope}
                onChange={(s) => setEditing({ ...editing, scope: s })} height={340} />
            </Paper>
            <Group justify="space-between" mt="md">
              <Text size="sm" c="dimmed">{scopeSummary(editing.scope, "Nothing picked")}</Text>
              <Group gap="xs">
                <Button variant="default" onClick={() => setEditing(null)}>Cancel</Button>
                <Button loading={busy} disabled={isEmptyScope(editing.scope)}
                  onClick={() => saveScope(editing.id, editing.before, editing.scope)}>Save</Button>
              </Group>
            </Group>
          </>
        )}
      </Modal>

      <RollModal target={rolling} onClose={() => setRolling(null)}
        onRolled={() => { reload(); reloadPersonal(); }} />

      <AddScopeModal opened={showAdd} folders={folders}
        onClose={() => { setShowAdd(false); reload(); }} />
    </>
  );
}

function ReadsNothing() {
  return (
    <Tooltip withArrow label="What it could read was deleted — its searches fail">
      <Badge size="sm" variant="light" color="red" leftSection={<IconAlertTriangle size={11} />}>Nothing</Badge>
    </Tooltip>
  );
}

/** An admin revoked the value. The key remains and works again after a roll. */
function NoValue() {
  return (
    <Tooltip withArrow label="An admin revoked its value — roll it to get a new one">
      <Badge size="sm" variant="light" color="gray" style={{ flex: "none" }}>No value</Badge>
    </Tooltip>
  );
}

/** The value from before the roll still works. Shown only until it ends. */
function Rolling({ old }: { old: PreviousValue | null }) {
  const live = liveOld(old);
  if (!live) return null;
  return (
    <Tooltip withArrow label={`The old value works until ${dateTime(live.expires_at)}`}>
      <Badge size="sm" variant="light" color="gray" style={{ flex: "none" }}>Rolling</Badge>
    </Tooltip>
  );
}

/** When the key was last used. During a roll, use of the old value counts too. */
function lastUsed(current: string | null, old: PreviousValue | null): string | null {
  const times = [current, liveOld(old)?.last_used_at ?? null].filter((t): t is string => !!t);
  return times.sort((x, y) => Date.parse(x) - Date.parse(y)).at(-1) ?? null;
}


// ── Details pane ─────────────────────────────────────────────

function AboutKeys({ admin, onClose }: { admin: boolean; onClose: () => void }) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconKey size={20} stroke={1.6} />} name="Agent keys" onClose={onClose} />
      <Section title="For agents" rule={false}>
        <Text size="sm" c="dimmed">
          A key for one agent. It reads only the folders and files you pick, and keeps working if you leave.
          If you lose access to something it reads — someone stops sharing it with you — the key stops
          reading it too. Use it from your code (API) or add it to an AI app like Claude (MCP).
        </Text>
      </Section>
      <Section title="Personal keys">
        <Text size="sm" c="dimmed">
          Reads what you can read at the moment, from your code (API). It stops working if your account
          is deactivated.
        </Text>
      </Section>
      <Section>
        <Text size="xs" c="dimmed">
          A key's value is shown once, when it's made or rolled. Keep it on the agent's server, never in
          a browser. To replace it, roll the key — the old value can keep working while you move over.
          {admin && " Admins see every key in Admin › Keys."}
        </Text>
        <Link to="/keys/guide" className="key-row" style={{ marginTop: 8 }}>
          <Text size="sm" style={{ flex: 1 }}>How to use keys</Text>
          <IconArrowRight size={15} stroke={1.8} className="key-row-icon" />
        </Link>
        <DocsLink page="agent-keys/">Agent keys and MCP in the docs</DocsLink>
      </Section>
    </Stack>
  );
}
