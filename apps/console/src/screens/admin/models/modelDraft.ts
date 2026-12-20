/** What the model dialog edits before it is saved, and the words the Models screen shares. */

import type { AdminModel, ModelProvider } from "../../../api/types";
import { KINDS, type ProviderDraft } from "../providers";

export type ModelDraft =
  Omit<AdminModel, "provider" | "external" | "input_price" | "output_price" | "is_default">
  & { provider_id: string; isNew: boolean };

/**
 * State of the model dialog: the model being entered, the provider step inside the dialog
 * ("kinds" is the kind cards, otherwise the fields of that kind), and the fields of a new model
 * the admin has touched (until then Id and Name are filled from the chosen model name).
 */
export type ModelEdit = {
  draft: ModelDraft; inline: "kinds" | ProviderDraft | null;
  touched: { id: boolean; name: boolean };
};

export const blankModel = (provider: string): ModelDraft => ({
  isNew: true, id: "", provider_id: provider, name: "", provider_model: "",
  input_cost: 0, output_cost: 0, margin_percent: null, vision: true, enabled: true, max_concurrency: 8,
  retry_seconds: 30,
});

export const UNTOUCHED = { id: false, name: false };

/** A deleted provider has no name: show at least its id. */
export const providerName = (m: AdminModel) => m.provider.name ?? m.provider.id;

/** Editable fields only: drops what the server computed (provider name, billing prices…). */
export const strip = (m: AdminModel): Omit<ModelDraft, "isNew"> => {
  const { provider, external: _e, input_price: _ic, output_price: _oc, is_default: _d, ...rest } = m;
  return { ...rest, provider_id: provider.id };
};

/** Field hints. The details panel and the model dialog share them so they cannot drift apart. */
export const HINT = {
  providerModel: ["The exact name sent to the provider's API"],
  id: ["How jobs and API keys refer to it. Can't be changed later"],
  name: ["What people see when they pick a model"],
  cost: ["What the provider charges. Jobs keep the price they were approved at"],
  price: ["Cost plus the margin — what estimates and credits use. The margin covers failed runs, which aren't charged"],
  concurrency: ["Each job sends one page at a time, so this caps requests to the model"],
  retry: ["Used when the provider rate limits without saying how long to wait"],
  vision: ["Pages are sent as images, so only models that read them can be picked"],
};

/** Provider's model name → suggested id, by the server's rule (lowercase, digits, . - _). */
export const modelId = (name: string) => name.toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[-._]+|[-._]+$/g, "");

/**
 * Suggests a Name from the chosen model name. Official providers (OpenAI, Claude, Gemini) use
 * the model name as is; compatible servers get where it runs: "gpt-5.4-nano (Poe)". made is a
 * provider just connected inside the model dialog and not in the list yet.
 */
export function suggestName(providerModel: string, providerId: string, providers: ModelProvider[],
  made?: ProviderDraft) {
  const p = providers.find((x) => x.id === providerId)
    ?? (made && {
      kind: made.kind,
      name: made.name.trim()
        || (made.kind === "openai-compatible" ? "Custom" : KINDS[made.kind].name),
    });
  return providerModel && p?.kind === "openai-compatible"
    ? `${providerModel} (${p.name})` : providerModel;
}
