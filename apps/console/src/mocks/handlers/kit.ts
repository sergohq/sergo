/**
 * What the mock handlers share: the state that requests change, and the helpers that shape
 * responses the way the server does.
 */
import { HttpResponse } from "msw";
import type {
  AdminBrowseDocument,
  AdminBrowseFolder,
  AdminNotice,
  AdminUser,
  AdminUserDetail,
  AgentKey,
  AgentKeyReader,
  DeactivateResult,
  Doc,
  ExpireOld,
  Feedback,
  Folder,
  Manager,
  Notice,
  OpenSearchConnection,
  PersonRef,
  PreviousValue,
  Processing,
  Ref,
  ScopeItem,
  User, UserStatus,
} from "../../api/types";
import {
  NOT_PROCESSED,
  agentKeys,
  docShares,
  docs,
  folderPath,
  folderPathFor,
  folderRootOwner,
  folders,
  isManagerOf,
  personalKeys,
  presets,
  ruleOf,
  users,
  visibleFolderIds,
} from "../data";
import type { MockAgentKey, MockFolder } from "../data";

// The OpenSearch connection, disconnected at first. Unlike the server, the mock does not try
// to connect; it only checks the shape of the URL.
export const openSearch: OpenSearchConnection = {
  url: null, username: null, masked: null, source: null, problem: null, missing: [],
};

// ── Auth: Authorization Bearer tok_<userId> ─────────────
export function principal(req: Request): string | null {
  const h = req.headers.get("authorization") ?? "";
  // Usernames may also contain - . _ (the server's auth.USERNAME_RE). \w alone would not match
  // them.
  const m = h.match(/^Bearer tok_([\w.+-]+)$/);
  return m ? m[1] : null;
}

/**
 * Document id to the number of polls left until its rendition exists. Absent: not requested
 * yet.
 */
export const copies = new Map<string, number>();

/**
 * A one-page PDF with the name as its only line. Written by hand, since the mock only needs
 * to show that the PDF viewer works.
 */
