import {
  IconDoorExit, IconDownload, IconFolderSymlink, IconPencil, IconPlayerStop, IconRestore, IconSearchOff, IconTrash,
  IconTrashX, IconUserPlus, IconWand,
} from "@tabler/icons-react";
import type { Action } from "../../components/ActionMenu";
import { isRoot } from "../../components/FolderTree";
import { saveOriginal } from "../../lib/download";
import { isBusy } from "../../lib/status";
import type { Doc, Folder, Manager } from "../../api/types";

/** Whether someone added me to this item directly. Leave is offered only then. */
const directlyMine = (managers: Manager[], me: string | undefined) =>
  managers.some((m) => m.username === me && !m.inherited_from && !m.owner);

/** What a menu item does. The screen supplies these: the menus only decide what is offered. */
export interface DriveActs {
  openDoc: (id: string) => void;
  openFolder: (id: string) => void;
  process: (ids: string[], folderIds: string[]) => void;
  cancelProcessing: (ids: string[], folderIds: string[]) => void;
  removeFromSearch: (ids: string[], folderIds: string[]) => void;
  share: (ids: string[], folderIds: string[]) => void;
  leave: (ids: string[], folderIds: string[], name: string) => void;
  move: (ids: string[], folderIds: string[]) => void;
  rename: (kind: "doc" | "folder", id: string, name: string) => void;
  trash: (ids: string[], folderIds: string[]) => void;
  restore: (ids: string[]) => void;
  deleteForever: (ids: string[]) => void;
}

/**
 * The menus of the documents screen: the row menu of a document, the row menu of a folder, and
 * the toolbar of a selection. They offer the same actions in the same order, and say why when
 * one is not possible here. `folder` is the folder being shown, `docs` its documents.
 */
