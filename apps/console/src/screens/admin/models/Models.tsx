import { useEffect, useState } from "react";
import { Badge, Button, Group, Menu, SegmentedControl, Stack, Table, Text } from "@mantine/core";
import { IconBrain, IconChartDots3, IconCloud, IconPlus, IconSortDescending } from "@tabler/icons-react";
import { api } from "../../../api/client";
import { messageFor } from "../../../lib/messages";
import { ScreenState, type LoadState } from "../../../components/ScreenState";
import { money } from "../../../lib/format";
import type {
  AdminModel, CreditUnit, EmbeddingModel, InstallSettings, List, ModelProvider, ModelProviderList, ModelUse,
  ProviderKindInfo, RerankerModel,
} from "../../../api/types";
import { Head, Section } from "../../../components/Details";
import { ListFoot } from "../../../components/ListFoot";
import {
  ConfirmModal, DetailsToggle, PlainTh, StateRow, useDetailsPane, useSend, type Confirm,
} from "../parts";
import { useListSelection } from "../useListSelection";
import {
  KINDS, KindCards, USE_LABEL, blankProvider, editProvider, kindsFor, providersFor, saveError,
  type ProviderDraft,
} from "../providers";
import {
  EmbeddingDetails, RerankerDetails, SearchModelModal, blankSearchModel, type SearchEdit,
} from "../SearchModels";
import { ModelDetails, ProviderDetails } from "./ModelDetails";
import { UNTOUCHED, blankModel, providerName, strip, type ModelEdit } from "./modelDraft";
import { ModelModal, ProviderModal } from "./ModelModal";
import "../../../components/list.css";

/** The views. "models" is the language models: the name is kept so that old links still work. */
type View = "models" | "embedding" | "rerank" | "providers";

const VIEWS: View[] = ["models", "embedding", "rerank", "providers"];

/**
 * The lists this screen reads together. Model rows show the provider name and providers show
 * usage counts, so they are always reloaded together.
 */
type ModelData = {
  models: AdminModel[]; providers: ModelProvider[]; kinds: ProviderKindInfo[];
  embedding: EmbeddingModel[]; rerankers: RerankerModel[];
};

/** What a provider is used for: "2 language · 1 embedding". Providers have no category of their
 *  own, so this comes from the registered models. */
const usedFor = (p: ModelProvider) => (Object.keys(USE_LABEL) as ModelUse[])
  .filter((u) => p.used_for[u]).map((u) => `${p.used_for[u]} ${USE_LABEL[u].toLowerCase()}`).join(" · ");

/**
 * Admin › Models: models and their providers. Language models are called by processors that
 * use a model (the ones that read pages); prices and estimates come from here. Embedding models
 * and rerankers are used by search (chosen in Search index). A provider is connected by picking
 * a kind and entering a key: on save the server checks the key, and the key is never shown
 * again (only its first and last four characters). Providers have no category: each view shows
 * the providers that can serve it. A processing job copies its model at approval, so changing
 * or deleting a model leaves approved jobs running as they were.
 */
