import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Button, Checkbox, Table, Text } from "@mantine/core";
import { Dropzone } from "@mantine/dropzone";
import { IconFolder, IconFolderPlus, IconUpload, IconUsers } from "@tabler/icons-react";
import { api, loadProcessOptions, session } from "../../api/client";
import { isNameError, messageFor } from "../../lib/messages";
import { toast } from "../../lib/toast";
import { folderLabel, isRoot, mountsOf } from "../../components/FolderTree";
import { byTime } from "../../lib/format";
import { ScreenState } from "../../components/ScreenState";
import { DocsLink } from "../../components/DocsLink";
import { useShell } from "../../components/ShellContext";
import type { Doc, Folder, ProcessOptions, ProcessResult, ProcessTarget } from "../../api/types";
import { type Action, ContextMenu } from "../../components/ActionMenu";
import {
  type Crumb, type DragItems, type NameEdit, sharedHere, DocRow, FolderRow, ListHead, type Sort, type SortKey,
  SortTh, TrashTable,
} from "./DriveList";
import {
  ConfirmDialog, MovePickerDialog, MovePreviewDialog, NewFolderDialog, UploadsPanel,
} from "./DriveDialogs";
import { DriveDetails, type DetailsSubject } from "./DriveDetails";
import { ProcessDialog, processBody, type ProcessPick, type ProcessRow } from "./ProcessDialog";
import { ShareDialog, type ShareTarget } from "./ShareDialog";
import { ListFoot } from "../../components/ListFoot";
import { NoticeBanner } from "../../components/Notices";
import { STATUS, driveStatus, useReadableFormats } from "../../lib/status";
import { useDetailsOpen } from "../../hooks/useDetailsOpen";
import { driveMenus } from "./driveMenus";
import { useDetailsData } from "./useDetailsData";
import { useDriveActions } from "./useDriveActions";
import { useDriveDocs } from "./useDriveDocs";
import { useUploads } from "./useUploads";
import { type RowRef, useRowSelection } from "./useRowSelection";
import { trashCountText } from "./words";
import "../../components/list.css";
import "./drive.css";
import { onEmptySpace } from "../../lib/list";

const PAGE_SIZE = 50;

/**
 * The documents screen, laid out like Google Drive: folders and documents in one list, and a
 * details pane on the right that can be closed. Shell owns the folder list (the same one Sidebar
 * shows), and the URL (?folder=) is the source of truth for the current folder.
 *
 * Split: list data and polling in useDriveDocs, selection and keyboard in useRowSelection,
 * uploads in useUploads, what is done to a selection in useDriveActions, the menus that offer it
 * in driveMenus, dialogs in DriveDialogs, row rendering in DriveList, the details pane in
 * DriveDetails (its data in useDetailsData). This component wires them together.
 */
