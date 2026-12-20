import { useEffect, useState } from "react";
import {
  Alert, Badge, Button, Checkbox, Group, Modal, SegmentedControl, Stack, Table, Text, TextInput, Textarea,
} from "@mantine/core";
import {
  IconAlertTriangle, IconEye, IconInfoCircle, IconPencil, IconPlayerStop, IconPlus, IconSpeakerphone,
} from "@tabler/icons-react";
import { api, ApiError } from "../../api/client";
import { Head, InfoRow, Section } from "../../components/Details";
import { ListFoot } from "../../components/ListFoot";
import { NOTICES_CHANGED, NoticeDialog } from "../../components/Notices";
import { ScreenState, type LoadState } from "../../components/ScreenState";
import { dateTime } from "../../lib/format";
import { messageFor } from "../../lib/messages";
import type { AdminNotice, List, NoticeKind, NoticePlacement } from "../../api/types";
import {
  ConfirmModal, DetailsToggle, PlainTh, StateRow, useDetailsPane, useSend, type Confirm,
} from "./parts";
import { useListSelection } from "./useListSelection";

/**
 * Admin › Notices: writes what people should be told. A notice shows as a dialog after sign-in
 * (popup) or a bar above the document list (banner); read and dismissed are remembered per
 * person in the browser. Storage and balance alerts are raised by Sergo itself, so they are
 * not here.
 */

type When = "live" | "scheduled" | "ended";
const whenOf = (n: AdminNotice, now = Date.now()): When =>
  Date.parse(n.starts_at) > now ? "scheduled" : n.ends_at && Date.parse(n.ends_at) <= now ? "ended" : "live";
const WHEN: Record<When, { label: string; color: string }> = {
  live: { label: "Showing", color: "green" },
  scheduled: { label: "Scheduled", color: "accent" },
  ended: { label: "Ended", color: "gray" },
};
const PLACEMENT: Record<NoticePlacement, string> = {
  both: "Pop-up and banner", popup: "Pop-up", banner: "Banner",
};

function KindIcon({ kind }: { kind: NoticeKind }) {
  return kind === "warning"
    ? <IconAlertTriangle size={20} stroke={1.6} className="row-icon" color="var(--notice-warn-icon)" />
    : <IconInfoCircle size={20} stroke={1.6} className="row-icon" />;
}

/** "Nov 12 – Nov 15", with the year when it is not this year. Short enough that two dates fit
 *  the list column uncut. */
function day(iso: string): string {
  const d = new Date(iso);
  const thisYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", ...(thisYear ? {} : { year: "numeric" }) });
}
const period = (n: AdminNotice) => n.ends_at ? `${day(n.starts_at)} – ${day(n.ends_at)}` : `From ${day(n.starts_at)}`;

