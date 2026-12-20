import { useState } from "react";
import { api, ApiError } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { toast } from "../../lib/toast";
import { folderLabel } from "../../components/FolderTree";
import type { Folder } from "../../api/types";
import type { Confirm, MovePreview } from "./DriveDialogs";
import type { useRowSelection } from "./useRowSelection";
import { CANCEL_NOTE, countText } from "./words";

/**
 * What the documents screen does to a selection: move (with its preview), trash, remove from
 * search, cancel processing, leave, restore, delete forever. The ones that need a yes first set
 * `confirming`, which the screen shows as a dialog. Each one clears the selection and reloads
 * what it changed.
 */
export function useDriveActions({ folders, me, sel, reloadDocs, reloadTrash, refreshFolders }: {
  folders: Folder[];
  me: string | undefined;
  sel: Pick<ReturnType<typeof useRowSelection>, "clear" | "setChecked">;
  reloadDocs: (silent?: boolean) => Promise<unknown>;
  reloadTrash: () => Promise<unknown>;
  refreshFolders: () => Promise<unknown>;
}) {
  const [busy, setBusy] = useState(false);
  const [movePreview, setMovePreview] = useState<MovePreview | null>(null);
  const [confirming, setConfirming] = useState<Confirm | null>(null);

  /**
   * Handles a failed action. A 404 means the item is gone or access was lost meanwhile (unshared,
   * trashed), so reload the list and the tree. If the whole folder is lost, the list turns into
   * Not found. A stale list would make the next action fail the same way.
   */
  function actionFailed(err: unknown) {
    toast(messageFor(err));
    if (err instanceof ApiError && err.status === 404) {
      sel.clear(); // so the selection and details pane stop showing what is gone
      void Promise.all([reloadDocs(), refreshFolders()]);
    }
  }

  /** One /batch/{action} call. Returns only success; the caller refreshes the screen. */
  async function postBatch(action: string, body: Record<string, unknown>, ids: string[], folderIds: string[])
    : Promise<boolean> {
    setBusy(true);
    try {
      await api(`/batch/${action}`, {
        method: "POST", body: JSON.stringify({ document_ids: ids, folder_ids: folderIds, ...body }),
      });
      return true;
    } catch (e) {
      actionFailed(e);
      return false;
    } finally {
      setBusy(false);
    }
  }
  async function batchOp(action: string, body: Record<string, unknown>, ids: string[], folderIds: string[] = []) {
    if (!(await postBatch(action, body, ids, folderIds))) return;
    sel.clear();
    // Folders affect both the tree and the list (move, trash, the held mark)
    await Promise.all([reloadDocs(true), reloadTrash(), folderIds.length ? refreshFolders() : null]);
  }

  // A moved item takes on the permissions of the target, so preview first and then confirm. A
  // folder moves whole, with everything inside it.
  async function previewMove(target: string, ids: string[], folderIds: string[]) {
    // A folder dropped on itself is only where the drag ended: ignore it silently
    folderIds = folderIds.filter((id) => id !== target);
    if (!ids.length && !folderIds.length) return;
    const res = await api<Omit<MovePreview, "target" | "targetId" | "ids" | "folderIds">>("/batch/move", {
      method: "POST",
      body: JSON.stringify({ document_ids: ids, folder_ids: folderIds, target_folder_id: target, dry_run: true }),
    }).catch((e) => { actionFailed(e); return null; });
    const tf = folders.find((f) => f.id === target);
    if (res) setMovePreview({ ...res, target: tf ? folderLabel(tf) : target, targetId: target, ids, folderIds });
  }
  async function applyMove() {
    if (!movePreview) return;
    await batchOp("move", { target_folder_id: movePreview.targetId }, movePreview.ids, movePreview.folderIds);
    setMovePreview(null);
  }

  function trashSelection(ids: string[], folderIds: string[]) {
    setConfirming({
      title: "Move to trash",
      body: `${countText(ids.length, folderIds.length)} will leave search results right away`
        + (folderIds.length ? " — a folder takes everything inside it" : "")
        + ". You can restore from Trash.",
      action: "Move to trash",
      run: () => batchOp("trash", {}, ids, folderIds),
    });
  }

  /**
   * Remove from search: stops running processing and deletes the chunks. For a folder it applies
   * once, to every document in it now.
   */
  function removeFromSearch(ids: string[], folderIds: string[]) {
    setConfirming({
      title: "Remove from search",
      body: `${countText(ids.length, folderIds.length)} will leave search results, and the processed text is deleted`
        + (folderIds.length ? " for everything inside the folders" : "")
        + ". The files stay. To bring them back, process them again.",
      action: "Remove from search",
      run: () => batchOp("remove-from-search", {}, ids, folderIds),
    });
  }

  /** Leave a shared item: the same as "Remove yourself" in the managers dialog, from the menu. */
  function leave(ids: string[], folderIds: string[], name: string) {
    setConfirming({
      title: `Leave “${name}”`,
      body: "You'll lose access right away, unless someone adds you again.",
      action: "Leave",
      run: async () => {
        if (!(await postBatch("unshare", { username: me }, ids, folderIds))) return;
        toast("You left.", "ok");
        sel.clear();
        await Promise.all([refreshFolders(), reloadDocs(true)]);
      },
    });
  }

  /** Restores one by one. A failure does not stop the rest; only the failed ones stay selected. */
  async function restoreMany(ids: string[]) {
    const failed: string[] = [];
    let lastError: unknown = null;
    for (const id of ids) {
      try { await api(`/trash/${id}/restore`, { method: "POST" }); }
      catch (e) { failed.push(id); lastError = e; }
    }
    sel.setChecked(new Set(failed));
    if (ids.length - failed.length > 0) {
      const n = ids.length - failed.length;
      toast(`Restored ${n} ${n === 1 ? "item" : "items"}.`, "ok");
    }
    if (lastError) actionFailed(lastError);
    // Restoring a folder changes the tree too. Reloading is cheap, so always do it.
    await Promise.all([reloadDocs(true), reloadTrash(), refreshFolders()]);
  }

  /**
   * Deletes permanently right away. It cannot be undone, so ask first. Trash counts toward the
   * storage total, so this is how to free space.
   */
  function deleteForever(ids: string[]) {
    setConfirming({
      title: "Delete forever",
      body: `${ids.length === 1 ? "This item" : `These ${ids.length} items`} will be deleted for good, `
        + "with the processed text — and for a folder, everything inside it. This can't be undone.",
      action: "Delete forever",
      run: async () => {
        const failed: string[] = [];
        let lastError: unknown = null;
        for (const id of ids) {
          try { await api(`/trash/${id}`, { method: "DELETE" }); }
          catch (e) { failed.push(id); lastError = e; }
        }
        sel.setChecked(new Set(failed));
        const n = ids.length - failed.length;
        if (n > 0) toast(`Deleted ${n} ${n === 1 ? "item" : "items"} forever.`, "ok");
        if (lastError) actionFailed(lastError);
        await reloadTrash();
      },
    });
  }

  function cancelProcessing(ids: string[], folderIds: string[]) {
    setConfirming({
      title: "Cancel processing", body: CANCEL_NOTE, action: "Cancel processing", dismiss: "Keep going",
      run: () => batchOp("cancel-processing", {}, ids, folderIds),
    });
  }

  return {
    busy, confirming, setConfirming, movePreview, setMovePreview, actionFailed, postBatch, previewMove, applyMove,
    trashSelection, removeFromSearch, cancelProcessing, leave, restoreMany, deleteForever,
  };
}
