import { useEffect, useState } from "react";
import { ActionIcon, Alert, Button, Group, Loader, Modal, Text, TextInput } from "@mantine/core";
import { IconAlertCircle, IconAlertTriangle } from "@tabler/icons-react";
import { api } from "../../api/client";
import { isNameError, messageFor } from "../../lib/messages";
import { FolderTree, folderLabel, subtreeIds } from "../../components/FolderTree";
import { PrincipalMultiPick } from "../../components/PrincipalPicker";
import type { Doc, Folder, MoveResult, Person, PersonRef } from "../../api/types";
import { countText } from "./words";

/** Move preview: the server's MoveResult (dry_run) plus what is being moved. */
export interface MovePreview extends MoveResult {
  target: string;
  targetId: string;
  ids: string[];
  folderIds: string[];
}

/** Irreversible actions get a real dialog: the native confirm() does not look like this app. */
export interface Confirm {
  title: string; body: string; action: string; run: () => void | Promise<void>;
  /** The dismiss button, Cancel by default. Changed when the action itself is "Cancel …". */
  dismiss?: string;
}

/** New folder: name and people to manage it with. A name clash shows under the field, other
 *  failures at the bottom of the dialog. */
export function NewFolderDialog({ opened, parent, onClose, onCreated }: {
  opened: boolean;
  parent: Folder | undefined;
  onClose: () => void;
  onCreated: (f: Folder) => void;
}) {
  const [name, setName] = useState("");
  const [managers, setManagers] = useState<Person[]>([]);
  const [nameError, setNameError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!opened) return;
    setName(""); setManagers([]); setNameError(null); setError(null);
  }, [opened]);

  async function create() {
    if (!parent || !name.trim() || busy) return;
    setBusy(true); setNameError(null); setError(null);
    try {
      const f = await api<Folder>("/folders", {
        method: "POST",
        body: JSON.stringify({ name, parent_id: parent.id, managers: managers.map((p) => p.username) }),
      });
      onCreated(f);
    } catch (e) {
      if (isNameError(e)) setNameError(messageFor(e)); else setError(messageFor(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal opened={opened} onClose={onClose} title="New folder">
      <Text size="sm" c="dimmed" mb="md">Created inside “{parent ? folderLabel(parent) : ""}”.</Text>
      {/* The Modal focus trap looks at data-autofocus, not autoFocus */}
      <TextInput label="Name" placeholder="e.g. HR policies" value={name} error={nameError} data-autofocus mb="sm"
        onChange={(e) => { setName(e.currentTarget.value); setNameError(null); }}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) create(); }} />
      <div style={{ marginBottom: 12 }}>
        <PrincipalMultiPick label="Managers" description="You're always a manager of what you create."
          value={managers} onChange={setManagers} />
      </div>
      {error && (
        <Alert color="red" variant="light" radius="md" icon={<IconAlertCircle size={16} />} mb="md">{error}</Alert>
      )}
      <Group justify="flex-end">
        <Button variant="default" onClick={onClose}>Cancel</Button>
        <Button disabled={busy || !name.trim()} onClick={create}>Create</Button>
      </Group>
    </Modal>
  );
}

/**
 * Renames a document, from the ⋮ of the document screen. The list renames inside the row
 * (NameEditor in DriveList). Only the part before the extension is selected, and if the
 * extension is deleted the server puts the original one back.
 */
export function RenameDocDialog({ doc, onClose, onRenamed }: {
  doc: Doc | null;
  onClose: () => void;
  onRenamed: (d: Doc) => void;
}) {
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (doc) { setName(doc.name); setError(null); } }, [doc]);

  async function save() {
    if (!doc || busy) return;
    if (!name.trim() || name.trim() === doc.name) { onClose(); return; }
    setBusy(true); setError(null);
    try {
      onRenamed(await api<Doc>(`/documents/${doc.id}`, { method: "PATCH", body: JSON.stringify({ name }) }));
    } catch (e) {
      setError(messageFor(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal opened={!!doc} onClose={onClose} title="Rename" size="sm">
      <TextInput label="Name" value={name} error={error} data-autofocus mb="md" spellCheck={false}
        onFocus={(e) => {
          const dot = e.currentTarget.value.lastIndexOf(".");
          e.currentTarget.setSelectionRange(0, dot > 0 ? dot : e.currentTarget.value.length);
        }}
        onChange={(e) => { setName(e.currentTarget.value); setError(null); }}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) save(); }} />
      <Group justify="flex-end">
        <Button variant="default" onClick={onClose}>Cancel</Button>
        <Button disabled={busy || !name.trim()} onClick={save}>Rename</Button>
      </Group>
    </Modal>
  );
}

/** Picks where to move to. Not the current place, nor the moved folder itself or below it. */
export function MovePickerDialog({ picking, folders, currentId, onClose, onPick }: {
  picking: { ids: string[]; folderIds: string[] } | null;
  folders: Folder[];
  currentId: string | null;
  onClose: () => void;
  onPick: (targetId: string) => void;
}) {
  return (
    <Modal opened={!!picking} onClose={onClose}
      title={picking ? `Move ${countText(picking.ids.length, picking.folderIds.length)}` : ""}>
      <Text size="sm" c="dimmed" mb="sm">
        What you move takes on the permissions of wherever it lands — a folder brings everything
        inside it. Pick a folder and you'll see what changes.
      </Text>
      {picking && (
        <FolderTree folders={folders} selected={null}
          disabledIds={new Set([...(currentId && !picking.folderIds.length ? [currentId] : []),
            ...subtreeIds(folders, picking.folderIds)])}
          onSelect={onPick} />
      )}
    </Modal>
  );
}