export default function Drive() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const { folders, foldersState, refreshFolders, setDetailsShown } = useShell();
  const inTrash = params.get("view") === "trash";
  // Top-level list of the folders other people shared with me: a view with folders only
  const inShared = params.get("view") === "shared";
  const selected = inTrash || inShared ? null : params.get("folder");
  const atMyRoot = !!folders.find((f) => f.id === selected && isRoot(f));
  const me = session().user?.username;
  const goFolder = (id: string, replace = false) => setParams({ folder: id }, { replace });

  const { docs, listState, listError, listGone, reloadDocs, trashItems, reloadTrash } =
    useDriveDocs({ folderId: selected, inShared, inTrash });
  const readable = useReadableFormats();
  const statusOf = (d: Doc) => driveStatus(d, readable);

  const [page, setPage] = useState(1);
  const [sort, setSort] = useState<Sort>({ key: "name", dir: 1 });
  const [dragging, setDragging] = useState(false);
  const [detailsOpen, setDetailsOpen] = useDetailsOpen();

  // Dialogs
  const [showCreate, setShowCreate] = useState(false);
  // error: the server rejected this name. The field stays open with the typed text to be fixed.
  const [editing, setEditing] = useState<
    { kind: RowRef["kind"]; id: string; draft: string; error?: string } | null>(null);
  const [picker, setPicker] = useState<DragItems | null>(null);
  const [mgrModal, setMgrModal] = useState<ShareTarget | null>(null);
  // Process dialog: for files just picked and still uploading (upload), or for the selected
  // documents and folders (docs)
  const [pick, setPick] = useState<
    { kind: "upload"; uploadIds: number[] } | { kind: "docs"; ids: string[]; folderIds: string[] } | null>(null);
  const [targets, setTargets] = useState<ProcessTarget[] | null>(null);
  const [procOptions, setProcOptions] = useState<ProcessOptions | null>(null);
  const [procBusy, setProcBusy] = useState(false);
  const [ctx, setCtx] = useState<{ x: number; y: number; actions: Action[] } | null>(null);

  const renameBusy = useRef(false);
  const { uploads, shownUploads, uploadFiles, retryUpload, dismissUploads } = useUploads({
    dialog: pick,
    onPicked: (uploadIds) => setPick({ kind: "upload", uploadIds }),
    onUploaded: () => reloadDocs(true),
  });
  const uploadRef = useRef<HTMLInputElement>(null);

  // ── Data ────────────────────────────────────────────────

  // No folder param: go to root. The URL is the source of truth, so fill the URL instead of state.
  useEffect(() => {
    if (foldersState !== "ready" || inTrash || inShared || selected || !folders.length) return;
    goFolder((folders.find(isRoot) ?? folders[0]).id, true);
  }, [foldersState, folders, selected, inTrash, inShared]);

  const folder = useMemo(() => folders.find((f) => f.id === selected), [folders, selected]);
  const locked = !selected ? "Pick a folder first" : folder?.synced ? "This folder is synced — files come from the source" : false;

  // New in the list header. Views with nowhere to create things get no button at all.
  const newActions: Action[] | null = !selected ? null : [
    { key: "folder", label: "New folder", icon: <IconFolderPlus size={16} stroke={1.6} />,
      disabled: locked, run: () => setShowCreate(true) },
    { key: "upload", label: "Upload", icon: <IconUpload size={16} stroke={1.6} />,
      disabled: locked, run: () => uploadRef.current?.click() },
  ];

  // Path above the title: the ancestors of the current folder. Other people's folders hang under
  // Shared with me, not under my root.
  const path = useMemo((): Crumb[] => {
    if (!folder) return [];
    const byId = new Map(folders.map((f) => [f.id, f]));
    const up: Folder[] = [];
    let cur = folder.parent_id ? byId.get(folder.parent_id) : undefined;
    while (cur) { up.unshift(cur); cur = cur.parent_id ? byId.get(cur.parent_id) : undefined; }
    const crumbs: Crumb[] = up.map((f) => ({ key: f.id, label: folderLabel(f), go: () => goFolder(f.id) }));
    const top = up[0] ?? folder;
    if (!isRoot(top)) {
      crumbs.unshift({ key: "shared", label: "Shared with me", go: () => setParams({ view: "shared" }) });
    }
    return crumbs;
  }, [folder, folders]);
  const title = inTrash ? "Trash" : inShared ? "Shared with me" : folder ? folderLabel(folder) : "";

  const childFolders = useMemo(() => {
    if (inShared) return mountsOf(folders);
    if (!folder) return [];
    return folders.filter((c) => c.parent_id === folder.id);
  }, [folder, folders, inShared]);

  // Folders first, then documents, each sorted on its own
  const shownFolders = useMemo(() => {
    const dir = sort.key === "name" ? sort.dir : 1;
    return [...childFolders].sort((a, b) => a.name.localeCompare(b.name) * dir);
  }, [childFolders, sort]);
  const shownDocs = useMemo(() => {
    const cmp = (a: Doc, b: Doc): number => {
      switch (sort.key) {
        case "name": return a.name.localeCompare(b.name);
        case "status": return STATUS[statusOf(a)].order - STATUS[statusOf(b)].order;
        case "uploaded_at": return byTime(a.uploaded_at, b.uploaded_at);
      }
    };
    return [...docs].sort((a, b) => cmp(a, b) * sort.dir);
  }, [docs, sort, readable]);
  const onSort = (k: SortKey) => {
    setSort((s) => (s.key === k ? { key: k, dir: s.dir === 1 ? -1 : 1 } : { key: k, dir: 1 }));
    setPage(1);
  };

  const rowCount = shownFolders.length + shownDocs.length;
  const pageCount = Math.max(1, Math.ceil(rowCount / PAGE_SIZE));
  const from = (Math.min(page, pageCount) - 1) * PAGE_SIZE;
  const pageFolders = shownFolders.slice(from, from + PAGE_SIZE);
  const pageDocs = shownDocs.slice(
    Math.max(0, from - shownFolders.length), Math.max(0, from + PAGE_SIZE - shownFolders.length));

  // ── Selection ───────────────────────────────────────────

  const rows: RowRef[] = [
    ...pageFolders.map((f) => ({ kind: "folder" as const, id: f.id })),
    ...pageDocs.map((d) => ({ kind: "doc" as const, id: d.id })),
  ];
  const openRow = (r: RowRef) => (r.kind === "folder" ? goFolder(r.id) : navigate(`/documents/${r.id}`));
  const sel = useRowSelection({
    rows, onOpen: openRow, onContextMenu: (at, actions) => setCtx({ ...at, actions }),
  });
  const { checked, checkedFolders } = sel;
  const {
    busy, confirming, setConfirming, movePreview, setMovePreview, actionFailed, postBatch, previewMove, applyMove,
    trashSelection, removeFromSearch, cancelProcessing, leave, restoreMany, deleteForever,
  } = useDriveActions({ folders, me, sel, reloadDocs, reloadTrash, refreshFolders });

  // A new location resets the selection, the rename field and the page
  useEffect(() => {
    sel.clear();
    setEditing(null);
    setPage(1);
  }, [selected, inTrash, inShared]);

  // ?select= opens this folder with one folder or file in it already selected (like "Show file
  // location" in Google Drive). The source link in the details pane and Can read in API keys use
  // it. If the target is the current folder itself, the selection is cleared so the details pane
  // shows that folder. For a file, wait for the list and jump to the page that holds it. The
  // param is used once and then removed.
  const selectParam = params.get("select");
  useEffect(() => {
    if (!selectParam || foldersState !== "ready") return;
    const isFolder = folders.some((f) => f.id === selectParam);
    if (!isFolder && selectParam !== selected && listState === "loading") return;
    const docAt = shownDocs.findIndex((d) => d.id === selectParam);
    if (selectParam === selected) sel.clear();
    else if (isFolder || docAt >= 0) {
      if (!isFolder) setPage(Math.floor((shownFolders.length + docAt) / PAGE_SIZE) + 1);
      sel.reveal({ kind: isFolder ? "folder" : "doc", id: selectParam });
    }
    setDetailsOpen(true);
    // share=1: the link came for a source folder, so open its managers dialog right away
    if (params.get("share") === "1") setMgrModal({ ids: [], folderIds: [selectParam] });
    setParams(selected ? { folder: selected } : {}, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectParam, foldersState, selected, listState]);

  // A menu or drag started on a selected row applies to the whole selection, otherwise to that row
  const idsFor = (docId: string) => (checked.has(docId) ? [...checked] : [docId]);
  const itemsFor = (r: RowRef): DragItems => (sel.isSelected(r)
    ? { ids: [...checked], folderIds: [...checkedFolders] }
    : r.kind === "doc" ? { ids: [r.id], folderIds: [] } : { ids: [], folderIds: [r.id] });
  const dragFrom = (r: RowRef) => ({
    items: () => itemsFor(r), onStart: () => setDragging(true), onEnd: () => setDragging(false),
  });

  /** The name field when this row is being renamed. Typing clears the server's rejection. */
  const editFor = (r: RowRef): NameEdit | null => editing?.kind === r.kind && editing.id === r.id ? {
    draft: editing.draft, error: editing.error,
    onDraft: (v) => setEditing((e) => e && { kind: e.kind, id: e.id, draft: v }),
    onCommit: commitRename, onCancel: () => setEditing(null),
  } : null;

  // ── Actions ─────────────────────────────────────────────

  /**
   * Stays where the folder was made and selects the new row, so a second folder made right after
   * does not end up inside the first.
   */
  async function onFolderCreated(f: Folder) {
    setShowCreate(false);
    await refreshFolders();
    const at = [...childFolders, f].sort((a, b) => a.name.localeCompare(b.name)).findIndex((x) => x.id === f.id);
    setPage(Math.floor(Math.max(0, at) / PAGE_SIZE) + 1);
    sel.reveal({ kind: "folder", id: f.id });
    toast(`Created “${f.name}”.`, "ok");
  }

  // Rename: Enter commits, Escape cancels, blur commits too. Folders and documents share the field.
  async function commitRename() {
    if (renameBusy.current || !editing) return;
    const e = editing;
    if (e.error) return; // still the rejected name: sending it again gets the same rejection
    renameBusy.current = true;
    try {
      const was = e.kind === "folder" ? folders.find((x) => x.id === e.id)?.name : docById(e.id)?.name;
      const name = e.draft.trim();
      if (!was || !name || name === was) { setEditing(null); return; }
      await api(e.kind === "folder" ? `/folders/${e.id}` : `/documents/${e.id}`,
        { method: "PATCH", body: JSON.stringify({ name }) });
      setEditing(null);
      toast(e.kind === "folder" ? "Folder renamed." : "Renamed.", "ok");
      await (e.kind === "folder" ? refreshFolders() : reloadDocs(true));
    } catch (err) {
      if (isNameError(err)) {
        // Leave it alone if the field has moved on to another row meanwhile
        setEditing((cur) => cur?.id === e.id ? { ...cur, error: messageFor(err) } : cur);
      } else {
        setEditing(null);
        actionFailed(err);
      }
    } finally {
      renameBusy.current = false;
    }
  }

  /**
   * After adding or removing managers in the dialog: refresh the tree (folder managers), the list
   * (shared marks on files) and the details pane.
   */
  async function afterShareChange() {
    reloadManagers();
    await Promise.all([refreshFolders(), reloadDocs(true)]);
  }
  /**
   * Goes to the folder an inherited manager comes from: opens the folder that holds it, selects it
   * and reopens the managers dialog there.
   */
  function openShareSource(folderId: string) {
    setMgrModal(null);
    const f = folders.find((x) => x.id === folderId);
    const parent = f?.parent_id && folders.some((x) => x.id === f.parent_id) ? f.parent_id : folderId;
    setParams({ folder: parent, select: folderId, share: "1" });
  }

  async function submitPick(preset: string, picks: ProcessPick[], model: string | null) {
    setProcBusy(true);
    const ok = await postBatch("process", processBody(preset, picks, model), picks.map((p) => p.docId), []);
    setProcBusy(false);
    if (!ok) return;
    setPick(null);
    sel.clear();
    reloadDocs(true);
  }
  /*
   * Reload the preset list and the last choice each time the dialog opens. When whole folders were
   * selected, the server returns the expanded list of rows.
   */
  useEffect(() => {
    if (!pick) return;
    let live = true;
    setProcOptions(null);
    loadProcessOptions().then((o) => { if (live) setProcOptions(o); }).catch(() => {});
    if (pick.kind === "docs") {
      setTargets(null);
      api<ProcessResult>("/batch/process", {
        method: "POST",
        body: JSON.stringify({ document_ids: pick.ids, folder_ids: pick.folderIds, dry_run: true }),
      })
        .then((r) => { if (live) setTargets(r.documents); })
        .catch((e) => actionFailed(e));
    }
    return () => { live = false; };
  }, [pick]);
  const pickRows: ProcessRow[] | null = !pick ? null
    : pick.kind === "upload"
      ? uploads.filter((u) => pick.uploadIds.includes(u.id)).map((u) => ({
          key: `u${u.id}`, name: u.name, format: u.format, size: u.size, docId: u.docId ?? null,
          upload: { progress: u.state === "done" ? 1 : u.progress, error: u.state === "error" ? u.msg ?? "failed" : undefined },
        }))
      : targets?.map((t) => ({ key: t.id, name: t.name, format: t.format, size: t.size_bytes, docId: t.id, status: t.status })) ?? null;

  // ── Menus ───────────────────────────────────────────────

  const docById = (id: string) => docs.find((d) => d.id === id);
  const { docActions, folderActions, toolbarActions, takeOutWhy } = driveMenus({
    folders, folder, docs, me,
    act: {
      openDoc: (id) => navigate(`/documents/${id}`),
      openFolder: (id) => goFolder(id),
      process: (ids, folderIds) => setPick({ kind: "docs", ids, folderIds }),
      cancelProcessing, removeFromSearch,
      share: (ids, folderIds) => setMgrModal({ ids, folderIds }),
      leave,
      move: (ids, folderIds) => setPicker({ ids, folderIds }),
      rename: (kind, id, name) => setEditing({ kind, id, draft: name }),
      trash: trashSelection, restore: restoreMany, deleteForever,
    },
  });
  const toolbar = toolbarActions([...checked], [...checkedFolders], inTrash);

  // ── Details pane subject ────────────────────────────────

  const selectedDoc = useMemo(
    () => (checked.size === 1 && checkedFolders.size === 0 ? docById([...checked][0]) ?? null : null),
    [checked, checkedFolders, docs]);
  const infoFolder = useMemo(() => {
    if (checked.size === 0 && checkedFolders.size === 1)
      return folders.find((f) => f.id === [...checkedFolders][0]) ?? folder;
    return folder;
  }, [checked, checkedFolders, folders, folder]);

  const { folderScopes, docManagers, docScopes, reloadManagers } = useDetailsData(selectedDoc, infoFolder);

  const subject: DetailsSubject | null = inTrash
    ? { kind: "trash", items: trashItems }
    : inShared && sel.count === 0
      ? { kind: "shared", count: childFolders.length + docs.length }
    : selectedDoc
      ? { kind: "doc", doc: selectedDoc, status: statusOf(selectedDoc), scopes: docScopes,
          folder: folders.find((f) => f.id === selectedDoc.folder_id),
          onManage: () => { setMgrModal({ ids: [selectedDoc.id], folderIds: [] }); },
          managers: docManagers }
      : sel.count > 1
        ? { kind: "multi", count: sel.count }
        : infoFolder
          ? { kind: "folder", folder: infoFolder, scopes: folderScopes,
              onManage: () => { setMgrModal({ ids: [], folderIds: [infoFolder.id] }); } }
          : null;

  // Sidebar collapses earlier while the details pane is showing. Leaving this screen clears it.
  const detailsVisible = detailsOpen && !!subject;
  useEffect(() => { setDetailsShown(detailsVisible); }, [detailsVisible, setDetailsShown]);
  useEffect(() => () => setDetailsShown(false), [setDetailsShown]);

  const footText = inTrash
    ? trashItems.length === 0 ? "Nothing in trash" : trashCountText(trashItems)
    : listState !== "ready" ? ""
      : rowCount === 0 ? "Nothing here yet"
        : `${from + 1}–${Math.min(from + PAGE_SIZE, rowCount)} of ${rowCount}`;

  // ── Render ──────────────────────────────────────────────

  return (
    <>
      <input ref={uploadRef} type="file" multiple hidden
        onChange={(e) => { if (e.target.files?.length && selected) uploadFiles(e.target.files, selected); e.target.value = ""; }} />

      {/* Dropping files anywhere uploads to the current folder, except during a list drag */}
      <Dropzone.FullScreen active={!dragging && !locked && !!selected}
        onDrop={(files) => { if (selected) uploadFiles(files, selected); }}>
        <div className="drop-overlay-msg">
          <Text fw={600} size="lg">Drop to upload</Text>
          <Text size="sm" c="dimmed">Into “{folder ? folderLabel(folder) : ""}”</Text>
        </div>
      </Dropzone.FullScreen>

      <div className="drive">
        <section className="list-pane">
          <ListHead path={path} title={title} folder={folder}
            selectionCount={sel.count} onClear={sel.clear} toolbar={toolbar}
            newActions={newActions}
            detailsOpen={detailsOpen} onToggleDetails={() => setDetailsOpen(!detailsOpen)} />
          <NoticeBanner />

          {/* Clicking empty space clears the selection, so the details pane shows the folder */}
          <div className="list-scroll"
            onClick={onEmptySpace(() => sel.clear())}>
            {inTrash ? (
              <TrashTable items={trashItems} checked={checked} onRestore={(id) => restoreMany([id])}
                onToggle={(id) => sel.toggle({ kind: "doc", id })}
                onToggleAll={(all) => sel.setChecked(all ? new Set(trashItems.map((t) => t.id)) : new Set())} />
            ) : (
              <Table role="grid" verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
                className="drive-table" data-selecting={sel.count > 0 || undefined}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th style={{ width: 32 }}>
                      {rows.length > 0 && (
                        <Checkbox size="xs" className="row-check" aria-label="Select everything on this page"
                          checked={rows.every(sel.isSelected)}
                          indeterminate={rows.some(sel.isSelected) && !rows.every(sel.isSelected)}
                          onChange={(e) => sel.selectAll(e.currentTarget.checked)} />
                      )}
                    </Table.Th>
                    <SortTh label="Name" k="name" sort={sort} onSort={onSort} />
                    {/* Wide enough that "Not processed" and "Can't process" are not cut off */}
                    <SortTh label="Status" k="status" sort={sort} onSort={onSort} w={136} className="col-status" />
                    <SortTh label="Uploaded" k="uploaded_at" sort={sort} onSort={onSort} w={120} className="col-uploaded" />
                    <Table.Th style={{ width: 84 }} className="col-size">
                      <span className="th-sort" style={{ cursor: "default" }}>Size</span>
                    </Table.Th>
                    <Table.Th style={{ width: 44 }} />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {listState === "ready" && pageFolders.map((f) => {
                    const r: RowRef = { kind: "folder", id: f.id };
                    return (
                      <FolderRow key={f.id} f={f} checked={checkedFolders.has(f.id)}
                        bind={sel.bind(r, `Folder ${f.name}`, () => folderActions(f))}
                        onToggle={() => sel.toggle(r)}
                        actions={folderActions(f)} onMenuOpen={() => sel.focus(r)}
                        edit={editFor(r)}
                        drag={takeOutWhy(f) ? null : dragFrom(r)}
                        onDropItems={(it) => previewMove(f.id, it.ids, it.folderIds)}
                        shared={!inShared && sharedHere(f.managers, me)} />
                    );
                  })}
                  {listState === "ready" && pageDocs.map((d) => {
                    const r: RowRef = { kind: "doc", id: d.id };
                    return (
                      <DocRow key={d.id} d={d} status={statusOf(d)} checked={checked.has(d.id)}
                        bind={sel.bind(r, `Document ${d.name}`, () => docActions(idsFor(d.id)))}
                        onToggle={() => sel.toggle(r)}
                        actions={docActions(idsFor(d.id))} onMenuOpen={() => sel.focus(r)}
                        drag={dragFrom(r)} docHref={`/documents/${d.id}`} edit={editFor(r)}
                        shared={!inShared && d.shared_with.some((u) => u.username !== me)} />
                    );
                  })}
                  {listState !== "ready" || rowCount === 0 ? (
                    <Table.Tr className="state-row">
                      {/* The checkbox cell stays empty, so the dashed box of an empty folder
                          starts at the name column like the row lines do */}
                      <Table.Td />
                      <Table.Td colSpan={5}>
                        {listState === "loading" ? (
                          <ScreenState status="loading" />
                        ) : listState === "error" && listGone ? (
                          <ScreenState status="empty" title="Not found"
                            hint="This folder doesn't exist, or you don't have access to it."
                            action={<Button size="xs" variant="default" mt={6}
                              onClick={() => setParams({})}>Go to My documents</Button>} />
                        ) : listState === "error" ? (
                          <ScreenState status="error" title="Couldn't load this folder" hint={listError}
                            onRetry={() => reloadDocs()} />
                        ) : inShared ? (
                          <ScreenState status="empty" plain
                            icon={<IconUsers size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                            title="Nothing shared with you yet"
                            hint="Files and folders others share with you show up here." />
                        ) : (
                          <ScreenState status="empty"
                            icon={<IconFolder size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                            title="This folder is empty"
                            hint="Drag files anywhere on this page, or use New."
                            // An empty "My documents" means a newcomer: link the docs on
                            // uploading, processing and sharing
                            action={atMyRoot ? (
                              <DocsLink page="folders-and-files/" size="sm">How folders, files and processing work</DocsLink>
                            ) : undefined} />
                        )}
                      </Table.Td>
                    </Table.Tr>
                  ) : null}
                </Table.Tbody>
              </Table>
            )}
          </div>

          <ListFoot text={footText} page={page} pageCount={inTrash ? 1 : pageCount} onPage={setPage} />
        </section>

        {detailsOpen && subject && <DriveDetails subject={subject} onClose={() => setDetailsOpen(false)} />}
      </div>

      <ContextMenu at={ctx} onClose={() => setCtx(null)} />

      <UploadsPanel items={shownUploads} onRetry={retryUpload}
        onDismiss={dismissUploads} />

      <ProcessDialog opened={!!pick} title="Process" rows={pickRows} options={procOptions} busy={procBusy}
        onLater={() => setPick(null)} onProcess={submitPick} />

      <MovePickerDialog picking={picker} folders={folders} currentId={selected}
        onClose={() => setPicker(null)}
        onPick={(id) => { const p = picker!; setPicker(null); previewMove(id, p.ids, p.folderIds); }} />

      <MovePreviewDialog preview={movePreview} me={me} busy={busy}
        onClose={() => setMovePreview(null)} onMove={applyMove} />

      <ShareDialog target={mgrModal} docs={docs} folders={folders} onClose={() => setMgrModal(null)}
        onChanged={afterShareChange} onOpenSource={openShareSource} />

      <ConfirmDialog confirming={confirming} busy={busy} onClose={() => setConfirming(null)} />

      <NewFolderDialog opened={showCreate} parent={folder} onClose={() => setShowCreate(false)}
        onCreated={onFolderCreated} />
    </>
  );
}