export function driveMenus({ folders, folder, docs, me, act }: {
  folders: Folder[]; folder: Folder | undefined; docs: Doc[]; me: string | undefined; act: DriveActs;
}) {
  const syncedWhy = folder?.synced ? "This folder is synced — its documents belong to the source" : false;
  const docById = (id: string) => docs.find((d) => d.id === id);
  const fileOnlyWhy = (ids: string[]) =>
    ids.some((id) => { const d = docById(id); return d && !folders.some((f) => f.id === d.folder_id); })
      ? "Shared with you as a file — only its folder's managers can move it or trash it" : false;

  /**
   * The processing group: Process, Cancel processing, Remove from search. If everything selected
   * is processing (Queued included), only Cancel is offered in place of Process; if mixed, both.
   * A folder would have to be expanded to know, so it always gets both. Same rule as Process… and
   * Cancel in the header of the document screen.
   */
  const processActions = (ids: string[], folderIds: string[], size: number, label: string): Action[] => {
    const busy = (id: string) => { const d = docById(id); return !!d && isBusy(d.processing); };
    const some = folderIds.length > 0 || ids.some(busy);
    const all = folderIds.length === 0 && ids.length > 0 && ids.every(busy);
    const process: Action = { key: "process", label, icon: <IconWand size={size} stroke={1.7} />,
      run: () => act.process(ids, folderIds) };
    const cancel: Action = { key: "cancel", label: "Cancel processing", icon: <IconPlayerStop size={size} stroke={1.7} />,
      run: () => act.cancelProcessing(ids, folderIds) };
    return [
      ...(all ? [cancel] : some ? [process, cancel] : [process]),
      { key: "unsearch", label: "Remove from search…", icon: <IconSearchOff size={size} stroke={1.7} />,
        run: () => act.removeFromSearch(ids, folderIds) },
    ];
  };

  // Someone who was given only the file cannot rename it either: a "name already exists"
  // rejection would reveal other files in a folder they cannot see.
  const renameWhy = (fileOnly: string | false): string | false =>
    fileOnly ? "Shared with you as a file — only its folder's managers can rename it" : syncedWhy;

  const docActions = (ids: string[]): Action[] => {
    const one = ids.length === 1 ? docById(ids[0]) : undefined;
    // Shared as a file only (the folder is not visible): move and trash are for the folder's
    // managers
    const fileOnly = fileOnlyWhy(ids);
    // Group order: view and process / people / organize / trash. Trash is risky, so it sits last.
    return [
      ...(one ? [
        { key: "open", label: "Open", run: () => act.openDoc(one.id) },
        { key: "download", label: "Download", icon: <IconDownload size={15} stroke={1.7} />,
          run: () => saveOriginal(one) },
      ] : []),
      ...processActions(ids, [], 15, "Process…"),
      { key: "manager", label: "Add manager…", divide: true, icon: <IconUserPlus size={15} stroke={1.7} />,
        run: () => act.share(ids, []) },
      // A file shared on its own: I can leave if I was added to it directly
      ...(one && fileOnly && me && one.shared_with.some((u) => u.username === me)
        ? [{ key: "leave", label: "Leave…", icon: <IconDoorExit size={15} stroke={1.7} />,
            run: () => act.leave([one.id], [], one.name) }] : []),
      { key: "move", label: "Move to…", divide: true, icon: <IconFolderSymlink size={15} stroke={1.7} />,
        disabled: fileOnly || syncedWhy, run: () => act.move(ids, []) },
      ...(one ? [
        { key: "rename", label: "Rename", icon: <IconPencil size={15} stroke={1.7} />,
          disabled: renameWhy(fileOnly),
          run: () => act.rename("doc", one.id, one.name) },
      ] : []),
      { key: "trash", label: "Move to trash", danger: true, divide: true, icon: <IconTrash size={15} stroke={1.7} />,
        disabled: fileOnly || syncedWhy, run: () => act.trash(ids, []) },
    ];
  };

  // Why changes to a folder's structure (rename, move, trash) are blocked: root and synced folders
  const structuralWhy = (f: Folder) => isRoot(f)
    ? "“My documents” is your one root — it can't be renamed, moved, or deleted"
    : f.synced ? "This folder is synced — its structure belongs to the source" : false;

  // Taking it out of where it is (move, trash): not possible for the top of a folder shared with
  // me, because its parent is not visible.
  const takeOutWhy = (f: Folder) => structuralWhy(f)
    || (f.parent_id && !folders.some((x) => x.id === f.parent_id)
      ? "Shared with you — only managers of the folder it's in can move it or trash it" : false);

  const folderActions = (f: Folder): Action[] => {
    const why = structuralWhy(f);
    const outWhy = takeOutWhy(f);
    // Same order as the document menu
    return [
      { key: "open", label: "Open", run: () => act.openFolder(f.id) },
      ...processActions([], [f.id], 15, "Process everything…"),
      { key: "manager", label: "Add manager…", divide: true, icon: <IconUserPlus size={15} stroke={1.7} />,
        run: () => act.share([], [f.id]) },
      // Only at the top of a shared folder: below it access is inherited, so there is nothing
      // to leave
      ...(outWhy && !why && directlyMine(f.managers, me)
        ? [{ key: "leave", label: "Leave…", icon: <IconDoorExit size={15} stroke={1.7} />,
            run: () => act.leave([], [f.id], f.name) }] : []),
      { key: "move", label: "Move to…", divide: true, icon: <IconFolderSymlink size={15} stroke={1.7} />,
        disabled: outWhy, run: () => act.move([], [f.id]) },
      { key: "rename", label: "Rename", icon: <IconPencil size={15} stroke={1.7} />,
        disabled: why, run: () => act.rename("folder", f.id, f.name) },
      { key: "trash", label: "Move to trash", danger: true, divide: true, icon: <IconTrash size={15} stroke={1.7} />,
        disabled: outWhy, run: () => act.trash([], [f.id]) },
    ];
  };

  /** The selection toolbar. Folders move and go to trash whole. Only root and synced folders block. */
  const toolbarActions = (checkedArr: string[], folderArr: string[], inTrash: boolean): Action[] => {
    const pickedWhy = folderArr.map((id) => folders.find((f) => f.id === id))
      .map((f) => (f ? takeOutWhy(f) : false)).find(Boolean) || fileOnlyWhy(checkedArr);
    const actions: Action[] = inTrash ? [
      { key: "restore", label: "Restore", icon: <IconRestore size={20} stroke={1.6} />,
        run: () => act.restore(checkedArr) },
      { key: "forever", label: "Delete forever", danger: true, divide: true, icon: <IconTrashX size={20} stroke={1.6} />,
        run: () => act.deleteForever(checkedArr) },
    ] : [
      // Same order as the menus, with a vertical line where the menu has a divider
      ...processActions(checkedArr, folderArr, 20, "Process"),
      { key: "manager", label: "Add manager", divide: true, icon: <IconUserPlus size={20} stroke={1.6} />,
        run: () => act.share(checkedArr, folderArr) },
      { key: "move", label: "Move to", divide: true, icon: <IconFolderSymlink size={20} stroke={1.6} />,
        disabled: pickedWhy || syncedWhy, run: () => act.move(checkedArr, folderArr) },
      { key: "trash", label: "Move to trash", danger: true, divide: true, icon: <IconTrash size={20} stroke={1.6} />,
        disabled: pickedWhy || syncedWhy, run: () => act.trash(checkedArr, folderArr) },
    ];
    return actions;
  };

  return { docActions, folderActions, toolbarActions, takeOutWhy };
}
