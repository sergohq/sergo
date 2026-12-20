import { useEffect, useState } from "react";
import { Button, Group, Modal, PasswordInput, Progress, SimpleGrid, Stack, Switch, Text, TextInput } from "@mantine/core";
import { IconKey, IconPencil } from "@tabler/icons-react";
import { api, session, setSession } from "../api/client";
import { useSignupPolicy } from "../lib/auth";
import { bytes, money } from "../lib/format";
import type { CreditAccount, StorageUse, User } from "../api/types";
import { messageFor } from "../lib/messages";
import { toast } from "../lib/toast";
import { InfoRow, Section } from "../components/Details";
import { LedgerEntries } from "./admin/Ledger";
import "../components/list.css";

/** The ledger shows this many of the latest entries. The rest is behind an expander. */
const LEDGER_FIRST = 10;

/**
 * My account: on the same sheet as other screens (title row + white sheet), sections divided by
 * thin rules as in the details pane, in one column. Editable: name, password (set for the first
 * time by people who only ever signed in by email code) and update emails. The rest is
 * read-only (an admin sets title and credits). Managed folders and agent keys are not listed:
 * Who can manage in the documents screen and the Agent keys screen are the place for those,
 * and repeating them here only made the page long.
 */
export default function Account() {
  // The stored session copy predates `username` for anyone signed in before it
  // existed, so read the profile from /me rather than trusting the cache.
  const [user, setUser] = useState<User | null>(session().user);
  const [credits, setCredits] = useState<CreditAccount | null>(null);
  const [storage, setStorage] = useState<StorageUse | null>(null);
  const [changing, setChanging] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [savingUpdates, setSavingUpdates] = useState(false);
  const loadMe = () => api<{ user?: User }>("/me").then((m) => m.user && setUser(m.user)).catch(() => {});
  // Sessions stored earlier lack has_password: treat it as set
  const hasPassword = user?.has_password !== false;
  /**
   * Turns update emails on or off. The server records the time it was turned on as consent. The
   * user in the session is updated too, so other screens do not see the old value.
   */
  async function setUpdates(on: boolean) {
    setSavingUpdates(true);
    try {
      const { user: u } = await api<{ user: User }>("/me", { method: "PATCH", body: JSON.stringify({ subscribed: on }) });
      const s = session();
      if (s.token && s.user) setSession(s.token, { ...s.user, ...u });
      setUser(u);
      toast(on ? "You'll get product updates by email." : "You won't get updates by email.", "ok");
    } catch (err) {
      toast(messageFor(err));
    } finally {
      setSavingUpdates(false);
    }
  }
  useEffect(() => {
    loadMe();
    api<CreditAccount>("/me/credits").then(setCredits).catch(() => setCredits(null));
    api<StorageUse>("/me/storage").then(setStorage).catch(() => setStorage(null));
  }, []);

  return (
    <div className="drive">
      <section className="list-pane">
        <div className="list-head">
          <h1 className="list-title">Account</h1>
        </div>
        <div className="list-scroll">
          <div className="account-body">
            <Section title="Profile" rule={false}>
              <SimpleGrid cols={2} spacing="md" verticalSpacing="sm">
                <InfoRow label="Name"><Text size="sm">{user?.name}</Text></InfoRow>
                <InfoRow label="Username"><Text size="sm" className="mono">{user?.username}</Text></InfoRow>
                <InfoRow label="Title"><Text size="sm" c={user?.title ? undefined : "dimmed"}>{user?.title || "—"}</Text></InfoRow>
                <InfoRow label="Role"><Text size="sm">{user?.role === "admin" ? "Admin" : "Member"}</Text></InfoRow>
              </SimpleGrid>
              <Text size="xs" c="dimmed" mt="sm">To change your title, ask an admin.</Text>
              <Group gap="xs" mt="md">
                <Button size="xs" radius="xl" variant="default" leftSection={<IconPencil size={15} stroke={1.8} />}
                  onClick={() => setRenaming(true)} disabled={!user}>Edit name…</Button>
                <Button size="xs" radius="xl" variant="default" leftSection={<IconKey size={15} stroke={1.8} />}
                  onClick={() => setChanging(true)}>{hasPassword ? "Change password…" : "Set a password…"}</Button>
              </Group>
            </Section>

            <Section title="Email">
              <Switch checked={!!user?.subscribed} disabled={!user || savingUpdates}
                onChange={(e) => setUpdates(e.currentTarget.checked)}
                label="Product updates"
                description="Sign-in and password emails are sent either way." />
            </Section>

            {storage && <Section title="Storage"><Storage s={storage} /></Section>}
            {credits && <Section title="Credits"><Credits c={credits} /></Section>}
          </div>
        </div>
      </section>
      <PasswordModal opened={changing} first={!hasPassword} onClose={() => setChanging(false)} onDone={loadMe} />
      {user && (
        <NameModal opened={renaming} current={user.name} onClose={() => setRenaming(false)} onSaved={setUser} />
      )}
    </div>
  );
}

/**
 * Edits my name (`PATCH /me`): the name that people I share with see. Signing up by email code
 * without a name makes the address the name, so users can fix it themselves. The title is
 * admin-only. The user in the session is updated too, so the top bar follows at once.
 */
