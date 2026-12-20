import { useEffect, useState } from "react";
import { ActionIcon, Button, Group, Modal, Stack, Text } from "@mantine/core";
import { IconX } from "@tabler/icons-react";
import { api } from "../../api/client";
import { plural } from "../../lib/format";
import { messageFor } from "../../lib/messages";
import { PrincipalSearch } from "../../components/PrincipalPicker";
import { toast } from "../../lib/toast";
import type { Person } from "../../api/types";
import type { AdminUserDetail, HandOverResult } from "../../api/types";

/**
 * Hands the documents of someone who left to a new owner. Shared by Users and All documents. It
 * shows the counts of what will move first, and after the recipient is picked asks for one more
 * click: everything moves into the recipient's documents and there is no undo.
 */
export function HandOverModal({ who, onClose, onDone }: {
  who: { id: string; name: string } | null;
  onClose: () => void;
  onDone: (r: HandOverResult) => void;
}) {
  const [counts, setCounts] = useState<AdminUserDetail | null>(null);
  const [to, setTo] = useState<Person | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setTo(null);
    setCounts(null);
    if (who) api<AdminUserDetail>(`/admin/users/${who.id}`).then(setCounts).catch(() => {});
  }, [who?.id]);

  async function go() {
    if (!who || !to) return;
    setBusy(true);
    try {
      const r = await api<HandOverResult>(`/admin/users/${who.id}/hand-over`, {
        method: "POST", body: JSON.stringify({ to: to.username }),
      });
      toast(`${to.name || to.username} now owns ${who.name}'s documents.`, "ok");
      onDone(r);
    } catch (e) {
      toast(messageFor(e));
    } finally {
      setBusy(false);
    }
  }

  const empty = counts && counts.folder_count + counts.document_count === 0;
  return (
    <Modal opened={!!who} onClose={onClose} title={who ? `Hand over ${who.name}'s documents` : ""}>
      {who && (
        <Stack gap="md">
          <Text size="sm" c="dimmed">
            {!counts ? "Counting what's there…" : empty ? "Their documents are empty — nothing to hand over."
              : `${plural(counts.folder_count, "folder")} and ${plural(counts.document_count, "file")} ` +
                `move into a new folder, “${who.name}'s documents”, in the ` +
                "documents of the person you pick. They become the owner. What was shared with others stays " +
                "shared, and agent keys keep reading it."}
          </Text>
          {!empty && (to ? (
            <Group gap={8} wrap="nowrap" className="manager-row">
              <div style={{ flex: 1, minWidth: 0 }}>
                <Text size="sm">{to.name || to.username}</Text>
                <Text size="xs" c="dimmed">{to.username}{to.title ? ` · ${to.title}` : ""}</Text>
              </div>
              <ActionIcon variant="subtle" color="gray" radius="xl" aria-label="Pick someone else" onClick={() => setTo(null)}>
                <IconX size={16} stroke={1.8} />
              </ActionIcon>
            </Group>
          ) : (
            <PrincipalSearch size="sm" ariaLabel="Hand over to" placeholder="Who takes them over?" onPick={setTo} />
          ))}
          <Group justify="flex-end" gap="xs">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button loading={busy} disabled={!to || !!empty} onClick={go}>Hand over</Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}
