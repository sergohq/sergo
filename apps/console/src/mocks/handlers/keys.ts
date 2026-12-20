/** Agent keys and personal keys, as their owners see them. */
import { HttpResponse, http } from "msw";
import type { ExpireOld } from "../../api/types";
import { agentKeys, personalKeys } from "../data";
import type { MockAgentKey } from "../data";
import {
  EXPIRE_MS,
  agentKeyOut,
  agentNameOk,
  badAgentName,
  cantAdd,
  err,
  isActive,
  livePrevious,
  managesKey,
  newValue,
  notFound,
  principal,
  roll,
  unknownPerson,
  userByName,
  userOf,
} from "./kit";

export const keysHandlers = [

  // ── Agent keys: only those the user manages, for admins too (Admin › Keys shows all) ──
  http.get("/v1/agent-keys", ({ request }) => {
    const u = userOf(request)!;
    return HttpResponse.json({
      items: agentKeys.filter((a) => managesKey(a, u.username)).map((a) => agentKeyOut(a, u.id)),
    });
  }),
  http.get("/v1/agent-keys/:id", ({ request, params }) => {
    const u = userOf(request)!;
    const a = agentKeys.find((x) => x.id === params.id);
    return a && managesKey(a, u.username) ? HttpResponse.json(agentKeyOut(a, u.id)) : notFound();
  }),

  // One action: creating a key with its scope returns the first value. A key is not created
  // with an empty scope.
  http.post("/v1/agent-keys", async ({ request }) => {
    const u = userOf(request)!;
    const body = (await request.json()) as {
      name: string; description?: string | null; folder_ids?: string[]; document_ids?: string[];
    };
    const fids = body.folder_ids ?? [], dids = body.document_ids ?? [];
    if (!agentNameOk(body.name.trim())) return badAgentName();
    if (!fids.length && !dids.length)
      return err(422, "empty_scope", "A key with no scope reads nothing, so it isn't made");
    const bad = cantAdd(u.id, fids, dids);
    if (bad) return bad;
    const fresh = newValue("sgk_s_");
    const now = new Date().toISOString();
    const a: MockAgentKey = {
      id: `acc-${Date.now()}`, name: body.name.trim(), description: body.description?.trim() || null,
      created_at: now, managers: [{ username: u.username, name: u.name }],
      scope: [...fids.map((id) => ({ type: "folder" as const, id })),
        ...dids.map((id) => ({ type: "document" as const, id }))],
      masked: fresh.masked, issued_by: u.username, issued_at: now, last_used_at: null, previous: null,
    };
    agentKeys.push(a);
    return HttpResponse.json({ ...agentKeyOut(a, u.id), value: fresh.value }, { status: 201 });
  }),

  // Name and description. The value stays the same (the server's patch_agent_key).
  http.patch("/v1/agent-keys/:id", async ({ request, params }) => {
    const u = userOf(request)!;
    const a = agentKeys.find((x) => x.id === params.id);
    if (!a || !managesKey(a, u.username)) return notFound();
    const b = (await request.json()) as { name?: string | null; description?: string | null };
    if (b.name != null) {
      if (!agentNameOk(b.name.trim())) return badAgentName();
      a.name = b.name.trim();
    }
    if (b.description != null) a.description = b.description.trim() || null;
    return HttpResponse.json(agentKeyOut(a, u.id));
  }),
  http.delete("/v1/agent-keys/:id", ({ request, params }) => {
    const u = userOf(request)!;
    const at = agentKeys.findIndex((x) => x.id === params.id && managesKey(x, u.username));
    if (at < 0) return notFound();
    agentKeys.splice(at, 1);
    return new HttpResponse(null, { status: 204 });
  }),

  // What it can read: adding needs a manager of the item; removing is one at a time (even
  // the last one can be removed).
  http.post("/v1/agent-keys/:id/scope", async ({ request, params }) => {
    const u = userOf(request)!;
    const a = agentKeys.find((x) => x.id === params.id);
    if (!a || !managesKey(a, u.username)) return notFound();
    const b = (await request.json()) as { folder_ids?: string[]; document_ids?: string[] };
    const fids = b.folder_ids ?? [], dids = b.document_ids ?? [];
    const bad = cantAdd(u.id, fids, dids);
    if (bad) return bad;
    for (const [type, ids] of [["folder", fids], ["document", dids]] as const)
      for (const id of ids) if (!a.scope.some((x) => x.id === id)) a.scope.push({ type, id });
    return HttpResponse.json(agentKeyOut(a, u.id));
  }),
  http.delete("/v1/agent-keys/:id/scope/:item", ({ request, params }) => {
    const u = userOf(request)!;
    const a = agentKeys.find((x) => x.id === params.id);
    const at = a ? a.scope.findIndex((x) => x.id === params.item) : -1;
    if (!a || !managesKey(a, u.username) || at < 0) return notFound();
    a.scope.splice(at, 1);
    return new HttpResponse(null, { status: 204 });
  }),

  // Managers: the console has no screen for them, but the API exists. A key cannot be left
  // with none.
  http.get("/v1/agent-keys/:id/managers", ({ request, params }) => {
    const u = userOf(request)!;
    const a = agentKeys.find((x) => x.id === params.id);
    if (!a || !managesKey(a, u.username)) return notFound();
    return HttpResponse.json({ items: a.managers });
  }),
  http.post("/v1/agent-keys/:id/managers", async ({ request, params }) => {
    const u = userOf(request)!;
    const a = agentKeys.find((x) => x.id === params.id);
    if (!a || !managesKey(a, u.username)) return notFound();
    const { username } = (await request.json()) as { username: string };
    const t = userByName(username?.trim().toLowerCase());
    if (!t || !isActive(t.username)) return unknownPerson(username);
    if (!managesKey(a, t.username)) a.managers.push({ username: t.username, name: t.name });
    return HttpResponse.json({ username: t.username, name: t.name }, { status: 201 });
  }),
  http.delete("/v1/agent-keys/:id/managers/:username", ({ request, params }) => {
    const u = userOf(request)!;
    const a = agentKeys.find((x) => x.id === params.id);
    if (!a || !managesKey(a, u.username) || !managesKey(a, params.username as string)) return notFound();
    if (a.managers.length <= 1)
      return err(422, "last_manager", "A key can't be left without a manager — add the replacement first, then remove this one");
    a.managers = a.managers.filter((m) => m.username !== params.username);
    return new HttpResponse(null, { status: 204 });
  }),

  // roll: a new value, with the old one working until the chosen time. A revoked key gets
  // its new value here too.
  http.post("/v1/agent-keys/:id/roll", async ({ request, params }) => {
    const u = userOf(request)!;
    const a = agentKeys.find((x) => x.id === params.id);
    if (!a || !managesKey(a, u.username)) return notFound();
    const { expire_old } = (await request.json()) as { expire_old: ExpireOld };
    if (!(expire_old in EXPIRE_MS)) return err(422, "invalid_request", "expire_old is one of now, 1h, 24h, 7d");
    const value = roll(a, "sgk_s_", expire_old);
    if (typeof value !== "string") return value;
    a.issued_by = u.username;
    a.issued_at = new Date().toISOString();
    return HttpResponse.json({ ...agentKeyOut(a, u.id), value });
  }),
  http.delete("/v1/agent-keys/:id/previous", ({ request, params }) => {
    const u = userOf(request)!;
    const a = agentKeys.find((x) => x.id === params.id);
    if (!a || !managesKey(a, u.username) || !livePrevious(a.previous)) return notFound();
    a.previous = null;
    return new HttpResponse(null, { status: 204 });
  }),

  // ── Personal keys: the user's own only ──
  http.get("/v1/personal-keys", ({ request }) =>
    HttpResponse.json({ items: (personalKeys[principal(request)!] ?? [])
      .map((k) => ({ ...k, previous: livePrevious(k.previous) })) })),
  http.post("/v1/personal-keys", async ({ request }) => {
    const uid = principal(request)!;
    const body = (await request.json()) as { access?: "read" | "read_write"; folder_ids?: string[] };
    const access = body.access ?? "read";
    const fresh = newValue(access === "read_write" ? "sgk_uw_" : "sgk_u_");
    const k = { id: `pk-${Date.now()}`, access, folder_ids: [...new Set(body.folder_ids ?? [])],
      masked: fresh.masked, created_at: new Date().toISOString(), last_used_at: null, previous: null };
    (personalKeys[uid] ??= []).push(k);
    return HttpResponse.json({ ...k, value: fresh.value }, { status: 201 });
  }),
  http.delete("/v1/personal-keys/:id", ({ request, params }) => {
    const mine = personalKeys[principal(request)!] ?? [];
    const at = mine.findIndex((k) => k.id === params.id);
    if (at < 0) return notFound();
    mine.splice(at, 1);
    return new HttpResponse(null, { status: 204 });
  }),
  http.post("/v1/personal-keys/:id/roll", async ({ request, params }) => {
    const k = (personalKeys[principal(request)!] ?? []).find((x) => x.id === params.id);
    if (!k) return notFound();
    const { expire_old } = (await request.json()) as { expire_old: ExpireOld };
    if (!(expire_old in EXPIRE_MS)) return err(422, "invalid_request", "expire_old is one of now, 1h, 24h, 7d");
    const value = roll(k, k.access === "read_write" ? "sgk_uw_" : "sgk_u_", expire_old);
    if (typeof value !== "string") return value;
    return HttpResponse.json({ ...k, value });
  }),
  http.delete("/v1/personal-keys/:id/previous", ({ request, params }) => {
    const k = (personalKeys[principal(request)!] ?? []).find((x) => x.id === params.id);
    if (!k || !livePrevious(k.previous)) return notFound();
    k.previous = null;
    return new HttpResponse(null, { status: 204 });
  }),
];
