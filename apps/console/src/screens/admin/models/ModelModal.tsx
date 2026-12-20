import { useEffect, useState } from "react";
import {
  Autocomplete, Button, Group, Modal, NumberInput, Select, Stack, Switch, Text, TextInput,
} from "@mantine/core";
import { api } from "../../../api/client";
import { InfoHint } from "../../../components/InfoHint";
import type { AdminModel, CreditUnit, List, ModelProvider, ProviderKindInfo } from "../../../api/types";
import {
  CONNECT, KINDS, KindCards, ProviderForm, blankProvider, hinted, saveError, type ProviderDraft,
} from "../providers";
import {
  HINT, UNTOUCHED, modelId, providerName, suggestName, type ModelDraft, type ModelEdit,
} from "./modelDraft";

/**
 * The model dialog. For a new model, when there is no provider or "+ Connect a provider…" is
 * chosen, the provider is connected inside the dialog, which then comes back with the new
 * provider selected and the model fields as they were.
 */
export function ModelModal({ edit, onChange, onClose, onSave, onConnect, providers, models, kinds, kindInfo, unit,
  installMargin, busy, providerError, clearProviderError }: {
  edit: ModelEdit | null;
  onChange: (e: ModelEdit) => void;
  onClose: () => void;
  onSave: () => void;
  /** Saves the provider and returns its id. null on failure (the reason is in providerError). */
  onConnect: (d: ProviderDraft) => Promise<string | null>;
  /** Only providers that can hold a language model. */
  providers: ModelProvider[];
  models: AdminModel[];
  kinds: ProviderKindInfo[];
  kindInfo: (k: ProviderKindInfo["kind"]) => ProviderKindInfo | undefined;
  unit: CreditUnit;
  installMargin: number;
  busy: boolean;
  providerError: string | null;
  clearProviderError: () => void;
}) {
  const d = edit?.draft;
  const inline = edit?.inline ?? null;
  const touched = edit?.touched ?? UNTOUCHED;
  const set = (patch: Partial<ModelEdit>) => { if (edit) onChange({ ...edit, ...patch }); };
  const setDraft = (draft: ModelDraft) => set({ draft });
  const suggest = (providerModel: string, providerId: string, made?: ProviderDraft) =>
    suggestName(providerModel, providerId, providers, made);

  // "Provider's name for it": pick from the names that provider lists with its current key
  const [offered, setOffered] = useState<{ provider: string; models: string[]; error: string | null } | null>(null);
  useEffect(() => {
    const pid = d?.provider_id;
    if (!pid || offered?.provider === pid) return;
    setOffered({ provider: pid, models: [], error: null });
    api<List<string>>(`/admin/model-providers/${pid}/available-models`)
      .then((r) => setOffered({ provider: pid, models: r.items, error: null }))
      .catch((e) => setOffered({ provider: pid, models: [], error: saveError(e) }));
  }, [d?.provider_id]);

  async function connectInline(draft: ProviderDraft) {
    const pid = await onConnect(draft);
    if (!pid || !edit) return;
    set({
      inline: null,
      draft: {
        ...edit.draft, provider_id: pid,
        ...(!touched.name && edit.draft.provider_model
          ? { name: suggest(edit.draft.provider_model, pid, draft) } : {}),
      },
    });
  }

  return (
    <Modal opened={!!edit} onClose={onClose}
      title={!d?.isNew ? `Edit ${d?.name ?? ""}`
        : inline === "kinds" ? "New model · Connect a provider"
        : inline ? `New model · Connect ${KINDS[inline.kind].name}` : "New model"}>
      {d && inline === "kinds" && (
        <Stack gap="sm">
          <Text size="sm" c="dimmed">
            {providers.length ? "Where the model runs. You'll come back here once it's connected."
              : "A model runs at a provider, and none is connected yet. Pick one — you'll come back here once it's connected."}
          </Text>
          <KindCards kinds={kinds} stacked
            onPick={(k) => { clearProviderError(); set({ inline: blankProvider(k) }); }} />
          {providers.length > 0 && (
            <Group justify="flex-end" mt="xs">
              <Button variant="default" onClick={() => set({ inline: null })}>Back</Button>
            </Group>
          )}
        </Stack>
      )}
      {d && inline && inline !== "kinds" && (
        <ProviderForm d={inline} info={kindInfo(inline.kind)} set={(x) => set({ inline: x })} busy={busy}
          error={providerError} back="Back" onBack={() => set({ inline: "kinds" })}
          onSave={() => connectInline(inline)} />
      )}
      {d && !inline && (
        <Stack gap="sm">
          <Select label="Provider" value={d.provider_id} allowDeselect={false} comboboxProps={{ withinPortal: true }}
            data={[...providers.map((p) => ({ value: p.id, label: p.name })),
              ...(d.isNew ? [{ value: CONNECT, label: "+ Connect a provider…" }] : [])]}
            onChange={(v) => v === CONNECT ? set({ inline: "kinds" }) : v && setDraft({
              ...d, provider_id: v,
              ...(d.isNew && !touched.name && d.provider_model
                ? { name: suggest(d.provider_model, v) } : {}),
            })} />
          <Autocomplete placeholder="gpt-5.4-nano" value={d.provider_model}
            comboboxProps={{ withinPortal: true }} limit={50}
            label={hinted("Provider's name for it", HINT.providerModel)}
            data={offered?.provider === d.provider_id ? offered.models : []}
            description={offered?.provider !== d.provider_id ? undefined
              : offered.error ? `Couldn't list its models — ${offered.error}`
              : offered.models.length ? `${offered.models.length} offered — type to filter` : "Loading its models…"}
            onChange={(v) => setDraft({
              ...d, provider_model: v,
              ...(d.isNew && !touched.id ? { id: modelId(v) } : {}),
              ...(d.isNew && !touched.name ? { name: suggest(v, d.provider_id) } : {}),
            })} />
          {d.isNew && (() => {
            const taken = models.find((m) => m.id === d.id);
            return (
              <TextInput value={d.id}
                label={hinted("Id", HINT.id)}
                description="Letters, digits, dots, dashes and underscores. Saved in lowercase"
                error={taken ? `Already used by ${taken.name} (${providerName(taken)}) — pick another id` : undefined}
                onChange={(e) => set({
                  touched: { ...touched, id: true }, draft: { ...d, id: e.currentTarget.value.toLowerCase() },
                })} />
            );
          })()}
          <TextInput label={hinted("Name", HINT.name)} value={d.name}
            onChange={(e) => set({
              touched: { ...touched, name: true }, draft: { ...d, name: e.currentTarget.value },
            })} />
          <Group grow>
            <NumberInput label={hinted("Input cost, per 1M tokens", HINT.cost)} prefix={unit === "cr" ? undefined : unit}
              suffix={unit === "cr" ? " cr" : undefined} min={0} decimalScale={4} value={d.input_cost}
              onChange={(v) => setDraft({ ...d, input_cost: Number(v) || 0 })} />
            <NumberInput label={hinted("Output cost, per 1M tokens", HINT.cost)} prefix={unit === "cr" ? undefined : unit}
              suffix={unit === "cr" ? " cr" : undefined} min={0} decimalScale={4} value={d.output_cost}
              onChange={(v) => setDraft({ ...d, output_cost: Number(v) || 0 })} />
          </Group>
          <NumberInput label={hinted("Margin (%)", HINT.price)} description={`Leave empty to use the install's ${installMargin}%`}
            min={0} max={500} value={d.margin_percent ?? ""} placeholder={`${installMargin}`}
            onChange={(v) => setDraft({ ...d, margin_percent: v === "" ? null : Number(v) })} />
          <Group grow>
            <NumberInput label={hinted("Jobs at once", HINT.concurrency)} min={1} max={100} value={d.max_concurrency}
              onChange={(v) => setDraft({ ...d, max_concurrency: Number(v) || 1 })} />
            <NumberInput label={hinted("Wait when rate limited (s)", HINT.retry)} min={1} max={3600} value={d.retry_seconds}
              onChange={(v) => setDraft({ ...d, retry_seconds: Number(v) || 30 })} />
          </Group>
          {/* The i sits outside the Switch label: inside it, the click goes to the Switch and the
              hint never opens */}
          <Group gap={4} wrap="nowrap">
            <Switch label="Reads images" checked={d.vision}
              onChange={(e) => setDraft({ ...d, vision: e.currentTarget.checked })} />
            <InfoHint what="Reads images" lines={HINT.vision} position="top" />
          </Group>
          <Group justify="flex-end" mt="md">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button loading={busy} onClick={onSave}
              disabled={d.isNew && (!d.id || models.some((m) => m.id === d.id))}>{d.isNew ? "Add model" : "Save"}</Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}

export function ProviderModal({ draft, info, onChange, busy, error, onClose, onSave }: {
  draft: ProviderDraft | null; info: ProviderKindInfo | undefined; onChange: (d: ProviderDraft) => void;
  busy: boolean; error: string | null; onClose: () => void; onSave: (d: ProviderDraft) => void;
}) {
  return (
    <Modal opened={!!draft} onClose={onClose}
      title={draft?.isNew ? `Connect ${KINDS[draft.kind].name}` : `Edit ${draft?.name ?? ""}`}>
      {draft && (
        <ProviderForm d={draft} info={info} set={onChange} busy={busy} error={error}
          back="Cancel" onBack={onClose} onSave={() => onSave(draft)} />
      )}
    </Modal>
  );
}
