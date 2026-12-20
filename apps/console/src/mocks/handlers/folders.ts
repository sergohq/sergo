/** Folders and their managers. */
import { HttpResponse, http } from "msw";
import type { Manager } from "../../api/types";
import { docShares, docs, folders, isManagerOf, users, visibleFolderIds } from "../data";
import type { MockFolder } from "../data";
import {
  chainOf,
  docOut,
  err,
  folderOut,
  isActive,
  isAdmin,
  keyReaders,
  managersOut,
  notFound,
  principal,
  siblingFolderTaken,
  unknownPerson,
  userOf,
} from "./kit";

export const foldersHandlers = [

  // ── folders ──────────────────────────────────────────
  http.get("/v1/folders", ({ request }) => {
    const uid = principal(request)!;
    const vis = visibleFolderIds(uid);
    return HttpResponse.json({ items: folders.filter((f) => vis.includes(f.id)).map((f) => folderOut(f, uid)) });
  }),

  http.get("/v1/folders/:id", ({ request, params }) => {
    const uid = principal(request)!;
    const f = folders.find((x) => x.id === params.id);
    if (!f || !visibleFolderIds(uid).includes(f.id))
      return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable"); // the two cases are not told apart
    return HttpResponse.json(folderOut(f, uid));
  }),

  // Creating a folder. New folders are added to the mock data.
  http.post("/v1/folders", async ({ request }) => {
    const uid = principal(request)!;
    const u = users.find((x) => x.id === uid)!;
    const body = (await request.json()) as { name: string; parent_id?: string | null; managers?: string[] };
    const match = (n: string) => users.find((x) => x.username === n || x.name === n);
    const unknown = (body.managers ?? []).filter((n) => !match(n));
    if (unknown.length)
      return err(422, "unknown_person", `No one named ${unknown.join(", ")} — give their username`);
    if (!body.name?.trim()) return err(422, "invalid_name", "Folder name is required");
    if (siblingFolderTaken(body.parent_id ?? null, body.name.trim()))
      return err(409, "name_taken", `There's already something called “${body.name.trim()}” here`);
    const managers: Manager[] = [u, ...(body.managers ?? []).map((n) => match(n)!)]
      .map((t) => ({ username: t.username, name: t.name, inherited_from: null, owner: false }));
    const f: MockFolder = {
      id: `f-${Date.now()}`, name: body.name, parent_id: body.parent_id ?? null, synced: false, personal: false,
      managers: managers.filter((m, i) => managers.findIndex((x) => x.username === m.username) === i),
      created_at: new Date().toISOString(), created_by: { username: u.username, name: u.name },
    };
    folders.push(f);
    return HttpResponse.json(folderOut(f, uid), { status: 201 });
  }),

  http.patch("/v1/folders/:id", async ({ request, params }) => {
    const f = folders.find((x) => x.id === params.id);
    if (!f) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    const body = (await request.json()) as { name?: string };
    if (body.name !== undefined) {
      const name = body.name.trim();
      if (!name) return err(422, "invalid_name", "Folder name is required");
      if (siblingFolderTaken(f.parent_id, name, f.id))
        return err(409, "name_taken", `There's already something called “${name}” here`);
      f.name = name;
    }
    return HttpResponse.json(folderOut(f, principal(request)!));
  }),

  // ── Folder managers: added and removed one at a time. An admin can add themselves to a folder
  // nobody manages ──
  http.get("/v1/folders/:id/managers", ({ request, params }) => {
    const uid = principal(request)!;
    const f = folders.find((x) => x.id === params.id);
    if (!f || !visibleFolderIds(uid).includes(f.id)) return notFound();
    return HttpResponse.json({ items: managersOut(f.managers, uid) });
  }),
  http.post("/v1/folders/:id/managers", async ({ request, params }) => {
    const uid = principal(request)!;
    const f = folders.find((x) => x.id === params.id);
    if (!f || !(isManagerOf(uid, f.id) || isAdmin(request))) return notFound();
    const { username } = (await request.json()) as { username: string };
    const t = users.find((x) => x.username === username?.trim().toLowerCase());
    if (!t || !isActive(t.username)) return unknownPerson(username);
    let m = f.managers.find((x) => x.username === t.username && !x.inherited_from);
    if (!m) {
      // Granting directly to someone who inherited turns that row into a direct one: one row
      // per person.
      f.managers = f.managers.filter((x) => x.username !== t.username);
      m = { username: t.username, name: t.name, inherited_from: null, owner: false };
      f.managers.push(m);
    }
    return HttpResponse.json(managersOut([m], uid)[0], { status: 201 });
  }),
  http.delete("/v1/folders/:id/managers/:username", ({ request, params }) => {
    const uid = principal(request)!;
    const f = folders.find((x) => x.id === params.id);
    if (!f || !isManagerOf(uid, f.id)) return notFound();
    const at = f.managers.findIndex((x) => x.username === params.username);
    if (at < 0) return notFound();
    if (f.managers[at].owner) return err(422, "cannot_remove_owner", "They own this — the owner can't be removed");
    if (f.managers[at].inherited_from)
      return err(422, "not_direct", "Nothing to remove here — their access comes from a folder above");
    if (!f.managers.some((x, i) => i !== at && isActive(x.username)))
      return err(422, "last_manager", "That's the last manager — someone has to keep managing this folder");
    f.managers.splice(at, 1);
    return new HttpResponse(null, { status: 204 });
  }),

  // To trash, with everything inside (the mock keeps no trash rows; it only removes them).
  http.delete("/v1/folders/:id", ({ params }) => {
    const i = folders.findIndex((x) => x.id === params.id);
    if (i < 0) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    const gone = new Set([String(params.id)]);
    for (let grew = true; grew;) {
      grew = false;
      for (const f of folders) if (f.parent_id && gone.has(f.parent_id) && !gone.has(f.id)) { gone.add(f.id); grew = true; }
    }
    for (let k = docs.length - 1; k >= 0; k--) if (gone.has(docs[k].folder_id)) docs.splice(k, 1);
    for (let k = folders.length - 1; k >= 0; k--) if (gone.has(folders[k].id)) folders.splice(k, 1);
    return new HttpResponse(null, { status: 204 });
  }),

  // The reverse lookup: keys that include this folder (directly or through a folder above). A
  // key that includes only a file inside is listed on that file.
  http.get("/v1/folders/:id/agent-keys", ({ params, request }) =>
    HttpResponse.json({ items: keyReaders(chainOf(params.id as string), userOf(request)?.username) })),

  // ── documents ────────────────────────────────────────
  http.get("/v1/documents", ({ request }) => {
    const uid = principal(request)!;
    const u = users.find((x) => x.id === uid);
    const q = new URL(request.url).searchParams;
    const folder = q.get("folder_id");
    const vis = visibleFolderIds(uid);
    // Files under Shared with me: shared as single files and not visible through a folder
    // (the server's shared_documents).
    let list = q.get("shared_with_me") === "true"
      ? docs.filter((d) => !!u && (docShares[d.id] ?? []).includes(u.username) && !vis.includes(d.folder_id))
      : docs.filter((d) => vis.includes(d.folder_id));
    if (folder) list = list.filter((d) => d.folder_id === folder);
    return HttpResponse.json({ items: list.map(docOut) });
  }),
];
