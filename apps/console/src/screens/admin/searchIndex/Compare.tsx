import { useEffect, useState } from "react";
import {
  Alert, Badge, Button, Group, Modal, NumberInput, Select, SimpleGrid, Stack, Text, TextInput,
} from "@mantine/core";
import { api } from "../../../api/client";
import type { IndexDef, RerankerModel, SearchResponse } from "../../../api/types";
import { errorText } from "./errorText";

/**
 * Compare: one query against the definition in use and this one, side by side. Query settings
 * on this definition's side can be tried without saving.
 */
export function Compare({ a, b, rerankers, onClose }: {
  a: IndexDef | undefined; b: IndexDef | null; rerankers: RerankerModel[]; onClose: () => void;
}) {
  const [query, setQuery] = useState("");
  const [meaning, setMeaning] = useState<number | null>(null);
  const [reranker, setReranker] = useState<string | null | undefined>(undefined);
  const [res, setRes] = useState<{ a: SearchResponse; b: SearchResponse } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { setRes(null); setError(null); setMeaning(null); setReranker(undefined); }, [b?.id]);

  async function search() {
    if (!a || !b || !query.trim()) return;
    setBusy(true); setError(null);
    const overrides = {
      ...(meaning !== null ? { dense: { weight: meaning } } : {}),
      ...(reranker !== undefined ? { rerank: { reranker } } : {}),
    };
    const one = (index: string, o?: object) => api<SearchResponse>("/search", { method: "POST", body: JSON.stringify({
      query, limit: 10, index, ...(o && Object.keys(o).length ? { overrides: o } : {}),
    }) });
    try {
      const [ra, rb] = await Promise.all([one(a.id), one(b.id, overrides)]);
      setRes({ a: ra, b: rb });
    } catch (e) {
      setError(errorText(e));
    } finally { setBusy(false); }
  }

  const q = (b?.query_defaults ?? {}) as Record<string, { weight?: number; reranker?: string | null }>;
  return (
    <Modal opened={!!b} onClose={onClose} size="xl" title={b && a ? `Compare ${b.id} with ${a.id}` : ""}>
      {b && a && (
        <Stack gap="sm">
          <Group align="flex-end" gap="xs" wrap="nowrap">
            <TextInput style={{ flex: 1 }} label="Query" placeholder="What people would search for" value={query}
              onChange={(e) => setQuery(e.currentTarget.value)}
              onKeyDown={(e) => { if (e.key === "Enter") search(); }} />
            <Button loading={busy} disabled={!query.trim()} onClick={search}>Search both</Button>
          </Group>
          <Group gap="sm" align="flex-end">
            <Text size="xs" c="dimmed" w="100%">Try on {b.id} without saving:</Text>
            {b.dense_embedder_id && (
              <NumberInput size="xs" w={150} label="Meaning weight" min={0} max={10} step={0.1} decimalScale={2}
                placeholder={String(q.dense?.weight ?? 0)} value={meaning ?? ""}
                onChange={(v) => setMeaning(v === "" ? null : Number(v))} />
            )}
            <Select size="xs" w={220} label="Reranker" comboboxProps={{ withinPortal: true }} allowDeselect={false}
              data={[{ value: "__saved", label: `As saved (${(q.rerank as { reranker?: string | null })?.reranker ?? "off"})` },
                { value: "", label: "Off" }, ...rerankers.map((r) => ({ value: r.id, label: r.id }))]}
              value={reranker === undefined ? "__saved" : reranker ?? ""}
              onChange={(v) => setReranker(v === "__saved" ? undefined : v || null)} />
          </Group>
          {error && <Alert color="red" variant="light">{error}</Alert>}
          {res && (
            <SimpleGrid cols={2} spacing="md">
              <Results title={`${a.id} · in use`} r={res.a} other={res.b} />
              <Results title={b.id} r={res.b} other={res.a} />
            </SimpleGrid>
          )}
        </Stack>
      )}
    </Modal>
  );
}

/** One side's results, marking documents the other side lacks and how far ranks moved. */
function Results({ title, r, other }: { title: string; r: SearchResponse; other: SearchResponse }) {
  const rankThere = new Map(other.results.map((x, i) => [x.document.id, i]));
  const found = r.steps.find((s) => s.name === "Matched")?.detail;
  return (
    <Stack gap={6}>
      <Text size="sm" fw={600}>{title}</Text>
      {found && <Text size="xs" c="dimmed">{found}</Text>}
      {r.results.length === 0 && <Text size="sm" c="dimmed">Nothing found</Text>}
      {r.results.map((x, i) => {
        const there = rankThere.get(x.document.id);
        return (
          <Stack key={x.document.id} gap={2} style={{ borderTop: "1px solid var(--mantine-color-gray-2)", paddingTop: 6 }}>
            <Group gap={6} wrap="nowrap">
              <Text size="xs" c="dimmed" w={18}>{i + 1}</Text>
              <Text size="sm" fw={500} truncate style={{ flex: 1 }}>{x.document.name}</Text>
              {there === undefined ? <Badge size="xs" variant="light" color="orange">Only here</Badge>
                : there !== i ? <Text size="xs" c="dimmed">{there > i ? `↑${there - i}` : `↓${i - there}`}</Text> : null}
            </Group>
            <Text size="xs" c="dimmed" lineClamp={2} pl={24}>{x.excerpt}</Text>
          </Stack>
        );
      })}
    </Stack>
  );
}
