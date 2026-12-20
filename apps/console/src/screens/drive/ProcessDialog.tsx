import { Fragment, useEffect, useState } from "react";
import {
  ActionIcon, Alert, Anchor, Badge, Button, Collapse, Divider, Group, Modal, Progress, Radio, Select, SimpleGrid, Stack, Table,
  Text, Tooltip, UnstyledButton,
} from "@mantine/core";
import { IconAdjustmentsHorizontal, IconChevronDown, IconChevronRight, IconInfoCircle } from "@tabler/icons-react";
import { api, session } from "../../api/client";
import { OptionFields } from "../../components/OptionFields";
import { bytes, plural, presetProcessor } from "../../lib/format";
import type { OptionSchema, ProcessOptions, ProcessorList, ProcessSort } from "../../api/types";
import { isBusy } from "../../lib/status";
import { type ProcessRow, ruleFor, useProcessPlan } from "./useProcessPlan";
import { DocsLink } from "../../components/DocsLink";
import "./processdialog.css";

export type { ProcessRow };

/**
 * What Process sends: per row the document, the preset chosen in place of the one above (null
 * if none), and options for that file alone (admins only).
 */
export interface ProcessPick { docId: string; presetId: string | null; options?: Record<string, unknown> }

/** Body of POST /batch/process. Row overrides go as {document: {preset_id, options}}. */
export function processBody(preset: string, picks: ProcessPick[], model: string | null) {
  const has = (o?: Record<string, unknown>) => !!o && Object.keys(o).length > 0;
  const overrides = Object.fromEntries(
    picks.filter((p) => p.presetId || has(p.options)).map((p) => [p.docId, {
      ...(p.presetId ? { preset_id: p.presetId } : {}), ...(has(p.options) ? { options: p.options } : {}),
    }]));
  return { preset_id: preset, model_id: model, overrides };
}

/** The row order is remembered by this browser. The server keeps only the preset and model. */
const SORT_KEY = "sergo.processSort";
function storedSort(): ProcessSort {
  try { return localStorage.getItem(SORT_KEY) === "estimate" ? "estimate" : "name"; } catch { return "name"; }
}
function storeSort(s: ProcessSort) {
  try { localStorage.setItem(SORT_KEY, s); } catch { /* the dialog works without it */ }
}

/**
 * The process dialog, shared by upload and reprocessing. The preset chosen at the top applies
 * its rules to each file, and a row can pick another preset. Process is disabled until a preset
 * is chosen. Later or closing processes nothing: the files stay Not processed.
 *
 * By default only the preset choice shows: estimates side by side per preset, the model on one
 * line (Change expands it), the file table folded into a one-line summary. The table opens when
 * some file cannot be read by the chosen preset but can by another, because that is where the
 * fix is made.
 *
 * Whether it costs credits is decided per row: if the processor of the row's rule uses a
 * model, the row goes through measuring, estimate and model choice; otherwise it is Free, even
 * within the same preset. Choosing a preset again clears all overrides. Rows that are
 * processing, have no rule or failed to upload say why and are not sent: nothing is silently
 * swapped for something else.
 */