export default function AdminModels() {
  const { view: v, selected, nav, pick, clearOnEmpty } = useListSelection<View>("view", "models");
  const [data, setData] = useState<ModelData | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [detailsOpen, setDetailsOpen] = useDetailsPane();
  const [modelEdit, setModelEdit] = useState<ModelEdit | null>(null);
  const [searchEdit, setSearchEdit] = useState<SearchEdit | null>(null);
  const [providerDraft, setProviderDraft] = useState<ProviderDraft | null>(null);
  const [providerError, setProviderError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<Confirm | null>(null);
  const [unit, setUnit] = useState<CreditUnit>("$");
  const [installMargin, setInstallMargin] = useState(0);
  const price = (n: number) => money(n, unit);

  const view: View = VIEWS.find((x) => x === v) ?? "models";

  const fetchAll = () =>
    Promise.all([
      api<List<AdminModel>>("/admin/models"), api<ModelProviderList>("/admin/model-providers"),
      api<List<EmbeddingModel>>("/admin/embedding-models"), api<List<RerankerModel>>("/admin/rerankers"),
    ]).then(([m, p, e, r]) => setData({
      models: m.items, providers: p.items, kinds: p.kinds, embedding: e.items, rerankers: r.items,
    }));
  const { busy, send } = useSend(fetchAll, saveError);
  const load = () => fetchAll()
    .then(() => setState("ready"))
    .catch((e) => { setError(messageFor(e)); setState("error"); });
  useEffect(() => {
    load();
    api<InstallSettings>("/admin/settings")
      .then((s) => { setUnit(s.values.credit_unit); setInstallMargin(s.values.margin_percent); })
      .catch(() => {});
  }, []);

  async function saveModel() {
    if (!modelEdit) return;
    const { isNew, id, ...body } = modelEdit.draft;
    const d = isNew
      ? await send<AdminModel>("/admin/models", "POST", { id: id || null, ...body }, "Model added.")
      : await send<AdminModel>(`/admin/models/${id}`, "PATCH", body,
        "Saved. Jobs approved from now on use it.");
    if (!d) return;
    if (isNew) pick(d.id);
    setModelEdit(null);
  }
  /** Saves and returns the id. null on failure, with the reason shown in the dialog. */
  async function putProvider(draft: ProviderDraft): Promise<string | null> {
    const { isNew, id, kind, name, endpoint, api_key, external } = draft;
    const body = { name, endpoint: endpoint || null, external };
    setProviderError(null);
    const d = await send<ModelProvider>(
      isNew ? "/admin/model-providers" : `/admin/model-providers/${id}`, isNew ? "POST" : "PATCH",
      // An edit leaves the key out to keep the saved one
      isNew ? { kind, ...body, api_key: api_key || null } : { ...body, ...(api_key ? { api_key } : {}) },
      isNew ? `${KINDS[kind].name} connected.` : "Saved.",
      (e) => { setProviderError(saveError(e)); return true; });
    return d?.id ?? null;
  }
  async function saveProvider(draft: ProviderDraft) {
    const pid = await putProvider(draft);
    if (!pid) return;
    if (draft.isNew) nav({ view: "providers", select: pid });
    setProviderDraft(null);
  }
  const connect = (k: ProviderKindInfo["kind"]) => { setProviderError(null); setProviderDraft(blankProvider(k)); };

  const models = data?.models ?? [];
  const providers = data?.providers ?? [];
  const embedding = data?.embedding ?? [];
  const rerankers = data?.rerankers ?? [];
  const allKinds = data?.kinds ?? [];
  const kinds = kindsFor(allKinds, "language");
  const kindInfo = (k: ProviderKindInfo["kind"]) => allKinds.find((x) => x.kind === k);
  const model = view === "models" ? models.find((m) => m.id === selected) : undefined;
  const provider = view === "providers" ? providers.find((p) => p.id === selected) : undefined;
  const emb = view === "embedding" ? embedding.find((e) => e.id === selected) : undefined;
  const rr = view === "rerank" ? rerankers.find((r) => r.id === selected) : undefined;
  const rows = { models: models.length, embedding: embedding.length, rerank: rerankers.length,
    providers: providers.length }[view];
  const noun = { models: "model", embedding: "embedding model", rerank: "reranker", providers: "provider" }[view];
  const footText = state !== "ready" ? "" : rows === 0 ? "Nothing here"
    : view === "models" ? `${rows} ${rows === 1 ? "model" : "models"} · ${models.filter((m) => m.enabled).length} on`
    : `${rows} ${noun}${rows === 1 ? "" : "s"}`;
  const startSearch = (use: "embedding" | "rerank") => {
    setProviderError(null);
    const eligible = providersFor(providers, allKinds, use);
    setSearchEdit({ draft: blankSearchModel(use, eligible[0]?.id ?? ""), inline: eligible.length ? null : "kinds",
      touchedId: false });
  };

  const startModel = () => {
    setProviderError(null);
    // With no provider that can hold a language model, the dialog opens on the connect step
    const eligible = providersFor(providers, allKinds, "language");
    setModelEdit({ draft: blankModel(eligible[0]?.id ?? ""), inline: eligible.length ? null : "kinds",
      touched: UNTOUCHED });
  };

  return (
    <>
      <div className="drive">
        <section className="list-pane">
          <div className="list-head">
            <h1 className="list-title">Models</h1>
            <div style={{ flex: 1 }} />
            {view === "providers" ? (
              <Menu position="bottom-end" width={260} withinPortal>
                <Menu.Target>
                  <Button radius="xl" leftSection={<IconPlus size={18} stroke={2.2} />} className="new-button"
                    disabled={state !== "ready"}>
                    New
                  </Button>
                </Menu.Target>
                <Menu.Dropdown>
                  {kindsFor(allKinds).map((k) => (
                    <Menu.Item key={k.kind} leftSection={KINDS[k.kind].icon} onClick={() => connect(k.kind)}>
                      <Text size="sm">{KINDS[k.kind].name}</Text>
                      <Text size="xs" c="dimmed">{k.uses.map((u) => USE_LABEL[u]).join(" · ")}</Text>
                    </Menu.Item>
                  ))}
                </Menu.Dropdown>
              </Menu>
            ) : (
              <Button radius="xl" leftSection={<IconPlus size={18} stroke={2.2} />} className="new-button"
                disabled={state !== "ready"}
                onClick={() => view === "models" ? startModel() : startSearch(view === "embedding" ? "embedding" : "rerank")}>
                New
              </Button>
            )}
            <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen(!detailsOpen)} />
          </div>
          <div className="keys-toolbar">
            <SegmentedControl size="xs" radius="xl" value={view} onChange={(x) => nav({ view: x as View })}
              data={[
                { value: "models", label: `Language${state === "ready" ? ` · ${models.length}` : ""}` },
                { value: "embedding", label: `Embedding${state === "ready" ? ` · ${embedding.length}` : ""}` },
                { value: "rerank", label: `Reranking${state === "ready" ? ` · ${rerankers.length}` : ""}` },
                { value: "providers", label: `Providers${state === "ready" ? ` · ${providers.length}` : ""}` },
              ]} />
          </div>

          <div className="list-scroll" onClick={clearOnEmpty}>
            <Table verticalSpacing={8} horizontalSpacing="sm" highlightOnHover={false}
              className="drive-table keys-table" role="grid">
              <Table.Thead>
                {view === "models" ? (
                  <Table.Tr>
                    <Table.Th style={{ width: 32 }} />
                    <PlainTh label="Model" />
                    <PlainTh label="Provider" w={160} className="col-owner" />
                    <PlainTh label="Per 1M tokens" w={150} className="col-used" />
                    <PlainTh label="At once" w={80} className="col-size" />
                  </Table.Tr>
                ) : view === "embedding" || view === "rerank" ? (
                  <Table.Tr>
                    <Table.Th style={{ width: 32 }} />
                    <PlainTh label="Model" />
                    <PlainTh label="Provider" w={160} className="col-owner" />
                    {view === "embedding" && <PlainTh label="Dims" w={80} className="col-size" />}
                    <PlainTh label="Used by" w={150} className="col-used" />
                  </Table.Tr>
                ) : (
                  <Table.Tr>
                    <Table.Th style={{ width: 32 }} />
                    <PlainTh label="Provider" />
                    <PlainTh label="Type" w={170} className="col-owner" />
                    <PlainTh label="Used for" w={170} className="col-size" />
                    <PlainTh label="Data goes" w={140} className="col-used" />
                  </Table.Tr>
                )}
              </Table.Thead>
              <Table.Tbody>
                {state === "ready" && view === "models" && models.map((m) => (
                  <Table.Tr key={m.id} className={"drive-row" + (selected === m.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === m.id} aria-label={`Model ${m.name}`} onClick={() => pick(m.id)}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconBrain size={20} stroke={1.6} className="row-icon" />
                        <Text size="sm" fw={500} truncate c={m.enabled ? undefined : "dimmed"}>{m.name}</Text>
                        {m.is_default && <Badge size="sm" variant="light">Default</Badge>}
                        {!m.enabled && <Badge size="sm" variant="light" color="gray">Off</Badge>}
                        {!m.vision && <Badge size="sm" variant="light" color="orange">No images</Badge>}
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner"><Text size="sm" c="dimmed" truncate>{providerName(m)}</Text></Table.Td>
                    <Table.Td className="col-used">
                      <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>{price(m.input_cost)} in · {price(m.output_cost)} out</Text>
                    </Table.Td>
                    <Table.Td className="col-size"><Text size="sm" c="dimmed">{m.max_concurrency}</Text></Table.Td>
                  </Table.Tr>
                ))}
                {state === "ready" && view === "embedding" && embedding.map((e) => (
                  <Table.Tr key={e.id} className={"drive-row" + (selected === e.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === e.id} aria-label={`Embedding model ${e.id}`} onClick={() => pick(e.id)}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconChartDots3 size={20} stroke={1.6} className="row-icon" />
                        <Text size="sm" fw={500} truncate>{e.id}</Text>
                        <Text size="xs" c="dimmed" truncate>{e.provider_model}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner"><Text size="sm" c="dimmed" truncate>{e.provider.name ?? e.provider.id}</Text></Table.Td>
                    <Table.Td className="col-size"><Text size="sm" c="dimmed">{e.dim}</Text></Table.Td>
                    <Table.Td className="col-used"><Text size="sm" c="dimmed" truncate>{e.used_by.join(", ") || "—"}</Text></Table.Td>
                  </Table.Tr>
                ))}
                {state === "ready" && view === "rerank" && rerankers.map((r) => (
                  <Table.Tr key={r.id} className={"drive-row" + (selected === r.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === r.id} aria-label={`Reranker ${r.id}`} onClick={() => pick(r.id)}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <IconSortDescending size={20} stroke={1.6} className="row-icon" />
                        <Text size="sm" fw={500} truncate>{r.id}</Text>
                        <Text size="xs" c="dimmed" truncate>{r.provider_model}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner"><Text size="sm" c="dimmed" truncate>{r.provider.name ?? r.provider.id}</Text></Table.Td>
                    <Table.Td className="col-used"><Text size="sm" c="dimmed" truncate>{r.used_by.join(", ") || "—"}</Text></Table.Td>
                  </Table.Tr>
                ))}
                {state === "ready" && view === "providers" && providers.map((p) => (
                  <Table.Tr key={p.id} className={"drive-row" + (selected === p.id ? " checked" : "")}
                    tabIndex={0} aria-selected={selected === p.id} aria-label={`Provider ${p.name}`} onClick={() => pick(p.id)}>
                    <Table.Td />
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <span className="row-icon">{KINDS[p.kind].icon}</span>
                        <Text size="sm" fw={500} truncate>{p.name}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td className="col-owner"><Text size="sm" c="dimmed">{KINDS[p.kind].name}</Text></Table.Td>
                    <Table.Td className="col-size"><Text size="sm" c="dimmed" truncate>{usedFor(p) || "—"}</Text></Table.Td>
                    <Table.Td className="col-used">
                      {p.external ? <Badge size="sm" variant="light" color="orange">Outside</Badge>
                        : <Badge size="sm" variant="light" color="gray">Stays inside</Badge>}
                    </Table.Td>
                  </Table.Tr>
                ))}
                {(state !== "ready" || rows === 0) && (
                  <StateRow cols={4} state={state} error={error} onRetry={load}
                    errorTitle="Couldn't load models"
                    empty={view === "models" ? (
                      <ScreenState status="empty" plain
                        icon={<IconBrain size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                        title="No models yet"
                        hint={providers.length ? "Presets that read pages with a model need one. Pick one your provider offers."
                          : "Presets that read pages with a model need one. You'll connect its provider along the way."}
                        action={<Button variant="default" radius="xl" size="xs" onClick={startModel}>Add a model</Button>} />
                    ) : view === "embedding" ? (
                      <ScreenState status="empty" plain
                        icon={<IconChartDots3 size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                        title="No embedding models yet"
                        hint="Meaning search needs one. Add it here, then build a definition with it in Search index."
                        action={<Button variant="default" radius="xl" size="xs" onClick={() => startSearch("embedding")}>Add an embedding model</Button>} />
                    ) : view === "rerank" ? (
                      <ScreenState status="empty" plain
                        icon={<IconSortDescending size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                        title="No rerankers yet"
                        hint="A reranker scores the top results again for each search. Turn it on in Search index."
                        action={<Button variant="default" radius="xl" size="xs" onClick={() => startSearch("rerank")}>Add a reranker</Button>} />
                    ) : (
                      <ScreenState status="empty" plain
                        icon={<IconCloud size={26} stroke={1.3} color="var(--mantine-color-gray-5)" />}
                        title="Connect a provider"
                        hint="Where the models run. Pick one — you'll enter its API key next."
                        action={<KindCards kinds={kindsFor(allKinds)} onPick={connect} />} />
                    )} />
                )}
              </Table.Tbody>
            </Table>
          </div>
          <ListFoot text={footText} />
        </section>

        {detailsOpen && (
          <aside className="details-pane" aria-label="Details">
            {model ? (
              <ModelDetails m={model} price={price} installMargin={installMargin} busy={busy}
                onClose={() => setDetailsOpen(false)}
                onEdit={() => setModelEdit({
                  draft: { ...strip(model), isNew: false }, inline: null, touched: UNTOUCHED,
                })}
                onEnabled={(on) => send(`/admin/models/${model.id}`, "PATCH", { enabled: on })}
                onDefault={(on) => send(`/admin/models/${model.id}`, "PATCH", { is_default: on })}
                onDelete={() => setConfirming({ title: `Delete ${model.name}?`, action: "Delete",
                  body: "Jobs already approved with it keep running. It can't be picked any more.",
                  run: () => {
                    send(`/admin/models/${model.id}`, "DELETE", undefined, "Model deleted.")
                      .then((ok) => ok && pick(null));
                  } })} />
            ) : emb ? (
              <EmbeddingDetails e={emb} busy={busy} onClose={() => setDetailsOpen(false)}
                onEdit={() => setSearchEdit({ draft: { use: "embedding", isNew: false, id: emb.id, provider_id: emb.provider.id,
                  provider_model: emb.provider_model, query_prefix: emb.query_prefix, passage_prefix: emb.passage_prefix,
                  batch_size: emb.batch_size }, inline: null, touchedId: true })}
                onDelete={() => setConfirming({ title: `Delete ${emb.id}?`, action: "Delete",
                  body: "Its vectors stay — adding the same model again uses them.",
                  run: () => {
                    send(`/admin/embedding-models/${emb.id}`, "DELETE", undefined, "Embedding model deleted.")
                      .then((ok) => ok && pick(null));
                  } })} />
            ) : rr ? (
              <RerankerDetails r={rr} busy={busy} onClose={() => setDetailsOpen(false)}
                onEdit={() => setSearchEdit({ draft: { use: "rerank", isNew: false, id: rr.id, provider_id: rr.provider.id,
                  provider_model: rr.provider_model, query_prefix: null, passage_prefix: null, batch_size: rr.batch_size },
                  inline: null, touchedId: true })}
                onDelete={() => setConfirming({ title: `Delete ${rr.id}?`, action: "Delete",
                  body: "It can't be picked in Search index any more.",
                  run: () => {
                    send(`/admin/rerankers/${rr.id}`, "DELETE", undefined, "Reranker deleted.")
                      .then((ok) => ok && pick(null));
                  } })} />
            ) : provider ? (
              <ProviderDetails p={provider} models={models.filter((m) => m.provider.id === provider.id)}
                embedding={embedding.filter((e) => e.provider.id === provider.id)}
                rerankers={rerankers.filter((r) => r.provider.id === provider.id)}
                busy={busy} onClose={() => setDetailsOpen(false)}
                onEdit={() => { setProviderError(null); setProviderDraft(editProvider(provider)); }}
                onDelete={() => setConfirming({ title: `Delete ${provider.name}?`, action: "Delete",
                  body: "Only a provider with no models can be deleted.",
                  run: () => {
                    send(`/admin/model-providers/${provider.id}`, "DELETE", undefined, "Provider deleted.")
                      .then((ok) => ok && pick(null));
                  } })} />
            ) : (
              <Stack gap={0} className="details-stack">
                <Head icon={<IconBrain size={20} stroke={1.6} />} name="Models" onClose={() => setDetailsOpen(false)} />
                <Section rule={false}>
                  <Text size="sm" c="dimmed">
                    The language models that processors can send pages to, and the embedding models and rerankers
                    that search uses — with the providers they run at. Connect a provider with its API key, then add
                    models to it. One provider can serve several kinds.
                  </Text>
                </Section>
                <Section title="Language">
                  <Text size="sm" c="dimmed">
                    Read pages for the presets that use a model. Estimates come from the prices here and each
                    model's tokens per page.
                  </Text>
                </Section>
                <Section title="Embedding · Reranking">
                  <Text size="sm" c="dimmed">
                    Used by search — pick them in Search index. An embedding model turns chunks into vectors for
                    meaning search; a reranker scores the top results again. The install pays for their use.
                  </Text>
                </Section>
              </Stack>
            )}
          </aside>
        )}
      </div>

      <ConfirmModal c={confirming} onClose={() => setConfirming(null)} />
      <ModelModal edit={modelEdit} onChange={setModelEdit} onClose={() => setModelEdit(null)} onSave={saveModel}
        onConnect={putProvider} providers={providersFor(providers, allKinds, "language")} models={models}
        kinds={kinds} kindInfo={kindInfo} unit={unit}
        installMargin={installMargin} busy={busy} providerError={providerError}
        clearProviderError={() => setProviderError(null)} />
      <SearchModelModal edit={searchEdit} onChange={setSearchEdit} onClose={() => setSearchEdit(null)}
        onSaved={(id) => { setSearchEdit(null); if (id) pick(id); }} send={send}
        onConnect={putProvider} providers={providers} kinds={allKinds} existing={{ embedding, rerank: rerankers }}
        busy={busy} providerError={providerError} clearProviderError={() => setProviderError(null)} />
      <ProviderModal draft={providerDraft} info={providerDraft ? kindInfo(providerDraft.kind) : undefined}
        onChange={setProviderDraft} busy={busy} error={providerError}
        onClose={() => setProviderDraft(null)} onSave={saveProvider} />
    </>
  );
}
