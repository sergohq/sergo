/** Agent keys and personal keys, as their owners see them. */

import type { PersonRef } from "./base";

/**
 * One thing an agent key can read: a folder (with its subfolders) or a file. When it has
 * been deleted, `deleted` is set and name and path are empty strings.
 */
export interface ScopeItem {
  type: "folder" | "document";
  id: string;
  name: string;
  /**
   * The path to the folder itself, or to the folder a file is in. The viewer's root reads
   * "My documents".
   */
  path: string;
  deleted: boolean;
}

/**
 * The value from before a roll. It works alongside the new value until expires_at. Whether
 * it was used in that time is visible, and it can be ended early.
 */
export interface PreviousValue {
  masked: string;
  /** ISO 8601 (as are the times below). lib/format.ts decides the format and the timezone. */
  expires_at: string;
  last_used_at: string | null;
}

/** When the old value stops working after a roll. There is no default. */
export type ExpireOld = "now" | "1h" | "24h" | "7d";

/** An agent key. It has one value; rolling replaces it. */
export interface AgentKey {
  id: string;
  name: string;
  /** What the key is for. MCP sends it to AI apps as the description. */
  description: string | null;
  scope: ScopeItem[];
  managers: PersonRef[];
  /** Null when an admin revoked it: a manager rolls it to get a new value. */
  masked: string | null;
  /** Who was given the current value, and when. */
  issued_by: PersonRef | null;
  issued_at: string | null;
  /**
   * The person who was given the value is no longer a manager. Nothing is cut off
   * automatically; this is only reported.
   */
  issuer_lost_manager: boolean;
  last_used_at: string | null;
  previous: PreviousValue | null;
  created_at: string;
}

/** Returned on create and on roll only. `value` comes just this once. */
export interface AgentKeyWithValue extends AgentKey {
  value: string;
}

/**
 * A personal key. It belongs to a person and reads what that person can see. With
 * folder_ids it is narrowed to those folders.
 */
export interface PersonalKey {
  id: string;
  access: "read" | "read_write";
  folder_ids: string[];
  masked: string;
  created_at: string;
  last_used_at: string | null;
  previous: PreviousValue | null;
}

export interface PersonalKeyWithValue extends PersonalKey {
  value: string;
}
