import { useEffect, useState } from "react";
import { Anchor, Button, Group, NumberInput, Stack, Text } from "@mantine/core";
import { api } from "../../api/client";
import { messageFor } from "../../lib/messages";
import { toast } from "../../lib/toast";
import type { List, TokenEstimate } from "../../api/types";
import { InfoRow, Section } from "../../components/Details";

const SOURCE: Record<TokenEstimate["source"], string> = {
  observed: "measured from recent pages",
  manual: "set by an admin",
  default: "the processor's default",
  none: "nothing to go by",
};

/**
 * Estimate values in the model details: tokens per page for each processor that uses a model,
 * with this model. An estimate uses, in order: measured usage (the average of recent parts,
 * once past a threshold) → the value an admin entered → the processor default. Enter a value
 * by hand to set a starting point before measurements accumulate.
 */
export function ModelEstimates({ modelId }: { modelId: string }) {
  const [rows, setRows] = useState<TokenEstimate[] | null>(null);
  const [editing, setEditing] = useState<{ processor: string; input: number; output: number } | null>(null);
  const [busy, setBusy] = useState(false);

  const path = `/admin/models/${modelId}/token-estimates`;
  const reload = () => api<List<TokenEstimate>>(path).then((r) => setRows(r.items));
  useEffect(() => {
    setRows(null);
    setEditing(null);
    reload().catch(() => setRows([]));
  }, [modelId]);

  async function save(processor: string, input: number, output: number) {
    await run(() => api<TokenEstimate>(`${path}/${processor}`, {
      method: "PUT",
      body: JSON.stringify({ input_tokens_per_page: input, output_tokens_per_page: output }),
    }), "Saved. Estimates use it until enough pages are measured.");
  }
  async function remove(processor: string) {
    await run(() => api(`${path}/${processor}`, { method: "DELETE" }), "Removed.");
  }
  async function run(call: () => Promise<unknown>, done: string) {
    setBusy(true);
    try {
      await call();
      await reload().catch(() => {});
      setEditing(null);
      toast(done, "ok");
    } catch (e) { toast(messageFor(e)); } finally { setBusy(false); }
  }

  if (!rows || rows.length === 0) return null;
  return (
    <Section title="Tokens per page">
      <Stack gap="sm">
        {rows.map((e) => (
          <InfoRow key={e.processor.id} label={e.processor.name ?? e.processor.id}
            hint={["What estimates use for one page with this model",
              `Measured once ${e.min_sample_count} pages are on record; until then a value set here, `
                + "or the processor's default"]}>
            {editing?.processor === e.processor.id ? (
              <Stack gap={6}>
                <Group grow gap={6}>
                  <NumberInput size="xs" label="Input" min={0} value={editing.input}
                    onChange={(v) => setEditing({ ...editing, input: Number(v) || 0 })} />
                  <NumberInput size="xs" label="Output" min={0} value={editing.output}
                    onChange={(v) => setEditing({ ...editing, output: Number(v) || 0 })} />
                </Group>
                <Group gap={6}>
                  <Button size="xs" loading={busy}
                    onClick={() => save(e.processor.id, editing.input, editing.output)}>Save</Button>
                  <Button size="xs" variant="default" onClick={() => setEditing(null)}>Cancel</Button>
                </Group>
              </Stack>
            ) : (
              <>
                <Text size="sm">
                  {e.used.input_tokens_per_page} in · {e.used.output_tokens_per_page} out
                </Text>
                <Text size="xs" c="dimmed">
                  {SOURCE[e.source]}
                  {e.observed && e.source !== "observed"
                    && ` · ${e.observed.sample_count} of ${e.min_sample_count} pages measured`
                    + ` (${e.observed.input_tokens_per_page} in`
                    + ` · ${e.observed.output_tokens_per_page} out so far)`}
                </Text>
                <Group gap={10}>
                  <Anchor size="xs" component="button" type="button" onClick={() => setEditing({
                    processor: e.processor.id,
                    input: (e.manual ?? e.used).input_tokens_per_page,
                    output: (e.manual ?? e.used).output_tokens_per_page,
                  })}>{e.manual ? "Change" : "Set a value"}</Anchor>
                  {e.manual && (
                    <Anchor size="xs" c="red" component="button" type="button" disabled={busy}
                      onClick={() => remove(e.processor.id)}>Remove the value</Anchor>
                  )}
                </Group>
              </>
            )}
          </InfoRow>
        ))}
      </Stack>
    </Section>
  );
}
