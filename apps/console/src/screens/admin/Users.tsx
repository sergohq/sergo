import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  Badge, Button, Group, List, Modal, PasswordInput, SegmentedControl, Stack, Table, Text, TextInput, UnstyledButton,
} from "@mantine/core";
import {
  IconArrowRight, IconCheck, IconFolder, IconKey, IconPencil, IconSearch, IconUser, IconUserCheck, IconUserOff,
  IconUserShare, IconUsers, IconX,
} from "@tabler/icons-react";
import { api } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { date as formatDate, dateTime, money, plural } from "../../lib/format";
import type { CreditUnit, List as ListOf } from "../../api/types";
import { useSignupPolicy } from "../../lib/auth";
import { ScreenState, type LoadState } from "../../components/ScreenState";
import { toast } from "../../lib/toast";
import { Head, InfoRow, Section } from "../../components/Details";
import { type Action, RowMenu } from "../../components/ActionMenu";
import { ListFoot } from "../../components/ListFoot";
import {
  ConfirmModal, ContextMenu, DetailsToggle, PAGE_SIZE, PlainTh, StateRow, USERS_CHANGED, footText, useDetailsPane,
  type Confirm,
} from "./parts";
import { HandOverModal } from "./HandOver";
import { CreditChangeModal, LedgerModal } from "./Ledger";
import type { AdminUser, AdminUserDetail, DeactivateResult, InstallSettings } from "../../api/types";
import "../../components/list.css";
import { onEmptySpace } from "../../lib/list";

type Tab = "members" | "waiting" | "left";
const isPending = (u: AdminUser) => u.status === "pending";
const tabOf = (u: AdminUser): Tab => isPending(u) ? "waiting" : u.status === "active" ? "members" : "left";
const nameOf = (u: AdminUser) => (u.name && u.name !== u.username ? u.name : u.username);

/**
 * Admin › Users: the starting point for everything about people. Signup approval, deactivation,
 * reactivation, and credits. Same frame as Keys: a row of choices (active, waiting, left), row
 * list, details pane. Each section of the details pane has one number and one link: All
 * documents is the place for documents, Keys for keys, Audit for activity. The names of what a
 * deactivation leaves behind are listed in the confirm dialog right before deactivating.
 */
