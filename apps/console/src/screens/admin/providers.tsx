import {
  Alert, Button, Group, PasswordInput, SimpleGrid, Stack, Switch, Text, TextInput, UnstyledButton,
} from "@mantine/core";
import {
  IconBrandGoogle, IconBrandOpenai, IconCloud, IconServer2, IconSparkles,
} from "@tabler/icons-react";
import { ApiError } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { InfoHint } from "../../components/InfoHint";
import type { ModelProvider, ModelUse, ProviderKind, ProviderKindInfo } from "../../api/types";

/**
 * Provider parts, shared by the four views of Models (Language, Embedding, Reranking,
 * Providers). Providers have no category. What a kind can do (uses) and which fields it takes
 * come from the server's kind table (kinds in GET /admin/model-providers).
 */

export type ProviderDraft = {
  isNew: boolean; id: string; kind: ProviderKind; name: string; endpoint: string; api_key: string;
  external: boolean; masked: string | null;
};

/** Display text and icon per kind. The field rules come from the server's kind table. */
export const KINDS: Record<ProviderKind, { name: string; blurb: string; icon: React.ReactNode; endpoint?: string }> = {
  openai: { name: "OpenAI", blurb: "GPT and embedding models through the OpenAI API. Needs an API key.",
    icon: <IconBrandOpenai size={20} stroke={1.6} /> },
  anthropic: { name: "Claude", blurb: "Claude models through the Anthropic API. Needs an API key.",
    icon: <IconSparkles size={20} stroke={1.6} /> },
  gemini: { name: "Gemini", blurb: "Gemini models through the Google Gemini API. Needs an API key.",
    icon: <IconBrandGoogle size={20} stroke={1.6} /> },
  "openai-compatible": { name: "OpenAI-compatible",
    blurb: "Your own server — vLLM, Ollama, an in-house gateway. Needs its address.",
    icon: <IconServer2 size={20} stroke={1.6} />, endpoint: "http://localhost:8000/v1" },
  cohere: { name: "Cohere-compatible", blurb: "Rerankers through Cohere, Jina or Voyage. Needs an API key.",
    icon: <IconCloud size={20} stroke={1.6} />, endpoint: "https://api.cohere.com/v2" },
  tei: { name: "TEI", blurb: "A Text Embeddings Inference server — one embedding model or reranker. Needs its address.",
    icon: <IconServer2 size={20} stroke={1.6} />, endpoint: "http://embedder:80" },
};
export const KIND_ORDER: ProviderKind[] = ["openai", "anthropic", "gemini", "openai-compatible", "cohere", "tei"];

export const USE_LABEL: Record<ModelUse, string> = {
  language: "Language", embedding: "Embedding", rerank: "Reranking",
};

/** Kinds that serve this use, in screen order, not in the order of the server's table. */
export const kindsFor = (kinds: ProviderKindInfo[], use?: ModelUse) =>
  KIND_ORDER.map((k) => kinds.find((x) => x.kind === k))
    .filter((k): k is ProviderKindInfo => !!k && (!use || k.uses.includes(use)));

/** Providers that can hold models of this use. */
export const providersFor = (providers: ModelProvider[], kinds: ProviderKindInfo[], use: ModelUse) =>
  providers.filter((p) => kinds.find((k) => k.kind === p.kind)?.uses.includes(use));

export const blankProvider = (kind: ProviderKind): ProviderDraft => ({
  isNew: true, id: "", kind, name: "", endpoint: "", api_key: "", external: true, masked: null,
});
export const editProvider = (p: ModelProvider): ProviderDraft => ({
  isNew: false, id: p.id, kind: p.kind, name: p.name, endpoint: p.endpoint ?? "", api_key: "",
  external: p.external, masked: p.masked,
});

/** Provider field hints, shared by the details panel and the provider dialog. */
export const PHINT = {
  endpoint: ["The server's base URL. From inside Docker, this machine is host.docker.internal"],
  key: ["Encrypted, and never shown again", "Checked against the provider when saved"],
  external: ["Inside only for a server in your own network",
    "People see this when they pick a model, so they know where their pages go"],
  name: ["How admins and people picking a model see it"],
};

/** The i next to a field label, for what is too long to put under the field (what it is for,
 *  when to change it). */
export const hinted = (label: string, lines: string[]) => (
  <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
    {label}<InfoHint what={label} lines={lines} position="top" />
  </span>
);

