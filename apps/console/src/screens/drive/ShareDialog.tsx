import { useEffect, useState } from "react";
import {
  ActionIcon, Alert, Anchor, Avatar, Button, Group, Modal, Popover, ScrollArea, Stack, Text, Tooltip,
} from "@mantine/core";
import { IconAlertTriangle, IconX } from "@tabler/icons-react";
import { api, session } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { toast } from "../../lib/toast";
import { folderLabel } from "../../components/FolderTree";
import { initials, principalName } from "../../components/Principal";
import { PrincipalSearch } from "../../components/PrincipalPicker";
import type { Doc, Folder, List, Manager, Person } from "../../api/types";

export interface ShareTarget { ids: string[]; folderIds: string[] }

/**
 * The managers dialog. Like the share dialog of Google Drive, one dialog adds managers, shows
 * who manages now and removes them. Edit managers in the details pane, Add manager in the menu
 * and the toolbar all open it.
 *
 * With one item selected, its manager list shows too. With several, only adding: each item has
 * different managers, and one merged list would blur what is being removed.
 *
 * Order and marks are the same as in the details pane: owner → direct → inherited, with the
 * column on the right saying how each one is a manager. Only directly assigned people can be
 * removed, never the owner. I can remove myself too (leaving a shared item). Removing anyone,
 * me included, asks first. A manager inherited from a folder above gets a link to that folder
 * (onOpenSource): removing them here would silently change everything else in that folder.
 */
