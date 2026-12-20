import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Alert, Anchor, Button, Collapse, Group, Modal, NumberInput, Select, SimpleGrid, Stack, Text, TextInput,
  Textarea, UnstyledButton,
} from "@mantine/core";
import { IconChevronDown, IconChevronRight } from "@tabler/icons-react";
import { api } from "../../../api/client";
import { plural } from "../../../lib/format";
import { toast } from "../../../lib/toast";
import type { EmbeddingModel, IndexDef } from "../../../api/types";
import { SPACES, STEMMERS, at, changes, indexError, isCfg, leaves, withValue, type Cfg } from "./indexConfig";
import { errorText } from "./errorText";

/**
 * New definition: copies the one in use (or startFrom) and lets the admin choose backend,
 * embedding model and index settings. Once created, it is built in the background.
 */
export function NewDefinition({ opened, startFrom, showSettings, onClose, defs, inUse, backends, chunks, embedding,
  pgvectorProblem, indexDefaults, textSearchConfigs, onConnectOpenSearch, onCreated }: {
  opened: boolean; startFrom?: string; showSettings: boolean; onClose: () => void; defs: IndexDef[];
  inUse: IndexDef | undefined; backends: string[]; chunks: number; embedding: EmbeddingModel[];
  pgvectorProblem: string | null; indexDefaults: Record<string, Cfg>; textSearchConfigs: string[];
  onConnectOpenSearch: () => void; onCreated: (name: string) => void;
}) {
  const [from, setFrom] = useState("");
  const [backend, setBackend] = useState("postgres");
  const [embedder, setEmbedder] = useState("");
  const [name, setName] = useState("");
  const [named, setNamed] = useState(false);
  const [cfg, setCfg] = useState<Cfg>({});
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!opened) return;
    const start = defs.find((d) => d.id === startFrom) ?? inUse ?? defs[0];
    setFrom(start?.id ?? ""); setBackend(start?.backend ?? "postgres"); setEmbedder(start?.dense_embedder_id ?? "");
    setNamed(false); setSettingsOpen(showSettings); setError(null);
  }, [opened]);
  useEffect(() => {
    if (named) return;
    const base = `${backend === "postgres" ? "pg" : "os"}_${embedder || "keywords"}`.slice(0, 32).replace(/_+$/, "");
    setName(defs.some((d) => d.id === base) ? `${base.slice(0, 29)}_2` : base);
  }, [backend, embedder, named]);

  // Search by meaning on Postgres runs on pgvector: without it no embedding model can be chosen
  // (OpenSearch still can)
  const noMeaning = backend === "postgres" ? pgvectorProblem : null;
  useEffect(() => { if (noMeaning) setEmbedder(""); }, [noMeaning]);

  const model = embedding.find((e) => e.id === embedder);
  const template = defs.find((d) => d.id === from);
  const taken = defs.some((d) => d.id === name);
  // Index settings start where the server starts: those of the copied definition for the same
  // backend, the backend's defaults otherwise
  const base: Cfg = (backend === template?.backend ? template.index_config : indexDefaults[backend]) ?? {};
  useEffect(() => { setCfg(base); }, [opened, from, backend]);
  const edits = changes(base, cfg);
  const edited = leaves(edits);
  const fieldError = indexError(backend, cfg, !!embedder);

  async function create() {
    setBusy(true); setError(null);
    try {
      await api("/admin/indexes", { method: "POST", body: JSON.stringify({
        id: name, from, backend, dense_embedder_id: embedder || null, ...(edited ? { index_config: edits } : {}),
      }) });
      toast(`Building ${name}. Search keeps using ${inUse?.id ?? from} until you switch.`, "ok");
      onCreated(name);
    } catch (e) {
      setError(errorText(e));
    } finally { setBusy(false); }
  }

  return (
    <Modal opened={opened} onClose={onClose} title="New definition">
      <Stack gap="sm">
        <Text size="sm" c="dimmed">
          Built next to the one in use, which keeps answering. Compare the two when it's ready, then switch.
        </Text>
        <Select label="Start from" description="Its settings are copied — except what you pick below"
          data={defs.map((d) => ({ value: d.id, label: d.in_use ? `${d.id} (in use)` : d.id }))}
          value={from} allowDeselect={false} comboboxProps={{ withinPortal: true }}
          onChange={(v) => {
            const d = defs.find((x) => x.id === v);
            if (d) { setFrom(d.id); setBackend(d.backend); setEmbedder(d.dense_embedder_id ?? ""); }
          }} />
        <Select label="Backend" data={backends} value={backend} allowDeselect={false} comboboxProps={{ withinPortal: true }}
          description={backend !== template?.backend ? `Settings start from ${backend}'s defaults — the two take different settings`
            : backends.length === 1 ? <>OpenSearch isn't connected — <Anchor component="button" type="button" size="xs"
              onClick={onConnectOpenSearch}>connect it</Anchor></> : undefined}
          onChange={(v) => v && setBackend(v)} />
        <Select label="Embedding model" comboboxProps={{ withinPortal: true }} allowDeselect={false}
          data={[{ value: "", label: "None — keywords only" },
            ...embedding.map((e) => ({ value: e.id, label: `${e.id} — ${e.provider_model}, ${e.dim} dims` }))]}
          value={embedder} onChange={(v) => setEmbedder(v ?? "")} disabled={!!noMeaning}
          description={noMeaning ? `Postgres can't search by meaning here — ${noMeaning}.`
            + (backends.includes("opensearch") ? " OpenSearch can." : "")
            : embedding.length ? "Adds meaning search next to keywords"
            : <>None added — <Anchor component={Link} to="/admin/models?view=embedding" size="xs">add one in Models</Anchor></>} />
        <div>
          <UnstyledButton onClick={() => setSettingsOpen((o) => !o)} aria-expanded={settingsOpen}
            style={{ padding: "4px 2px", borderRadius: 6 }}>
            <Group gap={6} wrap="nowrap">
              {settingsOpen ? <IconChevronDown size={16} /> : <IconChevronRight size={16} />}
              <Text size="sm" fw={500}>Index settings</Text>
              <Text size="xs" c="dimmed">
                · {edited ? `${plural(edited, "change")} from ${backend === template?.backend ? from : `${backend}'s defaults`}`
                  : backend === template?.backend ? `as in ${from}` : `${backend}'s defaults`}
              </Text>
            </Group>
          </UnstyledButton>
          <Collapse expanded={settingsOpen}>
            <Stack gap="sm" mt="xs">
              <IndexFields key={`${opened}:${from}:${backend}`} backend={backend} base={base} cfg={cfg}
                meaning={!!embedder} textSearchConfigs={textSearchConfigs}
                set={(path, value) => setCfg((c) => withValue(c, path, value))} />
            </Stack>
          </Collapse>
        </div>
        <TextInput label="Name" value={name} error={taken ? "Taken — pick another name" : undefined}
          description="Lowercase letters, digits and underscores, starting with a letter"
          onChange={(e) => { setNamed(true); setName(e.currentTarget.value.toLowerCase()); }} />
        {model && (
          <Alert variant="light" color={model.external ? "orange" : "gray"} p="xs">
            <Text size="xs">
              About {chunks.toLocaleString()} chunks will be embedded with {model.id}
              {model.external ? ` — their text goes to ${model.provider.name ?? model.provider.id}, and so will each search's query.`
                : ". It runs inside this install."}
              {" "}Vectors already made with it are reused.
            </Text>
          </Alert>
        )}
        {error && <Alert color="red" variant="light">{error}</Alert>}
        <Group justify="flex-end" mt="md">
          <Button variant="default" onClick={onClose}>Cancel</Button>
          <Button loading={busy} disabled={!name || taken || !from || !!fieldError} onClick={create}>
            Create and build
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/**
 * The index_config fields of a new definition, which differ per backend. Korean analyzers
 * (OpenSearch nori, Postgres kiwi) are not offered: the images do not ship the plugins. If the
 * copied definition uses one, it is kept.
 */
function IndexFields({ backend, base, cfg, meaning, textSearchConfigs, set }: {
  backend: string; base: Cfg; cfg: Cfg; meaning: boolean; textSearchConfigs: string[];
  set: (path: string, value: unknown) => void;
}) {
  // Kept as raw text so a blank line survives while lines are being deleted; it becomes a rule
  // list only when sent. A change of copied definition or backend remounts this (key), so it
  // starts from the base of that moment: cfg still holds the old value in that render.
  const syn = at(base, "lexical.synonyms");
  const [synonyms, setSynonyms] = useState(Array.isArray(syn) ? syn.join("\n") : "");
  const space = (
    <Select size="xs" label="Vector distance" comboboxProps={{ withinPortal: true }} allowDeselect={false}
      description="How closeness of embedding vectors is measured — cosine and ip rank alike for normalized vectors"
      data={SPACES} value={String(at(cfg, "dense.space"))} onChange={(v) => v && set("dense.space", v)} />
  );
  if (backend === "postgres") {
    const analyzer = at(cfg, "lexical.analyzer");
    const m = Number(at(cfg, "dense.m"));
    return (
      <>
        <Select size="xs" label="Language" searchable comboboxProps={{ withinPortal: true }} allowDeselect={false}
          description={isCfg(analyzer)
            ? `Words are cut by the ${analyzer.name} analyzer first — kept from the definition you start from`
            : "Postgres stems words and drops stop words for this language. simple keeps every word as written"}
          data={textSearchConfigs} value={String(at(cfg, "lexical.config"))}
          onChange={(v) => v && set("lexical.config", v)} />
        {meaning && (
          <>
            {space}
            <SimpleGrid cols={2} spacing="sm">
              <NumberInput size="xs" label="HNSW m" description="Links per vector" min={2} max={100} value={m}
                onChange={(v) => set("dense.m", Number(v) || 2)} />
              <NumberInput size="xs" label="ef_construction" description="Search width while building" min={4}
                max={1000} value={Number(at(cfg, "dense.ef_construction"))} error={indexError(backend, cfg, meaning)}
                onChange={(v) => set("dense.ef_construction", Number(v) || 4)} />
            </SimpleGrid>
          </>
        )}
      </>
    );
  }
  const type = at(cfg, "lexical.type");
  const stemmer = String(at(cfg, "lexical.stemmer"));
  const stop = at(cfg, "lexical.stopwords");
  const customStop = at(base, "lexical.stopwords");
  return (
    <>
      {type === "english" ? (
        <SimpleGrid cols={2} spacing="sm">
          <Select size="xs" label="Stemmer" comboboxProps={{ withinPortal: true }} allowDeselect={false}
            description="Cuts words to their stem"
            data={STEMMERS.some((s) => s.value === stemmer) ? STEMMERS : [...STEMMERS, { value: stemmer, label: stemmer }]}
            value={stemmer} onChange={(v) => v && set("lexical.stemmer", v)} />
          <Select size="xs" label="Stop words" comboboxProps={{ withinPortal: true }} allowDeselect={false}
            description="Common words left out"
            data={[{ value: "_english_", label: "English list" }, { value: "_none_", label: "None — keep every word" },
              ...(Array.isArray(customStop) ? [{ value: "__custom", label: `Custom (${plural(customStop.length, "word")})` }] : [])]}
            value={Array.isArray(stop) ? "__custom" : String(stop)}
            onChange={(v) => v && set("lexical.stopwords", v === "__custom" ? customStop : v)} />
        </SimpleGrid>
      ) : (
        <Text size="xs" c="dimmed">Analyzer {String(type)} — kept from the definition you start from.</Text>
      )}
      <SimpleGrid cols={2} spacing="sm">
        <NumberInput size="xs" label="BM25 k1" description="How much repeating a word adds" min={0} max={3} step={0.1}
          decimalScale={2} value={Number(at(cfg, "lexical.similarity.k1"))}
          onChange={(v) => set("lexical.similarity.k1", Number(v) || 0)} />
        <NumberInput size="xs" label="BM25 b" description="How much longer chunks are marked down" min={0} max={1}
          step={0.05} decimalScale={2} value={Number(at(cfg, "lexical.similarity.b"))}
          onChange={(v) => set("lexical.similarity.b", Number(v) || 0)} />
      </SimpleGrid>
      <Textarea size="xs" label="Synonyms" autosize minRows={2} maxRows={6} placeholder={"laptop, notebook\nlaptop => notebook"}
        description="One rule per line — laptop, notebook works both ways; laptop => notebook one way. Applied to queries"
        value={synonyms} onChange={(e) => {
          const v = e.currentTarget.value;
          setSynonyms(v);
          set("lexical.synonyms", v.split("\n").map((l) => l.trim()).filter(Boolean));
        }} />
      {meaning && space}
    </>
  );
}