/** Validation and key check failures of the admin API: the server's message says how to fix
 *  it, so it is shown as is. */
export const saveError = (e: unknown) =>
  e instanceof ApiError
    && ["invalid_model", "provider_check_failed", "provider_in_use", "model_exists", "model_in_use"].includes(e.code)
    ? e.message : messageFor(e);

export const CONNECT = "__connect";

/** Provider fields, shared by the dialog in Providers and the "Connect a provider" step of the
 *  model dialog. */
export function ProviderForm({ d, info, set: setDraft, busy, error, back, onBack, onSave }: {
  d: ProviderDraft; info: ProviderKindInfo | undefined; set: (d: ProviderDraft) => void; busy: boolean;
  error: string | null; back: string; onBack: () => void; onSave: () => void;
}) {
  const endpoint = info?.endpoint ?? "none";
  const set = (patch: Partial<ProviderDraft>) => setDraft({ ...d, ...patch });
  const keyNeeded = d.isNew && (info?.key_required ?? true);
  return (
    <Stack gap="sm">
      {endpoint !== "none" && (
        <TextInput label={hinted("Endpoint", PHINT.endpoint)} required={endpoint === "required"}
          placeholder={KINDS[d.kind].endpoint}
          description={endpoint === "optional" ? "Leave empty for the provider's own address" : undefined}
          value={d.endpoint} onChange={(e) => set({ endpoint: e.currentTarget.value })} />
      )}
      <PasswordInput label={hinted("API key", PHINT.key)} required={keyNeeded} autoComplete="off"
        placeholder={d.masked ?? (info?.key_required ? undefined : "Optional")}
        description={!d.isNew ? (d.masked ? "Leave empty to keep the saved key" : "None saved — add one if the server needs it")
          : info?.key_required ? undefined : "Leave empty if the server doesn't need one"}
        value={d.api_key} onChange={(e) => set({ api_key: e.currentTarget.value })} />
      {endpoint !== "none" && (
        <Group gap={4} wrap="nowrap">
          <Switch label="Sends data outside this install" checked={d.external}
            onChange={(e) => set({ external: e.currentTarget.checked })} />
          <InfoHint what="Sends data outside this install" lines={PHINT.external} position="top" />
        </Group>
      )}
      {/* Name goes last: left empty it gets the kind's name, so it is not a required field */}
      <TextInput label={hinted("Name", PHINT.name)} placeholder={info?.name ?? KINDS[d.kind].name}
        description={d.isNew ? "Optional — leave empty for the default" : undefined}
        value={d.name} onChange={(e) => set({ name: e.currentTarget.value })} />
      {error && <Alert color="red" variant="light">{error}</Alert>}
      <Group justify="flex-end" mt="md">
        <Button variant="default" onClick={onBack}>{back}</Button>
        <Button loading={busy}
          disabled={(keyNeeded && !d.api_key.trim()) || (endpoint === "required" && !d.endpoint.trim())}
          onClick={onSave}>
          {d.isNew ? "Connect" : "Save"}
        </Button>
      </Group>
      {busy && <Text size="xs" c="dimmed" ta="right">Checking with the provider…</Text>}
    </Stack>
  );
}

/** Kinds as cards. The empty state with no providers and "Connect a provider" in the model
 *  dialog offer the same choice. */
export function KindCards({ kinds, onPick, stacked }: {
  kinds: ProviderKindInfo[]; onPick: (k: ProviderKind) => void; stacked?: boolean;
}) {
  return (
    <SimpleGrid cols={stacked ? 1 : { base: 1, sm: 2, lg: 3 }} spacing="sm" mt={stacked ? 0 : "md"} style={{ textAlign: "left" }}>
      {kinds.map(({ kind, uses }) => (
        <UnstyledButton key={kind} onClick={() => onPick(kind)} className="kind-card" aria-label={`Connect ${KINDS[kind].name}`}>
          <Group gap={8} wrap="nowrap">{KINDS[kind].icon}<Text size="sm" fw={600}>{KINDS[kind].name}</Text></Group>
          <Text size="xs" c="dimmed" mt={6}>{KINDS[kind].blurb}</Text>
          <Text size="xs" c="dimmed" mt={4}>{uses.map((u) => USE_LABEL[u]).join(" · ")}</Text>
          <Text size="xs" fw={600} c="blue" mt="auto" pt={10}>Connect</Text>
        </UnstyledButton>
      ))}
    </SimpleGrid>
  );
}
