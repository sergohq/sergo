import { useEffect, useState } from "react";
import {
  Badge, Button, Group, Modal, NumberInput, SegmentedControl, Select, Stack, Table, TagsInput, Text,
  TextInput, Textarea,
} from "@mantine/core";
import { IconPencil, IconPlus, IconRoute, IconStack2 } from "@tabler/icons-react";
import { ApiError, api } from "../../api/client";
import { extList } from "../../lib/format";
import { messageFor, messageForCode } from "../../lib/messages";
import { OptionFields, optionLabel } from "../../components/OptionFields";
import { ScreenState, type LoadState } from "../../components/ScreenState";
import type {
  AdminPreset, Availability, DefaultRule, List, PresetRule, Processor, ProcessorList, Ref,
} from "../../api/types";
import { Head, InfoRow, Section } from "../../components/Details";
import { ListFoot } from "../../components/ListFoot";
import {
  ConfirmModal, DetailsToggle, PlainTh, StateRow, useDetailsPane, useSend, type Confirm,
} from "./parts";
import { useListSelection } from "./useListSelection";
import "../../components/list.css";

/** A rule group being edited. index null means a new group. */
interface RuleDraft {
  index: number | null;
  formats: string[];
  read_as: string | null;
  processor_id: string;
  options: Record<string, unknown>;
}

/** A preset being edited. The id is entered only for a new one. idError is why the server
 *  rejected the id. */
interface PresetDraft {
  isNew: boolean; id: string; name: string; description: string; position: number; idError?: string;
}

/** Same rule as ID in routes/admin/presets.py of the api, checked at the field before sending. */
const PRESET_ID = /^[a-z0-9][a-z0-9-]*$/;

const readsText = (r: Pick<PresetRule, "read_as">) => (r.read_as ? `.${r.read_as} rendition` : "The original");
const optionsText = (o: Record<string, unknown>) =>
  Object.entries(o).map(([k, v]) => `${optionLabel(k)} ${String(v)}`).join(" · ");
/** Row key. Within one preset a format is in only one group, so the format list is the key. */
const keyOf = (r: PresetRule) => r.formats.join(",");
/** A deleted processor has no name: show at least its id. */
const procName = (r: { processor: Ref }) => r.processor.name ?? r.processor.id;
type RuleFields = Pick<RuleDraft, "formats" | "read_as" | "processor_id" | "options">;
/** Rule as received → body to send, without what the server added (names, origin…). */
const fieldsOf = (r: PresetRule): RuleFields =>
  ({ formats: r.formats, read_as: r.read_as, processor_id: r.processor.id, options: r.options });
/** Drops the index used while editing. */
const ruleBody = (r: RuleFields): RuleFields =>
  ({ formats: r.formats, read_as: r.read_as, processor_id: r.processor_id, options: r.options });
const bodyOf = (rules: PresetRule[]) => ({ rules: rules.map(fieldsOf) });

/**
 * Admin › Processing presets: the presets users choose in the process dialog, and their rules.
 * A rule says, per format, which processor reads what (the original or a rendition) with which
 * options; formats processed the same way are grouped into one row. Only rows whose processor
 * uses a model go through estimates and credits, so a preset can mix in free rows. A processing
 * job copies what it needs when queued, so edits here leave queued jobs running as they were.
 *
 * Of the presets the installation suggests (Basic, Standard (AI)), only edits are stored on the
 * server. An edited rule shows as Changed, next to the suggested value and Use the default.
 * Untouched ones follow the new defaults after an upgrade.
 */
/** Who can use it: off, admins only (hidden while testing), everyone. */
const AVAILABILITY: { value: Availability; label: string }[] = [
  { value: "off", label: "Off" }, { value: "admins", label: "Admins only" }, { value: "all", label: "Everyone" },
];
const AVAILABILITY_DONE: Record<Availability, (label: string) => string> = {
  off: (l) => `${l} turned off.`, admins: (l) => `${l} is for admins only.`, all: (l) => `${l} is open to everyone.`,
};

