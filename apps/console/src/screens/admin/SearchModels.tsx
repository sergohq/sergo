import { useEffect, useState } from "react";
import {
  Alert, Anchor, Autocomplete, Button, Group, Modal, NumberInput, Select, Stack, Text, TextInput,
} from "@mantine/core";
import { IconChartDots3, IconLock, IconPencil, IconSortDescending } from "@tabler/icons-react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { Head, InfoRow, Section } from "../../components/Details";
import type { EmbeddingModel, List, ModelProvider, ProviderKindInfo, RerankerModel } from "../../api/types";
import {
  blankProvider, CONNECT, hinted, KINDS, KindCards, kindsFor, ProviderForm, providersFor, saveError,
  type ProviderDraft,
} from "./providers";

/**
 * Embedding models and rerankers, used by search. The source of truth is embedders and rerankers
 * in sergo_search; the API key is the provider's. The fields that define an embedding model's
 * vectors (model, dimension, prefix) cannot change after creation: to change them, create a new
 * model and build a new definition with it in Search index. A reranker stores nothing, so even
 * its model name can be edited.
 */

export type SearchUse = "embedding" | "rerank";
export type SearchDraft = {
  use: SearchUse; isNew: boolean; id: string; provider_id: string; provider_model: string;
  /** null lets the server fill in the values of models it knows (the e5 family). */
  query_prefix: string | null; passage_prefix: string | null;
  /** null means the server default (TEI 8, remote APIs 64, rerankers 32). */
  batch_size: number | null;
};
/** Dialog state: the model being entered, the provider step inside the dialog ("kinds" is the
 *  kind cards, otherwise the fields of that kind), and whether the id was touched. */
export type SearchEdit = { draft: SearchDraft; inline: "kinds" | ProviderDraft | null; touchedId: boolean };

export const blankSearchModel = (use: SearchUse, provider: string): SearchDraft => ({
  use, isNew: true, id: "", provider_id: provider, provider_model: "", query_prefix: null, passage_prefix: null,
  batch_size: null,
});

/** Model name → suggested id, by the server's rule (starts with a lowercase letter; lowercase,
 *  digits, _; 32 characters). */
export const searchModelId = (name: string) => {
  let base = (name.split("/").pop() ?? "").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
  if (base && !/^[a-z]/.test(base)) base = `m_${base}`;
  return base.slice(0, 32).replace(/_+$/, "");
};

const SHINT = {
  providerModel: ["The exact name sent to the provider's API"],
  id: ["How Search index refers to it. Can't be changed later"],
  dim: ["Measured when saved, by embedding one sentence"],
  prefix: ["Put before each query or chunk before it's embedded — some models are trained that way",
    "Left empty, it's filled for models known to need it (e5: “query: ” and “passage: ”)"],
  batch: ["How many texts go in one request. A CPU server answers big batches slowly"],
};

const LABEL: Record<SearchUse, { one: string; icon: React.ReactNode }> = {
  embedding: { one: "embedding model", icon: <IconChartDots3 size={20} stroke={1.6} /> },
  rerank: { one: "reranker", icon: <IconSortDescending size={20} stroke={1.6} /> },
};