export function ShareDialog({ target, docs, folders, onClose, onChanged, onOpenSource }: {
  target: ShareTarget | null;
  docs: Doc[];
  folders: Folder[];
  onClose: () => void;
  /** After adding or removing: the caller reloads the list and the tree. */
  onChanged: () => Promise<void> | void;
  /** Opens the source folder of an inherited manager, with this dialog for that folder. */
  onOpenSource: (folderId: string) => void;
}) {
  const me = session().user?.username;
  const single = target && target.ids.length + target.folderIds.length === 1 ? target : null;
  const folder = single?.folderIds.length ? folders.find((f) => f.id === single.folderIds[0]) : undefined;
  const doc = single?.ids.length ? docs.find((d) => d.id === single.ids[0]) : undefined;
  const [docManagers, setDocManagers] = useState<Manager[] | null>(null);
  const [busy, setBusy] = useState(false);
  // People added in this dialog while several items are selected. Each item has different
  // managers, so only these are shown, not a list.
  const [added, setAdded] = useState<Person[]>([]);
  useEffect(() => { setAdded([]); }, [target]);

  async function loadDocManagers(id: string) {
    try { setDocManagers((await api<List<Manager>>(`/documents/${id}/managers`)).items); }
    catch { setDocManagers([]); }
  }
  useEffect(() => {
    setDocManagers(null);
    if (single?.ids.length) loadDocManagers(single.ids[0]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [single?.ids[0]]);

  // Folder managers come with the folder list (onChanged reloads it). Documents are fetched.
  const managers: Manager[] | null = folder ? folder.managers : doc || single?.ids.length ? docManagers : null;

  /** Returns whether it succeeded, so that with several items the added person can be listed. */
  async function run(action: "share" | "unshare", username: string): Promise<boolean> {
    if (!target) return false;
    setBusy(true);
    try {
      await api(`/batch/${action}`, {
        method: "POST",
        body: JSON.stringify({ username, document_ids: target.ids, folder_ids: target.folderIds }),
      });
      toast(action === "share" ? "Manager added." : username === me ? "You left." : "Manager removed.", "ok");
      await onChanged();
      // After removing myself the item may no longer be visible: close without reloading the list
      if (action === "unshare" && username === me) onClose();
      else if (single?.ids.length) await loadDocManagers(single.ids[0]);
      return true;
    } catch (e) {
      toast(messageFor(e));
      return false;
    } finally {
      setBusy(false);
    }
  }

  const name = folder ? folderLabel(folder) : doc?.name;
  const n = target ? target.ids.length + target.folderIds.length : 0;
  const title = single ? `Who can manage “${name ?? ""}”` : `Add a manager to ${n} items`;
  // Adding grants management, not viewing: the new manager can share further and remove
  // others. So this is a warning, not a hint. It is about the person being added, not everyone
  // in the list: the owner and inherited managers see more than this file.
  const powers = "including sharing it and removing others";
  const scopeNote = single
    ? folder
      ? `People you add can manage this folder and everything in it — ${powers}.`
      : `People you add can manage this file — ${powers}. They won't see its folder.`
    : `People you add can manage each item — ${powers}. A folder includes everything in it.`;

  return (
    <Modal opened={!!target} onClose={onClose} title={title} size="md">
      <Stack gap="md">
        <PrincipalSearch ariaLabel="Add a manager" size="sm" placeholder="Add people by name or username"
          // Everyone in the list already manages it. Adding an inherited manager to a file does
          // nothing on the server, and adding one to a folder only creates a pointless direct row.
          taken={[...(managers ?? []).map((m) => m.username), ...added.map((h) => h.username)]}
          takenNote="Already manages this"
          onPick={async (h) => { if (await run("share", h.username) && !single) setAdded((a) => [...a, h]); }} />
        <Alert color="orange" variant="light" radius="md" py={8} px="sm"
          icon={<IconAlertTriangle size={16} stroke={1.8} />}>
          <Text size="xs">{scopeNote}</Text>
        </Alert>

        {!single && added.length > 0 && (
          <div>
            <Text size="sm" fw={600} mb={8}>Added to all {n} items</Text>
            <Stack gap={10}>
              {added.map((h) => (
                <Group key={h.username} gap={10} wrap="nowrap">
                  <Avatar size={32} radius="xl" color="gray">
                    <Text size="xs" fw={600}>{initials(h.name || h.username)}</Text>
                  </Avatar>
                  <div style={{ minWidth: 0 }}>
                    <Text size="sm" truncate>{h.name || h.username}</Text>
                    <Text size="xs" c="dimmed" truncate>{h.username}</Text>
                  </div>
                </Group>
              ))}
            </Stack>
          </div>
        )}

        {single && (
          <div>
            <Text size="sm" fw={600} mb={8}>People with access</Text>
            {managers === null ? (
              <Text size="sm" c="dimmed">Loading…</Text>
            ) : managers.length === 0 ? (
              <Text size="sm" c="dimmed">No managers</Text>
            ) : (
              <ScrollArea.Autosize mah={280}>
                <Stack gap={10}>
                  {managers.map((m) => {
                    const mine = m.username === me;
                    const label = principalName(m) ?? m.username;
                    const from = m.inherited_from;
                    const src = from ? folders.find((f) => f.id === from.id) : null;
                    return (
                      <Group key={m.username} gap={10} wrap="nowrap" className="share-row">
                        <Avatar size={32} radius="xl" color="gray">
                          <Text size="xs" fw={600}>{initials(label)}</Text>
                        </Avatar>
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <Text size="sm" truncate title={m.username}>
                            {label}{mine && <Text span size="sm" c="dimmed"> (me)</Text>}
                          </Text>
                          <Text size="xs" c="dimmed" truncate>
                            {/* The owner gets no source: it is their own space */}
                            {m.owner || !from ? (
                              m.username
                            ) : src ? (
                              <>Inherited from{" "}
                                <Anchor component="button" type="button" size="xs"
                                  onClick={() => onOpenSource(src.id)}>{folderLabel(src)}</Anchor></>
                            ) : (
                              <>Inherited from {from.name ?? "a folder above"}</>
                            )}
                          </Text>
                        </div>
                        {m.owner ? (
                          <Text size="xs" c="dimmed" style={{ flex: "none" }}>Owner</Text>
                        ) : from ? (
                          <Tooltip withArrow multiline maw={220}
                            label="Comes from a folder above — remove it there">
                            <Text size="xs" c="dimmed" style={{ flex: "none" }}>Inherited</Text>
                          </Tooltip>
                        ) : (
                          <RemoveButton busy={busy} what={folder ? "folder" : "file"} who={mine ? null : label}
                            onRemove={() => run("unshare", m.username)} />
                        )}
                      </Group>
                    );
                  })}
                </Stack>
              </ScrollArea.Autosize>
            )}
          </div>
        )}

        <Group justify="flex-end">
          <Button onClick={onClose}>Done</Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/**
 * Remove. Asks once, for me and for others. The removed person loses access right away, and
 * undoing it means adding them again. who is null for me (leaving a shared item).
 */
function RemoveButton({ busy, what, who, onRemove }: {
  busy: boolean; what: "folder" | "file"; who: string | null; onRemove: () => void;
}) {
  const [opened, setOpened] = useState(false);
  const label = who ? `Remove ${who}` : "Remove yourself";
  return (
    <Popover position="bottom-end" withArrow shadow="md" width={240} opened={opened} onChange={setOpened}>
      <Popover.Target>
        <Tooltip label={label} withArrow disabled={opened}>
          <ActionIcon variant="subtle" color="gray" radius="xl" disabled={busy}
            aria-label={label} onClick={() => setOpened((o) => !o)}>
            <IconX size={16} stroke={1.8} />
          </ActionIcon>
        </Tooltip>
      </Popover.Target>
      <Popover.Dropdown>
        <Text size="sm" mb="sm">
          {who
            ? `${who} will lose access to this ${what} right away.`
            : `You'll lose access to this ${what} unless someone adds you again.`}
        </Text>
        <Group justify="flex-end" gap="xs">
          <Button size="xs" variant="default" onClick={() => setOpened(false)}>Cancel</Button>
          <Button size="xs" color="red" disabled={busy}
            onClick={() => { setOpened(false); onRemove(); }}>{who ? "Remove" : "Remove me"}</Button>
        </Group>
      </Popover.Dropdown>
    </Popover>
  );
}