export default function AdminUsers() {
  const [params, setParams] = useSearchParams();
  const go = useNavigate();
  const tab = (["waiting", "left"].includes(params.get("tab") ?? "") ? params.get("tab") : "members") as Tab;
  const selected = params.get("select");
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [preview, setPreview] = useState<{ id: string; v: DeactivateResult } | null>(null);
  const [offboard, setOffboard] = useState<AdminUser | null>(null);
  const [docs, setDocs] = useState<{ id: string; v: AdminUserDetail } | null>(null);
  const [unit, setUnit] = useState<CreditUnit>("$");
  const [ledger, setLedger] = useState<AdminUser | null>(null);
  const [granting, setGranting] = useState<AdminUser | null>(null);
  const [editing, setEditing] = useState<AdminUser | null>(null);
  const [resetting, setResetting] = useState<AdminUser | null>(null);
  const [handing, setHanding] = useState<AdminUser | null>(null);
  const [confirming, setConfirming] = useState<Confirm | null>(null);
  const [ctx, setCtx] = useState<{ x: number; y: number; actions: Action[] } | null>(null);
  const [detailsOpen, setDetailsOpen] = useDetailsPane();
  const { mode: signup } = useSignupPolicy();

  const load = () => {
    setState("loading");
    return api<ListOf<AdminUser>>("/admin/users")
      .then((r) => { setUsers(r.items); setState("ready"); })
      .catch((e) => { setError(messageFor(e)); setState("error"); });
  };
  useEffect(() => {
    load();
    api<InstallSettings>("/admin/settings").then((s) => setUnit(s.values.credit_unit)).catch(() => {});
  }, []);
  useEffect(() => { setPage(1); }, [tab, q]);
  const m = (v: number) => money(v, unit);

  const picked = selected ? users.find((u) => u.id === selected) : undefined;
  // Names of what a deactivation would leave behind: asked with dry_run when the dialog opens
  useEffect(() => {
    if (!offboard) return;
    let live = true;
    api<DeactivateResult>(`/admin/users/${offboard.id}/deactivate`,
      { method: "POST", body: JSON.stringify({ dry_run: true }) })
      .then((v) => { if (live) setPreview({ id: offboard.id, v }); }).catch(() => {});
    return () => { live = false; };
  }, [offboard?.id]);

  // Summary for the details pane: folders and documents, keys, last sign-in
  useEffect(() => {
    if (!picked || tabOf(picked) === "waiting") return;
    let live = true;
    api<AdminUserDetail>(`/admin/users/${picked.id}`)
      .then((v) => { if (live) setDocs({ id: picked.id, v }); }).catch(() => {});
    return () => { live = false; };
  }, [picked?.id, state]);
  const docsOf = (u: AdminUser) => (docs?.id === u.id ? docs.v : null);
  const seeDocs = (u: AdminUser) => {
    const d = docsOf(u);
    return d?.root_id ? `/admin/folders?folder=${d.root_id}` : null;
  };

  const nav = (next: { tab?: Tab; select?: string | null }) => {
    const p = new URLSearchParams(params);
    if (next.tab) { if (next.tab === "members") p.delete("tab"); else p.set("tab", next.tab); p.delete("select"); }
    if (next.select !== undefined) { if (next.select) p.set("select", next.select); else p.delete("select"); }
    setParams(p, { replace: true });
  };
  const pick = (id: string | null) => nav({ select: id });

  const counts = useMemo(() => ({
    members: users.filter((u) => tabOf(u) === "members").length,
    waiting: users.filter((u) => tabOf(u) === "waiting").length,
    left: users.filter((u) => tabOf(u) === "left").length,
  }), [users]);
  const needle = q.trim().toLowerCase();
  const shown = useMemo(() => users.filter((u) => tabOf(u) === tab
    && (!needle || [u.username, u.name, u.title ?? ""].some((f) => f.toLowerCase().includes(needle)))),
  [users, tab, needle]);
  const pageCount = Math.max(1, Math.ceil(shown.length / PAGE_SIZE));
  const from = (Math.min(page, pageCount) - 1) * PAGE_SIZE;
  const pageRows = shown.slice(from, from + PAGE_SIZE);

  async function run(label: string, path: string, done: string) {
    try {
      await api(path, { method: "POST" });
      toast(done, "ok");
      await load();
      window.dispatchEvent(new Event(USERS_CHANGED)); // the waiting count in the sidebar
    } catch (e) {
      toast(messageFor(e) || label);
    }
  }
  const approve = (u: AdminUser) => run("approve", `/admin/users/${u.id}/approve`, `${u.name} can sign in now.`);
  const reject = (u: AdminUser) => setConfirming({
    title: `Reject ${u.name}?`, action: "Reject",
    body: "The request is deleted. They can ask again if sign-up is still open.",
    run: async () => { await run("reject", `/admin/users/${u.id}/reject`, `Rejected ${u.name}.`); pick(null); },
  });
  const reactivate = (u: AdminUser) => setConfirming({
    title: `Reactivate ${u.name}?`, action: "Reactivate", danger: false,
    body: "They can sign in again with everything they still manage. Personal keys don't come back — " +
      "those were deleted when the account was switched off.",
    run: () => run("reactivate", `/admin/users/${u.id}/reactivate`, `${u.name} can sign in again.`),
  });

  async function deactivate(u: AdminUser) {
    setOffboard(null);
    try {
      const r = await api<DeactivateResult>(`/admin/users/${u.id}/deactivate`, { method: "POST" });
      // Say what moved: a silent handover becomes a surprise later
      const after = [
        r.sole_manager_agent_keys.length
          && `${r.sole_manager_agent_keys.length} agent key(s) are now yours`,
        r.sole_manager_folders.length
          && `${r.sole_manager_folders.length} folder(s) have no manager`,
        r.personal_key_count && `${r.personal_key_count} personal key(s) deleted`,
      ].filter(Boolean);
      toast(`${u.name} can't sign in anymore.${after.length ? ` ${after.join(" · ")}.` : ""}`, "ok");
      await load();
    } catch (e) {
      toast(messageFor(e));
    }
  }

  const actions = (u: AdminUser): Action[] => {
    const t = tabOf(u);
    if (t === "waiting") return [
      { key: "approve", label: "Approve", icon: <IconCheck size={16} stroke={1.7} />, run: () => approve(u) },
      { key: "reject", label: "Reject…", icon: <IconX size={16} stroke={1.7} />, danger: true, run: () => reject(u) },
    ];
    const edit: Action[] = [
      { key: "edit", label: "Edit name and title…", icon: <IconPencil size={16} stroke={1.7} />, run: () => setEditing(u) },
      { key: "docs", label: "See their documents", icon: <IconFolder size={16} stroke={1.7} />, run: () => {
        const to = seeDocs(u);
        if (to) go(to); else toast(`${nameOf(u)} has no documents yet.`);
      } },
    ];
    if (t === "left") return [
      { key: "hand", label: "Hand over their documents…", icon: <IconUserShare size={16} stroke={1.7} />,
        run: () => setHanding(u) },
      ...edit,
      { key: "reactivate", label: "Reactivate…", icon: <IconUserCheck size={16} stroke={1.7} />, divide: true,
        run: () => reactivate(u) },
    ];
    return [
      ...edit,
      { key: "password", label: "Set a new password…", icon: <IconKey size={16} stroke={1.7} />, run: () => setResetting(u) },
      { key: "deactivate", label: "Deactivate…", icon: <IconUserOff size={16} stroke={1.7} />, danger: true,
        divide: true, disabled: u.role === "admin" ? "Admin accounts stay active — an install keeps a way back in" : false,
        run: () => setOffboard(u) },
    ];
  };
  const openCtx = (e: React.MouseEvent, u: AdminUser) => {
    e.preventDefault();
    pick(u.id);
    setCtx({ x: e.clientX, y: e.clientY, actions: actions(u) });
  };

  const noun = tab === "waiting" ? "request" : "person";
  const nouns = tab === "waiting" ? "requests" : "people";

  return (
    <>
      <div className="drive">
        <section className="list-pane">
          <div className="list-head">
            <h1 className="list-title">Users</h1>
            <div style={{ flex: 1 }} />
            <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen(!detailsOpen)} />
          </div>
          <div className="keys-toolbar">
            <SegmentedControl size="xs" radius="xl" value={tab} onChange={(v) => nav({ tab: v as Tab })}
              data={[
                { value: "members", label: `Members${state === "ready" ? ` · ${counts.members}` : ""}` },
                { value: "waiting", label: `Waiting${state === "ready" ? ` · ${counts.waiting}` : ""}` },
                { value: "left", label: `Deactivated${state === "ready" ? ` · ${counts.left}` : ""}` },
              ]} />
            <TextInput size="xs" radius="xl" placeholder="Filter by name or username" aria-label="Filter people"
              leftSection={<IconSearch size={13} stroke={1.6} />} value={q}
              onChange={(e) => setQ(e.currentTarget.value)} className="keys-filter" />
          </div>

          <div className="list-scroll"
            onClick={onEmptySpace(() => pick(null))}>
            <Table verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
              className="drive-table keys-table" role="grid">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th style={{ width: 32 }} />
                  <PlainTh label="Name" />
                  {/* When narrow, columns hide in the order Joined → Credits → Username
                      (col-keys → col-owner → col-used) */}
                  <PlainTh label="Username" w={150} className="col-used" />
                  {tab !== "waiting" && <PlainTh label="Credits" w={130} className="col-owner" />}
                  <PlainTh label={tab === "waiting" ? "Asked" : "Joined"} w={110}
                    className={tab === "waiting" ? "col-owner" : "col-keys"} />
                  <Table.Th style={{ width: 44 }} />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {state === "ready" && pageRows.map((u) => (
                  <Table.Tr key={u.id} className={"drive-row" + (selected === u.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === u.id} aria-label={`User ${u.username}`}
                    onClick={() => pick(u.id)} onContextMenu={(e) => openCtx(e, u)}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconUser size={20} stroke={1.6} className="row-icon" />
                        <Text size="sm" fw={500} truncate>{nameOf(u)}</Text>
                        {/* Most people are members, so only admin is marked */}
                        {u.role === "admin" && <Badge size="sm" variant="light" color="gray">Admin</Badge>}
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-used"><Text size="sm" c="dimmed" truncate>{u.username}</Text></Table.Td>
                    {tab !== "waiting" && (
                      <Table.Td className="col-owner">
                        <Text size="sm" style={{ whiteSpace: "nowrap" }}
                          c={u.balance < 0 ? "red" : !u.balance ? "dimmed" : undefined}>
                          {m(u.balance)}
                          {u.reserved ? <Text span size="xs" c="dimmed"> · {m(u.reserved)} held</Text> : null}
                        </Text>
                      </Table.Td>
                    )}
                    <Table.Td className={tab === "waiting" ? "col-owner" : "col-keys"}>
                      <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>
                        {u.created_at ? formatDate(u.created_at) : "—"}
                      </Text>
                    </Table.Td>
                    <Table.Td onClick={(e) => e.stopPropagation()}>
                      <RowMenu label={`Actions for ${u.username}`} onOpen={() => pick(u.id)} actions={actions(u)} />
                    </Table.Td>
                  </Table.Tr>
                ))}
                {(state !== "ready" || shown.length === 0) && (
                  <StateRow cols={tab === "waiting" ? 4 : 5} state={state} error={error} onRetry={load} errorTitle="Couldn't load users"
                    empty={<ScreenState status="empty" plain
                      icon={<IconUsers size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                      title={needle ? "No one matches" : tab === "waiting" ? "No one is waiting"
                        : tab === "left" ? "No one has been deactivated" : "No one has an account yet"}
                      hint={tab === "waiting" && !needle ? waitingHint(signup) : undefined} />} />
                )}
              </Table.Tbody>
            </Table>
          </div>

          <ListFoot text={footText(state, from, pageRows.length, shown.length, noun, nouns)}
            page={page} pageCount={pageCount} onPage={setPage} />
        </section>

        {detailsOpen && (
          <aside className="details-pane" aria-label="Details">
            {picked ? (
              <PersonDetails u={picked} overview={docsOf(picked)} docsLink={seeDocs(picked)} m={m}
                onGrant={() => setGranting(picked)} onLedger={() => setLedger(picked)}
                onApprove={() => approve(picked)} onReject={() => reject(picked)}
                onDeactivate={() => setOffboard(picked)} onReactivate={() => reactivate(picked)}
                onEdit={() => setEditing(picked)} onPassword={() => setResetting(picked)}
                onHandOver={() => setHanding(picked)}
                onClose={() => setDetailsOpen(false)} />
            ) : (
              <AboutUsers signup={signup} counts={counts} users={users} m={m} onClose={() => setDetailsOpen(false)} />
            )}
          </aside>
        )}
      </div>

      <ContextMenu at={ctx} onClose={() => setCtx(null)} />
      <ConfirmModal c={confirming} onClose={() => setConfirming(null)} />
      <EditModal u={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); load(); }} />
      <PasswordModal u={resetting} onClose={() => setResetting(null)} />
      <HandOverModal who={handing ? { id: handing.id, name: nameOf(handing) } : null} onClose={() => setHanding(null)}
        onDone={() => { setHanding(null); load(); }} />
      <LedgerModal who={ledger ? { id: ledger.id, name: nameOf(ledger) } : null} unit={unit}
        onClose={() => setLedger(null)} onChanged={load} />
      <CreditChangeModal who={granting ? { id: granting.id, name: nameOf(granting) } : null}
        kind={granting ? "grant" : null} unit={unit} onClose={() => setGranting(null)}
        onDone={() => { setGranting(null); load(); }} />
      <DeactivateModal u={offboard} preview={offboard && preview?.id === offboard.id ? preview.v : null}
        onClose={() => setOffboard(null)} onConfirm={() => offboard && deactivate(offboard)} />
    </>
  );
}