export function SearchModelModal({ edit, onChange, onClose, onSaved, send, onConnect, providers, kinds, existing,
  busy, providerError, clearProviderError }: {
  edit: SearchEdit | null;
  onChange: (e: SearchEdit) => void;
  onClose: () => void;
  /** After saving. The id if the model was newly created. */
  onSaved: (id: string | null) => void;
  send: <T = true>(path: string, method: string, body?: unknown, done?: string,
    fail?: (e: unknown) => boolean) => Promise<T | null>;
  /** Saves the provider and returns its id. null on failure (the reason is in providerError). */
  onConnect: (d: ProviderDraft) => Promise<string | null>;
  providers: ModelProvider[];
  kinds: ProviderKindInfo[];
  existing: { embedding: EmbeddingModel[]; rerank: RerankerModel[] };
  busy: boolean;
  providerError: string | null;
  clearProviderError: () => void;
}) {
  const d = edit?.draft;
  const inline = edit?.inline ?? null;
  const set = (patch: Partial<SearchEdit>) => { if (edit) onChange({ ...edit, ...patch }); };
  const setDraft = (draft: SearchDraft) => set({ draft });
  const [error, setError] = useState<string | null>(null);
  const use = d?.use ?? "embedding";
  const eligible = providersFor(providers, kinds, use);
  const cards = kindsFor(kinds, use);

  // "Provider's name for it": the names that provider lists for this use. TEI serves one
  // model, so it is filled in when empty.
  const [offered, setOffered] = useState<{ key: string; models: string[]; error: string | null } | null>(null);
  useEffect(() => {
    const pid = d?.provider_id;
    if (!pid || !d?.isNew) return;
    const key = `${pid}:${use}`;
    if (offered?.key === key) return;
    setOffered({ key, models: [], error: null });
    api<List<string>>(`/admin/model-providers/${pid}/available-models?use=${use}`)
      .then((r) => {
        setOffered({ key, models: r.items, error: null });
        if (r.items.length === 1 && edit && !edit.draft.provider_model) pickModel(r.items[0]);
      })
      .catch((e) => setOffered({ key, models: [], error: saveError(e) }));
  }, [d?.provider_id, d?.isNew, use]);
  useEffect(() => { setError(null); }, [edit === null]);

  function pickModel(name: string) {
    if (!edit) return;
    onChange({ ...edit, draft: { ...edit.draft, provider_model: name,
      ...(!edit.touchedId ? { id: searchModelId(name) } : {}) } });
  }

  async function connectInline(draft: ProviderDraft) {
    const pid = await onConnect(draft);
    if (!pid || !edit) return;
    set({ inline: null, draft: { ...edit.draft, provider_id: pid } });
  }

  async function save() {
    if (!d) return;
    setError(null);
    const base = d.use === "embedding" ? "/admin/embedding-models" : "/admin/rerankers";
    const body = d.isNew
      ? { provider_id: d.provider_id, provider_model: d.provider_model.trim(), id: d.id || null,
        batch_size: d.batch_size,
        ...(d.use === "embedding" ? { query_prefix: d.query_prefix, passage_prefix: d.passage_prefix } : {}) }
      : d.use === "embedding" ? { batch_size: d.batch_size }
      : { provider_model: d.provider_model.trim(), batch_size: d.batch_size };
    const res = await send<{ id: string }>(d.isNew ? base : `${base}/${d.id}`, d.isNew ? "POST" : "PATCH", body,
      d.isNew ? `${LABEL[d.use].one[0].toUpperCase()}${LABEL[d.use].one.slice(1)} added.` : "Saved.",
      (e) => { setError(saveError(e)); return true; });
    if (res) onSaved(d.isNew ? res.id : null);
  }

  const taken = d?.isNew && (d.use === "embedding" ? existing.embedding : existing.rerank).find((x) => x.id === d.id);
  const one = LABEL[use].one;
  return (
    <Modal opened={!!edit} onClose={onClose}
      title={!d?.isNew ? `Edit ${d?.id ?? ""}`
        : inline === "kinds" ? `New ${one} · Connect a provider`
        : inline ? `New ${one} · Connect ${KINDS[inline.kind].name}` : `New ${one}`}>
      {d && inline === "kinds" && (
        <Stack gap="sm">
          <Text size="sm" c="dimmed">
            {eligible.length ? "Where the model runs. You'll come back here once it's connected."
              : `No connected provider serves ${use === "embedding" ? "embedding models" : "rerankers"}. Pick one — you'll come back here once it's connected.`}
          </Text>
          <KindCards kinds={cards} stacked
            onPick={(k) => { clearProviderError(); set({ inline: blankProvider(k) }); }} />
          {eligible.length > 0 && (
            <Group justify="flex-end" mt="xs">
              <Button variant="default" onClick={() => set({ inline: null })}>Back</Button>
            </Group>
          )}
        </Stack>
      )}
      {d && inline && inline !== "kinds" && (
        <ProviderForm d={inline} info={kinds.find((k) => k.kind === inline.kind)} set={(x) => set({ inline: x })}
          busy={busy} error={providerError} back="Back" onBack={() => set({ inline: "kinds" })}
          onSave={() => connectInline(inline)} />
      )}
      {d && !inline && (
        <Stack gap="sm">
          {d.isNew ? (
            <Select label="Provider" value={d.provider_id} allowDeselect={false} comboboxProps={{ withinPortal: true }}
              data={[...eligible.map((p) => ({ value: p.id, label: p.name })),
                { value: CONNECT, label: "+ Connect a provider…" }]}
              onChange={(v) => v === CONNECT ? set({ inline: "kinds" })
                : v && setDraft({ ...d, provider_id: v, provider_model: "", ...(edit?.touchedId ? {} : { id: "" }) })} />
          ) : (
            <InfoRow label="Provider">
              <Text size="sm">{providers.find((p) => p.id === d.provider_id)?.name ?? d.provider_id}</Text>
            </InfoRow>
          )}
          {d.isNew || d.use === "rerank" ? (
            <Autocomplete value={d.provider_model} comboboxProps={{ withinPortal: true }} limit={50}
              label={hinted("Provider's name for it", SHINT.providerModel)}
              placeholder={use === "embedding" ? "text-embedding-3-small" : "rerank-v3.5"}
              data={d.isNew && offered?.key === `${d.provider_id}:${use}` ? offered.models : []}
              description={!d.isNew || offered?.key !== `${d.provider_id}:${use}` ? undefined
                : offered.error ? `Couldn't list its models — ${offered.error}`
                : offered.models.length ? `${offered.models.length} offered — type to filter`
                : "It doesn't list its models — type the name"}
              onChange={(v) => d.isNew ? pickModel(v) : setDraft({ ...d, provider_model: v })} />
          ) : (
            <InfoRow label="Provider's name for it"><Text size="sm">{d.provider_model}</Text></InfoRow>
          )}
          {d.isNew && (
            <TextInput value={d.id} label={hinted("Id", SHINT.id)}
              description="Lowercase letters, digits and underscores, starting with a letter"
              error={taken ? "Already used — pick another id" : undefined}
              onChange={(e) => set({ touchedId: true, draft: { ...d, id: e.currentTarget.value.toLowerCase() } })} />
          )}
          {d.isNew && d.use === "embedding" && (
            <Group grow>
              <TextInput label={hinted("Query prefix", SHINT.prefix)} placeholder="Filled if known"
                value={d.query_prefix ?? ""} onChange={(e) => setDraft({ ...d, query_prefix: e.currentTarget.value || null })} />
              <TextInput label={hinted("Passage prefix", SHINT.prefix)} placeholder="Filled if known"
                value={d.passage_prefix ?? ""} onChange={(e) => setDraft({ ...d, passage_prefix: e.currentTarget.value || null })} />
            </Group>
          )}
          <NumberInput label={hinted("Batch size", SHINT.batch)} min={1} max={2048} placeholder="Default"
            value={d.batch_size ?? ""} onChange={(v) => setDraft({ ...d, batch_size: v === "" ? null : Number(v) })} />
          {error && <Alert color="red" variant="light">{error}</Alert>}
          <Group justify="flex-end" mt="md">
            <Button variant="default" onClick={onClose}>Cancel</Button>
            <Button loading={busy} onClick={save}
              disabled={!d.provider_model.trim() || (d.isNew && (!d.provider_id || !!taken))
                || (!d.isNew && d.use === "embedding" && !d.batch_size)}>
              {d.isNew ? (d.use === "embedding" ? "Add embedding model" : "Add reranker") : "Save"}
            </Button>
          </Group>
          {busy && d.isNew && (
            <Text size="xs" c="dimmed" ta="right">
              {d.use === "embedding" ? "Checking with the provider and measuring its vectors…" : "Checking with the provider…"}
            </Text>
          )}
        </Stack>
      )}
    </Modal>
  );
}

