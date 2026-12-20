import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Badge, Button, Group, Modal, NumberInput, SegmentedControl, Stack, Switch, Table, Text } from "@mantine/core";
import { IconAdjustments } from "@tabler/icons-react";
import { api } from "../../api/client";
import { money, plural } from "../../lib/format";
import { messageFor } from "../../lib/messages";
import { ScreenState, type LoadState } from "../../components/ScreenState";
import { toast } from "../../lib/toast";
import { Head, InfoRow, Section } from "../../components/Details";
import { ListFoot } from "../../components/ListFoot";
import { DetailsToggle, PlainTh, StateRow, useDetailsPane } from "./parts";
import { DocsLink } from "../../components/DocsLink";
import type { InstallSettings, InstallValues } from "../../api/types";
import "../../components/list.css";
import { onEmptySpace } from "../../lib/list";

type Field = keyof InstallValues;
type Value = InstallValues[Field];

const SIGNUP: Record<string, string> = { off: "Off", approval: "By approval", open: "Open" };
const PEOPLE: Record<string, string> = { directory: "By name", exact: "Exact username" };
const SIGN_IN: Record<string, string> = { password: "Password", email: "Email code" };
/** Fields that only work with email. If one is on but email is not set up, "no email set up"
 *  is appended. */
const needsMail = (f: Field, v: InstallValues) => (f === "verify_email" && v.verify_email) || (f === "sign_in" && v.sign_in === "email");


/** The settings on screen: label, environment variable, description, and how a value reads.
 *  Same fields as install.FIELDS on the server. */
const FIELDS: { key: Field; label: string; env: string; about: string;
  show: (v: Value, all: InstallValues) => string;
  min?: number; max?: number; unit?: string;
  /** Amounts in the credit unit: decimals allowed, and the unit comes from credit_unit */
  credit?: boolean;
  /** For choice fields: value → display text */
  choices?: Record<string, string>;
  /** For fields where lowering the value deletes past data: the question asked before saving */
  shrinks?: string }[] = [
  { key: "signup", label: "Sign-up", env: "SERGO_SIGNUP",
    about: "Whether people can ask for an account on the sign-in page. By approval, they wait in Users › Waiting until you decide.",
    show: (v) => SIGNUP[String(v)] ?? String(v), choices: SIGNUP },
  { key: "verify_email", label: "Confirm email at sign-up", env: "SERGO_VERIFY_EMAIL",
    about: "People sign up with an email address and open the link sent there before their account exists. Needs email (SERGO_SMTP_HOST) — without it, this does nothing.",
    show: (v) => (v ? "On" : "Off") },
  { key: "sign_in", label: "Sign in with", env: "SERGO_SIGN_IN",
    about: "Email code: people enter their email and the 6-digit code (or link) sent there — no password needed. A new address gets an account when sign-up allows it, so the password sign-up page goes away. Anyone can still set a password in Account. Needs email (SERGO_SMTP_HOST) — without it, everyone uses a password.",
    show: (v) => SIGN_IN[String(v)] ?? String(v), choices: SIGN_IN },
  { key: "require_name", label: "Ask for a name at sign-up", env: "SERGO_REQUIRE_NAME",
    about: "New accounts must give a name. With email codes, it's asked right after the first code. Off, the name is optional and an account without one goes by its username.",
    show: (v) => (v ? "Required" : "Optional") },
  { key: "people_search", label: "Find people", env: "SERGO_PEOPLE_SEARCH",
    about: "How people find someone to share a folder or file with. By name lists everyone whose name or username has what they type — fine when everyone knows each other. Exact username finds someone only from their whole username or email, so people who sign up on their own can't list everyone else. Admins always search by name.",
    show: (v) => PEOPLE[String(v)] ?? String(v), choices: PEOPLE },
  { key: "session_hours", label: "Stay signed in for", env: "SERGO_SESSION_TTL_HOURS", min: 1, max: 720, unit: "hours",
    about: "How long a sign-in lasts. Applies to new sign-ins.", show: (v) => plural(Number(v), "hour") },
  { key: "max_file_mb", label: "Largest file", env: "SERGO_MAX_FILE_MB", min: 1, max: 1000, unit: "MB",
    about: "The biggest single file anyone can upload, admins included.", show: (v) => `${Number(v).toLocaleString()} MB` },
  { key: "user_storage_mb", label: "Storage per person", env: "SERGO_USER_STORAGE_MB", min: 0, max: 10_000_000, unit: "MB",
    about: "How much the files each person uploads can add up to. Files in the trash count until they're removed for good. 0 means no limit. Admins aren't limited.",
    show: (v) => (v === 0 ? "No limit" : `${Number(v).toLocaleString()} MB`) },
  { key: "original_on_demand", label: "Load originals on request", env: "SERGO_ORIGINAL_ON_DEMAND",
    about: "When on, a document's page shows the original file only after someone asks for it. Helps with large scans on slow connections.",
    show: (v) => (v ? "On" : "Off") },
  { key: "trash_days", label: "Keep the trash for", env: "SERGO_TRASH_RETENTION_DAYS", min: 1, max: 3650, unit: "days",
    about: "After this, deleted files and folders are removed for good.", show: (v) => plural(Number(v), "day"),
    shrinks: "Files and folders in the trash longer than this are removed for good at the next cleanup." },
  { key: "audit_days", label: "Keep the audit log for", env: "SERGO_AUDIT_RETENTION_DAYS", min: 0, max: 36500, unit: "days",
    about: "Older entries are removed. 0 keeps everything.", show: (v) => (v === 0 ? "Forever" : plural(Number(v), "day")),
    shrinks: "Entries older than this are removed for good at the next cleanup." },
  { key: "credit_unit", label: "Credit unit", env: "SERGO_CREDIT_UNIT",
    about: "How credit amounts are shown. There is no conversion — enter model prices in this unit. Changing it relabels existing balances.",
    show: (v) => (v === "cr" ? "Credits (cr)" : String(v)) },
  { key: "margin_percent", label: "Margin on model prices", env: "SERGO_CREDIT_MARGIN", min: 0, max: 500, unit: "%",
    about: "Added to each model's cost to set what people are charged. Failed work isn't charged, and this covers it. A model can set its own.",
    show: (v) => `${v}%` },
  { key: "signup_credit", label: "Credit for new accounts", env: "SERGO_SIGNUP_CREDIT", min: 0, max: 1000, credit: true,
    about: "Given once when a new account becomes active — at sign-up when it's open, or when you approve it. Lets people try model presets before you grant anything. 0 gives none.",
    show: (v, all) => (v === 0 ? "None" : money(Number(v), all.credit_unit)) },
];

