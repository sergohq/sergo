import { useEffect, useMemo, useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { Badge, Button, Group, Stack, Table, Text, TextInput, Tooltip } from "@mantine/core";
import {
  IconChevronRight, IconFolderFilled, IconFolderOpen, IconRobot, IconSearch, IconUserShare,
} from "@tabler/icons-react";
import { api } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { date as formatDate, dateTime, plural } from "../../lib/format";
import { FileIcon } from "../../components/FileIcon";
import { ScreenState, type LoadState } from "../../components/ScreenState";
import type { List, Manager } from "../../api/types";
import { Head, InfoRow, Section } from "../../components/Details";
import { type Action, RowMenu } from "../../components/ActionMenu";
import { ListFoot } from "../../components/ListFoot";
import { STATUS, isBusy, type DriveStatus } from "../../lib/status";
import { HandOverModal } from "./HandOver";
import { ContextMenu, DetailsToggle, PAGE_SIZE, PlainTh, StateRow, footText, useDetailsPane } from "./parts";
import type {
  AdminBrowse, AdminBrowseDocument, AdminBrowseFolder, AdminDocument, AdminPerson, AdminUserRef,
} from "../../api/types";
import "../../components/list.css";
import { onEmptySpace } from "../../lib/list";

type Row = { kind: "folder"; f: AdminBrowseFolder } | { kind: "file"; d: AdminBrowseDocument };
const managerName = (m: Manager) => m.name || m.username;
const ownerName = (o: AdminPerson) => o.name || o.username;

/** One status value for the list, the same badge as in Drive. The admin list does not carry
 *  index state, so it is derived from chunks alone. */
function fileStatus(d: AdminBrowseDocument): DriveStatus {
  if (isBusy(d.processing)) return d.processing.status as DriveStatus;
  if (d.processing.status === "failed") return "failed";
  if (d.chunk_count > 0) return "searchable";
  return d.processing.status === "none" ? "not_processed" : "no_text";
}

/**
 * Admin › one person's documents: browses the folders and files in them as Drive does. Opened
 * from the details pane in Users (Documents). The top level (the list of everyone's document
 * spaces) would duplicate Users and is left out: without a folder this redirects to Users.
 * Metadata only: no file is opened, no content or preview is read. The documents of someone
 * who left can be handed over here too (Hand over).
 */
export default function AdminFolders() {
  const [params, setParams] = useSearchParams();
  const go = useNavigate();
  const folderId = params.get("folder");
  const selected = params.get("select");
  const [data, setData] = useState<AdminBrowse | null>(null);
  const [people, setPeople] = useState<AdminUserRef[]>([]);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [doc, setDoc] = useState<AdminDocument | null>(null);
  const [handing, setHanding] = useState<{ id: string; name: string } | null>(null);
  const [ctx, setCtx] = useState<{ x: number; y: number; actions: Action[] } | null>(null);
  const [detailsOpen, setDetailsOpen] = useDetailsPane();

  const load = () => {
    setState("loading");
    const q = folderId ? `?${new URLSearchParams({ folder_id: folderId })}` : "";
    return api<AdminBrowse>(`/admin/browse${q}`)
      .then((d) => { setData(d); setState("ready"); })
      .catch((e) => { setError(messageFor(e)); setState("error"); });
  };
  useEffect(() => { load(); setPage(1); setQ(""); }, [folderId]);
  useEffect(() => {
    api<List<AdminUserRef>>("/admin/users")
      .then((r) => setPeople(r.items)).catch(() => setPeople([]));
  }, []);
  useEffect(() => { setPage(1); }, [q]);

  const nav = (next: { folder?: string | null; select?: string | null }) => {
    const p = new URLSearchParams(params);
    const set = (k: string, v: string | null | undefined) => {
      if (v === undefined) return;
      if (v) p.set(k, v); else p.delete(k);
    };
    if (next.folder !== undefined) { set("folder", next.folder); p.delete("select"); }
    set("select", next.select);
    setParams(p);
  };
  const pick = (id: string | null) => {
    const p = new URLSearchParams(params);
    if (id) p.set("select", id); else p.delete("select");
    setParams(p, { replace: true });
  };

  const rows: Row[] = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const hit = (name: string) => !needle || name.toLowerCase().includes(needle);
    if (!data) return [];
    return [
      ...data.folders.filter((f) => hit(f.name)).map((f) => ({ kind: "folder" as const, f })),
      ...data.documents.filter((d) => hit(d.name)).map((d) => ({ kind: "file" as const, d })),
    ];
  }, [data, q]);
  const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const from = (Math.min(page, pageCount) - 1) * PAGE_SIZE;
  const pageRows = rows.slice(from, from + PAGE_SIZE);

  const pickedFolder = selected ? data?.folders.find((f) => f.id === selected) : undefined;
  const pickedFile = selected ? data?.documents.find((d) => d.id === selected) : undefined;
  useEffect(() => {
    setDoc(null);
    if (pickedFile) api<AdminDocument>(`/admin/documents/${pickedFile.id}`).then(setDoc).catch(() => {});
  }, [pickedFile?.id]);

  /** That person (username) → their id in Users. The hand-over API takes the id. */
  const personOf = (o: AdminPerson | null) => (o ? people.find((u) => u.username === o.username) : undefined);
  const handOverFor = (f: AdminBrowseFolder) => {
    const u = personOf(f.owner);
    if (u && f.owner) setHanding({ id: u.id, name: ownerName(f.owner) });
  };
  const folderActions = (f: AdminBrowseFolder): Action[] => [
    { key: "open", label: "Open", icon: <IconFolderOpen size={16} stroke={1.7} />, run: () => nav({ folder: f.id }) },
    ...(f.personal && f.owner && f.owner.status !== "active" ? [{
      key: "hand", label: "Hand over…", icon: <IconUserShare size={16} stroke={1.7} />, divide: true,
      run: () => handOverFor(f),
    }] : []),
  ];
  const openCtx = (e: React.MouseEvent, id: string, actions: Action[]) => {
    e.preventDefault();
    pick(id);
    setCtx({ x: e.clientX, y: e.clientY, actions });
  };

  if (!folderId) return <Navigate to="/admin/users" replace />;

  const crumbs = data?.crumbs ?? [];
  const title = crumbs.at(-1)?.name ?? "…";
  // The first entry is Users (standing in for the list of document spaces), then the folders
  // above the current one. The last entry becomes the title.
  const path = crumbs.slice(0, -1);

  return (
    <>
      <div className="drive">
        <section className="list-pane">
          <div className="list-head">
            <div className="head-titles">
              <nav className="crumbs" aria-label="Breadcrumb">
                  <span className="crumb">
                    <a onClick={() => go("/admin/users")}>Users</a>
                    <IconChevronRight size={12} stroke={2} className="sep" />
                  </span>
                  {path.map((c) => (
                    <span key={c.id} className="crumb">
                      <a onClick={() => nav({ folder: c.id })}>{c.name}</a>
                      <IconChevronRight size={12} stroke={2} className="sep" />
                    </span>
                  ))}
                </nav>
              <div className="head-title-row">
                <h1 className="list-title">{title}</h1>
                {data?.folder?.synced && <Badge size="sm" variant="light" color="gray" className="crumb-badge">Synced</Badge>}
              </div>
            </div>
            <div style={{ flex: 1 }} />
            <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen(!detailsOpen)} />
          </div>
          <div className="keys-toolbar">
            <TextInput size="xs" radius="xl" placeholder="Filter this folder"
              aria-label="Filter" leftSection={<IconSearch size={13} stroke={1.6} />} value={q}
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
                  <PlainTh label="Managers" w={160} className="col-owner" />
                  <PlainTh label="Contents" w={140} className="col-keys" />
                  {/* The top level is a person's document space, which has no upload time */}
                  <PlainTh label="Uploaded" w={100} className="col-used" />
                  <Table.Th style={{ width: 44 }} />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {state === "ready" && pageRows.map((r) => r.kind === "folder" ? (
                  <Table.Tr key={r.f.id} className={"drive-row" + (selected === r.f.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === r.f.id} aria-label={`Folder ${r.f.name}`}
                    onClick={() => pick(r.f.id)} onDoubleClick={() => nav({ folder: r.f.id })}
                    onKeyDown={(e) => { if (e.key === "Enter") nav({ folder: r.f.id }); }}
                    onContextMenu={(e) => openCtx(e, r.f.id, folderActions(r.f))}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconFolderFilled size={20} className="row-icon folder-icon" />
                        <Text size="sm" fw={500} truncate>{r.f.name}</Text>
                        {r.f.synced && <Badge size="xs" variant="light" color="gray" style={{ flex: "none" }}>Synced</Badge>}
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner"><FolderPeople f={r.f} /></Table.Td>
                    <Table.Td className="col-keys">
                      <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>{contents(r.f)}</Text>
                    </Table.Td>
                    <Table.Td className="col-used"><Text size="sm" c="dimmed">—</Text></Table.Td>
                    <Table.Td onClick={(e) => e.stopPropagation()}>
                      <RowMenu label={`Actions for ${r.f.name}`} onOpen={() => pick(r.f.id)} actions={folderActions(r.f)} />
                    </Table.Td>
                  </Table.Tr>
                ) : (
                  <Table.Tr key={r.d.id} className={"drive-row" + (selected === r.d.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === r.d.id} aria-label={`File ${r.d.name}`}
                    onClick={() => pick(r.d.id)}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <FileIcon name={r.d.name} size={20} className="row-icon" />
                        <Text size="sm" truncate>{r.d.name}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner">
                      <Text size="sm" c="dimmed" truncate>
                        {r.d.shared_with.length ? `Also ${r.d.shared_with.length} shared directly` : "—"}
                      </Text>
                    </Table.Td>
                    <Table.Td className="col-keys"><StatusBadge d={r.d} /></Table.Td>
                    <Table.Td className="col-used">
                      <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>{formatDate(r.d.uploaded_at)}</Text>
                    </Table.Td>
                    <Table.Td />
                  </Table.Tr>
                ))}
                {(state !== "ready" || rows.length === 0) && (
                  <StateRow cols={5} state={state} error={error} onRetry={load} errorTitle="Couldn't load this folder"
                    empty={<ScreenState status="empty" plain
                      icon={<IconFolderOpen size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                      title={q ? "Nothing matches" : "This folder is empty"} />} />
                )}
              </Table.Tbody>
            </Table>
          </div>

          <ListFoot text={footText(state, from, pageRows.length, rows.length, "item")}
            page={page} pageCount={pageCount} onPage={setPage} />
        </section>

        {detailsOpen && (
          <aside className="details-pane" aria-label="Details">
            {pickedFolder ? (
              <FolderDetails f={pickedFolder} path={[...crumbs.map((c) => c.name), pickedFolder.name].join(" / ")}
                onOpen={() => nav({ folder: pickedFolder.id })}
                onHandOver={pickedFolder.personal && pickedFolder.owner && pickedFolder.owner.status !== "active"
                  ? () => handOverFor(pickedFolder) : undefined}
                onClose={() => setDetailsOpen(false)} />
            ) : pickedFile ? (
              <FileDetails d={pickedFile} detail={doc?.id === pickedFile.id ? doc : null}
                path={crumbs.map((c) => c.name).join(" / ")} onClose={() => setDetailsOpen(false)} />
            ) : data?.folder ? (
              <FolderDetails f={data.folder} path={crumbs.map((c) => c.name).join(" / ")}
                onHandOver={data.folder.personal && data.folder.owner && data.folder.owner.status !== "active"
                  ? () => handOverFor(data.folder!) : undefined}
                onClose={() => setDetailsOpen(false)} />
            ) : null}
          </aside>
        )}
      </div>

      <ContextMenu at={ctx} onClose={() => setCtx(null)} />
      <HandOverModal who={handing} onClose={() => setHanding(null)}
        onDone={() => { setHanding(null); go("/admin/users?tab=left"); }} />
    </>
  );
}

function contents(f: AdminBrowseFolder): string {
  const parts = [f.folder_count && plural(f.folder_count, "folder"),
    f.document_count && plural(f.document_count, "file")].filter(Boolean);
  return parts.join(", ") || "Empty";
}

/** At the top level the owner (orange mark if they left); inside, the first manager and the
 *  count of the rest. */
function FolderPeople({ f }: { f: AdminBrowseFolder }) {
  return (
    <Text size="sm" c="dimmed" truncate title={f.managers.map(managerName).join(", ")}>
      {f.managers.length ? managerName(f.managers[0]) : "—"}
      {f.managers.length > 1 && ` +${f.managers.length - 1}`}
    </Text>
  );
}

function StatusBadge({ d }: { d: AdminBrowseDocument }) {
  const s = STATUS[fileStatus(d)];
  return (
    <Tooltip withArrow label={d.processing.error ?? s.hint}>
      <Badge size="sm" variant={s.variant} color={s.color}>{s.label}</Badge>
    </Tooltip>
  );
}

function Managers({ list }: { list: Manager[] }) {
  return (
    <Stack gap={6}>
      {list.length === 0 && <Text size="sm" c="dimmed">Nobody</Text>}
      {list.map((m) => (
        <Group key={m.username} gap={6} wrap="nowrap" justify="space-between">
          <div style={{ minWidth: 0 }}>
            <Text size="sm" truncate>{managerName(m)}</Text>
            {m.inherited_from && (
              <Text size="xs" c="dimmed" truncate>From {m.inherited_from.name ?? "a folder above"}</Text>
            )}
          </div>
          {m.owner && <Text size="xs" c="dimmed">Owner</Text>}
        </Group>
      ))}
    </Stack>
  );
}

function FolderDetails({ f, path, onOpen, onHandOver, onClose }: {
  f: AdminBrowseFolder; path: string; onOpen?: () => void; onHandOver?: () => void; onClose: () => void;
}) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconFolderFilled size={20} />} name={f.name} onClose={onClose} />
      {f.owner && (
        <Section title="Owner" rule={false}>
          <Text size="sm" c={f.owner.status === "active" ? undefined : "dimmed"}>{ownerName(f.owner)}{f.owner.status !== "active" && " (left)"}</Text>
          {f.owner.status !== "active" && (
            <Text size="xs" c="orange" mt={4}>Deactivated — nobody can change these until someone takes them over.</Text>
          )}
          {onHandOver && (
            <Group justify="center" mt={10}>
              <Button size="xs" radius="xl" variant="default" leftSection={<IconUserShare size={15} stroke={1.8} />}
                onClick={onHandOver}>Hand over</Button>
            </Group>
          )}
        </Section>
      )}
      <Section title="Who can manage" rule={!f.owner}>
        <Managers list={f.managers} />
      </Section>
      <Section title="Details">
        <Stack gap={12}>
          {path && <InfoRow label="Location"><Text size="sm">{path}</Text></InfoRow>}
          <InfoRow label="Contents"><Text size="sm">{contents(f)}</Text></InfoRow>
          {f.synced && <InfoRow label="Synced"><Text size="sm">Its structure comes from the source</Text></InfoRow>}
        </Stack>
        {onOpen && (
          <Group justify="center" mt={12}>
            <Button size="xs" radius="xl" variant="default" leftSection={<IconFolderOpen size={15} stroke={1.8} />}
              onClick={onOpen}>Open</Button>
          </Group>
        )}
      </Section>
    </Stack>
  );
}