/** The definitions that use it, or a link to Search index when there are none. */
function UsedBy({ names, what }: { names: string[]; what: string }) {
  return names.length ? <Text size="sm">{names.join(", ")}</Text> : (
    <Text size="sm" c="dimmed">
      Nothing yet — {what} in <Anchor component={Link} to="/admin/search" size="sm">Search index</Anchor>
    </Text>
  );
}

export function EmbeddingDetails({ e, busy, onClose, onEdit, onDelete }: {
  e: EmbeddingModel; busy: boolean; onClose: () => void; onEdit: () => void; onDelete: () => void;
}) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={LABEL.embedding.icon} name={e.id} onClose={onClose} />
      <Section rule={false}>
        <Stack gap={10}>
          <Text size="sm" c="dimmed">Embedding model</Text>
          <Button variant="default" radius="xl" size="xs" leftSection={<IconPencil size={15} stroke={1.8} />}
            style={{ alignSelf: "flex-start" }} onClick={onEdit}>
            Edit
          </Button>
        </Stack>
      </Section>
      <Section title="Details">
        <Stack gap="sm">
          <InfoRow label="Provider"><Text size="sm">{e.provider.name ?? e.provider.id}</Text></InfoRow>
          <InfoRow label="Provider's name for it" hint={SHINT.providerModel}><Text size="sm">{e.provider_model}</Text></InfoRow>
          <InfoRow label="Dimensions" hint={SHINT.dim}><Text size="sm">{e.dim}</Text></InfoRow>
          <InfoRow label="Prefixes" hint={SHINT.prefix}>
            <Text size="sm">
              query {e.query_prefix ? <code>{JSON.stringify(e.query_prefix)}</code> : "none"} · passage{" "}
              {e.passage_prefix ? <code>{JSON.stringify(e.passage_prefix)}</code> : "none"}
            </Text>
          </InfoRow>
          <InfoRow label="Batch size" hint={SHINT.batch}><Text size="sm">{e.batch_size}</Text></InfoRow>
          <InfoRow label="Data goes">
            <Text size="sm">
              {e.external ? "Outside — every chunk when it's indexed, and each search's query" : "Stays inside this install"}
            </Text>
          </InfoRow>
          <InfoRow label="Used by"><UsedBy names={e.used_by} what="build a definition with it" /></InfoRow>
        </Stack>
      </Section>
      <Section>
        <Group gap={6} wrap="nowrap" align="flex-start">
          <IconLock size={14} stroke={1.7} style={{ marginTop: 3, flex: "none" }} color="var(--mantine-color-dimmed)" />
          <Text size="xs" c="dimmed">
            The model, its dimensions and prefixes decide the vectors, so they can't change. To use another one,
            add it here and build a new definition with it in Search index.
          </Text>
        </Group>
      </Section>
      <Section>
        <Button variant="light" color="red" radius="xl" size="xs" disabled={busy || e.used_by.length > 0} onClick={onDelete}>
          Delete embedding model
        </Button>
        {e.used_by.length > 0 && <Text size="xs" c="dimmed" mt={6}>Remove the definitions that use it first.</Text>}
      </Section>
    </Stack>
  );
}