/**
 * Admin › Settings: installation settings. Environment variables are the defaults, and edits
 * made here win. One field per row; select one to edit it in the details pane. "Use the
 * default" returns the field to its environment variable value.
 */
export default function AdminSettings() {
  const [params, setParams] = useSearchParams();
  const selected = params.get("select") as Field | null;
  const [data, setData] = useState<InstallSettings | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [detailsOpen, setDetailsOpen] = useDetailsPane();

  const load = () =>
    api<InstallSettings>("/admin/settings")
      .then((d) => { setData(d); setState("ready"); })
      .catch((e) => { setError(messageFor(e)); setState("error"); });
  useEffect(() => { load(); }, []);

  const pick = (k: Field | null) => {
    const p = new URLSearchParams(params);
    if (k) p.set("select", k); else p.delete("select");
    setParams(p, { replace: true });
  };

  /** Only the field sent changes. null means back to the environment variable. */
  async function save(k: Field, v: Value | null) {
    try {
      setData(await api<InstallSettings>("/admin/settings", { method: "PATCH", body: JSON.stringify({ [k]: v }) }));
      toast(v === null ? "Back to the default." : "Saved.", "ok");
    } catch (e) {
      toast(messageFor(e));
    }
  }

  const field = selected ? FIELDS.find((f) => f.key === selected) : undefined;

  return (
    <div className="drive">
      <section className="list-pane">
        <div className="list-head">
          <h1 className="list-title">Settings</h1>
          <div style={{ flex: 1 }} />
          <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen(!detailsOpen)} />
        </div>
        <div className="list-scroll"
          onClick={onEmptySpace(() => pick(null))}>
          <Table verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
            className="drive-table keys-table" role="grid">
            <Table.Thead>
              <Table.Tr>
                <Table.Th style={{ width: 32 }} />
                <PlainTh label="Setting" />
                <PlainTh label="Value" w={180} />
                <PlainTh label="Set by" w={120} className="col-owner" />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {state === "ready" && data && FIELDS.map((f) => {
                const changed = data.changed.includes(f.key);
                return (
                  <Table.Tr key={f.key} className={"drive-row" + (selected === f.key ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === f.key} aria-label={`Setting ${f.label}`}
                    onClick={() => pick(f.key)}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconAdjustments size={20} stroke={1.6} className="row-icon" />
                        <Text size="sm" fw={500} truncate>{f.label}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">
                        {f.show(data.values[f.key], data.values)}
                        {needsMail(f.key, data.values) && !data.mail && (
                          <Text span size="sm" c="dimmed"> · no email set up</Text>
                        )}
                      </Text>
                    </Table.Td>
                    <Table.Td className="col-owner">
                      {/* Variable names are long and get cut off in the list: Default in the
                          details pane shows them */}
                      {changed ? <Badge size="sm" variant="light" color="accent">Set here</Badge>
                        : <Text size="sm" c="dimmed" title={f.env}>Default</Text>}
                    </Table.Td>
                  </Table.Tr>
                );
              })}
              {state !== "ready" && (
                <StateRow cols={3} state={state} error={error} onRetry={load} errorTitle="Couldn't load settings"
                  empty={<ScreenState status="empty" plain title="No settings" />} />
              )}
            </Table.Tbody>
          </Table>
        </div>
        <ListFoot text={data ? `${data.changed.length} of ${FIELDS.length} set here` : ""} />
      </section>

      {detailsOpen && (
        <aside className="details-pane" aria-label="Details">
          {field && data ? (
            <SettingDetails key={field.key} f={field} data={data} onSave={(v) => save(field.key, v)}
              onClose={() => setDetailsOpen(false)} />
          ) : (
            <Stack gap={0} className="details-stack">
              <Head icon={<IconAdjustments size={20} stroke={1.6} />} name="Settings" onClose={() => setDetailsOpen(false)} />
              <Section rule={false}>
                <Text size="sm" c="dimmed">
                  How this install behaves. Each setting starts from its environment variable; what you set here
                  wins, and "Use the default" goes back to the variable. Changes apply right away.
                </Text>
                <DocsLink page="settings/">Every setting and its variable in the docs</DocsLink>
              </Section>
            </Stack>
          )}
        </aside>
      )}
    </div>
  );
}

