/**
 * Folders and what is done to a selection: managers, the keys that read a folder or document,
 * batch results, the trash.
 */

import type { PersonRef, Ref } from "./base";

export interface Folder {
  id: string;
  name: string;
  parent_id: string | null;
  synced: boolean;
  personal: boolean; // a personal root: someone's root folder
  own_root: boolean; // the viewer's own root; "My documents" in the tree is this one
  managers: Manager[]; // effective managers, with where each comes from
  created_at: string | null;
  created_by: PersonRef | null;
}

/**
 * A person who manages a folder or document. The server decides the order (owner, direct,
 * inherited).
 */
export interface Manager extends PersonRef {
  /** The folder above that the access is inherited from. Null when set directly. */
  inherited_from: Ref | null;
  /**
   * The owner of the personal root the item is in. Listed first; this access cannot be
   * removed.
   */
  owner: boolean;
}

/** One row of "Which keys can read" on a folder or document. */
export interface AgentKeyReader {
  id: string;
  name: string;
  managers: PersonRef[];
  /** A key the viewer manages. Otherwise the row does not link to the key screen. */
  mine: boolean;
  via: "folder" | "document";
}

export interface TrashItem {
  id: string;
  name: string;
  /** folder: a folder was deleted whole, and restoring it brings back its contents. */
  kind: "document" | "folder";
  /** Where it was. */
  folder_path: string;
  deleted_by: PersonRef;
  /** ISO 8601 (purge_at too). purge_at is in the future and reads "in 22 days". */
  deleted_at: string;
  purge_at: string;
}

/** POST /batch/* The result of POST /batch/*: the number of items actually changed. */
export interface BatchResult {
  count: number;
}

/** POST /batch/move. The shape is the same with dry_run. */
export interface MoveResult {
  count: number;
  dry_run: boolean;
  loses_access: PersonRef[];
  gains_access: PersonRef[];
  /**
   * Moving something out of another person's space transfers ownership: the previous owners
   * and the new owner. Empty when ownership does not change.
   */
  owners_from: PersonRef[];
  owner_to: PersonRef | null;
}
