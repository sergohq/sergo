import { useEffect, useRef, useState } from "react";
import { api, ApiError, upload } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { extOf } from "../../lib/format";
import type { Doc, PublicSettings } from "../../api/types";
import type { UploadItem } from "./DriveDialogs";

/**
 * The uploads of the documents screen: the rows of the upload panel, and sending the files.
 *
 * `dialog` is what the process dialog is open on. It opens on the files as soon as they are
 * picked (`onPicked`) and they upload behind it, so the panel must not drop a row the dialog
 * still shows. `onUploaded` runs when a round of uploads is over, to refresh the list.
 */
export function useUploads({ dialog, onPicked, onUploaded }: {
  dialog: { kind: string; uploadIds?: number[] } | null;
  onPicked: (uploadIds: number[]) => void;
  onUploaded: () => void;
}) {
  const [uploads, setUploads] = useState<UploadItem[]>([]);
  const upSeq = useRef(0);

  // The upload panel collapses once everything is done; failures stay until closed. Collapsed
  // rows are only hidden: they are dropped once the process dialog no longer shows them.
  const shownUploads = uploads.filter((u) => !u.hidden);
  useEffect(() => {
    if (!shownUploads.length || shownUploads.some((u) => u.state === "uploading")) return;
    const t = setTimeout(() => setUploads((u) => u.map((x) => (x.state === "error" ? x : { ...x, hidden: true }))), 4000);
    return () => clearTimeout(t);
  }, [uploads]);
  useEffect(() => {
    const keep = new Set(dialog?.kind === "upload" ? dialog.uploadIds : []);
    setUploads((u) => (u.some((x) => x.hidden && !keep.has(x.id)) ? u.filter((x) => !x.hidden || keep.has(x.id)) : u));
  }, [dialog]);

  /**
   * Opens the process dialog as soon as files are picked and uploads behind it. Closing the dialog
   * does not stop the uploads, and nothing is processed.
   */
  async function uploadFiles(files: FileList | File[], folderId: string) {
    const list = Array.from(files);
    const items: UploadItem[] = list.map((f) => ({
      id: ++upSeq.current, name: f.name, size: f.size, format: extOf(f.name) || null, progress: 0,
      state: "uploading", file: f, folderId,
    }));
    if (!items.length) return;
    // Files over the size limit are not sent and get the reason on their row, so nobody waits for
    // a whole upload only to get a 413. The server checks again.
    const maxMb = await api<PublicSettings>("/settings").then((s) => s.max_file_mb).catch(() => null);
    const tooBig = (f: File) => maxMb !== null && f.size > maxMb * 1024 ** 2;
    for (const it of items) {
      if (tooBig(it.file!)) {
        Object.assign(it, { state: "error", msg: `Over the ${maxMb} MB limit for one file.` });
      }
    }
    setUploads((u) => [...u, ...items]);
    onPicked(items.map((i) => i.id));
    for (const it of items) if (it.state === "uploading") await uploadOne(it.id, it.file!, folderId);
    onUploaded();
  }

  const patchUpload = (id: number, p: Partial<UploadItem>) =>
    setUploads((u) => u.map((x) => (x.id === id ? { ...x, ...p } : x)));

  async function uploadOne(id: number, f: File, folderId: string) {
    const fd = new FormData();
    fd.append("file", f);
    fd.append("folder_id", folderId);
    for (;;) {
      try {
        const doc = await upload<Doc>("/documents", fd, (fr) => patchUpload(id, { progress: fr }));
        // On a name clash the server stores it as "name (1)". Show the new name and the reason so
        // it does not read as an overwrite.
        const renamed = doc.name === f.name ? {}
          : { name: doc.name, msg: `Renamed — “${f.name}” is already here` };
        patchUpload(id, { state: "done", progress: 1, docId: doc.id, ...renamed });
      } catch (e) {
        // Rate limit: uploading many files at once hits it. Wait as long as the server says and
        // continue, instead of marking the file failed.
        if (e instanceof ApiError && e.status === 429 && e.retryAfter) {
          patchUpload(id, { progress: 0, msg: `Waiting ${e.retryAfter} s — too many uploads at once` });
          await new Promise((r) => setTimeout(r, e.retryAfter! * 1000));
          patchUpload(id, { msg: undefined });
          continue;
        }
        patchUpload(id, { state: "error", msg: messageFor(e) });
      }
      return;
    }
  }

  /** Retries one failed upload: same file, same folder. No processing (pick it in the list). */
  async function retryUpload(id: number) {
    const it = uploads.find((u) => u.id === id);
    if (!it?.file || !it.folderId) return;
    patchUpload(id, { state: "uploading", progress: 0, msg: undefined, hidden: false });
    await uploadOne(id, it.file, it.folderId);
    onUploaded();
  }

  const dismissUploads = () => setUploads((u) => u.map((x) => ({ ...x, hidden: true })));

  return { uploads, shownUploads, uploadFiles, retryUpload, dismissUploads };
}