function FileDetails({ d, detail, path, onClose }: {
  d: AdminBrowseDocument; detail: AdminDocument | null; path: string; onClose: () => void;
}) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<FileIcon name={d.name} size={20} />} name={d.name} onClose={onClose} />
      <Section title="Details" rule={false}>
        <Stack gap={12}>
          <InfoRow label="State"><StatusBadge d={d} /></InfoRow>
          <InfoRow label="Uploaded">
            <Text size="sm">{dateTime(d.uploaded_at)} by {d.uploaded_by.name || d.uploaded_by.username}</Text>
          </InfoRow>
          <InfoRow label="Location"><Text size="sm">{path}</Text></InfoRow>
        </Stack>
      </Section>
      <Section title="Who can manage">
        {detail ? <Managers list={detail.managers} /> : <Text size="sm" c="dimmed">…</Text>}
      </Section>
      <Section title="Which agent keys read it">
        {!detail ? <Text size="sm" c="dimmed">…</Text> : detail.read_by.length === 0 ? (
          <Text size="sm" c="dimmed">None</Text>
        ) : (
          <Stack gap={2}>
            {detail.read_by.map((k) => (
              <Link key={k.id} to={`/admin/keys?select=${k.id}`} className="key-row">
                <IconRobot size={16} stroke={1.6} className="key-row-icon" />
                <Text size="sm" style={{ flex: 1 }} truncate>{k.name}</Text>
                <Text size="xs" c="dimmed">{k.via === "document" ? "this file" : "its folder"}</Text>
              </Link>
            ))}
          </Stack>
        )}
      </Section>
    </Stack>
  );
}
