import { useMemo, useState } from "react";
import { Button, Group, Modal, Paper, Stack, Text } from "@mantine/core";
import { api } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { KeyOnce } from "../../components/KeyOnce";
import { KeyUsage } from "../../components/KeyUsage";
import { ScopePicker } from "../../components/ScopePicker";
import { EMPTY_SCOPE, isEmptyScope, scopeSummary, type Scope } from "../../lib/scope";
import type { AgentKeyWithValue, Folder } from "../../api/types";
import { AgentNameInput, DescriptionInput, agentNameOk } from "./keyFields";

/** One action: define what an agent reads, create it, issue its first key. */
export function AddScopeModal({ opened, folders, onClose }: {
  opened: boolean;
  folders: Folder[];
  onClose: () => void;
}) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [scope, setScope] = useState<Scope>(EMPTY_SCOPE);
  const [error, setError] = useState<string | null>(null);
  const [keyOnce, setKeyOnce] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const summary = useMemo(() => scopeSummary(scope, "Nothing picked"), [scope]);

  function close() {
    setName(""); setDescription(""); setScope(EMPTY_SCOPE); setError(null); setKeyOnce(null);
    onClose();
  }

  async function create() {
    setBusy(true);
    setError(null);
    try {
      const res = await api<AgentKeyWithValue>("/agent-keys", {
        method: "POST",
        body: JSON.stringify({ name, description, folder_ids: scope.folders, document_ids: scope.documents }),
      });
      setKeyOnce(res.value);
    } catch (e) {
      setError(messageFor(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal opened={opened} onClose={close} size="xl" title={keyOnce ? "Key made" : "New key for an agent"}>
      {keyOnce ? (
        <Stack gap="md">
          <KeyOnce value={keyOnce} />
          <KeyUsage keyValue={keyOnce} agent={name} />
          <Text size="sm" c="dimmed">
            Anyone who can reach this agent can ask about everything it reads.
          </Text>
          <Group justify="flex-end">
            <Button onClick={close}>Done</Button>
          </Group>
        </Stack>
      ) : (
        <>
          <AgentNameInput value={name} onChange={setName} mb="md" />
          <DescriptionInput value={description} onChange={setDescription} />
          <Text size="sm" fw={500} mb={4}>What it can read</Text>
          <Paper withBorder radius="md" style={{ overflow: "hidden" }}>
            <ScopePicker folders={folders} value={scope} onChange={setScope} height={320} />
          </Paper>
          <Text size="xs" c="dimmed" mt={6}>Only folders and files you manage are listed.</Text>
          {error && <Text size="sm" c="red" mt="sm">{error}</Text>}
          <Group justify="space-between" mt="lg">
            <Text size="sm" c="dimmed">{summary}</Text>
            <Group gap="xs">
              <Button variant="default" onClick={close}>Cancel</Button>
              <Button loading={busy} disabled={!agentNameOk(name) || isEmptyScope(scope)} onClick={create}>
                Make key
              </Button>
            </Group>
          </Group>
        </>
      )}
    </Modal>
  );
}