function NameModal({ opened, current, onClose, onSaved }: {
  opened: boolean; current: string; onClose: () => void; onSaved: (u: User) => void;
}) {
  const { requireName } = useSignupPolicy();
  const [name, setName] = useState(current);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { if (opened) { setName(current); setError(null); } }, [opened, current]);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const { user: u } = await api<{ user: User }>("/me", { method: "PATCH", body: JSON.stringify({ name }) });
      const { token, user } = session();
      if (token && user) setSession(token, { ...user, ...u });
      onSaved(u);
      onClose();
      toast("Name saved.", "ok");
    } catch (err) {
      setError(messageFor(err));
    } finally {
      setBusy(false);
    }
  }

  const unchanged = name.trim() === current;
  return (
    <Modal opened={opened} onClose={onClose} title="Edit name">
      <form onSubmit={save}>
        <Stack gap="sm">
          <TextInput label="Name" value={name} onChange={(e) => setName(e.currentTarget.value)} data-autofocus
            maxLength={80} autoComplete="name" error={error ?? undefined}
            description={requireName ? "People who share folders with you see this name."
              : "People who share folders with you see this name. Leave it empty to go by your username."} />
          <Group justify="flex-end" mt="md">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button type="submit" loading={busy} disabled={unchanged || (requireName && !name.trim())}>Save</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

/** Storage: the total of the originals I uploaded. Trash counts too, until deleted forever. */
function Storage({ s }: { s: StorageUse }) {
  const full = s.limit_bytes ? Math.min(100, (s.used_bytes / s.limit_bytes) * 100) : 0;
  return (
    <Stack gap="sm">
      <Text size="xs" c="dimmed">
        Files you upload count, including those in the trash until they're removed for good. One file can be up to{" "}
        {bytes(s.max_file_bytes)}.
      </Text>
      <InfoRow label="Used">
        <Text size="sm">
          {bytes(s.used_bytes)}{s.limit_bytes ? ` of ${bytes(s.limit_bytes)}` : " · no limit"}
        </Text>
      </InfoRow>
      {s.limit_bytes !== null && (
        <Progress value={full} size="sm" maw={360} color={full >= 90 ? "red" : "accent"} aria-label="Storage used" />
      )}
    </Stack>
  );
}

/**
 * Credits, spent on AI processing. Approval reserves the estimate, and when the job ends it is
 * settled at actual usage (failures are not charged).
 */
function Credits({ c }: { c: CreditAccount }) {
  const [all, setAll] = useState(false);
  const m = (v: number) => money(v, c.unit);
  // Only entries that moved the balance, plus reservations. Settlements for models without a
  // price, or failures that only released a reservation, mean nothing to a person.
  const entries = c.entries.filter((e) => e.delta_balance !== 0 || (e.kind === "reserve" && e.delta_reserved !== 0));
  return (
    <Stack gap="md">
      <Text size="xs" c="dimmed">
        AI processing spends credits; the rest is free. An admin hands them out.
      </Text>
      <Group gap="xl">
        <InfoRow label="Balance"><Text size="sm" fw={600} c={c.balance < 0 ? "red" : undefined}>{m(c.balance)}</Text></InfoRow>
        <InfoRow label="Held for work in progress"><Text size="sm">{m(c.reserved)}</Text></InfoRow>
        <InfoRow label="Available"><Text size="sm">{m(c.available)}</Text></InfoRow>
      </Group>
      {entries.length === 0 ? (
        <Text size="sm" c="dimmed">No credit activity yet.</Text>
      ) : (
        <>
          <LedgerEntries entries={all ? entries : entries.slice(0, LEDGER_FIRST)} unit={c.unit} plain />
          {entries.length > LEDGER_FIRST && (
            <Button size="xs" radius="xl" variant="default" style={{ alignSelf: "flex-start" }}
              onClick={() => setAll(!all)}>
              {all ? "Show fewer" : `Show all ${entries.length}`}
            </Button>
          )}
        </>
      )}
    </Stack>
  );
}

/**
 * Changes my own password, which requires the current one. Sign-ins elsewhere end and this tab
 * stays. A rare task, so a dialog. first: someone who only signed in by email code and has no
 * password sets one for the first time, so there is no current password field.
 */
function PasswordModal({ opened, first, onClose, onDone }: {
  opened: boolean; first: boolean; onClose: () => void; onDone: () => void;
}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const short = next.length > 0 && next.length < 8;
  const mismatch = again.length > 0 && again !== next;

  function close() {
    setCurrent(""); setNext(""); setAgain(""); setError(null);
    onClose();
  }

  async function change(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const body = first ? { new_password: next } : { current_password: current, new_password: next };
      await api("/me/password", { method: "POST", body: JSON.stringify(body) });
      close();
      onDone();
      toast(first ? "Password set. You can sign in with it or with a code." : "Password changed. You're signed out everywhere else.", "ok");
    } catch (err) {
      setError(messageFor(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal opened={opened} onClose={close} title={first ? "Set a password" : "Change password"}>
      <form onSubmit={change}>
        <Stack gap="sm">
          {first ? (
            <Text size="sm" c="dimmed">You sign in with a code we email you. A password is another way in.</Text>
          ) : (
            <PasswordInput label="Current password" autoComplete="current-password" value={current} data-autofocus
              onChange={(e) => setCurrent(e.currentTarget.value)} />
          )}
          <PasswordInput label={first ? "Password" : "New password"} autoComplete="new-password" value={next}
            data-autofocus={first || undefined}
            description="At least 8 characters." error={short ? "Use at least 8 characters." : undefined}
            onChange={(e) => setNext(e.currentTarget.value)} />
          <PasswordInput label={first ? "Password again" : "New password again"} autoComplete="new-password" value={again}
            error={mismatch ? "The two don't match." : undefined}
            onChange={(e) => setAgain(e.currentTarget.value)} />
          {error && <Text size="sm" c="red">{error}</Text>}
          <Text size="xs" c="dimmed">Other places you're signed in will be signed out.</Text>
          <Group justify="flex-end" mt="md">
            <Button variant="default" onClick={close}>Cancel</Button>
            <Button type="submit" loading={busy}
              disabled={(!first && !current) || next.length < 8 || again !== next}>
              {first ? "Set password" : "Change password"}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
