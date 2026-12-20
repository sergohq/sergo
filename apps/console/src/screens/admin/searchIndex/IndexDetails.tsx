import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Alert, Anchor, Badge, Button, Code, Group, NumberInput, Progress, Select, Stack, Text,
} from "@mantine/core";
import { IconArrowsLeftRight, IconDatabase } from "@tabler/icons-react";
import { relative } from "../../../lib/format";
import { Head, InfoRow, Section } from "../../../components/Details";
import type { IndexDef, RerankerModel } from "../../../api/types";
import { indexRows } from "./indexConfig";

/** Signals used at query time: the ones with a weight in query_defaults. sparse is left out
 *  because no code reads it yet. */
const SIGNALS: { key: string; label: string; hint: string }[] = [
  { key: "lexical", label: "Keywords", hint: "Words the chunk shares with the query, weighed by how often they appear and how rare they are (BM25)" },
  { key: "dense", label: "Meaning", hint: "Closeness of the embedding vectors — needs an embedding model" },
];

export function IndexState({ d }: { d: IndexDef }) {
  if (d.building) {
    const v = d.vectors;
    const pct = v && v.total ? Math.floor((100 * v.done) / v.total) : null;
    return (
      <Stack gap={4}>
        <Text size="sm" c="dimmed">{pct !== null && pct < 100 ? `Building · vectors ${pct}%` : "Building"}</Text>
        {pct !== null && pct < 100 && <Progress value={pct} size="xs" />}
      </Stack>
    );
  }
  if (d.build_error) return <Badge size="sm" variant="light" color="red">Build failed</Badge>;
  if (d.status === "not_built") return <Badge size="sm" variant="light" color="orange">Not built</Badge>;
  if (d.status === "needs_rebuild") return <Badge size="sm" variant="light" color="orange">Needs rebuild</Badge>;
  return <Text size="sm" c="dimmed">Ready</Text>;
}