export function tinyPdf(title: string): string {
  const text = title.replace(/[^\x20-\x7e]/g, "?").replace(/[()\\]/g, "");
  const stream = `BT /F1 18 Tf 72 720 Td (${text} - PDF copy) Tj ET`;
  const objs = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let out = "%PDF-1.4\n";
  const offsets: number[] = [];
  objs.forEach((o, i) => { offsets.push(out.length); out += `${i + 1} 0 obj\n${o}\nendobj\n`; });
  const xref = out.length;
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`;
  out += offsets.map((n) => `${String(n).padStart(10, "0")} 00000 n \n`).join("");
  out += `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`;
  return out;
}

export const err = (status: number, code: string, message: string) =>
  HttpResponse.json({ code, message }, { status });

// /admin/*: admin tokens only. Anything else gets 404 (missing and not allowed are not told
// apart).
export function isAdmin(request: Request): boolean {
  const uid = principal(request);
  return users.find((x) => x.id === uid)?.role === "admin";
}

export const pendingUsers = new Set<string>(["leo-finance"]);

/**
 * Deactivation has to persist in the mock too, for the screen to differ before and after.
 * Ethan has already left.
 */
export const deactivatedUsers = new Set<string>(["ethan-wu"]);

export const notFound = () => err(404, "not_found", "Not found, or not yours to see");

export const userOf = (req: Request) => users.find((x) => x.id === principal(req));

export const isActive = (username: string) => {
  const u = users.find((x) => x.username === username);
  return !!u && !pendingUsers.has(u.id) && !deactivatedUsers.has(u.id);
};

/** A person the mock no longer knows counts as someone who left. */
export const statusOf = (username: string): UserStatus => {
  const u = users.find((x) => x.username === username);
  return !u || deactivatedUsers.has(u.id) ? "deactivated" : pendingUsers.has(u.id) ? "pending" : "active";
};

/**
 * Visible through a folder, or shared as that single file. The same as the server's
 * _load_visible.
 */
export function canSeeDoc(uid: string, d: Doc): boolean {
  const u = users.find((x) => x.id === uid);
  return visibleFolderIds(uid).includes(d.folder_id) || (!!u && (docShares[d.id] ?? []).includes(u.username));
}

// A name is unique within its folder. Case is ignored.
export const siblingFolderTaken = (parent: string | null, name: string, exclude?: string) =>
  folders.some((f) => f.parent_id === parent && f.id !== exclude && f.name.toLowerCase() === name.toLowerCase());

/** Names the user did not type (upload, move) get a number: "Report (1).pdf". */
export function freeDocName(folder: string, name: string, exclude?: string): string {
  const taken = new Set(docs.filter((d) => d.folder_id === folder && d.id !== exclude).map((d) => d.name.toLowerCase()));
  if (!taken.has(name.toLowerCase())) return name;
  const dot = name.lastIndexOf(".");
  const [stem, ext] = dot > 0 ? [name.slice(0, dot), name.slice(dot)] : [name, ""];
  for (let n = 1; ; n++) if (!taken.has(`${stem} (${n})${ext}`.toLowerCase())) return `${stem} (${n})${ext}`;
}

// ── Install settings, as in the server's install.py: edited fields laid over the environment
// (fixed values here) ──
export const INSTALL_DEFAULTS = {
  signup: "approval", verify_email: true, sign_in: "password", require_name: true, people_search: "directory", session_hours: 12, original_on_demand: false, trash_days: 30, audit_days: 0,
  credit_unit: "$", margin_percent: 15, signup_credit: 0,
};

export type InstallKey = keyof typeof INSTALL_DEFAULTS;

export const installStored: Partial<Record<InstallKey, unknown>> = {};

export const installNow = () => ({ ...INSTALL_DEFAULTS, ...installStored }) as typeof INSTALL_DEFAULTS;

// The mock has no email: sign-up skips confirmation (so the approval flow shows), and the
// password reset screens use the handlers below.
export const installView = () => ({ values: installNow(), defaults: INSTALL_DEFAULTS, changed: Object.keys(installStored).sort(),
  mail: false });

// ── Admin › All documents, in the shape of the server's routes/admin/folders.py (no content,
// no preview) ──
export function ownerOfFolder(id: string) {
  const p = folderRootOwner(id);
  const u = p ? users.find((x) => x.username === p) : undefined;
  return u ? { username: u.username, name: u.name, status: statusOf(u.username) } : null;
}

export function browseFolder(f: MockFolder): AdminBrowseFolder {
  const owner = ownerOfFolder(f.id);
  return {
    id: f.id, name: f.personal && owner ? `${owner.name}'s documents` : f.name,
    personal: f.personal, synced: f.synced, owner, managers: managersOut(f.managers, null),
    folder_count: folders.filter((x) => x.parent_id === f.id).length,
    document_count: docs.filter((d) => d.folder_id === f.id).length,
  };
}

export const browseDoc = (d: Doc): AdminBrowseDocument => ({
  id: d.id, name: d.name, processing: d.processing, chunk_count: d.chunk_count,
  shared_with: (docShares[d.id] ?? []).map(person), uploaded_by: d.uploaded_by, uploaded_at: d.uploaded_at,
});

export function subtree(root: string): string[] {
  const out = [root];
  for (let i = 0; i < out.length; i++) for (const f of folders) if (f.parent_id === out[i]) out.push(f.id);
  return out;
}

/** The same rule as the server's keys.AGENT_NAME. */
export const AGENT_NAME = /^[a-z][a-z0-9]*(-[a-z0-9]+)*$/;

export const agentNameOk = (n: string) => n.length >= 2 && n.length <= 32 && AGENT_NAME.test(n);

export const badAgentName = () => err(422, "invalid_agent_name",
  "Use 2–32 lowercase letters, numbers and dashes, starting with a letter — e.g. hr-handbook");

// ── Key values, in the shape of the server's keys.generate and mask (a 30-character body + a
// 6-character checksum) ──
export const BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";

export function newValue(prefix: string): { value: string; masked: string } {
  const body = Array.from({ length: 36 }, () => BASE62[Math.floor(Math.random() * 62)]).join("");
  return { value: prefix + body, masked: `${prefix}${body.slice(0, 4)}••••••••${body.slice(-4)}` };
}