export default function AdminPresets() {
  const { view: presetParam, selected, nav, pick, clearOnEmpty } = useListSelection("preset");
  const [presets, setPresets] = useState<AdminPreset[] | null>(null);
  const [procs, setProcs] = useState<Processor[]>([]);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [detailsOpen, setDetailsOpen] = useDetailsPane();
  const [rule, setRule] = useState<RuleDraft | null>(null);
  const [presetDraft, setPresetDraft] = useState<PresetDraft | null>(null);
  const [confirming, setConfirming] = useState<Confirm | null>(null);
  const reload = () => api<List<AdminPreset>>("/admin/presets").then((r) => setPresets(r.items));
  const { busy, send } = useSend(reload);

  const load = () =>
    Promise.all([api<List<AdminPreset>>("/admin/presets"), api<ProcessorList>("/admin/processors")])
      .then(([p, l]) => { setPresets(p.items); setProcs(l.processors); setState("ready"); })
      .catch((e) => { setError(messageFor(e)); setState("error"); });
  useEffect(() => { load(); }, []);

  const preset = presets?.find((p) => p.id === presetParam) ?? presets?.[0];
  const rules = preset?.rules ?? [];
  const current = rules.find((r) => keyOf(r) === selected);

  async function saveRule() {
    if (!rule || !preset) return;
    const next = bodyOf(rules).rules;
    if (rule.index === null) next.push(ruleBody(rule));
    else next[rule.index] = ruleBody(rule);
    const saved = await send<AdminPreset>(`/admin/presets/${preset.id}/rules`, "PUT", { rules: next },
      "Saved. Jobs queued from now on use it.");
    if (!saved) return;
    // The server normalizes formats (lowercase, sorted), so the key can change: find the rule in
    // what came back and select it
    const got = saved.rules.find((r) => r.formats.some((f) => rule.formats.includes(f)));
    pick(got ? keyOf(got) : null);
    setRule(null);
  }

  const removeRule = (r: PresetRule) => preset && send(`/admin/presets/${preset.id}/rules`, "PUT",
    bodyOf(rules.filter((x) => keyOf(x) !== keyOf(r))), "Rule removed.").then((ok) => ok && pick(null));

  async function savePreset() {
    if (!presetDraft) return;
    const { name, description, position } = presetDraft;
    const body = { name, description, position };
    const ok = presetDraft.isNew
      ? await send("/admin/presets", "POST", { id: presetDraft.id, ...body },
        "Preset added — only admins see it until you open it to everyone.", (e) => {
          // A failure that another id fixes: keep the modal open and show it at the Id field
          if (!(e instanceof ApiError) || !["invalid_preset_id", "preset_exists"].includes(e.code)) return false;
          setPresetDraft((d) => d && { ...d, idError: messageFor(e) });
          return true;
        })
      : await send(`/admin/presets/${presetDraft.id}`, "PATCH", body, "Saved.");
    if (ok) { if (presetDraft.isNew) nav({ view: presetDraft.id }); setPresetDraft(null); }
  }

  /** Discards the edits and returns to the suggested values. formats null: the whole preset. */
  const useDefault = (formats: string[] | null) => preset && send(
    `/admin/presets/${preset.id}/use-default`, "POST", { formats },
    formats ? `Back to the default for ${extList(formats)}.` : `${preset.name} is back to the default.`);

  const footText = state !== "ready" ? "" : rules.length === 0 ? "Nothing here"
    : `${rules.length} ${rules.length === 1 ? "rule" : "rules"} · ${rules.reduce((n, r) => n + r.formats.length, 0)} file types`;

  return (
    <>
      <div className="drive">
        <section className="list-pane">
          <div className="list-head">
            <h1 className="list-title">Processing presets</h1>
            <div style={{ flex: 1 }} />
            <Button radius="xl" leftSection={<IconPlus size={18} stroke={2.2} />} className="new-button"
              disabled={!preset} onClick={() => preset && setRule({
                index: null, formats: [], read_as: null, processor_id: "", options: {},
              })}>
              New rule
            </Button>
            <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen(!detailsOpen)} />
          </div>
          <div className="keys-toolbar">
            {presets && presets.length > 0 && (
              <SegmentedControl size="xs" radius="xl" value={preset?.id ?? ""} onChange={(v) => nav({ view: v })}
                data={presets.map((p) => ({ value: p.id, label: p.removed ? `${p.name} (deleted)` : p.name }))} />
            )}
            <Button size="xs" radius="xl" variant="subtle" leftSection={<IconPlus size={14} stroke={2} />}
              onClick={() => setPresetDraft({ isNew: true, id: "", name: "", description: "", position: presets?.length ?? 0 })}>
              New preset
            </Button>
            {preset?.removed && <Badge size="sm" variant="light" color="gray">Deleted — nobody sees it</Badge>}
            {preset?.availability === "off" && <Badge size="sm" variant="light" color="gray">{preset.name} is off</Badge>}
            {preset?.availability === "admins" && <Badge size="sm" variant="light" color="orange">Admins only</Badge>}
          </div>

          <div className="list-scroll" onClick={clearOnEmpty}>
            <Table verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
              className="drive-table keys-table" role="grid">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th style={{ width: 32 }} />
                  <PlainTh label="File types" />
                  <PlainTh label="Processor" w={220} className="col-owner" />
                  <PlainTh label="Reads" w={130} className="col-used" />
                  <PlainTh label="Cost" w={90} className="col-size" />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {state === "ready" && rules.map((r, i) => (
                  <Table.Tr key={keyOf(r)} className={"drive-row" + (selected === keyOf(r) ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === keyOf(r)} aria-label={`Rule for ${extList(r.formats)}`}
                    onClick={() => pick(keyOf(r))} onDoubleClick={() => setRule({ index: i, ...fieldsOf(r) })}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconRoute size={20} stroke={1.6} className="row-icon" />
                        <Text size="sm" fw={500} truncate>{extList(r.formats)}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner">
                      <Group gap={6} wrap="nowrap">
                        <Text size="sm" c="dimmed" truncate>{procName(r)}</Text>
                        {r.source === "changed" && <Badge size="sm" variant="light" color="grape">Changed</Badge>}
                        {r.missing ? <Badge size="sm" variant="light" color="orange">Unknown</Badge>
                          : r.not_running && <Badge size="sm" variant="light" color="orange">Not running</Badge>}
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-used"><Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>{readsText(r)}</Text></Table.Td>
                    <Table.Td className="col-size">
                      {r.uses_model ? <Badge size="sm" variant="light">Model</Badge> : <Text size="sm" c="dimmed">Free</Text>}
                    </Table.Td>
                  </Table.Tr>
                ))}
                {(state !== "ready" || rules.length === 0) && (
                  <StateRow cols={4} state={state} error={error} onRetry={load}
                    errorTitle="Couldn't load processing presets"
                    empty={<ScreenState status="empty" plain
                      icon={<IconRoute size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                      title={presets?.length ? "No rules yet" : "No presets yet"}
                      hint={presets?.length
                        ? "A rule says which processor reads which file types. Add one with New rule."
                        : "Add a preset with New preset."} />} />
                )}
              </Table.Tbody>
            </Table>
          </div>

          <ListFoot text={footText} />
        </section>

        {detailsOpen && (
          <aside className="details-pane" aria-label="Details">
            {current && preset ? (
              <RuleDetails r={current} busy={busy} onClose={() => setDetailsOpen(false)}
                onEdit={() => setRule({ index: rules.indexOf(current), ...fieldsOf(current) })}
                onUseDefault={() => useDefault(current.formats)}
                onDelete={() => setConfirming({
                  title: `Remove the rule for ${extList(current.formats)}?`, action: "Remove",
                  body: `${preset.name} won't read these file types until another rule takes them.`
                    + (preset.builtin ? " Upgrades won't add it back; Use the default does." : ""),
                  run: () => { removeRule(current); },
                })} />
            ) : preset ? (
              <PresetDetails p={preset} busy={busy} onClose={() => setDetailsOpen(false)}
                onEdit={() => setPresetDraft({ isNew: false, id: preset.id, name: preset.name,
                  description: preset.description, position: preset.position })}
                onPatch={(body, done) => send(`/admin/presets/${preset.id}`, "PATCH", body, done)}
                onRestore={() => send(`/admin/presets/${preset.id}/restore`, "POST", undefined,
                  `${preset.name} is back.`)}
                onUseDefault={useDefault}
                onDelete={() => setConfirming({
                  title: `Delete ${preset.name}?`, action: "Delete",
                  body: preset.builtin
                    ? "Nobody sees it any more, and upgrades won't bring it back. Use the default restores it."
                    : "Its rules go too. Past jobs keep its id but lose its name.",
                  run: () => { send(`/admin/presets/${preset.id}`, "DELETE", undefined, "Preset deleted.")
                    .then((ok) => ok && !preset.builtin && nav({ view: "" })); },
                })} />
            ) : (
              <Stack gap={0} className="details-stack">
                <Head icon={<IconStack2 size={20} stroke={1.6} />} name="Processing presets" onClose={() => setDetailsOpen(false)} />
              </Stack>
            )}
          </aside>
        )}
      </div>

      <ConfirmModal c={confirming} onClose={() => setConfirming(null)} />
      <RuleModal draft={rule} procs={procs} busy={busy} onChange={setRule} onClose={() => setRule(null)} onSave={saveRule} />
      <PresetModal draft={presetDraft} busy={busy} onChange={setPresetDraft} onClose={() => setPresetDraft(null)}
        onSave={savePreset} />
    </>
  );
}

const FIELD_NAMES: Record<string, string> = {
  name: "name", description: "description", position: "order", availability: "who can use it",
};

function PresetDetails({ p, busy, onClose, onEdit, onPatch, onRestore, onUseDefault, onDelete }: {
  p: AdminPreset; busy: boolean; onClose: () => void; onEdit: () => void;
  onPatch: (body: Record<string, unknown>, done: string) => void; onRestore: () => void;
  onUseDefault: (formats: string[] | null) => void; onDelete: () => void;
}) {
  const changedRules = p.rules.filter((r) => r.source === "changed");
  const untouched = p.changed.length === 0 && changedRules.length === 0 && p.dropped.length === 0 && !p.removed;
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconStack2 size={20} stroke={1.6} />} name={p.name} onClose={onClose} />
      {p.removed && (
        <Section rule={false}>
          <Stack gap={8}>
            <Text size="sm">Deleted — nobody sees it, and upgrades won't bring it back. Bringing it back keeps
              what you had changed.</Text>
            <Button radius="xl" size="xs" disabled={busy} style={{ alignSelf: "flex-start" }}
              onClick={onRestore}>Bring it back</Button>
          </Stack>
        </Section>
      )}
      <Section rule={false}>
        <Stack gap={10}>
          <Text size="sm" c="dimmed">{p.description || "No description"}</Text>
          <Button variant="default" radius="xl" size="xs" leftSection={<IconPencil size={15} stroke={1.8} />}
            style={{ alignSelf: "flex-start" }} onClick={onEdit}>Edit preset</Button>
        </Stack>
      </Section>
      <Section title="Who can use it">
        <Stack gap={10}>
          <SegmentedControl size="xs" radius="xl" value={p.availability} disabled={busy}
            style={{ alignSelf: "flex-start" }} data={AVAILABILITY}
            onChange={(v) => onPatch({ availability: v as Availability }, AVAILABILITY_DONE[v as Availability](p.name))} />
          <Text size="xs" c="dimmed">
            Admins only keeps a preset out of everyone else's dialog while you try it. Off means files sent with
            {` ${p.name}`} fail with that reason until it is on again.
          </Text>
        </Stack>
      </Section>
      {p.builtin && !p.removed && (
        <Section title="Suggested by the install">
          <Stack gap={8}>
            <Text size="sm" c="dimmed">
              {untouched
                ? "As the install suggests. Upgrades bring new suggestions in on their own."
                : "What you haven't changed follows the install's suggestions, upgrades included. What you "
                  + "changed stays as you left it."}
            </Text>
            {p.changed.length > 0 && (
              <Text size="sm">Changed: {p.changed.map((f) => FIELD_NAMES[f] ?? f).join(", ")}</Text>
            )}
            {changedRules.length > 0 && (
              <Text size="sm">Changed rules: {changedRules.map((r) => extList(r.formats)).join(", ")}</Text>
            )}
            {p.dropped.map((d: DefaultRule) => (
              <Group key={d.formats.join(",")} gap={8} wrap="nowrap">
                <Text size="sm" style={{ flex: 1 }}>
                  Taken out: {extList(d.formats)} <Text span size="xs" c="dimmed">({procName(d)})</Text>
                </Text>
                <Button variant="subtle" radius="xl" size="compact-xs" disabled={busy}
                  onClick={() => onUseDefault(d.formats)}>Put back</Button>
              </Group>
            ))}
            {!untouched && (
              <Button variant="default" radius="xl" size="xs" disabled={busy} style={{ alignSelf: "flex-start" }}
                onClick={() => onUseDefault(null)}>Use the default for all of it</Button>
            )}
          </Stack>
        </Section>
      )}
      <Section title="How it works">
        <Text size="sm" c="dimmed">
          Each file type has one rule here: the processor that reads it, whether it reads the original or a
          rendition converted first, and options over the processor's defaults. Rules whose processor uses a
          model are measured and cost credits; the others are free — even in the same preset. Jobs copy what
          they run when they are queued, so changes apply to jobs queued from now on.
        </Text>
      </Section>
      {!p.removed && (
        <Section>
          <Button variant="light" color="red" radius="xl" size="xs" disabled={busy} onClick={onDelete}>
            Delete preset
          </Button>
        </Section>
      )}
    </Stack>
  );
}

