import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ActionIcon, Alert, Anchor, Badge, Button, Group, Menu, Modal, Popover, Stack, Text, Tooltip, UnstyledButton } from "@mantine/core";
import {
  IconAlertTriangle, IconCheck, IconChevronRight, IconClock, IconDotsVertical, IconDownload, IconFolderOpen,
  IconHistory, IconPencil, IconPlayerStop, IconSearchOff, IconTrash, IconUserPlus, IconWand, IconX,
} from "@tabler/icons-react";
import { api, ApiError, loadProcessOptions } from "../api/client";
import { messageFor } from "../lib/messages";
import { ScreenState, type LoadState } from "../components/ScreenState";
import { folderLabel, isRoot } from "../components/FolderTree";
import { FileIcon } from "../components/FileIcon";
import { JobList } from "../components/DocHistory";
import { DocPanes } from "../components/DocPanes";
import { useShell } from "../components/ShellContext";
import { toast } from "../lib/toast";
import type { AgentKeyReader, Doc, Folder, List, ProcessOptions } from "../api/types";
import { type Action, ActionMenuItems } from "../components/ActionMenu";
import { ProcessDialog, processBody, type ProcessPick } from "./drive/ProcessDialog";
import { ShareDialog, type ShareTarget } from "./drive/ShareDialog";
import { RenameDocDialog } from "./drive/DriveDialogs";
import { CANCEL_NOTE } from "./drive/words";
import { POLL_MS } from "./drive/useDriveDocs";
import {
  STALLED, type DriveStatus, STATUS, busyText, driveStatus, isBusy, needsPolling,
  useReadableFormats,
} from "../lib/status";
import { extOf, ranWith } from "../lib/format";
import "../components/list.css";
import { saveOriginal } from "../lib/download";

/**
 * The document screen: its job is to show the original and the chunks side by side. The header
 * matches the list header of Drive (path, title, status, actions) and there is no details pane:
 * managers, keys that read it and the uploader are in Drive's details pane, reached with "Show
 * in folder". What only this screen has (is it searchable, what read it) is in the popover
 * behind the status badge. The comparison needs the width, so Sidebar is collapsed too.
 */
