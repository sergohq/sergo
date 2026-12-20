/** Admin: users, everyone's keys, browsing folders, install settings, the audit log. */
import { HttpResponse, http } from "msw";
import type { AuditPage, HandOverResult, Manager } from "../../api/types";
import { adminData, agentKeys, audit, docs, folders, personalKeys, users } from "../data";
import type { MockFolder } from "../data";
import {
  INSTALL_DEFAULTS,
  InstallKey,
  adminAgentDetail,
  adminAgentRow,
  adminUserDetail,
  adminUserOut,
  browseDoc,
  browseFolder,
  chainOf,
  deactivatedUsers,
  documentManagers,
  err,
  installStored,
  installView,
  isActive,
  statusOf,
  isAdmin,
  keyReaders,
  managersOut,
  managesKey,
  notFound,
  offboardPreview,
  pendingUsers,
  principal,
  siblingFolderTaken,
  subtree,
  unknownPerson,
  userByName,
} from "./kit";

export const adminHandlers = [

  http.get("/v1/admin/users", ({ request }) => isAdmin(request)
    ? HttpResponse.json({ items: users.map(adminUserOut) }) : notFound()),
  http.get("/v1/admin/users/:id", ({ request, params }) => {
    const u = users.find((x) => x.id === params.id);
    return !isAdmin(request) || !u ? notFound()
      : HttpResponse.json(adminUserDetail(u, principal(request)));
  }),

  http.post("/v1/admin/users/:id/approve", ({ params }) => {
    const u = users.find((x) => x.id === params.id);
    if (!u) return notFound();
    pendingUsers.delete(u.id);
    return HttpResponse.json(adminUserOut(u));
  }),

  // With dry_run it only reports what would be left. The confirm dialog asks before
  // deactivating.
  http.post("/v1/admin/users/:id/deactivate", async ({ request, params }) => {
    const id = String(params.id);
    const u = users.find((x) => x.id === id);
    if (!u || deactivatedUsers.has(id)) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    if (u.role === "admin")
      return err(422, "cannot_deactivate_admin", "Admin accounts can't be deactivated — an install must keep a way back in");
    const b = (await request.json().catch(() => null)) as { dry_run?: boolean } | null;
    const pv = offboardPreview(id, principal(request), !!b?.dry_run);
    if (pv.dry_run) return HttpResponse.json(pv);
    deactivatedUsers.add(id);
    // Agent keys this user managed alone are taken over by the admin, so the agents keep
    // working.
    for (const key of pv.sole_manager_agent_keys) {
      const a = agentKeys.find((x) => x.id === key.id)!;
      if (!managesKey(a, "admin")) a.managers.unshift({ username: "admin", name: "Site Admin" });
    }
    personalKeys[id] = [];
    return HttpResponse.json(pv);
  }),

  http.post("/v1/admin/users/:id/reactivate", ({ params }) => {
    const id = String(params.id);
    const u = users.find((x) => x.id === id);
    if (!u || pendingUsers.has(id) || !deactivatedUsers.has(id))
      return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    // Deleted personal keys are not brought back: that takes issuing new ones, not
    // reactivation.
    deactivatedUsers.delete(id);
    return HttpResponse.json(adminUserOut(u));
  }),

  http.post("/v1/admin/users/:id/reject", ({ params }) => {
    const id = String(params.id);
    pendingUsers.delete(id);
    const i = users.findIndex((u) => u.id === id);
    if (i >= 0) users.splice(i, 1);
    return new HttpResponse(null, { status: 204 });
  }),

  // ── Admin › Keys: metadata only. An admin can change the owner and revoke ──
  http.get("/v1/admin/agent-keys", ({ request }) => !isAdmin(request) ? notFound()
    : HttpResponse.json({
      items: [...agentKeys].sort((x, y) => y.created_at.localeCompare(x.created_at)).map(adminAgentRow),
    })),
  http.get("/v1/admin/agent-keys/:id", ({ request, params }) => {
    const a = agentKeys.find((x) => x.id === params.id);
    return !isAdmin(request) || !a ? notFound() : HttpResponse.json(adminAgentDetail(a));
  }),
  // Sets the owner to one person. It replaces, not adds (the server's change_owner).
  http.post("/v1/admin/agent-keys/:id/change-owner", async ({ request, params }) => {
    const a = agentKeys.find((x) => x.id === params.id);
    if (!isAdmin(request) || !a) return notFound();
    const { username } = (await request.json()) as { username: string };
    const t = userByName(username);
    if (!t || !isActive(t.username)) return unknownPerson(username);
    a.managers = [{ username: t.username, name: t.name }];
    return HttpResponse.json(adminAgentDetail(a));
  }),
  // Revokes the value only (the old value too). The name, scope and owner remain, and the
  // owner gets a new value by rolling.
  http.post("/v1/admin/agent-keys/:id/revoke", ({ request, params }) => {
    const a = agentKeys.find((x) => x.id === params.id);
    if (!isAdmin(request) || !a) return notFound();
    a.masked = null;
    a.previous = null;
    return HttpResponse.json(adminAgentDetail(a));
  }),
  http.get("/v1/admin/personal-keys", ({ request }) => !isAdmin(request) ? notFound()
    : HttpResponse.json({
      items: Object.entries(personalKeys).flatMap(([uid, ks]) => {
        const u = users.find((x) => x.id === uid)!;
        return ks.map((k) => ({
          id: k.id, access: k.access, masked: k.masked,
          owner: { username: u.username, name: u.name, status: statusOf(u.username) },
          created_at: k.created_at, last_used_at: k.last_used_at,
        }));
      }).sort((x, y) => y.created_at.localeCompare(x.created_at)),
    })),
  http.delete("/v1/admin/personal-keys/:id", ({ request, params }) => {
    if (!isAdmin(request)) return notFound();
    for (const ks of Object.values(personalKeys)) {
      const at = ks.findIndex((k) => k.id === params.id);
      if (at >= 0) { ks.splice(at, 1); return new HttpResponse(null, { status: 204 }); }
    }
    return notFound();
  }),

  // Admin only: picking a user reproduces that person's documents (metadata only). A shared
  // folder appears under every person who manages it, which is correct.
  http.get("/v1/admin/browse", ({ request }) => {
    if (!isAdmin(request)) return notFound();
    const id = new URL(request.url).searchParams.get("folder_id");
    if (!id) return HttpResponse.json({
      folder: null, crumbs: [], documents: [],
      folders: folders.filter((f) => f.personal).map(browseFolder).sort((x, y) => x.name.localeCompare(y.name)),
    });
    const here = folders.find((f) => f.id === id);
    if (!here) return notFound();
    const up: (typeof folders)[number][] = [];
    for (let cur: typeof here | undefined = here; cur; cur = folders.find((f) => f.id === cur!.parent_id)) up.unshift(cur);
    const crumbs = up.map(browseFolder).map((c) => ({ id: c.id, name: c.name }));
    return HttpResponse.json({
      folder: browseFolder(here), crumbs,
      folders: folders.filter((f) => f.parent_id === id).map(browseFolder).sort((x, y) => x.name.localeCompare(y.name)),
      documents: docs.filter((d) => d.folder_id === id).map(browseDoc).sort((x, y) => x.name.localeCompare(y.name)),
    });
  }),
  http.get("/v1/admin/documents/:id", ({ request, params }) => {
    const d = docs.find((x) => x.id === params.id);
    const f = d && folders.find((x) => x.id === d.folder_id);
    if (!isAdmin(request) || !d || !f) return notFound();
    const read_by = keyReaders(chainOf(f.id), undefined, d.id).map(({ id, name, via }) => ({ id, name, via }));
    return HttpResponse.json({
      ...browseDoc(d), folder_id: d.folder_id, read_by, managers: managersOut(documentManagers(d), null),
    });
  }),

  // ── Editing people, passwords, hand-over (the server's routes/admin/users.py) ──
  http.patch("/v1/admin/users/:id", async ({ request, params }) => {
    const u = users.find((x) => x.id === params.id);
    if (!isAdmin(request) || !u) return notFound();
    const b = (await request.json()) as { name?: string; title?: string };
    if (b.name !== undefined) {
      u.name = b.name.trim() || u.username;
      const root = folders.find((f) => f.id === `f-p-${u.id}`);
      if (root) root.name = u.name;
    }
    if (b.title !== undefined) u.title = b.title.trim();
    return HttpResponse.json(adminUserOut(u));
  }),
  http.post("/v1/admin/users/:id/password", async ({ request, params }) => {
    if (!isAdmin(request) || !users.some((x) => x.id === params.id)) return notFound();
    const { new_password } = (await request.json()) as { new_password: string };
    if (new_password.length < 8) return err(422, "weak_password", "Password must be at least 8 characters");
    return new HttpResponse(null, { status: 204 });
  }),
  // Moves what is in the root of someone who left under the recipient's root, as
  // "<name>'s documents". Ownership follows location.
  http.post("/v1/admin/users/:id/hand-over", async ({ request, params }) => {
    const src = users.find((x) => x.id === params.id);
    if (!isAdmin(request) || !src) return notFound();
    if (isActive(src.username)) return err(422, "still_active", "Only a deactivated person's documents can be handed over");
    const { to } = (await request.json()) as { to: string };
    const dst = users.find((x) => x.username === to);
    if (!dst || !isActive(dst.username)) return unknownPerson(to);
    const srcRoot = `f-p-${src.id}`, dstRoot = `f-p-${dst.id}`;
    const kids = folders.filter((f) => f.parent_id === srcRoot);
    const files = docs.filter((d) => d.folder_id === srcRoot);
    if (!kids.length && !files.length) return err(422, "nothing_to_hand_over", "Their documents are empty");
    const base = `${src.name}'s documents`;
    let name = base;
    for (let n = 1; siblingFolderTaken(dstRoot, name); n++) name = `${base} (${n})`;
    const owner: Manager = { username: dst.username, name: dst.name, inherited_from: null, owner: true };
    const nf: MockFolder = {
      id: `f-${Date.now()}`, name, parent_id: dstRoot, synced: false, personal: false, managers: [owner],
      created_at: new Date().toISOString(), created_by: { username: dst.username, name: dst.name },
    };
    folders.push(nf);
    kids.forEach((f) => { f.parent_id = nf.id; });
    files.forEach((d) => { d.folder_id = nf.id; });
    // The mock stores managers already expanded, so the owner is replaced on everything
    // below the moved folder.
    const moved = subtree(nf.id);
    for (const f of folders.filter((x) => moved.includes(x.id) && x.id !== nf.id))
      f.managers = [owner, ...f.managers.filter((m) => !m.owner && m.username !== src.username)];
    return HttpResponse.json({ folder: { id: nf.id, name }, folder_count: moved.length - 1,
      document_count: docs.filter((d) => moved.includes(d.folder_id)).length } as HandOverResult);
  }),

  // ── Install settings ──
  http.get("/v1/admin/settings", ({ request }) => isAdmin(request) ? HttpResponse.json(installView()) : notFound()),
  http.patch("/v1/admin/settings", async ({ request }) => {
    if (!isAdmin(request)) return notFound();
    const b = (await request.json()) as Record<string, unknown>;
    const bad = Object.keys(b).filter((k) => !(k in INSTALL_DEFAULTS));
    if (bad.length) return err(422, "invalid_setting", `No setting named ${bad.join(", ")}`);
    for (const [k, v] of Object.entries(b)) {
      if (v === null) delete installStored[k as InstallKey];
      else installStored[k as InstallKey] = v;
    }
    return HttpResponse.json(installView());
  }),
  http.get("/v1/admin/orphans", ({ request }) => isAdmin(request) ? HttpResponse.json(adminData.orphans) : err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable")),
  // Filtering and paging happen on the server (the server's admin/audit.py), and the console
  // receives one page at a time. The mock's cursor is the number of rows to skip.
  http.get("/v1/admin/audit", ({ request }) => {
    if (!isAdmin(request)) return notFound();
    const u = new URL(request.url).searchParams;
    const q = (u.get("q") ?? "").trim().toLowerCase();
    const who = u.get("who") ?? "all";
    const offset = Number(u.get("cursor") ?? 0), limit = Number(u.get("limit") ?? 50);
    const rows = audit.filter((e) =>
      (!q || [e.actor, e.action, e.target, e.end_user ?? ""].some((f) => f.toLowerCase().includes(q)))
      && (who === "all" || (who === "keys") === e.actor.startsWith("sgk_")));
    const page: AuditPage = { total: rows.length, items: rows.slice(offset, offset + limit),
      next_cursor: offset + limit < rows.length ? String(offset + limit) : null };
    return HttpResponse.json(page);
  }),
];
