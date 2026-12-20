/** Admin: users, everyone's keys, browsing folders, install settings, the audit log. */

import type { Role } from "./accounts";
import type { List, PersonRef, Ref } from "./base";
import type { Processing } from "./documents";
import type { Manager } from "./folders";
import type { PreviousValue, ScopeItem } from "./keys";

export interface AuditEntry {
  id: number;
  /** ISO 8601. Only the audit screen shows absolute times. */
  created_at: string;
  actor: string; // user or key masked
  /**
   * When the actor is a key, whose key: the agent name or "<person>'s personal key". Null
   * for a revoked key.
   */
  key_name: string | null;
  action: string;
  target: string;
  /** The person the agent reported (X-Sergo-End-User). Not verified. */
  end_user: string | null;
  /**
   * The target in machine-readable form. Search only for now (query, results, limit, index,
   * settings_fp…).
   */
  detail: Record<string, unknown> | null;
}

/** One page of the audit log. The next page is fetched with next_cursor (null at the end). */
export interface AuditPage extends List<AuditEntry> { total: number; next_cursor: string | null }

/** A folder with the path this admin sees it under. */
export interface FolderRef { id: string; name: string; path: string }

/** The console writes the sentences; the server gives only names and times. */
export interface StaleAgentKey { id: string; name: string; last_used_at: string | null }

export interface Orphans { folders: FolderRef[]; stale_agent_keys: StaleAgentKey[] }

/**
 * The owner of a key or folder. username is the identifier; `deactivated` is someone who has
 * left.
 */
export interface AdminPerson { username: string; name: string; status: UserStatus }

/** One agent key row of Admin › Keys. Metadata only. */
export interface AdminAgentKey {
  id: string; name: string; description: string | null;
  /**
   * Current managers come first. People who left and the admin who took over may be listed
   * with them.
   */
  managers: AdminPerson[];
  manager_left: boolean;
  /**
   * The number of folders and files it can read now (deleted ones excluded). At 0, searches
   * fail.
   */
  read_count: number;
  /** Null: revoked, so it has no value. It works again once its owner rolls it. */
  masked: string | null;
  /** The later of the last uses of the current value and of the value before the roll. */
  last_used_at: string | null;
  created_at: string;
}

export interface AdminAgentKeyDetail extends AdminAgentKey {
  /** Deleted items are left out. Their number is deleted_read_count. */
  can_read: ScopeItem[];
  deleted_read_count: number;
  issued_by: PersonRef | null;
  issued_at: string | null;
  previous: PreviousValue | null;
}

export interface AdminPersonalKey {
  id: string; access: "read" | "read_write"; masked: string; owner: AdminPerson;
  created_at: string; last_used_at: string | null;
}

/** The minimal identity the person picker reads. username is the identifier, name a hint. */
export interface AdminUserRef { id: string; username: string; name: string; active: boolean }

/** One folder row of All documents. A personal root is named "<name>'s documents". */
export interface AdminBrowseFolder {
  id: string; name: string; personal: boolean; synced: boolean;
  owner: AdminPerson | null;
  managers: Manager[];
  folder_count: number; document_count: number;
}

/** One file row. No preview and no content. */
export interface AdminBrowseDocument {
  id: string; name: string; processing: Processing;
  chunk_count: number; shared_with: PersonRef[]; uploaded_by: PersonRef; uploaded_at: string;
}

export interface AdminBrowse {
  folder: AdminBrowseFolder | null;
  crumbs: { id: string; name: string }[];
  folders: AdminBrowseFolder[];
  documents: AdminBrowseDocument[];
}

export interface AdminDocument extends AdminBrowseDocument {
  folder_id: string;
  managers: Manager[];
  read_by: { id: string; name: string; via: "folder" | "document" }[];
}

/** pending: waiting for sign-up approval. deactivated: left. */
export type UserStatus = "pending" | "active" | "deactivated";

export interface AdminUser {
  id: string; username: string; name: string; title: string | null; role: Role;
  status: UserStatus; created_at: string | null;
  balance: number; reserved: number;  // credits, in the display unit
}

/**
 * For the details pane: counts only. The names are listed in the deactivation dialog.
 * root_id is that person's root folder (null when there is none).
 */
export interface AdminUserDetail extends AdminUser {
  root_id: string | null; folder_count: number; document_count: number; sole_folder_count: number;
  agent_key_count: number; sole_agent_key_count: number; personal_key_count: number;
  last_signed_in_at: string | null;
  /** When the user opted in to the updates emails. Null when not subscribed. */
  subscribed_at: string | null;
}

/**
 * Deactivation. With dry_run: what would be affected, shown before deactivating. Otherwise:
 * what was left afterwards. The shape is the same.
 */
export interface DeactivateResult {
  dry_run: boolean;
  /** Folders the user managed alone. They are left without a manager. */
  sole_manager_folders: FolderRef[];
  /** Agent keys the user managed alone. The admin who deactivates takes them over. */
  sole_manager_agent_keys: Ref[];
  /** The number of personal keys that are deleted. */
  personal_key_count: number;
}

export interface HandOverResult { folder: Ref; folder_count: number; document_count: number }

export interface InstallValues {
  signup: "off" | "approval" | "open"; verify_email: boolean; sign_in: "password" | "email";
  require_name: boolean; people_search: "directory" | "exact";
  session_hours: number; original_on_demand: boolean;
  max_file_mb: number; user_storage_mb: number; trash_days: number; audit_days: number;
  credit_unit: "$" | "₩" | "€" | "cr"; margin_percent: number;
  /** Credits a new account gets once when it becomes active, in credit_unit. */
  signup_credit: number;
}

/**
 * mail: whether the install can send email (SERGO_SMTP_HOST). Without it, verify_email and
 * sign_in=email have no effect.
 */
export interface InstallSettings { values: InstallValues; defaults: InstallValues; changed: string[]; mail: boolean }
