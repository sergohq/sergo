import { useEffect, useState } from "react";
import { Button, Group, Modal, NumberInput, Stack, Text, Textarea } from "@mantine/core";
import { api } from "../../api/client";
import { dateTime, money } from "../../lib/format";
import { messageFor } from "../../lib/messages";
import { toast } from "../../lib/toast";
import type { CreditAccount, CreditEntry, CreditUnit } from "../../api/types";
import { InfoRow } from "../../components/Details";

export type ChangeKind = "grant" | "revoke" | "adjust";
const CHANGE: Record<ChangeKind, { title: string; action: string; hint: string }> = {
  grant: { title: "Grant credits", action: "Grant", hint: "Adds to the balance." },
  revoke: { title: "Take credits back", action: "Take back", hint: "Takes from the balance — it can go below zero." },
  adjust: { title: "Adjust the balance", action: "Adjust", hint: "Corrects a mistake. Use a minus sign to subtract." },
};
const KIND: Record<CreditEntry["kind"], string> = {
  grant: "Granted", revoke: "Taken back", adjust: "Adjusted", reserve: "Held", settle: "Charged",
};

interface Who { id: string; name: string }

/**
 * Grant, take back, adjust: takes a reason and records it in the ledger and the audit log.
 * Shared by the details pane in Users (Grant) and the ledger dialog. It returns the one new
 * ledger entry; the caller reloads the balance.
 */
export function CreditChangeModal({ who, kind, unit, onClose, onDone }: {
  who: Who | null; kind: ChangeKind | null; unit: CreditUnit; onClose: () => void;
  onDone: (e: CreditEntry) => void;
}) {
  const [amount, setAmount] = useState<number | "">("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { setAmount(""); setNote(""); }, [who?.id, kind]);
  const c = kind ? CHANGE[kind] : null;

  async function apply() {
    if (!who || !kind || amount === "") return;
    setBusy(true);
    try {
      const e = await api<CreditEntry>(`/admin/users/${who.id}/credits`, {
        method: "POST", body: JSON.stringify({ kind, amount, note }),
      });
      toast(`${CHANGE[kind].action} done.`, "ok");
      onDone(e);
    } catch (e) { toast(messageFor(e)); } finally { setBusy(false); }
  }

  return (
    <Modal opened={!!who && !!c} onClose={onClose} title={c && who ? `${c.title} — ${who.name}` : ""}>
      {c && (
        <Stack gap="sm">
          <Text size="sm" c="dimmed">{c.hint}</Text>
          <NumberInput label="Amount" prefix={unit === "cr" ? undefined : unit} suffix={unit === "cr" ? " cr" : undefined}
            decimalScale={unit === "₩" ? 0 : 2} allowNegative={kind === "adjust"}
            min={kind === "adjust" ? undefined : 0} value={amount} data-autofocus
            onChange={(v) => setAmount(v === "" ? "" : Number(v))} />
          <Textarea label="Why (optional)" description="Goes in the ledger and the audit log" autosize minRows={2}
            value={note} onChange={(e) => setNote(e.currentTarget.value)} />
          <Group justify="flex-end" mt="md">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button loading={busy} disabled={amount === ""} onClick={apply}>{c.action}</Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}

/** One person's ledger: balance, reserved amount and the entries. Take back and adjust are
 *  done here. Something to look at and close, so a dialog. */
export function LedgerModal({ who, unit, onClose, onChanged }: {
  who: Who | null; unit: CreditUnit; onClose: () => void; onChanged: () => void;
}) {
  const [account, setAccount] = useState<CreditAccount | null>(null);
  const [change, setChange] = useState<ChangeKind | null>(null);
  const m = (v: number, sign = false) => money(v, unit, { sign });
  const load = (id: string) =>
    api<CreditAccount>(`/admin/users/${id}/credits`)
      .then(setAccount).catch((e) => toast(messageFor(e)));
  useEffect(() => {
    setAccount(null);
    if (who) load(who.id);
  }, [who?.id]);

  return (
    <>
      <Modal opened={!!who && !change} onClose={onClose} title={who ? `Credits — ${who.name}` : ""} size="lg">
        {!account ? <Text size="sm" c="dimmed">Loading…</Text> : (
          <Stack gap="md">
            <Group gap="xl">
              <InfoRow label="Balance">
                <Text size="sm" fw={600} c={account.balance < 0 ? "red" : undefined}>{m(account.balance)}</Text>
              </InfoRow>
              <InfoRow label="Held for work in progress"><Text size="sm">{m(account.reserved)}</Text></InfoRow>
              <InfoRow label="Available"><Text size="sm">{m(account.available)}</Text></InfoRow>
            </Group>
            <Group gap="xs">
              <Button size="xs" radius="xl" onClick={() => setChange("grant")}>Grant</Button>
              <Button size="xs" radius="xl" variant="default" onClick={() => setChange("revoke")}>Take back</Button>
              <Button size="xs" radius="xl" variant="subtle" onClick={() => setChange("adjust")}>Adjust</Button>
            </Group>
            {account.entries.length === 0 ? <Text size="sm" c="dimmed">Nothing in the ledger yet.</Text> : (
              <div style={{ maxHeight: 420, overflowY: "auto" }}>
                <LedgerEntries entries={account.entries} unit={unit} showActor />
              </div>
            )}
          </Stack>
        )}
      </Modal>
      <CreditChangeModal who={who} kind={change} unit={unit} onClose={() => setChange(null)}
        onDone={() => { if (who) load(who.id); setChange(null); onChanged(); }} />
    </>
  );
}

/** Ledger entries, drawn the same in the admin's ledger dialog and on the account screen. */
export function LedgerEntries({ entries, unit, showActor, plain }: {
  entries: CreditEntry[]; unit: CreditUnit; showActor?: boolean;
  /** For the person themselves: notes on reserve and settle entries (token counts, model) and
   *  released reservations are left out, only the date shows. Reasons from an admin stay. */
  plain?: boolean;
}) {
  const m = (v: number, sign = false) => money(v, unit, { sign, precise: true });
  return (
    <Stack gap={8}>
      {entries.map((e) => (
        <div key={e.id}>
          <Group justify="space-between" wrap="nowrap" gap={8}>
            <Text size="sm" truncate>{KIND[e.kind]}{e.document?.name ? ` — ${e.document.name}` : ""}</Text>
            <Text size="sm" c={e.delta_balance > 0 ? "green" : undefined} style={{ whiteSpace: "nowrap" }}>
              {e.delta_balance ? m(e.delta_balance, true) : e.delta_reserved ? `${m(e.delta_reserved, true)} held` : "—"}
            </Text>
          </Group>
          <Text size="xs" c="dimmed">
            {dateTime(e.created_at)}{showActor && e.actor ? ` · ${e.actor}` : ""}
            {e.note && !(plain && (e.kind === "reserve" || e.kind === "settle")) ? ` · ${e.note}` : ""}
            {!plain && e.kind === "settle" && e.delta_reserved ? ` · released ${m(-e.delta_reserved)}` : ""}
          </Text>
        </div>
      ))}
    </Stack>
  );
}
