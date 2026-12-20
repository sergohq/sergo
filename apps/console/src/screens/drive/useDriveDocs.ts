import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../api/client";
import { messageFor } from "../../lib/messages";
import type { LoadState } from "../../components/ScreenState";
import type { Doc, List, TrashItem } from "../../api/types";
import { driveStatus, needsPolling } from "../../lib/status";

export const POLL_MS = 2000;

/**
 * List data for Drive: the documents of the current place (a folder, or Shared with me) and
 * the trash.
 *
 * Reloaded when the place changes, every 2 seconds while some status is about to change
 * (processing, index catching up), and when the window comes back. Coming back also shows
 * what other people uploaded to or deleted from the same folder. A late answer to an earlier
 * request (when hopping between folders quickly) is dropped by sequence number.
 */
export function useDriveDocs({ folderId, inShared, inTrash }: {
  folderId: string | null; inShared: boolean; inTrash: boolean;
}) {
  const [docs, setDocs] = useState<Doc[]>([]);
  const [listState, setListState] = useState<LoadState>("loading");
  const [listError, setListError] = useState<string | null>(null);
  // A folder that is gone or not visible (404). Retrying gives the same, so it is drawn as
  // Not found, not as an error.
  const [listGone, setListGone] = useState(false);
  const [trashItems, setTrashItems] = useState<TrashItem[]>([]);
  const seq = useRef(0);

  /** silent is a background refresh (polling, after an upload): it does not blank the list. */
  async function reloadDocs(silent = false) {
    if (!folderId && !inShared) return;
    const mine = ++seq.current;
    if (!silent) { setListState("loading"); setListError(null); setListGone(false); }
    try {
      // Files in Shared with me: shared as a file only, so they do not show through a folder
      const next = await api<List<Doc>>(
        inShared ? "/documents?shared_with_me=true" : `/documents?folder_id=${folderId}`);
      if (mine !== seq.current) return;
      setDocs(next.items);
      setListState("ready");
    } catch (e) {
      if (mine !== seq.current) return;
      setListError(messageFor(e));
      setListGone(e instanceof ApiError && e.status === 404);
      setListState("error");
    }
  }
  const reloadTrash = () => api<List<TrashItem>>("/trash").then((r) => setTrashItems(r.items)).catch(() => {});

  // Trash reloads on every visit, so deletions from other screens and other people show
  useEffect(() => { reloadTrash(); }, [inTrash]);

  useEffect(() => {
    setDocs([]);
    reloadDocs();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [folderId, inTrash, inShared]);

  useEffect(() => {
    if (!docs.some((d) => needsPolling(driveStatus(d)))) return;
    const t = setTimeout(() => reloadDocs(true), POLL_MS);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docs]);

  useEffect(() => {
    const onBack = () => {
      if (document.visibilityState !== "visible") return;
      reloadDocs(true);
      if (inTrash) reloadTrash();
    };
    // visibilitychange when coming back from another tab, focus when from another window
    document.addEventListener("visibilitychange", onBack);
    window.addEventListener("focus", onBack);
    return () => {
      document.removeEventListener("visibilitychange", onBack);
      window.removeEventListener("focus", onBack);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [folderId, inTrash, inShared]);

  return { docs, listState, listError, listGone, reloadDocs, trashItems, reloadTrash };
}
