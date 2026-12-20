/** Documents, batch actions, the presets and models a person picks from, the trash. */
import { HttpResponse, http } from "msw";
import type { AiModelList, Doc, PresetList, ProcessingJob, Rendition, SearchResponse } from "../../api/types";
import {
  NOT_PROCESSED,
  agentKeys,
  docShares,
  docText,
  docs,
  folderPathFor,
  folderRootOwner,
  folders,
  isManagerOf,
  presets,
  trash,
  users,
  visibleFolderIds,
} from "../data";
import {
  canSeeDoc,
  chainOf,
  copies,
  docOut,
  documentManagers,
  err,
  freeDocName,
  isActive,
  isBusy,
  keyReaders,
  lastChoice,
  managersOut,
  managesKey,
  notFound,
  planned,
  principal,
  subtree,
  tinyPdf,
  unknownPerson,
  usablePresets,
  userOf,
} from "./kit";

export const documentsHandlers = [

  http.post("/v1/documents", async ({ request }) => {
    const uid = principal(request)!;
    const u = users.find((x) => x.id === uid)!;
    const fd = await request.formData();
    const file = fd.get("file") as File;
    const folder = (fd.get("folder_id") as string) || folders.find((x) => x.personal)?.id || "f-p-admin";
    const ext = file.name.includes(".") ? file.name.split(".").pop()!.toLowerCase() : null;
    // Without a preset the document is Not processed. The console picks one in the Process
    // dialog.
    const preset = (fd.get("preset_id") as string) || null;
    const processing = preset && ext ? planned(preset, ext) : NOT_PROCESSED;
    const d: Doc = {
      id: `d-${Date.now()}`, folder_id: folder, name: freeDocName(folder, file.name),
      format: ext, size_bytes: file.size, page_count: null, pages_estimated: false, chunk_count: 0,
      indexed: false,
      processing, deferred_approval: null, shared_with: [],
      uploaded_by: { username: u.username, name: u.name }, uploaded_at: new Date().toISOString(),
    };
    docs.push(d);
    docText[d.id] = { original: "(dev mock — real parsing happens in the compose stack)", extract: "" };
    // The mock finishes processing after 3 seconds, so polling sees a real status change.
    if (processing.status === "queued") setTimeout(() => {
      d.processing = { ...d.processing, status: "done", waiting_for: null, changed_at: new Date().toISOString() };
      d.chunk_count = 3; d.indexed = true; docText[d.id].extract = "(dev mock) first chunk";
    }, 3000);
    return HttpResponse.json(docOut(d), { status: 201 });
  }),
  http.get("/v1/documents/:id/managers", ({ request, params }) => {
    const uid = principal(request)!;
    const d = docs.find((x) => x.id === params.id);
    if (!d || !canSeeDoc(uid, d)) return notFound();
    return HttpResponse.json({ items: managersOut(documentManagers(d), uid) });
  }),
  // Shares a single file. Nothing is added for someone who already manages its folder (the
  // server's grant_document_manager).
  http.post("/v1/documents/:id/managers", async ({ request, params }) => {
    const uid = principal(request)!;
    const d = docs.find((x) => x.id === params.id);
    if (!d || !canSeeDoc(uid, d)) return notFound();
    const { username } = (await request.json()) as { username: string };
    const t = users.find((x) => x.username === username?.trim().toLowerCase());
    if (!t || !isActive(t.username)) return unknownPerson(username);
    const list = (docShares[d.id] ??= []);
    if (!isManagerOf(t.id, d.folder_id) && !list.includes(t.username)) list.push(t.username);
    const m = documentManagers(d).find((x) => x.username === t.username)!;
    return HttpResponse.json(managersOut([m], uid)[0], { status: 201 });
  }),
  http.delete("/v1/documents/:id/managers/:username", ({ request, params }) => {
    const d = docs.find((x) => x.id === params.id);
    if (!d || !canSeeDoc(principal(request)!, d)) return notFound();
    const m = documentManagers(d).find((x) => x.username === params.username);
    if (!m) return notFound();
    if (m.owner) return err(422, "cannot_remove_owner", "They own this — the owner can't be removed");
    if (m.inherited_from)
      return err(422, "not_direct", "Nothing to remove here — their access comes from a folder above");
    docShares[d.id] = (docShares[d.id] ?? []).filter((u) => u !== m.username);
    return new HttpResponse(null, { status: 204 });
  }),
  http.get("/v1/documents/:id", ({ request, params }) => {
    const d = docs.find((x) => x.id === params.id);
    if (!d || !canSeeDoc(principal(request)!, d)) return notFound();
    return HttpResponse.json(docOut(d));
  }),

  // Rename: keeps the extension as the server does (adding it back if missing) and refuses a
  // name already taken in the folder.
  http.patch("/v1/documents/:id", async ({ request, params }) => {
    const d = docs.find((x) => x.id === params.id);
    if (!d || !canSeeDoc(principal(request)!, d)) return notFound();
    let name = ((await request.json()) as { name: string }).name.trim();
    const ext = d.name.includes(".") ? d.name.slice(d.name.lastIndexOf(".")) : "";
    if (!name || name === ext) return err(422, "invalid_name", "The name can't be empty");
    if (ext && !name.toLowerCase().endsWith(ext.toLowerCase())) name += ext;
    if (docs.some((x) => x.id !== d.id && x.folder_id === d.folder_id && x.name.toLowerCase() === name.toLowerCase()))
      return err(409, "name_taken", `There's already something called “${name}” here`);
    d.name = name;
    return HttpResponse.json(docOut(d));
  }),

  http.get("/v1/documents/:id/jobs", ({ params }) => {
    const d = docs.find((x) => x.id === params.id);
    if (!d) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    const p = d.processing;
    if (p.status === "none") return HttpResponse.json({ items: [] });
    const job: ProcessingJob = {
      id: 1, kind: "process", processor: p.processor, processor_version: p.processor ? "1.0" : null,
      preset: p.preset, rendition_format: p.rendition_format, options: null, model: null, changed_options: [],
      status: p.status, attempts: 1, estimate: null, cost: null, settled: false,
      error: p.error, warnings: p.warnings,
      created_at: d.uploaded_at, started_at: p.status === "queued" ? null : d.uploaded_at,
      finished_at: isBusy(p) ? null : p.changed_at,
    };
    return HttpResponse.json({ items: [job] });
  }),
  http.get("/v1/documents/:id/chunks", ({ params, request }) => {
    const d = docs.find((x) => x.id === params.id);
    if (!d) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    const page = Number(new URL(request.url).searchParams.get("page") ?? 1);
    const text = docText[d.id]?.extract || "(dev mock)";
    // A docx has section headings and estimated pages (python-docx in Basic, before pages are
    // matched to the PDF copy).
    const docx = d.name.endsWith(".docx");
    const items = d.chunk_count > 0 && page === 1
      ? [{ seq: 0, page: 1, char_count: text.length, text, heading: docx ? "Chapter 1 General Provisions" : null }] : [];
    return HttpResponse.json({
      page, page_count: 1, chunk_count: d.chunk_count, offset: 0, pages_estimated: docx, items });
  }),
  http.get("/v1/documents/:id/original", ({ params }) => {
    const d = docs.find((x) => x.id === params.id);
    return d ? new HttpResponse(docText[d.id]?.original ?? "", { headers: { "Content-Type": "text/plain" } })
      : err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
  }),
  // The PDF rendition: an office document has none at first. Once requested, it exists after
  // two polls.
  http.get("/v1/documents/:id/renditions/pdf", ({ params }) => {
    const d = docs.find((x) => x.id === params.id);
    if (!d) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    const left = copies.get(d.id);
    const r = (status: Rendition["status"], page_count: number | null = null): Rendition =>
      ({ status, reason: null, page_count });
    if (left === undefined) return HttpResponse.json(r("none"));
    if (left > 0) { copies.set(d.id, left - 1); return HttpResponse.json(r("running")); }
    return HttpResponse.json(r("done", 1));
  }),
  http.post("/v1/documents/:id/renditions/pdf", ({ params }) => {
    const d = docs.find((x) => x.id === params.id);
    if (!d) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    if (!copies.has(d.id)) copies.set(d.id, 2);
    return HttpResponse.json({ status: "queued", reason: null, page_count: null } as Rendition, { status: 202 });
  }),
  http.get("/v1/documents/:id/renditions/pdf/file", ({ params }) => {
    const d = docs.find((x) => x.id === params.id);
    if (!d || copies.get(d.id) !== 0) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    return new HttpResponse(tinyPdf(d.name), { headers: { "Content-Type": "application/pdf" } });
  }),
  http.get("/v1/documents/:id/agent-keys", ({ params, request }) => {
    const d = docs.find((x) => x.id === params.id);
    if (!d) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    return HttpResponse.json({ items: keyReaders(chainOf(d.folder_id), userOf(request)?.username, d.id) });
  }),

  // Batch actions, including the move preview.
  http.post("/v1/batch/:action", async ({ request, params }) => {
    const raw = (await request.json()) as {
      document_ids?: string[]; folder_ids?: string[]; target_folder_id?: string; dry_run?: boolean;
      username?: string; preset_id?: string; overrides?: Record<string, { preset_id?: string }>;
    };
    const op = ({ process: "process", trash: "delete", move: "move", share: "add_manager", unshare: "remove_manager",
      "cancel-processing": "cancel_processing", "remove-from-search": "remove_from_search" } as Record<string, string>)[
      String(params.action)] ?? String(params.action);
    const body = {
      document_ids: raw.document_ids ?? [], folder_ids: raw.folder_ids, op, target_folder: raw.target_folder_id,
      preview: raw.dry_run, manager: raw.username, preset: raw.preset_id,
      choices: Object.fromEntries(Object.entries(raw.overrides ?? {}).map(([k, v]) => [k, { preset: v.preset_id }])),
    };
    const person = (u: string) => {
      const x = users.find((y) => y.username === u);
      return { username: u, name: x?.name ?? u };
    };
    if (body.op === "process") {
      const targets = docs.filter((x) => body.document_ids.includes(x.id) || (body.folder_ids ?? []).includes(x.folder_id));
      const live = targets;
      const rows = live.map((d) => ({ id: d.id, name: d.name, size_bytes: d.size_bytes,
        format: d.format, status: d.processing.status }));
      if (body.preview) return HttpResponse.json({ count: rows.length, documents: rows });
      if (live.some((d) => isBusy(d.processing)))
        return err(409, "already_processing", "Already processing — wait for it, or cancel processing first");
      if (!body.preset || !presets.some((p) => p.id === body.preset && p.availability !== "off"))
        return err(422, "unknown_preset", `No processing preset ${JSON.stringify(body.preset ?? null)} to process with`);
      lastChoice.preset = body.preset;
      for (const d of live) {
        const pid = body.choices?.[d.id]?.preset ?? body.preset;
        d.processing = planned(pid, d.name.split(".").pop()!.toLowerCase());
        if (d.processing.status !== "queued") continue;
        d.processing = { ...d.processing, status: "running", waiting_for: null };
        setTimeout(() => {
          d.processing = { ...d.processing, status: "done", waiting_for: null, changed_at: new Date().toISOString() };
          d.chunk_count = d.chunk_count || 3; d.indexed = true;
        }, 3000);
      }
      return HttpResponse.json({ count: live.length, documents: rows });
    }
    if (body.op === "cancel_processing" || body.op === "remove_from_search") {
      const inFolders = new Set(body.folder_ids ?? []);
      const targets = docs.filter((x) => body.document_ids.includes(x.id) || inFolders.has(x.folder_id));
      const none = NOT_PROCESSED;
      for (const d of targets) {
        if (body.op === "remove_from_search") { d.processing = none; d.chunk_count = 0; d.indexed = false; }
        else if (isBusy(d.processing)) d.processing = d.chunk_count > 0 ? { ...d.processing, status: "done" } : none;
      }
      return HttpResponse.json({ count: targets.length });
    }
    if (body.op === "add_manager" || body.op === "remove_manager") {
      // A selected folder is shared as a folder (everything below becomes visible), a selected
      // file as that file only. The same rule as the server.
      const who = users.find((u) => u.username === body.manager || u.name === body.manager);
      if (!who) return err(422, "unknown_person", `No one named ${body.manager ?? ""}`);
      let n = 0;
      for (const f of folders.filter((x) => (body.folder_ids ?? []).includes(x.id))) {
        const at = f.managers.findIndex((m) => m.username === who.username);
        if (body.op === "add_manager" && at < 0) {
          f.managers.push({ username: who.username, name: who.name, inherited_from: null, owner: false });
          n += 1;
        } else if (body.op === "remove_manager" && at >= 0 && !f.managers[at].inherited_from
          && !f.managers[at].owner) {
          f.managers.splice(at, 1); n += 1;
        }
      }
      for (const id of body.document_ids) {
        const list = (docShares[id] ??= []);
        if (body.op === "add_manager" && !list.includes(who.username)) { list.push(who.username); n += 1; }
        if (body.op === "remove_manager" && list.includes(who.username)) {
          list.splice(list.indexOf(who.username), 1); n += 1;
        }
      }
      if (body.op === "remove_manager" && n === 0)
        return err(422, "not_direct", "Nothing to remove here — their access comes from a folder above");
      return HttpResponse.json({ count: n });
    }
    if (body.op === "move") {
      const me = userOf(request)!;
      const moving = docs.filter((d) => body.document_ids.includes(d.id));
      const from = moving[0];
      const fromF = folders.find((f) => f.id === from?.folder_id);
      const toF = folders.find((f) => f.id === body.target_folder);
      const fromNames = new Set((fromF?.managers ?? []).map((m) => m.username));
      const toNames = new Set(toF ? toF.managers.map((m) => m.username) : [me.username]);
      // Ownership follows location: something moved out of another person's space belongs to
      // the owner of the new space (the server's _ownership_change).
      const dest = toF ? folderRootOwner(toF.id) : me.username;
      const src = [...new Set([...moving.map((d) => d.folder_id), ...(body.folder_ids ?? [])]
        .map((id) => folderRootOwner(id)).filter((o): o is string => !!o && o !== dest))].sort();
      const owned = { owners_from: src.map(person), owner_to: src.length && dest ? person(dest) : null };
      const access = {
        loses_access: [...fromNames].filter((n) => !toNames.has(n)).map(person),
        gains_access: [...toNames].filter((n) => !fromNames.has(n)).map(person),
      };
      if (body.preview) return HttpResponse.json({ count: moving.length, dry_run: true, ...access, ...owned });
      if (toF)
        for (const d of moving) { d.name = freeDocName(toF.id, d.name, d.id); d.folder_id = toF.id; }
      return HttpResponse.json({ count: moving.length, dry_run: false, ...access, ...owned });
    }
    if (body.op === "delete") {
      const gone = docs.filter((d) => body.document_ids.includes(d.id) || (body.folder_ids ?? []).includes(d.folder_id));
      for (const d of gone) docs.splice(docs.indexOf(d), 1);
      return HttpResponse.json({ count: gone.length });
    }
    return HttpResponse.json({ count: body.document_ids.length });
  }),

  // The presets available to the user: the admin shape reduced to the user-side fields.
  http.get("/v1/presets", ({ request }) => {
    const usable = usablePresets(request);
    const list: PresetList = {
      items: usable.map((p) => ({
        id: p.id, name: p.name, description: p.description,
        availability: p.availability === "admins" ? "admins" : "all", uses_model: p.uses_model,
        rules: p.rules.map((r) => ({
          formats: r.formats, read_as: r.read_as, processor: r.processor,
          uses_model: r.uses_model, options: r.options, missing: r.missing, not_running: r.not_running,
        })),
      })),
      last_used_id: usable.some((p) => p.id === lastChoice.preset) ? lastChoice.preset : null,
    };
    return HttpResponse.json(list);
  }),
  // The mock has no registered models, so the Process dialog shows free presets only.
  http.get("/v1/models", () =>
    HttpResponse.json({ items: [], default_id: null, last_used_id: null } as AiModelList)),

  http.get("/v1/trash", () => HttpResponse.json({ items: trash })),
  http.post("/v1/trash/:id/restore", () => new HttpResponse(null, { status: 204 })),

  // ── search: resolve the scope, filter, match. No answer generation.
  http.post("/v1/search", async ({ request }) => {
    const uid = principal(request)!;
    const body = (await request.json()) as {
      query: string; limit?: number; offset?: number; agent_key_id?: string | null;
      filter?: { folder_ids?: string[]; document_ids?: string[] } | null;
    };
    // Trying a search as an agent key from the console: only for a manager of that key (or an
    // admin). The scope is the key's (subfolders included).
    const me = users.find((x) => x.id === uid)!;
    const agent = body.agent_key_id ? agentKeys.find((a) => a.id === body.agent_key_id) : undefined;
    if (body.agent_key_id && (!agent || !(managesKey(agent, me.username) || me.role === "admin")))
      return notFound();
    const roots = agent?.scope.filter((x) => x.type === "folder").map((x) => x.id) ?? [];
    const vis = agent
      ? folders.filter((f) => roots.some((root) => subtree(root).includes(f.id))).map((f) => f.id)
      : visibleFolderIds(uid);
    const text = (d: Doc) => docText[d.id]?.extract ?? "";
    let pool = docs.filter((d) => vis.includes(d.folder_id) && d.chunk_count > 0);
    let disjoint = false;
    const inFolders = body.filter?.folder_ids ?? [], inDocs = body.filter?.document_ids ?? [];
    const filtered = inFolders.length > 0 || inDocs.length > 0;
    if (filtered) {
      const within = pool.filter((d) =>
        inFolders.some((f) => subtree(f).includes(d.folder_id)) || inDocs.includes(d.id));
      disjoint = within.length === 0 && pool.length > 0;
      pool = within;
    }
    const q = body.query.trim();
    const all = pool.filter((d) => q === "" || text(d).includes(q) || d.name.includes(q));
    const from = body.offset ?? 0, limit = body.limit ?? 10;
    const hits = all.slice(from, from + limit);
    const res: SearchResponse = {
      next_offset: all.length > from + limit ? from + limit : null,
      results: hits.map((d, i) => {
        // A docx has section headings and estimated pages, the same rule as for chunks.
        const docx = d.name.endsWith(".docx");
        return {
          document: { id: d.id, name: d.name, folder_path: folderPathFor(d.folder_id, agent ? "" : uid),
                      pages_estimated: docx },
          chunk_id: `${d.id}:${String(i % 3).padStart(5, "0")}`,
          excerpt: text(d).split("\n")[0].slice(0, 90), page: 1 + (i % 3),
          heading: docx ? "Chapter 1 General Provisions" : null, view_page_may_help: false,
          scores: { score: 0.032 - i * 0.002, lexical_rank: i + 1, dense_rank: i + 2 },
          passages: [],
        };
      }),
      steps: [
        { name: "Scope", detail: `${vis.length} folder${vis.length === 1 ? "" : "s"} you can read`
            + (filtered ? " → 1 after intersecting the filter" : "") },
        { name: "Index", detail: "default (postgres)" },
        { name: "Matched", detail: `${hits.length} ${hits.length === 1 ? "passage" : "passages"} by keywords`
            + ` · ${hits.length} by meaning` },
      ],
      warnings: disjoint ? ["filter_outside_scope"] : [],
      modes: ["lexical", "dense"],
    };
    return HttpResponse.json(res);
  }),
];
