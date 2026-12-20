import { useEffect, useState } from "react";
import {
  Alert, Badge, Button, Group, Modal, PasswordInput, Stack, Text, TextInput, Tooltip,
} from "@mantine/core";
import { api } from "../../../api/client";
import { toast } from "../../../lib/toast";
import { InfoRow } from "../../../components/Details";
import type { OpenSearchConnection } from "../../../api/types";
import { errorText } from "./errorText";

/** OpenSearch connection: whether it is connected, where, and definitions not on this cluster. */
export function OpenSearchState({ os, onOpenSearch, busy, onConnect, onDisconnect }: {
  os: OpenSearchConnection | null; onOpenSearch: string[]; busy: boolean;
  onConnect: () => void; onDisconnect: () => void;
}) {
  if (!os) return <Text size="sm" c="dimmed">Checking…</Text>;
  if (!os.url) {
    return (
      <Stack gap="xs" align="flex-start">
        <Text size="sm" c="dimmed">
          Not connected. Start the opensearch service, then connect it here to build definitions on it.
        </Text>
        <Button size="xs" radius="xl" variant="default" onClick={onConnect}>Connect…</Button>
      </Stack>
    );
  }
  return (
    <Stack gap={12}>
      <InfoRow label="Address"><Text size="sm" style={{ wordBreak: "break-all" }}>{os.url}</Text></InfoRow>
      {os.source === "env" && (
        <Text size="xs" c="dimmed">From SEARCH_OPENSEARCH_URL. Connecting here takes over from it.</Text>
      )}
      {os.username && <InfoRow label="Username"><Text size="sm">{os.username}</Text></InfoRow>}
      <InfoRow label="State">
        {os.problem ? <Badge size="sm" variant="light" color="red">Can't connect</Badge>
          : <Text size="sm">Connected</Text>}
      </InfoRow>
      {os.problem && <Alert color="red" variant="light" p="xs"><Text size="xs">{os.problem}</Text></Alert>}
      {!os.problem && os.missing.length > 0 && (
        <Alert color="orange" variant="light" p="xs">
          <Text size="xs">Not on this cluster: {os.missing.join(", ")}. Rebuild to fill it.</Text>
        </Alert>
      )}
      <Group gap="xs">
        <Button size="xs" radius="xl" variant="default" onClick={onConnect}>Change…</Button>
        <Tooltip withArrow disabled={!onOpenSearch.length}
          label={`Remove the OpenSearch definitions first — ${onOpenSearch.join(", ")}`}>
          <Button size="xs" radius="xl" variant="subtle" color="red" loading={busy}
            disabled={onOpenSearch.length > 0} onClick={onDisconnect}>Disconnect</Button>
        </Tooltip>
      </Group>
    </Stack>
  );
}

/**
 * Connects to OpenSearch. The server tries the connection before saving. Once connected, the
 * next search or indexing uses it, without restarting the api.
 */
export function ConnectOpenSearch({ opened, current, onClose, onConnected }: {
  opened: boolean; current: OpenSearchConnection | null; onClose: () => void;
  onConnected: (c: OpenSearchConnection) => void;
}) {
  const [url, setUrl] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!opened) return;
    setUrl(current?.url ?? "http://opensearch:9200"); setUsername(current?.username ?? "");
    setPassword(""); setError(null);
  }, [opened]);
  const keeps = !!current?.masked && username.trim() === (current.username ?? "");

  async function save() {
    setBusy(true); setError(null);
    try {
      const c = await api<OpenSearchConnection>("/admin/opensearch", { method: "PUT", body: JSON.stringify({
        url, username: username.trim() || null, password: password || null,
      }) });
      toast(c.missing.length
        ? `Connected. Rebuild ${c.missing.join(", ")} — ${c.missing.length === 1 ? "its index isn't" : "their indexes aren't"} on this cluster.`
        : "Connected. New definitions can use OpenSearch.", c.missing.length ? undefined : "ok");
      onConnected(c);
    } catch (e) {
      setError(errorText(e));
    } finally { setBusy(false); }
  }

  return (
    <Modal opened={opened} onClose={onClose} title={current?.url ? "Change the OpenSearch connection" : "Connect OpenSearch"}>
      <Stack gap="sm">
        <TextInput label="Address" required value={url} placeholder="http://opensearch:9200"
          description="The compose service is http://opensearch:9200. From inside Docker, this machine is host.docker.internal"
          onChange={(e) => setUrl(e.currentTarget.value)} />
        <TextInput label="Username" value={username} autoComplete="off"
          description="Leave empty when the cluster has no security plugin"
          onChange={(e) => setUsername(e.currentTarget.value)} />
        <PasswordInput label="Password" value={password} autoComplete="off" disabled={!username.trim()}
          placeholder={keeps ? current?.masked ?? undefined : undefined}
          description={keeps ? "Leave empty to keep the saved password" : "Encrypted, and never shown again"}
          onChange={(e) => setPassword(e.currentTarget.value)} />
        {error && <Alert color="red" variant="light">{error}</Alert>}
        <Group justify="flex-end" mt="md">
          <Button variant="default" onClick={onClose}>Cancel</Button>
          <Button loading={busy} disabled={!url.trim()} onClick={save}>{current?.url ? "Save" : "Connect"}</Button>
        </Group>
        {busy && <Text size="xs" c="dimmed" ta="right">Checking with OpenSearch…</Text>}
      </Stack>
    </Modal>
  );
}
