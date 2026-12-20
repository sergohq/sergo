import { Button, Stack, Switch, Text } from "@mantine/core";
import { IconBrain, IconPencil } from "@tabler/icons-react";
import type { AdminModel, EmbeddingModel, ModelProvider, RerankerModel } from "../../../api/types";
import { Head, InfoRow, Section } from "../../../components/Details";
import { ModelEstimates } from "../ModelEstimates";
import { KINDS, PHINT } from "../providers";
import { HINT, providerName } from "./modelDraft";

export function ModelDetails({ m, price, installMargin, busy, onClose, onEdit, onEnabled, onDefault, onDelete }: {
  m: AdminModel; price: (n: number) => string; installMargin: number; busy: boolean;
  onClose: () => void; onEdit: () => void; onEnabled: (on: boolean) => void; onDefault: (on: boolean) => void;
  onDelete: () => void;
}) {
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={<IconBrain size={20} stroke={1.6} />} name={m.name} onClose={onClose} />
      <Section rule={false}>
        <Stack gap={10}>
          <Text size="sm" c="dimmed">{m.id}</Text>
          <Button variant="default" radius="xl" size="xs" leftSection={<IconPencil size={15} stroke={1.8} />}
            style={{ alignSelf: "flex-start" }} onClick={onEdit}>
            Edit model
          </Button>
        </Stack>
      </Section>
      <Section title="Details">
        <Stack gap="sm">
          <InfoRow label="Provider"><Text size="sm">{providerName(m)}</Text></InfoRow>
          <InfoRow label="Provider's name for it" hint={HINT.providerModel}>
            <Text size="sm">{m.provider_model}</Text>
          </InfoRow>
          <InfoRow label="Cost per 1M tokens" hint={HINT.cost}>
            <Text size="sm">{price(m.input_cost)} input · {price(m.output_cost)} output</Text>
          </InfoRow>
          <InfoRow label="Charged per 1M tokens" hint={HINT.price}>
            <Text size="sm">{price(m.input_price)} input · {price(m.output_price)} output</Text>
            <Text size="xs" c="dimmed">
              Margin {m.margin_percent ?? installMargin}%{m.margin_percent === null ? " (install default)" : ""}
            </Text>
          </InfoRow>
          <InfoRow label="Jobs at once" hint={HINT.concurrency}>
            <Text size="sm">{m.max_concurrency}</Text>
          </InfoRow>
          <InfoRow label="Wait when rate limited" hint={HINT.retry}>
            <Text size="sm">{m.retry_seconds} s, unless the provider says</Text>
          </InfoRow>
          <InfoRow label="Data goes">
            <Text size="sm">{m.external ? "Outside — to the provider" : "Stays inside this install"}</Text>
          </InfoRow>
        </Stack>
      </Section>
      <ModelEstimates modelId={m.id} />
      <Section title="State">
        <Stack gap={10}>
          <Switch checked={m.enabled} disabled={busy} label={m.enabled ? "On" : "Off"}
            onChange={(e) => onEnabled(e.currentTarget.checked)} />
          <Switch checked={m.is_default} disabled={busy} label="Default model"
            description="Picked for people who haven't chosen a model before"
            onChange={(e) => onDefault(e.currentTarget.checked)} />
          {m.is_default && !m.enabled && <Text size="xs" c="orange">It's off, so nothing is picked in advance.</Text>}
          {!m.vision && (
            <Text size="xs" c="orange">
              Doesn't read images — processors that read pages with a model can't use it.
            </Text>
          )}
        </Stack>
      </Section>
      <Section>
        <Button variant="light" color="red" radius="xl" size="xs" disabled={busy} onClick={onDelete}>
          Delete model
        </Button>
      </Section>
    </Stack>
  );
}

export function ProviderDetails({ p, models, embedding, rerankers, busy, onClose, onEdit, onDelete }: {
  p: ModelProvider; models: AdminModel[]; embedding: EmbeddingModel[]; rerankers: RerankerModel[]; busy: boolean;
  onClose: () => void; onEdit: () => void; onDelete: () => void;
}) {
  const used = [
    ...models.map((m) => m.name), ...embedding.map((e) => `${e.id} (embedding)`),
    ...rerankers.map((r) => `${r.id} (reranking)`),
  ];
  return (
    <Stack gap={0} className="details-stack">
      <Head icon={KINDS[p.kind].icon} name={p.name} onClose={onClose} />
      <Section rule={false}>
        <Stack gap={10}>
          <Text size="sm" c="dimmed">{p.id}</Text>
          <Button variant="default" radius="xl" size="xs" leftSection={<IconPencil size={15} stroke={1.8} />}
            style={{ alignSelf: "flex-start" }} onClick={onEdit}>
            Edit provider
          </Button>
        </Stack>
      </Section>
      <Section title="Details">
        <Stack gap="sm">
          <InfoRow label="Type"><Text size="sm">{KINDS[p.kind].name}</Text></InfoRow>
          {p.endpoint && (
            <InfoRow label="Endpoint" hint={PHINT.endpoint}><Text size="sm">{p.endpoint}</Text></InfoRow>
          )}
          <InfoRow label="Data goes" hint={PHINT.external}>
            <Text size="sm">
              {p.external ? "Outside — shown to users as an external service" : "Stays inside this install"}
            </Text>
          </InfoRow>
          <InfoRow label="API key" hint={PHINT.key}>
            <Text size="sm" ff={p.masked ? "monospace" : undefined}>{p.masked ?? "None"}</Text>
          </InfoRow>
          <InfoRow label="Models">
            <Text size="sm">{used.join(", ") || "None"}</Text>
          </InfoRow>
        </Stack>
      </Section>
      <Section>
        <Button variant="light" color="red" radius="xl" size="xs" disabled={busy} onClick={onDelete}>
          Delete provider
        </Button>
      </Section>
    </Stack>
  );
}