export function ProcessDialog({ opened, title, rows, options, busy, onLater, onProcess }: {
  opened: boolean;
  /** Title while the rows are unknown (the server is expanding selected folders). Once the rows
   *  arrive, the dialog counts them itself. */
  title: string;
  rows: ProcessRow[] | null;
  options: ProcessOptions | null;
  busy: boolean;
  onLater: () => void;
  onProcess: (preset: string, picks: ProcessPick[], model: string | null) => void;
}) {
  const [presetId, setPresetId] = useState<string | null>(null);
  const [modelId, setModelId] = useState<string | null>(null);
  const [filesOpen, setFilesOpen] = useState(false);
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  // Admins only: options for a single file (chunk size and so on), applied over the rule's
  // values. One row is expanded at a time.
  const admin = session().user?.role === "admin";
  const [optValues, setOptValues] = useState<Record<string, Record<string, unknown>>>({});
  const [optOpen, setOptOpen] = useState<string | null>(null);
  const [schemas, setSchemas] = useState<Map<string, OptionSchema> | null>(null);
  const [sort, setSortState] = useState<ProcessSort>("name");
  const setSort = (s: ProcessSort) => { setSortState(s); storeSort(s); };
  const {
    presets, models, model, credits, money, preset, byId, measured, takers, blocked, plan, paid, estimate,
    outlook, basis, list, sorted, pending, uploading, ready, paidRows, measuring, stuck, total, short, skips,
    skipped, fixable, stop,
  } = useProcessPlan({ opened, rows, options, presetId, overrides, modelId, sort });
  useEffect(() => {
    if (!opened) return;
    setPresetId(options?.last.preset ?? null);
    // Last choice → the default set by the admin (last.model already follows that order) → the
    // only model. Disabled models are not in the list.
    setModelId(options?.last.model ?? (models.length === 1 ? models[0].id : null));
    setSortState(storedSort());
    setFilesOpen(false);
    setOverrides({});
    setOptValues({});
    setOptOpen(null);
  }, [opened, options]);
  useEffect(() => {
    if (!opened || !admin || schemas) return;
    api<ProcessorList>("/admin/processors")
      .then((l) => setSchemas(new Map(l.processors.map((p) => [p.id, p.options_schema]))))
      .catch(() => setSchemas(new Map()));
  }, [opened, admin, schemas]);

  const optionSet = (key: string) => Object.keys(optValues[key] ?? {}).length > 0;
  const exceptions = new Set([...Object.keys(overrides), ...Object.keys(optValues).filter(optionSet)]).size;
  useEffect(() => { if (fixable > 0) setFilesOpen(true); }, [fixable > 0]);

  const upTotal = pending.reduce((n, r) => n + (r.size ?? 0), 0);
  const upDone = pending.reduce((n, r) => n + (r.size ?? 0) * (r.upload?.progress ?? 0), 0);
  // If none of the uploads went in (access lost, connection dropped) there is nothing to choose:
  // the dialog reports the failure and offers no processing
  const allFailed = list.length > 0 && list.every((r) => r.upload?.error);
  // The title counts what is really sent: with skipped rows, "Process 8 of 9 files"
  const heading = rows === null ? title
    : allFailed ? (list.length === 1 ? `Couldn't upload ${list[0].name}` : `Couldn't upload ${plural(list.length, "file")}`)
    : skipped && skipped < list.length ? `Process ${list.length - skipped} of ${plural(list.length, "file")}`
    : `Process ${plural(list.length, "file")}`;

  // A new preset can mean a different processor, so its options are cleared too
  const pickPreset = (id: string) => { setPresetId(id); setOverrides({}); setOptValues({}); setOptOpen(null); };
  const clearChoices = () => { setOverrides({}); setOptValues({}); setOptOpen(null); };
  const submit = () => {
    if (!preset) return;
    onProcess(preset.id, ready.map((r) => ({
      docId: r.docId!, presetId: overrides[r.key] ?? null, options: optValues[r.key],
    })), paidRows.length ? modelId : null);
  };

  const note = !preset
    ? "Pick how to process these files. Later leaves them Not processed and out of search."
    : uploading ? "Process turns on when the uploads finish."
    : stop ? ""
    : paidRows.length && measuring ? (stuck ?? "Counting pages…")
    : `${plural(ready.length, "file")} will be processed`;

  const sortHead = (key: ProcessSort, label: string) => (
    <UnstyledButton onClick={() => setSort(key)}>
      <Text size="sm" fw={700}>{label}{sort === key ? " ↓" : ""}</Text>
    </UnstyledButton>
  );

  return (
    <Modal opened={opened} onClose={onLater} title={heading} size={allFailed ? "md" : "xl"} centered>
      {allFailed ? (
        <Stack gap="md">
          <Text size="sm">{list[0].upload?.error}</Text>
          <Text size="xs" c="dimmed">Nothing was added, so there's nothing to process.</Text>
          <Group justify="flex-end"><Button onClick={onLater}>Close</Button></Group>
        </Stack>
      ) : (
      <Stack gap="md">
        {/* Presets stack vertically, so more presets only add rows. The model line always shows,
            so the height does not change when one is picked. */}
        <Stack gap={8} role="radiogroup" aria-label="How to process">
          {presets.map((p) => {
            const o = outlook(p);
            const checked = p.id === presetId;
            // With an amount: bold, plus the basis icon. "+" when some rows are not known yet:
            // still being counted, or counted only once this preset is chosen (docx)
            const priced = o.paid > 0 && !!model && !(o.sum === 0 && (o.waiting || o.unmeasured > 0));
            const price = o.read === 0 ? "" : o.paid === 0 ? "Free" : !model ? "Uses credits"
              : priced ? `≈ ${money(o.sum)}${o.waiting || o.unmeasured ? "+" : ""}`
              : o.waiting ? "Counting pages…" : "Priced when picked";
            return (
              <div key={p.id} className="pd-card" data-checked={checked || undefined}>
                <UnstyledButton className="pd-card-main" role="radio" aria-checked={checked}
                  onClick={() => pickPreset(p.id)}>
                  <Group wrap="nowrap" align="flex-start" gap="sm">
                    <Radio.Indicator checked={checked} mt={2} />
                    <Stack gap={2} style={{ flex: 1, minWidth: 0 }}>
                      <Group gap={8}>
                        <Text size="sm" fw={500}>{p.name}</Text>
                        {p.availability === "admins" && <Text size="xs" c="orange">Admins only</Text>}
                      </Group>
                      <Text size="xs" c="dimmed">{p.description}</Text>
                      {rows !== null && o.cant > 0 && (
                        <Text size="xs" c="orange">Can't read {o.cant} of {plural(list.length, "file")}</Text>
                      )}
                    </Stack>
                    <Group gap={4} wrap="nowrap">
                      <Text size="sm" fw={priced ? 500 : undefined} c={priced ? undefined : "dimmed"}
                        style={{ whiteSpace: "nowrap" }}>{price}</Text>
                      {priced && (
                        <Tooltip label={basis(p)} withArrow multiline maw={300} style={{ whiteSpace: "pre-line" }}>
                          <IconInfoCircle size={14} stroke={1.8} className="pd-info" aria-label="How this is estimated" />
                        </Tooltip>
                      )}
                    </Group>
                  </Group>
                </UnstyledButton>
                {o.paid > 0 && (
                  <div className="pd-card-model">
                    {models.length === 0 ? (
                      <Text size="xs" c="dimmed">No model is set up — ask an admin.</Text>
                    ) : (
                      <Select size="xs" w={340} placeholder="Pick a model" aria-label="Model" value={modelId}
                        allowDeselect={false} comboboxProps={{ withinPortal: true }}
                        onChange={(v) => { setModelId(v); if (!checked) pickPreset(p.id); }}
                        data={models.map((m) => ({ value: m.id, label: m.name }))}
                        rightSectionWidth={model?.external ? 92 : undefined} rightSectionPointerEvents="none"
                        rightSection={model?.external
                          ? <Group gap={4} wrap="nowrap"><ExternalTag /><IconChevronDown size={14} /></Group>
                          : undefined}
                        renderOption={({ option }) => (
                          <Group justify="space-between" wrap="nowrap" w="100%">
                            <Text size="xs">{option.label}</Text>
                            {models.find((m) => m.id === option.value)?.external && <ExternalTag />}
                          </Group>
                        )} />
                    )}
                  </div>
                )}
              </div>
            );
          })}
          {options && presets.length === 0 && (
            <Text size="sm" c="dimmed">No processing preset is turned on — ask an admin.</Text>
          )}
        </Stack>

        {credits && (
          <SimpleGrid cols={3} spacing={8}>
            <div className="pd-tile">
              <Group gap={4} wrap="nowrap">
                <Text size="xs" c="dimmed">Estimated cost</Text>
                {paidRows.length > 0 && model && !measuring && (
                  <Tooltip label={basis(preset)} withArrow multiline maw={300} style={{ whiteSpace: "pre-line" }}>
                    <IconInfoCircle size={13} stroke={1.8} className="pd-info" aria-label="How this is estimated" />
                  </Tooltip>
                )}
              </Group>
              <Text className="pd-tile-value">
                {!preset ? "—" : paidRows.length === 0 ? "Free" : !model ? "—"
                  : measuring ? "Counting…" : `≈ ${money(total)}`}
              </Text>
            </div>
            <div className="pd-tile">
              <Text size="xs" c="dimmed">Your balance</Text>
              <Text className="pd-tile-value" c={credits.available < 0 ? "red" : undefined}>{money(credits.available)}</Text>
            </div>
            <div className="pd-tile">
              <Text size="xs" c="dimmed">Left after</Text>
              <Text className="pd-tile-value" c={short ? "red" : undefined}>
                {paidRows.length && model && !measuring ? `≈ ${money(credits.available - total)}` : money(credits.available)}
              </Text>
            </div>
          </SimpleGrid>
        )}

        <div>
          <Divider mb={6} />
          <Group justify="space-between" wrap="nowrap">
            <UnstyledButton onClick={() => setFilesOpen((o) => !o)} aria-expanded={filesOpen} className="pd-files-toggle">
              <Group gap={6} wrap="nowrap">
                {filesOpen ? <IconChevronDown size={16} /> : <IconChevronRight size={16} />}
                <Text size="sm">{rows === null ? "Counting files…"
                  : `${filesOpen ? "Hide" : "Show"} ${list.length === 1 ? "the file" : plural(list.length, "file")}`}</Text>
                {exceptions > 0 && <Text size="xs" c="dimmed">· {exceptions} set differently</Text>}
              </Group>
            </UnstyledButton>
            {exceptions > 0 && (
              <Anchor size="xs" component="button" type="button" onClick={clearChoices}>Reset</Anchor>
            )}
          </Group>
          {uploading && (
            <Stack gap={2} mt={6}>
              <Text size="xs" c="dimmed">Uploading {plural(pending.length, "file")}</Text>
              <Progress value={upTotal ? (upDone / upTotal) * 100 : 0} size="xs" />
            </Stack>
          )}
          {skips.size > 0 && (
            <Stack gap={0} mt={6}>
              {[...skips].map(([why, n]) => (
                <Text key={why} size="xs" c={why === "Already processing" ? "dimmed" : "orange"}>
                  {plural(n, "file")} skipped — {why}
                </Text>
              ))}
            </Stack>
          )}
          <Collapse expanded={filesOpen}>
            <div style={{ maxHeight: 320, overflowY: "auto", marginTop: 8 }}>
              <Table verticalSpacing={6} horizontalSpacing="xs" stickyHeader>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>{sortHead("name", "File")}</Table.Th><Table.Th w={130}>Size</Table.Th>
                    <Table.Th w={250}>Processed with</Table.Th><Table.Th w={110}>{sortHead("estimate", "Estimate")}</Table.Th>
                    {admin && <Table.Th w={36} />}
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {sorted.map((r) => {
                    const p = plan(r);
                    const choices = takers(r.format);
                    const shown = p.presetId ? byId.get(p.presetId) : undefined;
                    const tunable = admin && !!p.rule && !p.why;
                    return (
                      <Fragment key={r.key}>
                      <Table.Tr>
                        <Table.Td>
                          <Text size="sm" truncate maw={260} title={r.name}>{r.name}</Text>
                          {optionSet(r.key) && <Text size="xs" c="blue">Own options</Text>}
                        </Table.Td>
                        <Table.Td>
                          {r.upload && !r.upload.error && r.upload.progress < 1 ? (
                            <Stack gap={2}>
                              <Text size="xs" c="dimmed">Uploading {Math.round(r.upload.progress * 100)}%</Text>
                              <Progress value={r.upload.progress * 100} size="xs" />
                            </Stack>
                          ) : r.docId && paid(r) && !p.why ? (
                            <Text size="sm" c="dimmed">
                              {measured[r.docId]?.status === "done"
                                ? plural(measured[r.docId].page_count ?? 0, "page")
                                : "Counting pages…"}
                            </Text>
                          ) : <Text size="sm" c="dimmed">{bytes(r.size)}</Text>}
                        </Table.Td>
                        <Table.Td>
                          {blocked(r) ? (
                            <Text size="xs" c={isBusy(r) ? "dimmed" : "orange"}>{p.why}</Text>
                          ) : !preset ? (
                            <Text size="xs" c="dimmed">—</Text>
                          ) : choices.length > 1 || (choices.length > 0 && !ruleFor(preset, r.format)) ? (
                            // Several presets read this format, or the one above cannot
                            <Stack gap={2}>
                              <Group gap={4} wrap="nowrap">
                                <Select size="xs" style={{ flex: 1 }} value={overrides[r.key] ?? (p.rule ? p.presetId : null)}
                                  allowDeselect={false} comboboxProps={{ withinPortal: true }}
                                  placeholder={p.why && !overrides[r.key] ? `${p.why} — pick one` : undefined}
                                  data={choices.map((c) => ({
                                    value: c.id, label: presetProcessor(c.name, ruleFor(c, r.format)!.processor.name),
                                  }))}
                                  onChange={(v) => {
                                    setOverrides((o) => {
                                      const next = { ...o };
                                      if (!v || v === preset.id) delete next[r.key];
                                      else next[r.key] = v;
                                      return next;
                                    });
                                    // The processor can change, so this row's options are cleared
                                    setOptValues((o) => { const next = { ...o }; delete next[r.key]; return next; });
                                  }} />
                                {overrides[r.key] && <Text size="xs" c="dimmed" title="Set differently from the preset above">*</Text>}
                              </Group>
                              {p.why && overrides[r.key] && <Text size="xs" c="orange">{p.why}</Text>}
                            </Stack>
                          ) : p.why ? (
                            <Text size="xs" c="orange">{p.why}</Text>
                          ) : (
                            <Text size="xs" c="dimmed">
                              {shown && p.rule ? presetProcessor(shown.name, p.rule.processor.name) : "—"}
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm" c="dimmed">
                            {p.why || !p.rule ? "" : !p.rule.uses_model ? "Free"
                              : (() => { const e = estimate(r); return e === null ? "" : `≈ ${money(e)}`; })()}
                          </Text>
                        </Table.Td>
                        {admin && (
                          <Table.Td>
                            {tunable && (
                              <Tooltip label="Options for this file" withArrow>
                                <ActionIcon size="sm" radius="xl" aria-label={`Options for ${r.name}`}
                                  aria-expanded={optOpen === r.key}
                                  variant={optOpen === r.key || optionSet(r.key) ? "light" : "subtle"}
                                  color={optionSet(r.key) ? "blue" : "gray"}
                                  onClick={() => setOptOpen((k) => (k === r.key ? null : r.key))}>
                                  <IconAdjustmentsHorizontal size={15} stroke={1.8} />
                                </ActionIcon>
                              </Tooltip>
                            )}
                          </Table.Td>
                        )}
                      </Table.Tr>
                      {tunable && optOpen === r.key && (
                        <Table.Tr className="pd-opts-row">
                          <Table.Td colSpan={5}>
                            <Group justify="space-between" mb={6} wrap="nowrap">
                              <Text size="xs" fw={600}>
                                Options for {r.name}
                                <Text span size="xs" c="dimmed" fw={400}> — {p.rule!.processor.name}. Empty fields use the preset's value</Text>
                              </Text>
                              {optionSet(r.key) && (
                                <Anchor size="xs" component="button" type="button"
                                  onClick={() => setOptValues((o) => { const next = { ...o }; delete next[r.key]; return next; })}>
                                  Reset this file
                                </Anchor>
                              )}
                            </Group>
                            {schemas === null ? <Text size="xs" c="dimmed">Loading…</Text> : (
                              <OptionFields cols={3} schema={schemas.get(p.rule!.processor.id)} base={p.rule!.options}
                                value={optValues[r.key] ?? {}}
                                onChange={(v) => setOptValues((o) => ({ ...o, [r.key]: v }))} />
                            )}
                          </Table.Td>
                        </Table.Tr>
                      )}
                      </Fragment>
                    );
                  })}
                </Table.Tbody>
              </Table>
            </div>
          </Collapse>
        </div>

        {stop && <Alert color="orange" variant="light" p="xs"><Text size="xs">{stop}</Text></Alert>}
        <Group justify="space-between" wrap="nowrap">
          <Stack gap={2}>
            <Text size="xs" c="dimmed">{note}</Text>
            <DocsLink page="processing/">How presets work</DocsLink>
          </Stack>
          <Group gap="xs" wrap="nowrap">
            <Button variant="default" onClick={onLater}>Later</Button>
            <Tooltip disabled={!(paidRows.length && model && !measuring)} withArrow
              label={`Estimated ${money(total)} — you're charged for what's actually used`}>
              <Button loading={busy} onClick={submit}
                disabled={!preset || uploading || ready.length === 0 || (paidRows.length > 0 && (!model || measuring || short))}>
                Process
              </Button>
            </Tooltip>
          </Group>
        </Group>
      </Stack>
      )}
    </Modal>
  );
}

/** A model that sends data outside: made to stand out when choosing. */
function ExternalTag() {
  return <Badge size="xs" variant="light" color="orange" radius="sm" style={{ textTransform: "none" }}>External</Badge>;
}