export function RerankerDetails({ r, busy, onClose, onEdit, onDelete }: {
  r: RerankerModel; busy: boolean; onClose: () => void; onEdit: () => void; onDelete: () => void;
}) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={LABEL.rerank.icon} name={r.id} onClose={onClose} />
      <Section rule={false}>
        <Stack gap={10}>
          <Text size="sm" c="dimmed">Reranker</Text>
          <Button variant="default" radius="xl" size="xs" leftSection={<IconPencil size={15} stroke={1.8} />}
            style={{ alignSelf: "flex-start" }} onClick={onEdit}>
            Edit
          </Button>
        </Stack>
      </Section>
      <Section title="Details">
        <Stack gap="sm">
          <InfoRow label="Provider"><Text size="sm">{r.provider.name ?? r.provider.id}</Text></InfoRow>
          <InfoRow label="Provider's name for it" hint={SHINT.providerModel}><Text size="sm">{r.provider_model}</Text></InfoRow>
          <InfoRow label="Batch size" hint={SHINT.batch}><Text size="sm">{r.batch_size}</Text></InfoRow>
          <InfoRow label="Data goes">
            <Text size="sm">
              {r.external ? "Outside — each search sends its query and top passages" : "Stays inside this install"}
            </Text>
          </InfoRow>
          <InfoRow label="Used by"><UsedBy names={r.used_by} what="turn it on for a definition" /></InfoRow>
        </Stack>
      </Section>
      <Section>
        <Button variant="light" color="red" radius="xl" size="xs" disabled={busy || r.used_by.length > 0} onClick={onDelete}>
          Delete reranker
        </Button>
        {r.used_by.length > 0 && <Text size="xs" c="dimmed" mt={6}>Turn reranking off where it's used first.</Text>}
      </Section>
    </Stack>
  );
}