export const EXPIRE_MS: Record<ExpireOld, number> = { now: 0, "1h": 3_600_000, "24h": 86_400_000, "7d": 604_800_000 };

/** Only before its expiry; an expired one counts as absent (the server's _previous). */
export const livePrevious = (p: PreviousValue | null) => (p && Date.parse(p.expires_at) > Date.now() ? p : null);

export const latest = (...ts: (string | null | undefined)[]) =>
  ts.filter((t): t is string => !!t).sort((x, y) => Date.parse(x) - Date.parse(y)).at(-1) ?? null;

/**
 * Issues a new value and makes the current one the old value. Refused while an old value
 * still works (the server's _rolled).
 */
export function roll(k: { masked: string | null; last_used_at: string | null; previous: PreviousValue | null },
  prefix: string, expire: ExpireOld): string | Response {
  const live = livePrevious(k.previous);
  if (live)
    return err(409, "roll_in_progress", `The old value still works until ${live.expires_at} — end it first`);
  const fresh = newValue(prefix);
  k.previous = k.masked && expire !== "now"
    ? { masked: k.masked, expires_at: new Date(Date.now() + EXPIRE_MS[expire]).toISOString(),
        last_used_at: k.last_used_at }
    : null;
  k.masked = fresh.masked;
  k.last_used_at = null;
  return fresh.value;
}

/**
 * What a key can read. Deleted items are not dropped silently but marked `deleted` (the
 * server's scope_items). A viewer of "" gives the paths as a key sees them.
 */
export function scopeItems(a: MockAgentKey, viewer: string): ScopeItem[] {
  return a.scope.map(({ type, id }) => {
    if (type === "folder") {
      const f = folders.find((x) => x.id === id);
      if (f) return { type, id, name: f.name, path: folderPathFor(id, viewer), deleted: false };
    } else {
      const d = docs.find((x) => x.id === id);
      if (d) return { type, id, name: d.name, path: folderPathFor(d.folder_id, viewer), deleted: false };
    }
    return { type, id, name: "", path: "", deleted: true };
  });
}

export function agentKeyOut(a: MockAgentKey, viewer: string): AgentKey {
  return {
    id: a.id, name: a.name, description: a.description, scope: scopeItems(a, viewer), managers: a.managers,
    masked: a.masked, issued_by: a.issued_by ? person(a.issued_by) : null, issued_at: a.issued_at,
    issuer_lost_manager: !!a.issued_by && !a.managers.some((m) => m.username === a.issued_by),
    last_used_at: a.last_used_at, previous: livePrevious(a.previous), created_at: a.created_at,
  };
}

export const managesKey = (a: MockAgentKey, username: string | undefined) =>
  !!username && a.managers.some((m) => m.username === username);

export const userByName = (username: string) => users.find((x) => x.username === username);

export const unknownPerson = (username: string) =>
  err(422, "unknown_person", `No one named ${username} — give their username`);

/**
 * Only a manager of an item can add it. For a file, a person it is shared with directly can
 * too (the server's _assert_can_add).
 */
export function cantAdd(uid: string, folderIds: string[], docIds: string[]): Response | null {
  const u = users.find((x) => x.id === uid)!;
  const bad = [
    ...folderIds.filter((f) => !isManagerOf(uid, f)).map(folderPath),
    ...docIds.filter((id) => {
      const d = docs.find((x) => x.id === id);
      return !d || !(isManagerOf(uid, d.folder_id) || (docShares[id] ?? []).includes(u.username));
    }),
  ];
  return bad.length
    ? err(422, "not_manager", `You can only add what you manage, and you don't manage: ${bad.join(", ")}`)
    : null;
}

// ── The shapes of Admin › Keys, as in the server's routes/admin/keys.py ──
export function adminOwners(a: MockAgentKey) {
  return a.managers
    .map((m) => ({ username: m.username, name: m.name, status: statusOf(m.username) }))
    .sort((x, y) => Number(y.status === "active") - Number(x.status === "active"));
}

export function adminAgentRow(a: MockAgentKey) {
  const owners = adminOwners(a);
  return {
    id: a.id, name: a.name, description: a.description, managers: owners,
    manager_left: owners.length === 0 || owners.some((o) => o.status !== "active"),
    read_count: scopeItems(a, "").filter((x) => !x.deleted).length, masked: a.masked,
    last_used_at: latest(a.last_used_at, livePrevious(a.previous)?.last_used_at), created_at: a.created_at,
  };
}