function waitingHint(signup: string | null): string {
  if (signup === "off") return "Sign-up is off, so no request can arrive. Set SERGO_SIGNUP=approval to let people ask.";
  if (signup === "open") return "Sign-up is open — new accounts are active right away and land in Members.";
  return "Requests to join show up here until you approve or reject them.";
}

// ── Details pane ─────────────────────────────────────────────

function AboutUsers({ signup, counts, users, m, onClose }: {
  signup: string | null; counts: Record<Tab, number>; users: AdminUser[]; m: (v: number) => string;
  onClose: () => void;
}) {
  const balance = users.reduce((a, u) => a + u.balance, 0);
  const held = users.reduce((a, u) => a + u.reserved, 0);
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconUsers size={20} stroke={1.6} />} name="Users" onClose={onClose} />
      <Section rule={false}>
        <Text size="sm" c="dimmed">
          Everyone who can sign in to this console. Pick someone to see their credits, documents and keys,
          and to switch them off when they leave.
        </Text>
      </Section>
      <Section title="Sign-up">
        <Text size="sm" c="dimmed">
          {signup === "off" ? "Off — no one can ask for an account from the sign-in page."
            : signup === "open" ? "Open — anyone can make an account and it's active right away."
            : "By approval — people ask for an account and wait in Waiting until you decide."}
        </Text>
        {counts.waiting > 0 && <Text size="sm" c="accent" mt={8}>{counts.waiting} waiting for you.</Text>}
      </Section>
      <Section title="Credits">
        <Stack gap={8}>
          <InfoRow label="Everyone's balance"><Text size="sm">{m(balance)}</Text></InfoRow>
          <InfoRow label="Held for work in progress"><Text size="sm">{m(held)}</Text></InfoRow>
          <Text size="xs" c="dimmed">
            What people can spend on files read by a language model. Pressing Process holds the estimate; the
            actual use is charged when the work ends. Failed work isn't charged. The unit and margin are in Settings.
          </Text>
        </Stack>
      </Section>
      <Section title="When someone leaves">
        <Text size="sm" c="dimmed">
          Deactivate them. They can't sign in and their personal keys are deleted. Agent keys only they
          looked after pass to you — hand them on in Admin › Keys. Their documents stay where they are.
        </Text>
      </Section>
    </Stack>
  );
}