function RuleDetails({ r, busy, onClose, onEdit, onUseDefault, onDelete }: {
  r: PresetRule; busy: boolean; onClose: () => void; onEdit: () => void; onUseDefault: () => void;
  onDelete: () => void;
}) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconRoute size={20} stroke={1.6} />} name={extList(r.formats)} onClose={onClose} />
      <Section rule={false}>
        <Button variant="default" radius="xl" size="xs" leftSection={<IconPencil size={15} stroke={1.8} />}
          onClick={onEdit}>Edit rule</Button>
      </Section>
      <Section title="What it does">
        <Stack gap="sm">
          <InfoRow label="Processor">
            <Group gap={6}>
              <Text size="sm">{procName(r)}</Text>
              {r.missing ? <Badge size="sm" variant="light" color="orange">Unknown</Badge>
                : r.not_running && <Badge size="sm" variant="light" color="orange">Not running</Badge>}
            </Group>
            <Text size="xs" c="dimmed">{r.processor.id}</Text>
            {r.missing && <Text size="xs" c="dimmed">No container has announced it yet — jobs wait in the queue until one does.</Text>}
            {!r.missing && r.not_running && <Text size="xs" c="dimmed">Jobs wait in the queue until it starts.</Text>}
          </InfoRow>
          <InfoRow label="Reads" hint={["The original, or a rendition converted first — like the PDF of a Word file"]}>
            <Text size="sm">{readsText(r)}</Text>
          </InfoRow>
          <InfoRow label="Options"><Text size="sm">{optionsText(r.options) || "The processor's defaults"}</Text></InfoRow>
          <InfoRow label="Cost">
            <Text size="sm">{r.uses_model ? "Uses a model — measured, estimated and charged in credits" : "Free"}</Text>
          </InfoRow>
        </Stack>
      </Section>
      {r.source === "default" && (
        <Section title="Suggested by the install">
          <Text size="sm" c="dimmed">As the install suggests — upgrades bring new suggestions in until you change it.</Text>
        </Section>
      )}
      {r.source === "changed" && !r.default && (
        <Section title="Suggested by the install">
          <Text size="sm" c="dimmed">Added here — the install doesn't suggest a rule for these file types.</Text>
        </Section>
      )}
      {r.source === "changed" && r.default && (
        <Section title="The install suggests">
          <Stack gap="sm">
            <InfoRow label="Processor">
              <Text size="sm">{procName(r.default)}</Text>
              <Text size="xs" c="dimmed">{r.default.processor.id}</Text>
            </InfoRow>
            <InfoRow label="Reads"><Text size="sm">{readsText(r.default)}</Text></InfoRow>
            <InfoRow label="Options">
              <Text size="sm">{optionsText(r.default.options) || "The processor's defaults"}</Text>
            </InfoRow>
            <Button variant="default" radius="xl" size="xs" disabled={busy} style={{ alignSelf: "flex-start" }}
              onClick={onUseDefault}>Use the default</Button>
          </Stack>
        </Section>
      )}
      <Section>
        <Button variant="light" color="red" radius="xl" size="xs" disabled={busy} onClick={onDelete}>Remove rule</Button>
      </Section>
    </Stack>
  );
}

