import { useEffect, useState } from "react";
import { ActionIcon, Button, Group, Modal, Table, Text, Tooltip } from "@mantine/core";
import { IconInfoCircle } from "@tabler/icons-react";
import { api } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { ScreenState, type LoadState } from "../../components/ScreenState";
import { useShell } from "../../components/ShellContext";
import { toast } from "../../lib/toast";

// The right-click menu is the same one Drive uses
export { ContextMenu } from "../../components/ActionMenu";
export { PlainTh } from "../../components/PlainTh";
import { useDetailsOpen } from "../../hooks/useDetailsOpen";

/**
 * Pieces shared by the admin screens, so that each screen does not rebuild the frame of Drive
 * and Agent keys (list header, row of choices, row list, details pane). Styles are in
 * components/list.css.
 */

export const PAGE_SIZE = 50;

/** Users fires this after approve, reject and deactivate, so the sidebar recounts the people
 *  waiting for approval. */
export const USERS_CHANGED = "sergo:users-changed";

/** Whether the details pane is open. While it shows, Sidebar collapses earlier (as in Drive). */
export function useDetailsPane(): [boolean, (v: boolean) => void] {
  const [open, setOpen] = useDetailsOpen();
  const { setDetailsShown } = useShell();
  useEffect(() => { setDetailsShown(open); }, [open, setDetailsShown]);
  useEffect(() => () => setDetailsShown(false), [setDetailsShown]);
  return [open, setOpen];
}

export function DetailsToggle({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <Tooltip label={open ? "Hide details" : "Show details"} withArrow>
      <ActionIcon variant={open ? "light" : "subtle"} color="gray" radius="xl" size="lg"
        aria-label="Toggle details" aria-pressed={open} onClick={onToggle}>
        <IconInfoCircle size={20} stroke={1.6} />
      </ActionIcon>
    </Tooltip>
  );
}

/** One table row for the loading, error and empty states. The first cell (the checkbox column)
 *  stays empty. */
export function StateRow({ cols, state, error, onRetry, errorTitle, empty }: {
  cols: number;
  state: LoadState;
  error?: string | null;
  onRetry?: () => void;
  errorTitle: string;
  empty: React.ReactNode;
}) {
  return (
    <Table.Tr className="state-row">
      <Table.Td />
      <Table.Td colSpan={cols}>
        {state === "loading" ? <ScreenState status="loading" />
          : state === "error" ? <ScreenState status="error" title={errorTitle} hint={error} onRetry={onRetry} />
          : empty}
      </Table.Td>
    </Table.Tr>
  );
}

/** "1–50 of 120 people", or "Nothing here" when empty. */
export function footText(state: LoadState, from: number, shown: number, total: number,
  noun: string, plural = `${noun}s`): string {
  if (state !== "ready") return "";
  if (total === 0) return "Nothing here";
  return `${from + 1}–${from + shown} of ${total} ${total === 1 ? noun : plural}`;
}

/**
 * A mutating call: sets busy, calls, reloads the list, toasts. The admin API returns only the
 * one changed item (nothing on delete), and that change can alter other rows (default model,
 * order), so the list is read again with reload. Returns the response (true for a 204), or
 * null on failure. Failures are toasted, unless fail returns true because the screen already
 * showed the error.
 */
export function useSend(reload: () => Promise<unknown>,
  errorText: (e: unknown) => string = messageFor) {
  const [busy, setBusy] = useState(false);
  async function send<T = true>(path: string, method: string, body?: unknown, done?: string,
    fail?: (e: unknown) => boolean): Promise<T | null> {
    setBusy(true);
    try {
      const data = await api<T | undefined>(path,
        { method, body: body === undefined ? undefined : JSON.stringify(body) });
      // The change is already on the server: a failed reload is not reported as a failed save
      await reload().catch(() => {});
      if (done) toast(done, "ok");
      return data ?? (true as T);
    } catch (e) {
      if (!fail?.(e)) toast(errorText(e));
      return null;
    } finally { setBusy(false); }
  }
  return { busy, send };
}

export interface Confirm { title: string; body: React.ReactNode; action: string; danger?: boolean; run: () => void }

export function ConfirmModal({ c, onClose }: { c: Confirm | null; onClose: () => void }) {
  return (
    <Modal opened={!!c} onClose={onClose} title={c?.title} size="sm">
      <Text size="sm" c="dimmed" mb="lg" component="div">{c?.body}</Text>
      <Group justify="flex-end">
        <Button variant="default" onClick={onClose}>Cancel</Button>
        <Button color={c?.danger === false ? undefined : "red"}
          onClick={() => { const x = c; onClose(); x?.run(); }}>
          {c?.action}
        </Button>
      </Group>
    </Modal>
  );
}