/** One summary line → the screen that handles it. */
function LinkRow({ to, children }: { to: string; children: React.ReactNode }) {
  return (
    <Link to={to} className="key-row" style={{ alignSelf: "stretch" }}>
      <Text size="sm" style={{ flex: 1 }}>{children}</Text>
      <IconArrowRight size={15} stroke={1.8} className="key-row-icon" />
    </Link>
  );
}


function PersonDetails({ u, overview: o, docsLink, m, onGrant, onLedger, onApprove, onReject, onDeactivate,
  onReactivate, onEdit, onPassword, onHandOver, onClose }: {
  u: AdminUser; overview: AdminUserDetail | null; docsLink: string | null; m: (v: number) => string;
  onGrant: () => void; onLedger: () => void;
  onApprove: () => void; onReject: () => void; onDeactivate: () => void; onReactivate: () => void;
  onEdit: () => void; onPassword: () => void; onHandOver: () => void;
  onClose: () => void;
}) {
  const t = tabOf(u);
  const sole = o ? [o.sole_folder_count && plural(o.sole_folder_count, "folder"),
    o.sole_agent_key_count && plural(o.sole_agent_key_count, "agent key")].filter(Boolean) : [];
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconUser size={20} stroke={1.6} />} name={nameOf(u)} onClose={onClose} />
      <Section rule={false}>
        <Stack gap={8}>
          <Group gap={6}>
            <Text size="sm" c="dimmed">{u.username}</Text>
            {u.role === "admin" && <Badge size="sm" variant="light" color="gray">Admin</Badge>}
            {t === "left" && <Badge size="sm" variant="light" color="gray">Deactivated</Badge>}
          </Group>
          {u.title && <Text size="sm" c="dimmed">{u.title}</Text>}
          {t !== "waiting" && (
            <Group gap="xs">
              <Button size="xs" radius="xl" variant="default" leftSection={<IconPencil size={15} stroke={1.8} />}
                onClick={onEdit}>Edit</Button>
              {t === "members" && (
                <Button size="xs" radius="xl" variant="default" leftSection={<IconKey size={15} stroke={1.8} />}
                  onClick={onPassword}>Set password</Button>
              )}
            </Group>
          )}
        </Stack>
      </Section>

      {t === "waiting" ? (
        <Section title="Request">
          <Stack gap={12}>
            <InfoRow label="Asked"><Text size="sm">{u.created_at ? dateTime(u.created_at) : "—"}</Text></InfoRow>
            <Group gap="xs">
              <Button size="xs" radius="xl" leftSection={<IconCheck size={15} />} onClick={onApprove}>Approve</Button>
              <Button size="xs" radius="xl" variant="default" onClick={onReject}>Reject</Button>
            </Group>
          </Stack>
        </Section>
      ) : (
        <>
          <Section title="Credits">
            <Stack gap={8}>
              <Group gap="xs" justify="space-between" wrap="nowrap">
                <Text size="sm" fw={600} c={u.balance < 0 ? "red" : undefined}>
                  {m(u.balance)}
                  {u.reserved ? <Text span size="xs" c="dimmed" fw={400}> · {m(u.reserved)} held</Text> : null}
                </Text>
                <Button size="compact-xs" radius="xl" onClick={onGrant}>Grant</Button>
              </Group>
              <UnstyledButton className="key-row" onClick={onLedger}>
                <Text size="sm" style={{ flex: 1 }}>Ledger, take back, adjust</Text>
                <IconArrowRight size={15} stroke={1.8} className="key-row-icon" />
              </UnstyledButton>
            </Stack>
          </Section>

          <Section title="Documents">
            {(() => {
              const text = !o ? "…" : o.folder_count + o.document_count === 0 ? "Empty"
                : `${plural(o.folder_count, "folder")}, ${plural(o.document_count, "file")}`;
              return docsLink ? <LinkRow to={docsLink}>{text}</LinkRow> : <Text size="sm" c="dimmed">{text}</Text>;
            })()}
          </Section>

          <Section title="Keys">
            <LinkRow to={`/admin/keys?owner=${encodeURIComponent(u.username)}`}>
              {!o ? "…"
                : `${plural(o.agent_key_count, "agent key")}, `
                  + plural(o.personal_key_count, "personal key")}
            </LinkRow>
            {/* What they alone look after: deactivating changes who looks after it, or leaves no
                one. The deactivation dialog lists the names. */}
            {t === "members" && sole.length > 0 && (
              <Text size="xs" c="dimmed" mt={6}>Only they look after {sole.join(" and ")}.</Text>
            )}
          </Section>

          <Section title="Activity">
            <Stack gap={6}>
              <InfoRow label="Joined"><Text size="sm">{u.created_at ? dateTime(u.created_at) : "—"}</Text></InfoRow>
              <InfoRow label="Last signed in">
                <Text size="sm">
                  {!o ? "…" : o.last_signed_in_at ? dateTime(o.last_signed_in_at) : "Not recently"}
                </Text>
              </InfoRow>
              {/* Consent to update emails. The recipient list comes from a server command
                  (python -m sergo.users subscribers). */}
              <InfoRow label="Updates by email">
                <Text size="sm">{!o ? "…" : o.subscribed_at ? `Yes, since ${dateTime(o.subscribed_at)}` : "No"}</Text>
              </InfoRow>
              <LinkRow to={`/admin/audit?who=people&q=${encodeURIComponent(nameOf(u))}`}>What they did</LinkRow>
            </Stack>
          </Section>

          <Section>
            <Stack gap={10} align="center">
              {t === "members" && u.role !== "admin" && (
                <Button size="xs" radius="xl" variant="light" color="red" onClick={onDeactivate}>Deactivate…</Button>
              )}
              {t === "members" && u.role === "admin" && (
                <Text size="xs" c="dimmed" ta="center">Admin accounts stay active — an install keeps a way back in.</Text>
              )}
              {t === "left" && (
                <Group gap="xs">
                  {/* Nobody looks after the documents of someone who left: hand them over first */}
                  {o && o.folder_count + o.document_count > 0 && (
                    <Button size="xs" radius="xl" leftSection={<IconUserShare size={15} stroke={1.8} />} onClick={onHandOver}>
                      Hand over documents
                    </Button>
                  )}
                  <Button size="xs" radius="xl" variant="default" onClick={onReactivate}>Reactivate</Button>
                </Group>
              )}
            </Stack>
          </Section>
        </>
      )}
    </Stack>
  );
}