export default function DocumentDetail() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const initialPage = Math.max(1, Number(params.get("page")) || 1);
  const nav = useNavigate();
  const { folders, setSidebarYield } = useShell();
  const [doc, setDoc] = useState<Doc | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [keys, setKeys] = useState<AgentKeyReader[] | "denied" | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState<"trash" | "unsearch" | "cancel" | null>(null);
  const [processOpen, setProcessOpen] = useState(false);
  const [jobsOpen, setJobsOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [share, setShare] = useState<ShareTarget | null>(null);
  const [options, setOptions] = useState<ProcessOptions | null>(null);

  useEffect(() => {
    setSidebarYield(true);
    return () => setSidebarYield(false);
  }, [setSidebarYield]);

  const reload = useCallback(async () => {
    try {
      setDoc(await api<Doc>(`/documents/${id}`));
      setState("ready");
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setNotFound(true);
      else { setError(messageFor(e)); setState("error"); }
    }
  }, [id]);

  useEffect(() => { setNotFound(false); setState("loading"); void reload(); }, [reload]);
  useEffect(() => {
    loadProcessOptions().then(setOptions).catch(() => setOptions(null));
  }, []);
  const loadKeys = useCallback(() => {
    api<List<AgentKeyReader>>(`/documents/${id}/agent-keys`).then((r) => setKeys(r.items))
      .catch(() => setKeys("denied"));
  }, [id]);
  useEffect(() => { setKeys(null); loadKeys(); }, [loadKeys]);

  // While the server is about to change the status (processing, index catching up), poll on
  // our own, with the same rule and interval as the list
  const readable = useReadableFormats();
  const status = doc ? driveStatus(doc, readable) : null;
  const working = !!status && needsPolling(status);
  useEffect(() => {
    if (!working) return;
    const t = setInterval(reload, POLL_MS);
    return () => clearInterval(t);
  }, [working, reload]);

  async function batchOp(action: "trash" | "cancel-processing" | "remove-from-search") {
    if (!doc) return;
    setBusy(true);
    try {
      await api(`/batch/${action}`, { method: "POST", body: JSON.stringify({ document_ids: [doc.id] }) });
      await reload();
    } catch (e) {
      toast(messageFor(e));
    } finally {
      setBusy(false);
    }
  }

  async function process(preset: string, picks: ProcessPick[], model: string | null) {
    setBusy(true);
    try {
      await api("/batch/process", {
        method: "POST",
        body: JSON.stringify({ document_ids: picks.map((p) => p.docId), ...processBody(preset, picks, model) }),
      });
      setProcessOpen(false);
      await reload();
    } catch (e) { toast(messageFor(e)); } finally { setBusy(false); }
  }

  async function trash() {
    if (!doc) return;
    try {
      await api(`/documents/${doc.id}`, { method: "DELETE" });
      nav(`/documents?folder=${doc.folder_id}`);
    } catch (e) {
      toast(messageFor(e));
    }
  }

  const download = () => { if (doc) void saveOriginal(doc); };

  // Inside someone else's folder the path hangs under Shared with me, not my root, as in Drive
  const crumbs = useMemo(() => {
    if (!doc) return [];
    const byId = new Map(folders.map((f) => [f.id, f]));
    const path: Folder[] = [];
    let cur = byId.get(doc.folder_id);
    while (cur) { path.unshift(cur); cur = cur.parent_id ? byId.get(cur.parent_id) : undefined; }
    const items = path.map((f) => ({ key: f.id, label: folderLabel(f), to: `/documents?folder=${f.id}&select=${doc.id}` }));
    // No visible folder at all means only this file was shared
    if (!path.length || !isRoot(path[0])) {
      items.unshift({ key: "shared", label: "Shared with me", to: "/documents?view=shared" });
    }
    return items;
  }, [doc, folders]);

  if (notFound)
    return (
      <div className="drive">
        <section className="list-pane">
          <ScreenState status="empty" plain
            icon={<IconAlertTriangle size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
            title="Not found"
            hint="This document doesn't exist, or you don't have access to it." />
        </section>
      </div>
    );
  if (state === "loading") return <div className="drive"><section className="list-pane"><ScreenState status="loading" /></section></div>;
  if (state === "error")
    return <div className="drive"><section className="list-pane"><ScreenState status="error" hint={error} onRetry={reload} /></section></div>;
  if (!doc) return null;

  const p = doc.processing;
  // Shared as a file only (its folder is not visible): move and trash are for the folder's
  // managers, the same rule as in Drive
  const fileOnly = !folders.some((f) => f.id === doc.folder_id)
    ? "Shared with you as a file — only its folder's managers can trash it" : false;
  const synced = folders.find((f) => f.id === doc.folder_id)?.synced
    ? "This folder is synced — its documents belong to the source" : false;
  const inFolder = folders.some((f) => f.id === doc.folder_id);
  const actions: Action[] = [
    // Managers, keys that read it and the uploader are in Drive's details pane: open it with
    // this document selected
    { key: "folder", label: "Show in folder", icon: <IconFolderOpen size={15} stroke={1.7} />,
      run: () => nav(inFolder ? `/documents?folder=${doc.folder_id}&select=${doc.id}` : "/documents?view=shared") },
    { key: "download", label: "Download", icon: <IconDownload size={15} stroke={1.7} />, run: download },
    // Same order as the document menu in Drive: view and process / people / organize / trash.
    // Process and Cancel are the buttons in the header.
    { key: "history", label: "Processing history", icon: <IconHistory size={15} stroke={1.7} />,
      run: () => setJobsOpen(true) },
    { key: "unsearch", label: "Remove from search…", icon: <IconSearchOff size={15} stroke={1.7} />,
      disabled: p.status === "none" && doc.chunk_count === 0 ? "Nothing of it is in search" : false,
      run: () => setConfirm("unsearch") },
    { key: "manager", label: "Add manager…", divide: true, icon: <IconUserPlus size={15} stroke={1.7} />,
      run: () => setShare({ ids: [doc.id], folderIds: [] }) },
    { key: "rename", label: "Rename…", divide: true, icon: <IconPencil size={15} stroke={1.7} />,
      disabled: fileOnly ? "Shared with you as a file — only its folder's managers can rename it" : synced,
      run: () => setRenaming(true) },
    { key: "trash", label: "Move to trash", danger: true, divide: true, icon: <IconTrash size={15} stroke={1.7} />,
      disabled: fileOnly || synced, run: () => setConfirm("trash") },
  ];

  return (
    <div className="drive">
      <section className="list-pane">
        <div className="list-head">
          <div className="head-titles">
            <nav className="crumbs" aria-label="Breadcrumb">
              {crumbs.map((c) => (
                <span key={c.key} className="crumb">
                  <Link to={c.to}>{c.label}</Link>
                  <IconChevronRight size={12} stroke={2} className="sep" />
                </span>
              ))}
            </nav>
            <div className="head-title-row">
              <span className="doc-title-icon"><FileIcon name={doc.name} size={20} /></span>
              {/* A long name is cut to one line. With no details pane here, hover or tap shows the
                  full name. */}
              <Tooltip label={doc.name} multiline maw={480} openDelay={400} withArrow
                events={{ hover: true, focus: true, touch: true }}>
                <h1 className="list-title" tabIndex={0}>{doc.name}</h1>
              </Tooltip>
              <StatusBadge doc={doc} status={status!} keys={keys} onHistory={() => setJobsOpen(true)} />
            </div>
          </div>
          <div style={{ flex: 1 }} />
          {isBusy(p) ? (
            <Button variant="default" radius="xl" disabled={busy} onClick={() => setConfirm("cancel")}
              leftSection={<IconPlayerStop size={16} stroke={1.8} />} className="head-action"
              aria-label="Cancel processing">
              <span className="head-action-label">Cancel processing</span>
            </Button>
          ) : (
            // Not offered for a format no preset reads: the dialog would only say "No preset reads"
            <Button variant={status === "not_processed" ? "filled" : "default"} radius="xl"
              disabled={busy || status === "unsupported"}
              title={status === "unsupported" ? STATUS.unsupported.hint : undefined}
              onClick={() => setProcessOpen(true)} className="head-action"
              leftSection={<IconWand size={16} stroke={1.8} />}
              aria-label={p.status === "none" ? "Process" : "Process again"}>
              <span className="head-action-label">{p.status === "none" ? "Process…" : "Process again…"}</span>
            </Button>
          )}
          <Menu position="bottom-end" width={240} shadow="md">
            <Menu.Target>
              <ActionIcon variant="subtle" color="gray" radius="xl" size="lg" aria-label="More actions">
                <IconDotsVertical size={19} stroke={1.7} />
              </ActionIcon>
            </Menu.Target>
            <Menu.Dropdown><ActionMenuItems actions={actions} /></Menu.Dropdown>
          </Menu>
        </div>

        <Banner doc={doc} onHistory={() => setJobsOpen(true)} />
        <DocPanes doc={doc} options={options} initialPage={initialPage} onHistory={() => setJobsOpen(true)}
          onPageShown={(p) => {
            // No history entry per page: Back returns to where the document was opened from
            const next = new URLSearchParams(params);
            if (p > 1) next.set("page", String(p)); else next.delete("page");
            setParams(next, { replace: true });
          }} />
      </section>

      <ProcessDialog opened={processOpen} title="Process this document" options={options} busy={busy}
        rows={[{
          key: doc.id, name: doc.name, docId: doc.id, size: doc.size_bytes ?? null, status: p.status,
          format: doc.format ?? (extOf(doc.name) || null),
        }]}
        onLater={() => setProcessOpen(false)} onProcess={process} />

      <RenameDocDialog doc={renaming ? doc : null} onClose={() => setRenaming(false)}
        onRenamed={(d) => { setRenaming(false); setDoc(d); toast("Renamed.", "ok"); }} />

      <Modal opened={jobsOpen} onClose={() => setJobsOpen(false)} size="xl" centered title="Processing history">
        {jobsOpen && <JobList docId={doc.id} unit={options?.credits.unit ?? "$"} />}
      </Modal>

      <ShareDialog target={share} docs={[doc]} folders={folders} onClose={() => setShare(null)}
        onChanged={loadKeys} onOpenSource={(folderId) => {
          // Same route as in Drive: open with the source folder selected and its managers dialog up
          const f = folders.find((x) => x.id === folderId);
          const parent = f?.parent_id && folders.some((x) => x.id === f.parent_id) ? f.parent_id : folderId;
          nav(`/documents?folder=${parent}&select=${folderId}&share=1`);
        }} />

      <Modal opened={confirm === "cancel"} onClose={() => setConfirm(null)} title="Cancel processing" size="sm">
        <Text size="sm" c="dimmed" mb="lg">{CANCEL_NOTE}</Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={() => setConfirm(null)}>Keep going</Button>
          <Button color="red" onClick={() => { setConfirm(null); void batchOp("cancel-processing"); }}>
            Cancel processing
          </Button>
        </Group>
      </Modal>

      <Modal opened={confirm === "unsearch"} onClose={() => setConfirm(null)} title="Remove from search" size="sm">
        <Text size="sm" c="dimmed" mb="lg">
          “{doc.name}” leaves search results and its processed text is deleted. The file stays; process it
          again to bring it back.
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={() => setConfirm(null)}>Cancel</Button>
          <Button color="red" onClick={() => { setConfirm(null); void batchOp("remove-from-search"); }}>
            Remove from search
          </Button>
        </Group>
      </Modal>

      <Modal opened={confirm === "trash"} onClose={() => setConfirm(null)} title="Move to trash" size="sm">
        <Text size="sm" c="dimmed" mb="lg">“{doc.name}” leaves search results immediately. You can restore it from Trash.</Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={() => setConfirm(null)}>Cancel</Button>
          <Button color="red" onClick={() => { setConfirm(null); void trash(); }}>Move to trash</Button>
        </Group>
      </Modal>
    </div>
  );
}

/**
 * The status next to the title: same value and color as the status column of the Drive list.
 * Clicking shows the three layers on the way to search (processing → index → keys) and what
 * read the document. The reason it is not searchable sits at the first failing layer.
 */
function StatusBadge({ doc, status, keys, onHistory }: {
  doc: Doc; status: DriveStatus; keys: AgentKeyReader[] | "denied" | null; onHistory: () => void;
}) {
  const st = STATUS[status];
  const p = doc.processing;
  // Each layer is one of four: done (✓), waiting (clock, cannot be judged yet), may need
  // attention (⚠, failed once and retrying), blocked (✕). With only ✓ and ✕, processing and
  // retrying would look done.
  const layers: { layer: string; verdict: string; state: "ok" | "wait" | "warn" | "bad" }[] = [
    {
      layer: "Processing",
      verdict: p.status === "failed" ? "Failed — see the history"
        : isBusy(p) ? busyText(doc)
        : status === "unsupported" ? "Can't process — no preset reads this type of file"
        : p.status === "none" ? "Not processed — process it to put it in search"
        : `${doc.chunk_count} chunk${doc.chunk_count === 1 ? "" : "s"}${p.warnings.length ? ` · ${p.warnings.length} warning${p.warnings.length > 1 ? "s" : ""}` : ""}`,
      state: p.status === "failed" || p.status === "none" ? "bad"
        : status === "retrying" ? "warn" : isBusy(p) ? "wait" : "ok",
    },
    {
      layer: "Index",
      verdict: doc.indexed ? "In the index"
        : doc.chunk_count > 0 ? "Chunks ready — the index is catching up"
        : isBusy(p) ? "Goes in when processing finishes"
        : "Nothing to index",
      state: doc.indexed ? "ok" : p.status === "done" && doc.chunk_count === 0 ? "bad" : "wait",
    },
    {
      layer: "Agent keys",
      verdict: keys === null ? "Checking…"
        : keys === "denied" ? "Only a manager of this folder can see this"
        : keys.length === 0 ? "No agent key can read it — only people see it"
        : `${keys.length} key${keys.length > 1 ? "s" : ""} can read it`,
      state: keys === null ? "wait" : keys === "denied" || keys.length > 0 ? "ok" : "bad",
    },
  ];
  // A layer can only be judged once the one above is done: dim everything below the first
  // open layer
  const firstOpen = layers.findIndex((l) => l.state !== "ok");
  return (
    <Popover position="bottom-start" withArrow shadow="md" width={320}>
      <Popover.Target>
        <UnstyledButton className="crumb-badge doc-status" aria-label={`${st.label} — can search find it?`}>
          <Badge size="sm" variant={st.variant} color={st.color} style={{ cursor: "pointer" }}>{st.label}</Badge>
        </UnstyledButton>
      </Popover.Target>
      <Popover.Dropdown>
        <Text size="sm" fw={600}>Can search find it</Text>
        <div className="layers">
          {layers.map((l, i) => (
            <div key={l.layer} className="layer" data-state={l.state}
              data-blocked={(firstOpen >= 0 && i > firstOpen) || undefined}>
              <span className="layer-mark">
                {l.state === "bad" ? <IconX size={13} stroke={2.4} />
                  : l.state === "warn" ? <IconAlertTriangle size={12} stroke={2.2} />
                  : l.state === "wait" ? <IconClock size={13} stroke={2.2} />
                  : <IconCheck size={13} stroke={2.4} />}
              </span>
              <div className="layer-body">
                <Text size="sm" fw={600}>{l.layer}</Text>
                <Text size="sm" c="dimmed">{l.verdict}</Text>
              </div>
            </div>
          ))}
        </div>
        {p.status !== "none" && (
          <Stack gap={2} mt={4} pt="xs" style={{ borderTop: "1px solid var(--surface-border)" }}>
            <Text size="xs" c="dimmed">
              {ranWith(p)}
              {" — read "}{p.rendition_format ? `the ${p.rendition_format.toUpperCase()} copy` : "the original"}
            </Text>
            <Anchor component="button" size="xs" ta="left" onClick={onHistory}>Processing history</Anchor>
          </Stack>
        )}
      </Popover.Dropdown>
    </Popover>
  );
}

/**
 * One line above the panes: only what must be known before comparing (failure, a rejected
 * request, waiting for measurement, warnings)
 */
function Banner({ doc, onHistory }: { doc: Doc; onHistory: () => void }) {
  const p = doc.processing;
  const item =
    p.status === "failed" ? { color: "red", title: "Processing failed", body: p.error ?? "" }
    : doc.deferred_approval?.status === "rejected" ? { color: "orange", title: "Not processed",
      body: `Uploaded with a key that asked for AI processing, but it wasn't approved: ${doc.deferred_approval.reason ?? ""}` }
    : p.stalled ? { color: "orange", title: "Waiting",
      body: `${STALLED} An admin can see it in Processors.` }
    : doc.deferred_approval?.status === "measuring" ? { color: "gray", title: "Waiting for a page count",
      body: "Uploaded with a key that asked for AI processing — it starts once the pages are counted, "
        + "if your balance covers the estimate." }
    : p.status === "done" && p.warnings.length ? { color: "orange", title: "Processed with warnings",
      body: p.warnings.join(" · ") }
    : null;
  if (!item) return null;
  return (
    <div className="doc-banner">
      <Alert color={item.color} variant="light" radius="md" py={8} icon={<IconAlertTriangle size={16} />}>
        <Text size="sm"><b>{item.title}</b> — {item.body}{" "}
          {p.status === "failed" && <Anchor component="button" size="sm" onClick={onHistory}>See history</Anchor>}
        </Text>
      </Alert>
    </div>
  );
}