/** For fields where 0 means "forever" (audit_days), 0 is the longest value. */
const keeps = (v: number) => (v === 0 ? Infinity : v);

function SettingDetails({ f, data, onSave, onClose }: {
  f: (typeof FIELDS)[number]; data: InstallSettings; onSave: (v: Value | null) => Promise<void>; onClose: () => void;
}) {
  const [draft, setDraft] = useState<Value>(data.values[f.key]);
  const [busy, setBusy] = useState(false);
  // The value being confirmed before saving. null is Use the default.
  const [asking, setAsking] = useState<{ v: Value | null } | null>(null);
  useEffect(() => { setDraft(data.values[f.key]); }, [data, f.key]);
  const changed = data.changed.includes(f.key);
  const dirty = draft !== data.values[f.key];
  const run = async (v: Value | null) => { setBusy(true); try { await onSave(v); } finally { setBusy(false); } };
  // Do not let the field silently clamp an out-of-range value: keep it and say so
  const numeric = f.min !== undefined;
  const outOfRange = numeric && (typeof draft !== "number" || draft < f.min! || draft > f.max!);
  const shrinking = (v: Value | null) => !!f.shrinks
    && keeps(Number(v ?? data.defaults[f.key])) < keeps(Number(data.values[f.key]));
  const save = (v: Value | null) => (shrinking(v) ? setAsking({ v }) : run(v));

  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconAdjustments size={20} stroke={1.6} />} name={f.label} onClose={onClose} />
      <Section rule={false}><Text size="sm" c="dimmed">{f.about}</Text></Section>
      {f.key === "verify_email" && !data.mail && (
        <Section rule={false}>
          <Text size="sm">This install can't send email yet, so sign-ups aren't confirmed.</Text>
        </Section>
      )}
      {f.key === "sign_in" && !data.mail && (
        <Section rule={false}>
          <Text size="sm">This install can't send email yet, so everyone signs in with a password.</Text>
        </Section>
      )}
      <Section title="Value">
        <Stack gap={12}>
          {f.choices ? (
            <SegmentedControl size="xs" fullWidth value={String(draft)} onChange={(v) => setDraft(v as Value)}
              data={Object.entries(f.choices).map(([value, label]) => ({ value, label }))} />
          ) : f.key === "credit_unit" ? (
            <SegmentedControl size="xs" fullWidth value={String(draft)} onChange={(v) => setDraft(v as Value)}
              data={["$", "₩", "€", "cr"].map((u) => ({ value: u, label: u }))} />
          ) : typeof data.defaults[f.key] === "boolean" ? (
            <Switch checked={!!draft} onChange={(e) => setDraft(e.currentTarget.checked)} label={draft ? "On" : "Off"} />
          ) : (
            <NumberInput size="sm" min={f.min} max={f.max} clampBehavior="none" allowDecimal={!!f.credit}
              rightSection={<Text size="xs" c="dimmed" pr={8}>{f.credit ? data.values.credit_unit : f.unit}</Text>}
              rightSectionWidth={56}
              error={outOfRange ? `Use ${f.min} to ${f.max}` : undefined}
              value={typeof draft === "number" ? draft : ""}
              onChange={(v) => setDraft(typeof v === "number" ? v : ("" as Value))} />
          )}
          <Group justify="flex-end" gap="xs">
            <Button size="xs" radius="xl" loading={busy} disabled={!dirty || outOfRange} onClick={() => save(draft)}>
              Save
            </Button>
          </Group>
        </Stack>
      </Section>
      <Section title="Default">
        <Stack gap={10}>
          <InfoRow label={f.env}><Text size="sm">{f.show(data.defaults[f.key], data.values)}</Text></InfoRow>
          {changed && (
            <Button size="xs" radius="xl" variant="default" loading={busy} style={{ alignSelf: "center" }}
              onClick={() => save(null)}>
              Use the default
            </Button>
          )}
        </Stack>
      </Section>
      <Modal opened={!!asking} onClose={() => setAsking(null)}
        title={asking ? `${f.label} ${f.show(asking.v ?? data.defaults[f.key], data.values)}?` : ""}>
        <Text size="sm">{f.shrinks} This can't be undone.</Text>
        <Group justify="flex-end" mt="lg" gap="xs">
          <Button variant="default" onClick={() => setAsking(null)}>Cancel</Button>
          <Button color="red" onClick={() => { const a = asking; setAsking(null); if (a) run(a.v); }}>Save</Button>
        </Group>
      </Modal>
    </Stack>
  );
}