function RuleModal({ draft, procs, busy, onChange, onClose, onSave }: {
  draft: RuleDraft | null; procs: Processor[]; busy: boolean;
  onChange: (d: RuleDraft) => void; onClose: () => void; onSave: () => void;
}) {
  const readers = procs.filter((p) => p.kind === "read");
  const proc = draft ? procs.find((p) => p.id === draft.processor_id) : undefined;
  return (
    <Modal opened={!!draft} onClose={onClose} title={draft?.index === null ? "New rule" : "Edit rule"}>
      {draft && (
        <Stack gap="sm">
          <TagsInput label="File types" description="Like pdf or docx. A type can be in one rule per preset."
            value={draft.formats}
            onChange={(v) => onChange({ ...draft, formats: v.map((x) => x.toLowerCase().replace(/^\./, "")) })} />
          <Select label="Processor" allowDeselect={false} comboboxProps={{ withinPortal: true }}
            description={proc ? `${proc.description} Reads ${extList(proc.input_formats)}.` : undefined}
            data={readers.map((p) => ({
              value: p.id,
              label: `${p.name}${p.uses_model ? " · model" : ""}${p.alive ? "" : " (not running)"}`,
            }))}
            value={draft.processor_id || null}
            onChange={(v) => onChange({ ...draft, processor_id: v ?? "", read_as: null, options: {} })} />
          <Select label="Reads" allowDeselect={false} comboboxProps={{ withinPortal: true }}
            description="Automatic reads the original when the processor takes it, or the rendition it needs."
            data={[{ value: "", label: "Automatic" },
              ...(proc?.input_formats ?? []).map((f) => ({ value: f, label: `.${f} (converted first if needed)` }))]}
            value={draft.read_as ?? ""}
            onChange={(v) => onChange({ ...draft, read_as: v || null })} />
          <Text size="sm" fw={500} mt="xs">Options</Text>
          <Text size="xs" c="dimmed" mt={-6}>Empty fields keep the processor's default.</Text>
          {proc
            ? <OptionFields schema={proc.options_schema} value={draft.options} onChange={(o) => onChange({ ...draft, options: o })} />
            : <Text size="xs" c="dimmed">Pick a processor to see its options.</Text>}
          <Group justify="flex-end" mt="md">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button loading={busy} onClick={onSave} disabled={!draft.formats.length || !draft.processor_id}>
              {draft.index === null ? "Add rule" : "Save"}
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}

function PresetModal({ draft, busy, onChange, onClose, onSave }: {
  draft: PresetDraft | null; busy: boolean;
  onChange: (d: PresetDraft) => void; onClose: () => void; onSave: () => void;
}) {
  const idError = draft?.idError
    ?? (draft?.id && !PRESET_ID.test(draft.id)
      ? messageForCode("invalid_preset_id") : undefined);
  return (
    <Modal opened={!!draft} onClose={onClose} title={draft?.isNew ? "New preset" : `Edit ${draft?.name ?? ""}`}>
      {draft && (
        <Stack gap="sm">
          {draft.isNew && (
            <TextInput label="Id" description="Lowercase letters, digits and dashes. Jobs keep this id."
              value={draft.id} error={idError}
              onChange={(e) => onChange({ ...draft, id: e.currentTarget.value, idError: undefined })} />
          )}
          <TextInput label="Name" description="What people pick in the dialog"
            value={draft.name} onChange={(e) => onChange({ ...draft, name: e.currentTarget.value })} />
          <Textarea label="Description" autosize minRows={2}
            value={draft.description} onChange={(e) => onChange({ ...draft, description: e.currentTarget.value })} />
          <NumberInput label="Order" description="Lower comes first in the dialog" value={draft.position}
            onChange={(v) => onChange({ ...draft, position: Number(v) || 0 })} />
          {draft.isNew && (
            <Text size="xs" c="dimmed">New presets start as admins only — open them to everyone when they're ready.</Text>
          )}
          <Group justify="flex-end" mt="md">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button loading={busy} onClick={onSave} disabled={!draft.name.trim() || (draft.isNew && (!draft.id || !!idError))}>
              {draft.isNew ? "Add preset" : "Save"}
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}