/** Move confirmation: who loses and who gains access, and a warning that taking things out of
 *  someone else's space transfers ownership. */
export function MovePreviewDialog({ preview, me, busy, onClose, onMove }: {
  preview: MovePreview | null;
  me: string | undefined;
  busy: boolean;
  onClose: () => void;
  onMove: () => void;
}) {
  // People by display name, "you" for me
  const who = (people: (PersonRef | null)[]) => people.filter((p): p is PersonRef => !!p)
    .map((p) => (p.username === me ? "you" : p.name || p.username)).join(", ");
  const from = preview?.owners_from ?? [];
  return (
    <Modal opened={!!preview} onClose={onClose}
      title={preview ? `Move ${countText(preview.ids.length, preview.folderIds.length)} to “${preview.target}”` : ""}>
      {preview && (
        <>
          {/* Taking things out of someone else's space transfers ownership. Unlike trash, the
              original owner cannot undo it. */}
          {from.length > 0 && (
            <Alert variant="light" color="red" radius="md" icon={<IconAlertTriangle size={16} />} mb="sm"
              title="Ownership changes">
              <Text size="sm">
                {who(from)} {from.length > 1 || from[0].username === me ? "own" : "owns"} this now. After the move it
                belongs to {who([preview.owner_to])}
                {from.some((o) => preview.loses_access.some((l) => l.username === o.username))
                  ? ", and they can't see it or move it back." : "."}
              </Text>
            </Alert>
          )}
          <Alert variant="light" color="orange" radius="md" icon={<IconAlertCircle size={16} />} mb="md">
            <Text size="sm"><b>Loses access:</b> {who(preview.loses_access) || "no one"}</Text>
            <Text size="sm"><b>Gains access:</b> {who(preview.gains_access) || "no one"}</Text>
          </Alert>
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button disabled={busy} onClick={onMove}>Move</Button>
          </Group>
        </>
      )}
    </Modal>
  );
}

export function ConfirmDialog({ confirming, busy, onClose }: {
  confirming: Confirm | null; busy: boolean; onClose: () => void;
}) {
  return (
    <Modal opened={!!confirming} onClose={onClose} title={confirming?.title} size="sm">
      {confirming && (
        <>
          <Text size="sm" c="dimmed" mb="lg">{confirming.body}</Text>
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>{confirming.dismiss ?? "Cancel"}</Button>
            <Button color="red" disabled={busy}
              onClick={async () => { const c = confirming; onClose(); await c.run(); }}>
              {confirming.action}
            </Button>
          </Group>
        </>
      )}
    </Modal>
  );
}

/** One file being uploaded. Rows of the process dialog read it too, so when done it is
 *  hidden, not removed. */
export interface UploadItem {
  id: number; name: string; size: number; format: string | null; progress: number;
  state: "uploading" | "done" | "error"; msg?: string; docId?: string;
  hidden?: boolean;
  /** For retrying after a failure: the picked file and the folder it was going to. */
  file?: File; folderId?: string;
}

/** The upload panel at the bottom right. Collapses when all are done; failures stay until
 *  closed. */
export function UploadsPanel({ items, onDismiss, onRetry }: {
  items: UploadItem[]; onDismiss: () => void; onRetry?: (id: number) => void;
}) {
  if (!items.length) return null;
  const finished = items.filter((u) => u.state !== "uploading").length;
  const failed = items.filter((u) => u.state === "error").length;
  // Failures first, so one among dozens is not buried below
  const shown = [...items].sort((a, b) => Number(b.state === "error") - Number(a.state === "error"));
  return (
    <div className="uploads-panel">
      <div className="uploads-head">
        <Text size="sm" fw={600}>
          {finished < items.length ? `Uploading ${finished}/${items.length}` : `Uploaded ${items.length - failed}`}
          {failed > 0 && <Text span size="sm" c="red" fw={600}> · {failed} failed</Text>}
        </Text>
        <ActionIcon variant="subtle" color="gray" size="md" aria-label="Dismiss" onClick={onDismiss}>✕</ActionIcon>
      </div>
      <div className="uploads-list">
        {shown.map((u) => (
          <div key={u.id} className="upload-row">
            <span className={`upload-state ${u.state}`}>
              {u.state === "uploading" ? <Loader size={12} /> : u.state === "done" ? "✓" : "✕"}
            </span>
            <span className="upload-text">
              <span className="upload-name">{u.name}</span>
              {u.msg && <Text size="xs" c="dimmed" truncate>{u.msg}</Text>}
            </span>
            {u.state === "error" && u.file && onRetry && (
              <Button size="compact-xs" variant="default" radius="xl" ml="auto" onClick={() => onRetry(u.id)}>
                Retry
              </Button>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