export function IndexDetails({ d, inUse, rerankers, busy, onUse, onCompare, onRebuild, onChangeIndex, onSave, onClose }: {
  d: IndexDef; inUse: IndexDef | undefined; rerankers: RerankerModel[]; busy: string | null;
  onUse: () => void; onCompare: () => void; onRebuild: () => void; onChangeIndex: () => void;
  onSave: (changes: Record<string, unknown>) => Promise<boolean>; onClose: () => void;
}) {
  const q = d.query_defaults as Record<string, { weight?: number } & Record<string, unknown>>;
  const rerank = q.rerank as { reranker: string | null; candidates: number };
  const signals = SIGNALS.filter((s) => typeof q[s.key]?.weight === "number");
  const initial = () => ({
    weights: Object.fromEntries(signals.map((s) => [s.key, q[s.key].weight as number])),
    reranker: rerank.reranker, candidates: rerank.candidates,
  });
  const [form, setForm] = useState(initial);
  useEffect(() => { setForm(initial()); }, [JSON.stringify(d.query_defaults)]);
  const changed = JSON.stringify(form) !== JSON.stringify(initial());
  const save = () => onSave({
    ...Object.fromEntries(signals.filter((s) => form.weights[s.key] !== q[s.key].weight)
      .map((s) => [s.key, { weight: form.weights[s.key] }])),
    ...(form.reranker !== rerank.reranker || form.candidates !== rerank.candidates
      ? { rerank: { reranker: form.reranker, candidates: form.candidates } } : {}),
  });

  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconDatabase size={20} stroke={1.6} />} name={d.id} onClose={onClose} />
      {!d.in_use && (
        <Section rule={false}>
          <Group gap="xs">
            <Button size="xs" radius="xl" disabled={d.status === "not_built"} loading={busy === `${d.id}:use`}
              onClick={onUse}>Use this one</Button>
            <Button size="xs" radius="xl" variant="default" disabled={d.status === "not_built" || !inUse}
              leftSection={<IconArrowsLeftRight size={15} stroke={1.7} />} onClick={onCompare}>
              Compare
            </Button>
          </Group>
          {d.status === "not_built" && (
            <Text size="xs" c="dimmed" mt={6}>Can be used once it's built. {inUse?.id} answers meanwhile.</Text>
          )}
        </Section>
      )}
      <Section title="Details" rule={d.in_use ? false : undefined}>
        <Stack gap={12}>
          <InfoRow label="State"><IndexState d={d} /></InfoRow>
          {d.build_error && (
            <Alert color="red" variant="light" p="xs">
              <Text size="xs">{d.build_error}</Text>
            </Alert>
          )}
          <InfoRow label="Used by search"><Text size="sm">{d.in_use ? "Yes" : "No"}</Text></InfoRow>
          <InfoRow label="Backend"><Text size="sm">{d.backend}</Text></InfoRow>
          <InfoRow label="Embedding model">
            <Text size="sm">{d.dense_embedder_id ?? "None — keywords only"}</Text>
          </InfoRow>
          {d.vectors && (
            <InfoRow label="Vectors"><Text size="sm">{d.vectors.done} of {d.vectors.total} chunks</Text></InfoRow>
          )}
          {d.df_stats && (
            <InfoRow label="Word statistics">
              <Text size="sm">{d.df_stats.chunk_count} chunks · {relative(d.df_stats.built_at)}</Text>
            </InfoRow>
          )}
          <InfoRow label="Built">
            {d.applied_index_fp ? <Code>{d.applied_index_fp}</Code> : <Text size="sm" c="dimmed">Not yet</Text>}
          </InfoRow>
        </Stack>
      </Section>
      <Section title="Search settings">
        <Stack gap="sm">
          <Text size="xs" c="dimmed">Weights are relative between the kinds that are on. 0 turns one off.</Text>
          {signals.map((s) => (
            <NumberInput key={s.key} size="xs" label={s.label} description={s.hint} min={0} max={10} step={0.1}
              decimalScale={2} disabled={s.key === "dense" && !d.dense_embedder_id} value={form.weights[s.key]}
              onChange={(v) => setForm({ ...form, weights: { ...form.weights, [s.key]: Number(v) || 0 } })} />
          ))}
          <Select size="xs" label="Reranker" comboboxProps={{ withinPortal: true }}
            description={rerankers.length ? "Scores the top results again for each search"
              : <>None added — <Anchor component={Link} to="/admin/models?view=rerank" size="xs">add one in Models</Anchor></>}
            data={[{ value: "", label: "Off" }, ...rerankers.map((r) => ({ value: r.id, label: `${r.id} — ${r.provider_model}` }))]}
            value={form.reranker ?? ""} allowDeselect={false}
            onChange={(v) => setForm({ ...form, reranker: v || null })} />
          {form.reranker && (
            <NumberInput size="xs" label="Results to rescore" min={1} max={200} value={form.candidates}
              onChange={(v) => setForm({ ...form, candidates: Number(v) || 1 })} />
          )}
          <Group justify="flex-end" gap="xs">
            <Button size="xs" variant="default" disabled={!changed} onClick={() => setForm(initial())}>Reset</Button>
            <Button size="xs" disabled={!changed} loading={busy === `${d.id}:settings`} onClick={save}>Save</Button>
          </Group>
        </Stack>
      </Section>
      <Section title="Index settings">
        <Stack gap={12}>
          {indexRows(d).map(([label, value]) => (
            <InfoRow key={label} label={label}><Text size="sm">{value}</Text></InfoRow>
          ))}
          <Text size="xs" c="dimmed">
            Changing these means building again — the change goes in a new definition made from this one, built
            beside it.
          </Text>
          <Group>
            <Button size="xs" radius="xl" variant="default" onClick={onChangeIndex}>Change…</Button>
          </Group>
        </Stack>
      </Section>
      <Section>
        <Group justify="center" gap="xs">
          <Button size="xs" radius="xl" variant={d.status === "needs_rebuild" ? "filled" : "default"}
            color={d.status === "needs_rebuild" ? "orange" : undefined} disabled={d.building}
            loading={busy === `${d.id}:rebuild`} onClick={onRebuild}>
            {d.status === "not_built" ? "Build" : "Rebuild"}
          </Button>
        </Group>
      </Section>
      <Section title="All settings">
        <Code block style={{ fontSize: 11 }}>
          {JSON.stringify({ index_config: d.index_config, query_defaults: d.query_defaults }, null, 2)}
        </Code>
      </Section>
    </Stack>
  );
}