export function adminAgentDetail(a: MockAgentKey) {
  const items = scopeItems(a, "");
  return {
    ...adminAgentRow(a), can_read: items.filter((x) => !x.deleted),
    deleted_read_count: items.filter((x) => x.deleted).length,
    issued_by: a.issued_by ? person(a.issued_by) : null, issued_at: a.issued_at,
    previous: livePrevious(a.previous),
  };
}

/**
 * What deactivation leaves behind: folders and agent keys with no manager other than this
 * person, and the personal keys that are deleted with them.
 */
export function offboardPreview(id: string, viewerId: string | null, dry_run: boolean): DeactivateResult {
  const u = users.find((x) => x.id === id);
  if (!u)
    return { dry_run, sole_manager_folders: [], sole_manager_agent_keys: [], personal_key_count: 0 };
  const only = (ms: { username: string }[]) =>
    ms.length > 0 && ms.every((m) => m.username === u.username);
  return {
    dry_run,
    sole_manager_folders: folders.filter((f) => only(f.managers))
      .map((f) => ({ id: f.id, name: f.name, path: folderPathFor(f.id, viewerId) })),
    sole_manager_agent_keys: agentKeys.filter((a) => only(a.managers)).map((a) => ({ id: a.id, name: a.name })),
    personal_key_count: (personalKeys[id] ?? []).length,
  };
}

/** One row of Admin › Users. The mock keeps no credits. */
export const adminUserOut = (u: User): AdminUser => ({
  id: u.id, username: u.username, name: u.name, title: u.title || null, role: u.role,
  status: pendingUsers.has(u.id) ? "pending" : deactivatedUsers.has(u.id) ? "deactivated" : "active",
  created_at: "2026-08-01T00:00:00Z", balance: 0, reserved: 0,
});

/** The counts for the details pane, with the same fields as the server's user_detail. */
export function adminUserDetail(u: User, viewerId: string | null): AdminUserDetail {
  const root = folders.find((f) => f.id === `f-p-${u.id}`);
  const below = root ? subtree(root.id) : [];
  const pv = offboardPreview(u.id, viewerId, true);
  return {
    ...adminUserOut(u), root_id: root?.id ?? null, folder_count: Math.max(0, below.length - 1),
    document_count: docs.filter((d) => below.includes(d.folder_id)).length,
    sole_folder_count: pv.sole_manager_folders.length,
    agent_key_count: agentKeys.filter((a) => managesKey(a, u.username)).length,
    sole_agent_key_count: pv.sole_manager_agent_keys.length,
    personal_key_count: pv.personal_key_count, last_signed_in_at: null, subscribed_at: null,
  };
}

/** The last approved choice, which the Process dialog preselects. */
export const lastChoice: { preset: string | null } = { preset: null };

/**
 * The processing status a format gets when processed with a preset. The same rule as the
 * server's presets.plan: without a rule it fails.
 */
export function planned(presetId: string, ext: string): Processing {
  const p = presets.find((x) => x.id === presetId && x.availability !== "off");
  const r = ruleOf(p, ext);
  const changed_at = new Date().toISOString();
  if (!p || !r) return { ...NOT_PROCESSED, status: "failed", preset: { id: presetId, name: p?.name ?? null },
    error: `${p?.name ?? presetId} can't read .${ext}`, changed_at };
  return { ...NOT_PROCESSED, status: "queued", waiting_for: "turn", preset: { id: p.id, name: p.name },
    processor: r.processor, rendition_format: r.read_as, changed_at };
}

export const isBusy = (p: Processing) => p.status === "queued" || p.status === "running";

/** A reference to a person by username. For someone not in `users`, the name is the username. */
export function person(username: string): PersonRef {
  const u = users.find((x) => x.username === username);
  return { username, name: u?.name ?? username };
}

/**
 * A document as returned. docShares is the source of the directly shared people, so
 * shared_with is filled in on output.
 */
export const docOut = (d: Doc): Doc => ({ ...d, shared_with: (docShares[d.id] ?? []).map(person) });