/** States the cost before deactivating: agent keys they alone looked after go to the admin,
 *  folders stay, personal keys are deleted. */
function DeactivateModal({ u, preview, onClose, onConfirm }: {
  u: AdminUser | null; preview: DeactivateResult | null; onClose: () => void; onConfirm: () => void;
}) {
  const nothing = preview && !preview.sole_manager_agent_keys.length
    && !preview.sole_manager_folders.length && !preview.personal_key_count;
  return (
    <Modal opened={!!u} onClose={onClose} title={u ? `Deactivate ${u.name}?` : ""}>
      {u && (
        <Stack gap="md">
          <Text size="sm" c="dimmed">
            They can't sign in from now on, and their sessions end right away. Agent keys keep working —
            an agent key belongs to the agent, not to a person.
          </Text>
          {!preview ? <Text size="sm" c="dimmed">Checking what's attached…</Text> : nothing ? (
            <Text size="sm">Nothing else is attached to this account.</Text>
          ) : (
            <Stack gap="sm">
              {preview.sole_manager_agent_keys.length > 0 && (
                <ModalList title="Agent keys only they look after — they become yours"
                  hint="Hand them on with Change owner in Admin › Keys."
                  items={preview.sole_manager_agent_keys.map((k) => k.name ?? k.id)} />
              )}
              {preview.sole_manager_folders.length > 0 && (
                <ModalList title="Folders only they manage — left as they are"
                  items={preview.sole_manager_folders.map((f) => f.path)} />
              )}
              {preview.personal_key_count > 0 && (
                <Text size="sm" fw={600}>
                  {plural(preview.personal_key_count, "personal key")} — deleted
                </Text>
              )}
            </Stack>
          )}
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button color="red" disabled={!preview} onClick={onConfirm}>Deactivate</Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}

function ModalList({ title, hint, items }: { title: string; hint?: string; items: string[] }) {
  return (
    <div>
      <Text size="sm" fw={600}>{title}</Text>
      {hint && <Text size="xs" c="dimmed">{hint}</Text>}
      <List size="sm" c="dimmed" withPadding>
        {items.map((x) => <List.Item key={x}>{x}</List.Item>)}
      </List>
    </div>
  );
}

function EditModal({ u, onClose, onSaved }: { u: AdminUser | null; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState("");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (u) { setName(u.name); setTitle(u.title ?? ""); } }, [u?.id]);
  async function save() {
    if (!u) return;
    setBusy(true);
    try {
      await api(`/admin/users/${u.id}`, { method: "PATCH", body: JSON.stringify({ name, title }) });
      toast("Saved.", "ok");
      onSaved();
    } catch (e) {
      toast(messageFor(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal opened={!!u} onClose={onClose} title={u ? `Edit ${u.username}` : ""}>
      {u && (
        <Stack gap="md">
          <TextInput label="Name" description="Shown to others, and in paths like “Ava Bennett's documents”."
            placeholder={u.username} value={name} onChange={(e) => setName(e.currentTarget.value)} data-autofocus />
          <TextInput label="Title" description="Helps tell people with the same name apart. Optional."
            value={title} onChange={(e) => setTitle(e.currentTarget.value)} />
          <Text size="xs" c="dimmed">The username ({u.username}) stays — it's how they sign in.</Text>
          <Group justify="flex-end" gap="xs">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button loading={busy} onClick={save}>Save</Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}

/** A readable temporary password, without look-alike characters (0 O 1 l I). */
function makePassword(): string {
  const abc = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  const bytes = crypto.getRandomValues(new Uint8Array(14));
  return Array.from(bytes, (b) => abc[b % abc.length]).join("");
}

/** A new password to hand to someone who forgot theirs. All their sessions end. */
function PasswordModal({ u, onClose }: { u: AdminUser | null; onClose: () => void }) {
  const [pw, setPw] = useState("");
  const [shown, setShown] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setPw(""); setShown(false); }, [u?.id]);
  async function save() {
    if (!u) return;
    setBusy(true);
    try {
      await api(`/admin/users/${u.id}/password`,
        { method: "POST", body: JSON.stringify({ new_password: pw }) });
      toast(`New password set for ${u.username}. They're signed out everywhere.`, "ok");
      onClose();
    } catch (e) {
      toast(messageFor(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal opened={!!u} onClose={onClose} title={u ? `Set a new password for ${u.username}` : ""}>
      {u && (
        <Stack gap="md">
          <Text size="sm" c="dimmed">
            For someone who forgot theirs. They're signed out everywhere and sign in with this one — tell them
            yourself; nothing is sent.
          </Text>
          <Group gap="xs" align="flex-end" wrap="nowrap">
            <PasswordInput label="New password" description="At least 8 characters." style={{ flex: 1 }}
              value={pw} onChange={(e) => setPw(e.currentTarget.value)} autoComplete="new-password"
              visible={shown} onVisibilityChange={setShown} />
            {/* A generated one is shown: it has to be read to be handed over */}
            <Button variant="default" onClick={() => { setPw(makePassword()); setShown(true); }}>Make one</Button>
          </Group>
          <Group justify="flex-end" gap="xs">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button loading={busy} disabled={pw.length < 8} onClick={save}>Set password</Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}