// A datetime-local field speaks local time without a zone: ISO (Z) when sending, local time
// when receiving
function toLocalInput(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const p = (x: number) => String(x).padStart(2, "0");
  const day = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  return `${day}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
const fromLocalInput = (v: string) => (v ? new Date(v).toISOString() : null);

type Draft = {
  id: string | null; title: string; body: string; kind: NoticeKind;
  popup: boolean; banner: boolean; audience: "all" | "admins";
  link_url: string; link_label: string; starts: string; ends: string;
};
const blank: Draft = {
  id: null, title: "", body: "", kind: "info", popup: true, banner: true, audience: "all",
  link_url: "", link_label: "", starts: "", ends: "",
};
const draftOf = (n: AdminNotice): Draft => ({
  id: n.id, title: n.title, body: n.body, kind: n.kind,
  popup: n.placement !== "banner", banner: n.placement !== "popup", audience: n.audience,
  link_url: n.link_url ?? "", link_label: n.link_label ?? "",
  starts: toLocalInput(n.starts_at), ends: toLocalInput(n.ends_at),
});

export default function AdminNotices() {
  const { selected, pick, clearOnEmpty } = useListSelection("view");
  const [items, setItems] = useState<AdminNotice[]>([]);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [detailsOpen, setDetailsOpen] = useDetailsPane();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [preview, setPreview] = useState<AdminNotice | null>(null);
  const [confirming, setConfirming] = useState<Confirm | null>(null);

  const reload = () => api<List<AdminNotice>>("/admin/notices").then((r) => {
    setItems(r.items);
    // Reload my own notices too, so the admin sees the bar or dialog right after writing
    window.dispatchEvent(new Event(NOTICES_CHANGED));
  });
  const load = () => reload().then(() => setState("ready"))
    .catch((e) => { setError(messageFor(e)); setState("error"); });
  useEffect(() => { load(); }, []);
  const { busy, send } = useSend(reload);

  const current = items.find((n) => n.id === selected);
  const live = items.filter((n) => whenOf(n) === "live").length;
  const footText = state !== "ready" ? "" : items.length === 0 ? "Nothing here"
    : `${items.length} ${items.length === 1 ? "notice" : "notices"} · ${live} showing`;

  const endNow = (n: AdminNotice) => send(`/admin/notices/${n.id}`, "PATCH",
    { ends_at: new Date().toISOString() }, "Ended — nobody sees it any more.");

  return (
    <>
      <div className="drive">
        <section className="list-pane">
          <div className="list-head">
            <h1 className="list-title">Notices</h1>
            <div style={{ flex: 1 }} />
            <Button radius="xl" leftSection={<IconPlus size={18} stroke={2.2} />} className="new-button"
              onClick={() => setDraft(blank)}>
              New notice
            </Button>
            <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen(!detailsOpen)} />
          </div>

          <div className="list-scroll" onClick={clearOnEmpty}>
            <Table verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
              className="drive-table keys-table" role="grid">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th style={{ width: 32 }} />
                  <PlainTh label="Title" />
                  <PlainTh label="State" w={110} className="col-reads" />
                  <PlainTh label="Shows as" w={150} className="col-owner" />
                  <PlainTh label="For" w={90} className="col-used" />
                  <PlainTh label="When" w={170} className="col-keys" />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {state === "ready" && items.map((n) => { const w = WHEN[whenOf(n)]; return (
                  <Table.Tr key={n.id} className={"drive-row" + (selected === n.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === n.id} aria-label={`Notice ${n.title}`}
                    onClick={() => pick(n.id)} onDoubleClick={() => setDraft(draftOf(n))}
                    onKeyDown={(e) => { if (e.key === "Enter") setDraft(draftOf(n)); }}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <KindIcon kind={n.kind} />
                        <Text size="sm" fw={500} truncate>{n.title}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-reads">
                      <Badge size="sm" variant="light" color={w.color}>{w.label}</Badge>
                    </Table.Td>
                    <Table.Td className="col-owner">
                      <Text size="sm" c="dimmed" truncate>{PLACEMENT[n.placement]}</Text>
                    </Table.Td>
                    <Table.Td className="col-used">
                      <Text size="sm" c="dimmed">{n.audience === "admins" ? "Admins" : "Everyone"}</Text>
                    </Table.Td>
                    <Table.Td className="col-keys">
                      <Text size="sm" c="dimmed" truncate>{period(n)}</Text>
                    </Table.Td>
                  </Table.Tr>
                ); })}
                {(state !== "ready" || items.length === 0) && (
                  <StateRow cols={5} state={state} error={error} onRetry={load}
                    errorTitle="Couldn't load notices"
                    empty={<ScreenState status="empty" plain
                      icon={<IconSpeakerphone size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                      title="No notices yet"
                      hint={"Write one with New notice — it shows after people sign in, above their "
                        + "documents, or both."} />} />
                )}
              </Table.Tbody>
            </Table>
          </div>

          <ListFoot text={footText} />
        </section>

        {detailsOpen && (
          <aside className="details-pane" aria-label="Details">
            {current ? (
              <NoticeDetails n={current} busy={busy} onClose={() => setDetailsOpen(false)}
                onEdit={() => setDraft(draftOf(current))}
                onPreview={() => setPreview(current)}
                onEnd={() => setConfirming({
                  title: "End this notice now?", action: "End now", danger: false,
                  body: "It comes off the pop-up and the banner for everyone. It stays here, so you can "
                    + "extend it later.",
                  run: () => { endNow(current); },
                })}
                onDelete={() => setConfirming({
                  title: `Delete “${current.title}”?`, action: "Delete",
                  body: "It disappears for everyone and from this list. The audit log keeps that it existed.",
                  run: () => { send(`/admin/notices/${current.id}`, "DELETE", undefined, "Notice deleted.")
                    .then((ok) => ok && pick(null)); },
                })} />
            ) : (
              <Stack gap={0} className="details-stack">
                <Head icon={<IconSpeakerphone size={20} stroke={1.6} />} name="Notices"
                  onClose={() => setDetailsOpen(false)} />
                <Section rule={false}>
                  <Text size="sm" c="dimmed">
                    A pop-up opens once, the next time someone opens Sergo. A banner sits above their documents until
                    they close it. Each browser remembers what it has shown, so on another computer a notice shows once
                    more.
                  </Text>
                </Section>
                <Section>
                  <Text size="sm" c="dimmed">
                    Storage and credit warnings aren't written here — Sergo shows those itself, in the same banner.
                  </Text>
                </Section>
              </Stack>
            )}
          </aside>
        )}
      </div>

      <ConfirmModal c={confirming} onClose={() => setConfirming(null)} />
      <NoticeModal draft={draft} busy={busy} onChange={setDraft} onClose={() => setDraft(null)}
        send={send} onSaved={(id) => { setDraft(null); if (id) pick(id); }} />
      {preview && (
        <NoticeDialog notices={[{ ...preview, dismissible: true }]} onDone={() => setPreview(null)} />
      )}
    </>
  );
}

function NoticeDetails({ n, busy, onClose, onEdit, onPreview, onEnd, onDelete }: {
  n: AdminNotice; busy: boolean; onClose: () => void; onEdit: () => void; onPreview: () => void;
  onEnd: () => void; onDelete: () => void;
}) {
  const when = whenOf(n);
  return (
    <Stack gap={0} className="details-stack">
      <Head name={n.title}
        icon={n.kind === "warning"
          ? <IconAlertTriangle size={20} stroke={1.6} /> : <IconInfoCircle size={20} stroke={1.6} />} onClose={onClose}
        meta={<Badge size="sm" variant="light" color={WHEN[when].color}>{WHEN[when].label}</Badge>} />
      <Section rule={false}>
        <Group gap={8}>
          <Button variant="default" radius="xl" size="xs" leftSection={<IconPencil size={15} stroke={1.8} />}
            onClick={onEdit}>
            Edit
          </Button>
          <Button variant="default" radius="xl" size="xs" leftSection={<IconEye size={15} stroke={1.8} />}
            onClick={onPreview}>
            Preview
          </Button>
          {when !== "ended" && (
            <Button variant="default" radius="xl" size="xs" leftSection={<IconPlayerStop size={15} stroke={1.8} />}
              disabled={busy} onClick={onEnd}>
              End now
            </Button>
          )}
        </Group>
      </Section>
      {n.body && (
        <Section title="Text">
          <Text size="sm" style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{n.body}</Text>
        </Section>
      )}
      <Section title="Details">
        <Stack gap="sm">
          <InfoRow label="Kind"><Text size="sm">{n.kind === "warning" ? "Warning" : "Info"}</Text></InfoRow>
          <InfoRow label="Shows as"><Text size="sm">{PLACEMENT[n.placement]}</Text></InfoRow>
          <InfoRow label="For"><Text size="sm">{n.audience === "admins" ? "Admins only" : "Everyone"}</Text></InfoRow>
          <InfoRow label="Starts"><Text size="sm">{dateTime(n.starts_at)}</Text></InfoRow>
          <InfoRow label="Ends">
            <Text size="sm">{n.ends_at ? dateTime(n.ends_at) : "When you delete it"}</Text>
          </InfoRow>
          {n.link_url && (
            <InfoRow label="Link">
              <Text size="sm" style={{ wordBreak: "break-all" }}>{n.link_label} — {n.link_url}</Text>
            </InfoRow>
          )}
          <InfoRow label="Written by">
            <Text size="sm">{n.created_by?.name ?? "Someone who left"} · {dateTime(n.created_at)}</Text>
          </InfoRow>
        </Stack>
      </Section>
      <Section>
        <Button variant="light" color="red" radius="xl" size="xs" disabled={busy} onClick={onDelete}>
          Delete notice
        </Button>
      </Section>
    </Stack>
  );
}

function NoticeModal({ draft: d, busy, onChange, onClose, send, onSaved }: {
  draft: Draft | null;
  busy: boolean;
  onChange: (d: Draft) => void;
  onClose: () => void;
  send: <T = true>(path: string, method: string, body?: unknown, done?: string,
    fail?: (e: unknown) => boolean) => Promise<T | null>;
  onSaved: (id: string | null) => void;
}) {
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { setError(null); }, [d === null]);
  if (!d) return <Modal opened={false} onClose={onClose}>{null}</Modal>;
  const set = (patch: Partial<Draft>) => onChange({ ...d, ...patch });

  async function save() {
    if (!d) return;
    setError(null);
    const body = {
      title: d.title, body: d.body, kind: d.kind, audience: d.audience,
      placement: d.popup && d.banner ? "both" : d.popup ? "popup" : "banner",
      link_url: d.link_url.trim() || null, link_label: d.link_label.trim() || null,
      // A new notice with this left empty starts now: the server decides
      ...(d.starts || d.id ? { starts_at: fromLocalInput(d.starts) ?? new Date().toISOString() } : {}),
      ends_at: fromLocalInput(d.ends),
    };
    const res = await send<AdminNotice>(
      d.id ? `/admin/notices/${d.id}` : "/admin/notices", d.id ? "PATCH" : "POST", body,
      d.id ? "Saved." : "Notice added.",
      // The server says what is wrong per field: show it without closing the dialog
      (e) => {
        if (!(e instanceof ApiError) || e.status !== 422) return false;
        setError(e.message);
        return true;
      });
    if (res) onSaved(d.id ? null : res.id);
  }

  return (
    <Modal opened onClose={onClose} title={d.id ? "Edit notice" : "New notice"} size="lg">
      <Stack gap="sm">
        <TextInput label="Title" value={d.title} data-autofocus maxLength={120}
          placeholder="Scheduled maintenance on Sat, Nov 15"
          onChange={(e) => set({ title: e.currentTarget.value })} />
        <Textarea label="Text" autosize minRows={4} maxRows={12} maxLength={2000} value={d.body}
          description="Leave a blank line between paragraphs. Start a line with “- ” for a list."
          onChange={(e) => set({ body: e.currentTarget.value })} />
        <Group grow align="flex-start">
          <Stack gap={4}>
            <Text size="sm" fw={500}>Kind</Text>
            <SegmentedControl size="xs" radius="xl" value={d.kind}
              onChange={(v) => set({ kind: v as NoticeKind })}
              data={[{ value: "info", label: "Info" }, { value: "warning", label: "Warning" }]} />
          </Stack>
          <Stack gap={4}>
            <Text size="sm" fw={500}>For</Text>
            <SegmentedControl size="xs" radius="xl" value={d.audience}
              onChange={(v) => set({ audience: v as Draft["audience"] })}
              data={[{ value: "all", label: "Everyone" }, { value: "admins", label: "Admins only" }]} />
          </Stack>
        </Group>
        <Stack gap={6}>
          <Text size="sm" fw={500}>Shows as</Text>
          <Checkbox label="Pop-up — once, the next time someone opens Sergo" checked={d.popup}
            onChange={(e) => set({ popup: e.currentTarget.checked })} />
          <Checkbox label="Banner above their documents — until they close it" checked={d.banner}
            onChange={(e) => set({ banner: e.currentTarget.checked })} />
        </Stack>
        <Group grow align="flex-start">
          <TextInput label="Link (optional)" placeholder="https://… or /search" value={d.link_url}
            onChange={(e) => set({ link_url: e.currentTarget.value })} />
          <TextInput label="Link text" placeholder="Learn more" maxLength={40} value={d.link_label}
            disabled={!d.link_url.trim()} onChange={(e) => set({ link_label: e.currentTarget.value })} />
        </Group>
        <Group grow align="flex-start">
          <TextInput type="datetime-local" label="Starts" value={d.starts}
            description={d.id ? undefined : "Leave empty to start now"}
            onChange={(e) => set({ starts: e.currentTarget.value })} />
          <TextInput type="datetime-local" label="Ends" value={d.ends}
            description="Leave empty to keep it up until you delete it"
            onChange={(e) => set({ ends: e.currentTarget.value })} />
        </Group>
        {d.id && (
          <Text size="xs" c="dimmed">
            People who already saw it won't see it again. To tell everyone again, write a new notice.
          </Text>
        )}
        {error && <Alert color="red" variant="light">{error}</Alert>}
        <Group justify="flex-end" mt="md">
          <Button variant="default" onClick={onClose}>Cancel</Button>
          <Button loading={busy} onClick={save} disabled={!d.title.trim() || (!d.popup && !d.banner)}>
            {d.id ? "Save" : "Add notice"}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
