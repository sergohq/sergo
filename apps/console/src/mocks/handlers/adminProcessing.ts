/** Admin › Processing: processors, presets, models and providers. */
import { HttpResponse, http } from "msw";
import type { AdminPreset, PresetRule } from "../../api/types";
import { basicRules, jobQueue, presets, processorInstances, processors, providerKinds } from "../data";
import { err, isAdmin, notFound } from "./kit";

export const adminProcessingHandlers = [
  // Processors, the queue, index definitions.
  http.get("/v1/admin/processors", ({ request }) => isAdmin(request)
    ? HttpResponse.json({ processors, instances: processorInstances, queue: jobQueue })
    : err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable")),
  // Presets: an edit returns only the changed preset, a delete returns 204 (the server's
  // routes/admin/presets.py).
  http.get("/v1/admin/presets", ({ request }) => isAdmin(request)
    ? HttpResponse.json({ items: presets }) : notFound()),
  http.post("/v1/admin/presets", async ({ request }) => {
    if (!isAdmin(request)) return notFound();
    const b = (await request.json()) as { id: string; name: string; description?: string; position?: number };
    if (!/^[a-z0-9][a-z0-9-]*$/.test(b.id)) return err(422, "invalid_preset_id", "A preset id is lowercase letters, digits and dashes");
    if (presets.some((p) => p.id === b.id)) return err(409, "preset_exists", `Preset ${b.id} already exists`);
    const p: AdminPreset = { id: b.id, name: b.name, description: b.description ?? "",
      position: b.position ?? presets.length, availability: "admins", uses_model: false, rules: [],
      builtin: false, removed: false, changed: [], dropped: [] };
    presets.push(p);
    return HttpResponse.json(p, { status: 201 });
  }),
  http.put("/v1/admin/presets/:id/rules", async ({ request, params }) => {
    const p = presets.find((x) => x.id === params.id);
    if (!isAdmin(request) || !p) return notFound();
    const body = (await request.json()) as { rules: { formats: string[]; read_as: string | null; processor_id: string; options: Record<string, unknown> }[] };
    const seen = new Set<string>();
    for (const r of body.rules) for (const f of r.formats) {
      if (seen.has(f)) return err(422, "invalid_preset", `.${f} is in more than one rule`);
      seen.add(f);
    }
    p.rules = body.rules.map((r): PresetRule => {
      const proc = processors.find((x) => x.id === r.processor_id);
      // The mock does not compare with the defaults: every rule saved in a preset the
      // install suggests counts as changed.
      return { formats: [...r.formats].sort(), read_as: r.read_as ?? null, options: r.options ?? {},
        processor: { id: r.processor_id, name: proc?.name ?? null },
        uses_model: !!proc?.uses_model, missing: !proc, not_running: !proc?.alive,
        source: p.builtin ? "changed" : "custom", default: null };
    });
    p.uses_model = p.rules.some((r) => r.uses_model);
    return HttpResponse.json(p);
  }),
  http.patch("/v1/admin/presets/:id", async ({ request, params }) => {
    const p = presets.find((x) => x.id === params.id);
    if (!isAdmin(request) || !p) return notFound();
    const b = (await request.json()) as
      Partial<Pick<AdminPreset, "name" | "description" | "position" | "availability">>;
    for (const k of ["name", "description", "position", "availability"] as const)
      if (b[k] !== undefined && b[k] !== null) Object.assign(p, { [k]: b[k] });
    return HttpResponse.json(p);
  }),
  // Restores a suggested preset that was deleted. Edits to it are kept.
  http.post("/v1/admin/presets/:id/restore", ({ request, params }) => {
    const p = presets.find((x) => x.id === params.id);
    if (!isAdmin(request) || !p) return notFound();
    p.removed = false;
    return HttpResponse.json(p);
  }),
  http.delete("/v1/admin/presets/:id", ({ request, params }) => {
    const at = presets.findIndex((x) => x.id === params.id);
    if (!isAdmin(request) || at < 0) return notFound();
    // A preset the install suggests is only marked removed. Restore or "Use the default"
    // brings it back.
    if (presets[at].builtin) presets[at].removed = true;
    else presets.splice(at, 1);
    return new HttpResponse(null, { status: 204 });
  }),
  http.post("/v1/admin/presets/:id/use-default", ({ request, params }) => {
    if (!isAdmin(request)) return notFound();
    const p = presets.find((x) => x.id === params.id);
    if (!p?.builtin) return err(422, "not_a_default", `${params.id} is not a preset the install suggests`);
    // The mock reverts the whole preset, not single formats. There is only Basic.
    Object.assign(p, { rules: basicRules, removed: false, changed: [], dropped: [], name: "Basic",
      availability: "all" });
    return HttpResponse.json(p);
  }),
  // The mock has no registered models: the list is empty.
  http.get("/v1/admin/models", ({ request }) => isAdmin(request)
    ? HttpResponse.json({ items: [] }) : notFound()),
  http.get("/v1/admin/model-providers", ({ request }) => isAdmin(request)
    ? HttpResponse.json({ items: [], kinds: providerKinds })
    : notFound()),
  // The mock has no search models: the list is empty.
  http.get("/v1/admin/embedding-models", ({ request }) => isAdmin(request)
    ? HttpResponse.json({ items: [] }) : notFound()),
  http.get("/v1/admin/rerankers", ({ request }) => isAdmin(request)
    ? HttpResponse.json({ items: [] }) : notFound()),
  http.get("/v1/admin/models/:id/token-estimates", ({ request }) => isAdmin(request)
    ? HttpResponse.json({ items: [] }) : notFound()),
  http.delete("/v1/admin/processors/:id", ({ request, params }) => {
    if (!isAdmin(request)) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    const at = processors.findIndex((x) => x.id === params.id);
    if (at < 0) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    processors.splice(at, 1);
    return new HttpResponse(null, { status: 204 });
  }),
];
