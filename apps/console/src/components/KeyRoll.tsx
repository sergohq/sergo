import { useEffect, useState } from "react";
import { Button, Group, Modal, Radio, Stack, Text } from "@mantine/core";
import { api } from "../api/client";
import { dateTime } from "../lib/format";
import { messageFor } from "../lib/messages";
import type { AgentKeyWithValue, ExpireOld, PreviousValue } from "../api/types";
import { KeyChip } from "./KeyChip";
import { KeyOnce } from "./KeyOnce";
import { KeyUsage } from "./KeyUsage";
import { TimeAgo } from "./TimeAgo";

/**
 * No default: the person rolling the key decides when the old value stops working (the server
 * has no default either).
 */
const EXPIRE: { value: ExpireOld; label: string }[] = [
  { value: "now", label: "Right away" },
  { value: "1h", label: "In 1 hour" },
  { value: "24h", label: "In 24 hours" },
  { value: "7d", label: "In 7 days" },
];

/**
  * The old value, if it still works. The server returns null once the expiry has passed, but that
  * can happen while the screen is open, so the time is checked here too.
 */
export function liveOld(p: PreviousValue | null): PreviousValue | null {
  return p && Date.parse(p.expires_at) > Date.now() ? p : null;
}

/**
 * A key cannot be rolled while its old value still works (a key has at most two values). Returns
 * the reason for the locked menu item.
 */
export function rollBlocked(p: PreviousValue | null): string | false {
  const old = liveOld(p);
  return old ? `The old value works until ${dateTime(old.expires_at)} — end it first` : false;
}

export interface RollTarget {
  /** The name for the dialog title: the agent key name, or the masked value of a personal key. */
  name: string;
  /** /agent-keys/{id} or /personal-keys/{id}; /roll is appended to it. */
  path: string;
  /** The key has no value now (revoked by an admin), so there is no old value to expire. */
  revoked: boolean;
  /** The name, if it is an agent key. The usage of the new value then shows MCP too. */
  agent?: string;
}

/**
  * Rolls a key: issues a new value and asks when the old one should stop working. The new value
  * is shown only once, in this dialog. Unless the old value ends right away, both work for a while:
  * the user can move agents over, check "last used" in the details pane to see that nothing still
  * uses the old value, and end it early.
 */
export function RollModal({ target, onClose, onRolled }: {
  target: RollTarget | null;
  onClose: () => void;
  /** Called after the new value is issued. The caller refetches its list. */
  onRolled: () => void;
}) {
  const [expire, setExpire] = useState<ExpireOld | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<Pick<AgentKeyWithValue, "value" | "previous"> | null>(null);
  useEffect(() => { setExpire(null); setError(null); setDone(null); }, [target]);

  async function roll() {
    if (!target) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api<Pick<AgentKeyWithValue, "value" | "previous">>(`${target.path}/roll`, {
        method: "POST", body: JSON.stringify({ expire_old: target.revoked ? "now" : expire }),
      });
      setDone(r);
      onRolled();
    } catch (e) {
      setError(messageFor(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal opened={!!target} onClose={onClose} size="lg"
      title={done ? "New value made" : `Roll ${target?.name ?? ""}`}>
      {target && (done ? (
        <Stack gap="md">
          <KeyOnce value={done.value} />
          <KeyUsage keyValue={done.value} agent={target.agent} />
          <Text size="sm" c="dimmed">
            {done.previous
              ? `The old value keeps working until ${dateTime(done.previous.expires_at)}. ` +
                "Once your agents use the new one, you can end it early from the key's details."
              : target.revoked ? "What it reads stays the same." : "The old value has stopped working."}
          </Text>
          <Group justify="flex-end"><Button onClick={onClose}>Done</Button></Group>
        </Stack>
      ) : (
        <Stack gap="md">
          {target.revoked ? (
            <Text size="sm">
              It has no value now — an admin revoked it. Rolling gives it a new one, shown once.
              What it reads stays the same.
            </Text>
          ) : (
            <>
              <Text size="sm">
                You get a new value, shown once. The old one can keep working for a while, so you can
                move your agents to the new value before it stops.
              </Text>
              <Radio.Group label="When should the old value stop working?" value={expire}
                onChange={(v) => setExpire(v as ExpireOld)}>
                <Stack gap={8} mt={8}>
                  {EXPIRE.map((o) => <Radio key={o.value} value={o.value} label={o.label} />)}
                </Stack>
              </Radio.Group>
              <Text size="xs" c="dimmed">
                Until then both values work. The key's details show when the old value was last used,
                so you can check nothing still uses it — and end it early.
              </Text>
            </>
          )}
          {error && <Text size="sm" c="red">{error}</Text>}
          <Group justify="flex-end" gap="xs">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button loading={busy} disabled={!target.revoked && !expire} onClick={roll}>Roll key</Button>
          </Group>
        </Stack>
      ))}
    </Modal>
  );
}

/**
 * The old value that still works after a roll: when it expires and when it was last used. With
 * `onEnd`, a button ends it now.
 */
export function OldValue({ old, onEnd }: { old: PreviousValue; onEnd?: () => void }) {
  return (
    <Group gap={6} wrap="nowrap" className="manager-row" align="flex-start">
      <div style={{ flex: 1, minWidth: 0 }}>
        <Text size="xs" c="dimmed" mb={2}>Old value</Text>
        <KeyChip value={old.masked} size="xs" />
        <Text size="xs" c="dimmed" mt={2}>
          Works until {dateTime(old.expires_at)} · {old.last_used_at
            ? <>last used <TimeAgo iso={old.last_used_at} /></> : "never used"}
        </Text>
      </div>
      {onEnd && (
        <Button variant="default" radius="xl" size="compact-xs" onClick={onEnd} style={{ flex: "none" }}>
          End it now
        </Button>
      )}
    </Group>
  );
}