/** The presets a user can choose. Presets limited to admins are for admins only. */
export function usablePresets(request: Request) {
  const admin = isAdmin(request);
  return presets.filter((p) => !p.removed && (p.availability === "all" || (admin && p.availability === "admins")));
}

/** Recorded verdicts. The mock keeps them in memory only. */
export const feedback: Feedback[] = [];

/**
 * A personal root is not shown under the person's bare name. The viewer's own is "My
 * documents" (the server's folder_path_for).
 */
export function labelRef(ref: Ref, viewer: string | null): Ref {
  const f = folders.find((x) => x.id === ref.id);
  if (!f?.personal) return ref;
  return { id: ref.id, name: viewer && f.id === `f-p-${viewer}` ? "My documents" : `${f.name}'s documents` };
}

export const managersOut = (ms: Manager[], viewer: string | null): Manager[] =>
  ms.map((m) => ({ ...m, inherited_from: m.inherited_from && labelRef(m.inherited_from, viewer) }));

/** A folder as returned. own_root depends on the viewer. */
export const folderOut = (f: MockFolder, viewer: string): Folder =>
  ({ ...f, own_root: f.id === `f-p-${viewer}`, managers: managersOut(f.managers, viewer) });

/** The folder and the folders above it. */
export function chainOf(id: string): string[] {
  const out: string[] = [];
  for (let cur = folders.find((x) => x.id === id); cur; cur = folders.find((x) => x.id === cur!.parent_id))
    out.push(cur.id);
  return out;
}

/**
 * The managers of a document, in order: the owner, people the file is shared with directly,
 * people inherited from folders (the server's document_managers_list).
 */
export function documentManagers(d: Doc): Manager[] {
  const f = folders.find((x) => x.id === d.folder_id);
  const direct: Manager[] = (docShares[d.id] ?? [])
    .map((u) => ({ ...person(u), inherited_from: null, owner: false }));
  const viaFolder = (f?.managers ?? []).filter((m) => !direct.some((x) => x.username === m.username))
    .map((m) => ({ ...m, inherited_from: m.inherited_from ?? (f ? { id: f.id, name: f.name } : null) }));
  return [...direct, ...viaFolder].sort((a, b) => Number(b.owner) - Number(a.owner));
}

/**
 * "Which keys can read" for a folder or a document, one row per key (the server's
 * _shared.agent_key_readers).
 */
export function keyReaders(folderChain: string[], me: string | undefined, docId?: string): AgentKeyReader[] {
  return agentKeys.flatMap((a): AgentKeyReader[] => {
    const byFolder = a.scope.some((x) => x.type === "folder" && folderChain.includes(x.id));
    const byDoc = !!docId && a.scope.some((x) => x.type === "document" && x.id === docId);
    if (!byFolder && !byDoc) return [];
    return [{ id: a.id, name: a.name, managers: a.managers, mine: managesKey(a, me),
      via: byFolder ? "folder" : "document" }];
  }).sort((x, y) => x.name.localeCompare(y.name));
}

// Notices: those written by an admin are here. A system notice (storage) is always shown to
// non-admins; the server derives it from the current state.
export const notices: AdminNotice[] = [{
  id: "nMaint15", kind: "warning", title: "Scheduled maintenance on Sat, Nov 15",
  body: "Sergo will be read-only from 02:00 to 04:00 KST while we upgrade the database.\n\n"
    + "- Uploads and processing pause. Anything queued picks up again afterwards.\n"
    + "- Search, documents and agent keys keep working.",
  placement: "both", audience: "all", link_url: null, link_label: null,
  starts_at: "2026-11-12T00:00:00Z", ends_at: "2026-11-15T19:00:00Z",
  created_by: { username: "admin", name: "Site Admin" }, created_at: "2026-11-12T00:00:00Z",
}];

export const STORAGE_NOTICE: Notice = {
  id: "storage-90", kind: "warning", title: "You've used 92% of your storage",
  body: "942.1 MB of 1024.0 MB. Files in Trash count too — empty it to free up space.",
  placement: "banner", link_url: "/documents?view=trash", link_label: "Open Trash", dismissible: true,
  created_by: null, starts_at: null,
};
