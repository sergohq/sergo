import type { Folder, ScopeItem } from "../api/types";

/**
 * A scope is what this product already means by scope: a list of folders
 * (subtree included) plus a list of individual documents as exceptions —
 * the same shape as `agent_key_scope` on the server, and as a search filter.
 *
 * Empty means "everything in reach" everywhere it's used — no narrowing.
 */
export interface Scope {
  folders: string[];
  documents: string[];
}

export const EMPTY_SCOPE: Scope = { folders: [], documents: [] };

/**
 * The scope as URL parameters: ?in=folder,folder&doc=document. Search keeps it there so a reload
 * or a shared link gives the same scope.
 */
export function scopeFromParams(p: URLSearchParams): Scope {
  const list = (k: string) => (p.get(k) ?? "").split(",").filter(Boolean);
  return { folders: list("in"), documents: list("doc") };
}
export function withScope(p: URLSearchParams, s: Scope): URLSearchParams {
  const next = new URLSearchParams(p);
  if (s.folders.length) next.set("in", s.folders.join(",")); else next.delete("in");
  if (s.documents.length) next.set("doc", s.documents.join(",")); else next.delete("doc");
  return next;
}
export const isEmptyScope = (s: Scope) => s.folders.length === 0 && s.documents.length === 0;

/**
 * What an agent key can read now. Deleted items are left out: the picker cannot hold them again,
 * and nothing is read through them.
 */
export function scopeOf(items: ScopeItem[]): Scope {
  const live = items.filter((x) => !x.deleted);
  return {
    folders: live.filter((x) => x.type === "folder").map((x) => x.id),
    documents: live.filter((x) => x.type === "document").map((x) => x.id),
  };
}

/**
 * Strict ancestors, walking only through folders the viewer can see. A folder
 * mounted from elsewhere stops the walk — it isn't physically under the
 * viewer's root, so ticking the root must not silently include it.
 */
export function ancestorIds(folders: Folder[], id: string): string[] {
  const byId = new Map(folders.map((f) => [f.id, f]));
  const out: string[] = [];
  let cur = byId.get(id)?.parent_id ?? null;
  while (cur && byId.has(cur)) {
    out.push(cur);
    cur = byId.get(cur)!.parent_id ?? null;
  }
  return out;
}

export const descendantIds = (folders: Folder[], id: string): string[] =>
  folders.filter((f) => ancestorIds(folders, f.id).includes(id)).map((f) => f.id);

/** Covered by an ancestor — ticked, but not editable at this level. */
export const folderCoveredByAncestor = (scope: Scope, folders: Folder[], id: string) =>
  ancestorIds(folders, id).some((a) => scope.folders.includes(a));

export const folderIncluded = (scope: Scope, folders: Folder[], id: string) =>
  scope.folders.includes(id) || folderCoveredByAncestor(scope, folders, id);

/** A document is in scope by name, or because its folder (or an ancestor) is. */
export const documentIncluded = (scope: Scope, folders: Folder[], docId: string, folderId: string) =>
  scope.documents.includes(docId) || folderIncluded(scope, folders, folderId);

/**
 * Adding a folder drops everything it now covers — child folders and the files
 * inside them alike. Keeping the value minimal matters: it's what gets sent to
 * the server, a scope that lists both a folder and its children reads as if the
 * children were special, and a tick that swallowed only half of it would untick
 * back to a different selection than the one it replaced.
 */
export function toggleFolder(
  scope: Scope,
  folders: Folder[],
  id: string,
  next: boolean,
  docFolders?: Map<string, string>,
): Scope {
  if (!next) return { ...scope, folders: scope.folders.filter((f) => f !== id) };
  const covered = new Set([id, ...descendantIds(folders, id)]);
  return {
    folders: [...scope.folders.filter((f) => !covered.has(f)), id],
    // A file we can't place stays — being unable to prove it's inside isn't
    // grounds for dropping it
    documents: scope.documents.filter((d) => {
      const home = docFolders?.get(d);
      return !home || !covered.has(home);
    }),
  };
}

export function toggleDocument(scope: Scope, docId: string, next: boolean): Scope {
  return next
    ? { ...scope, documents: [...scope.documents.filter((d) => d !== docId), docId] }
    : { ...scope, documents: scope.documents.filter((d) => d !== docId) };
}

export function scopeSummary(scope: Scope, emptyLabel: string): string {
  if (isEmptyScope(scope)) return emptyLabel;
  const parts: string[] = [];
  if (scope.folders.length) parts.push(`${scope.folders.length} folder${scope.folders.length > 1 ? "s" : ""}`);
  if (scope.documents.length) parts.push(`${scope.documents.length} file${scope.documents.length > 1 ? "s" : ""}`);
  return parts.join(" · ");
}

/**
 * Folders with something in scope underneath but not taken whole — the mark
 * that says "look inside". A folder holding a ticked file counts too, so the
 * caller passes what it knows of document → folder; ids it can't place simply
 * don't mark anything.
 */
export function partialFolderIds(
  scope: Scope,
  folders: Folder[],
  docFolders?: Map<string, string>,
): Set<string> {
  const byId = new Map(folders.map((f) => [f.id, f]));
  const marked = new Set<string>();
  // Walks only through visible folders, same as ancestorIds — a mount stops it
  const markUp = (from: string | null | undefined, includeSelf: boolean) => {
    let cur = includeSelf ? from ?? null : byId.get(from ?? "")?.parent_id ?? null;
    while (cur && byId.has(cur)) {
      marked.add(cur);
      cur = byId.get(cur)!.parent_id ?? null;
    }
  };
  for (const id of scope.folders) markUp(id, false);
  for (const id of scope.documents) markUp(docFolders?.get(id), true);
  // Already in scope reads as included, not partial
  for (const id of [...marked]) if (folderIncluded(scope, folders, id)) marked.delete(id);
  return marked;
}
