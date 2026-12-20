/**
 * The signed-in person and what the sign-in screens read: the user, public settings, people
 * search, storage and credits.
 */

import type { List, PersonRef, Ref } from "./base";

export type Role = "admin" | "user";

export interface User {
  id: string; // an opaque string; the name used to sign in is username
  username: string;
  name: string;
  role: Role;
  title: string;
  /**
   * Signed in with a password someone else set. Until a new one is set, only /set-password
   * works. Absent from sessions stored by older versions.
   */
  password_change_required?: boolean;
  /**
   * false: signs in by email code only, and sets a first password in Account. Absent from
   * sessions stored by older versions (treated as true).
   */
  has_password?: boolean;
  /**
   * Whether the user receives the important-updates emails (the switch in Account). Absent
   * from sessions stored by older versions.
   */
  subscribed?: boolean;
}

/** One row of GET /people, used where a person is picked from a search. */
export interface Person extends PersonRef {
  title: string | null; // a hint for telling people with the same name apart
}

/**
 * `exact`: whether only whole-username matches were looked up. It is returned for an empty q
 * too, so the prompt can be chosen before the user types.
 */
export interface PersonList extends List<Person> { exact: boolean }

export type CreditUnit = "$" | "₩" | "€" | "cr";

export interface CreditEntry {
  id: number;
  kind: "grant" | "revoke" | "adjust" | "reserve" | "settle";
  /**
   * The change this entry made to the balance and to the held amount. The account's balance
   * and reserved are their sums.
   */
  delta_balance: number;
  delta_reserved: number;
  document: Ref | null;
  job_id: number | null;
  actor: string | null;
  note: string | null;
  created_at: string;
}

export interface CreditAccount {
  unit: CreditUnit;
  balance: number;
  reserved: number;
  /** balance - reserved: the amount checked on approval. */
  available: number;
  entries: CreditEntry[];
}

export type OAuthProvider = "github" | "google";

/** The install settings readable without signing in (GET /settings). */
export interface PublicSettings {
  signup: "off" | "approval" | "open";
  /**
   * The sign-up username must be an email address, and the account is created only when the
   * emailed link is opened.
   */
  confirm_email: boolean;
  /** "Forgot password?" on the login screen. Only on installs that can send email. */
  password_reset: boolean;
  /**
   * How people sign in. email: sign up and sign in with a code or link sent by email (only on
   * installs that can send email).
   */
  sign_in: "password" | "email";
  /**
   * Whether a name is required at sign-up. With email codes it is asked after the first
   * code.
   */
  require_name: boolean;
  /** The GitHub and Google sign-in buttons: only providers the install has an OAuth app for. */
  oauth: OAuthProvider[];
  /** Linked from the consent line of the sign-up screen. Without them the line is not shown. */
  terms_url: string | null;
  privacy_url: string | null;
  /**
   * The user docs (SERGO_DOCS_URL, with the trailing /), for the Docs menu and help links.
   * Null: no links are shown.
   */
  docs_url: string | null;
  original_on_demand: boolean;
  /** Checked before uploading. The server makes the actual decision. */
  max_file_mb: number;
  /**
   * The first admin is still to be created. open: the sign-in screen sends people to the setup
   * screen. expired: its time ran out; restarting the api opens it again.
   */
  setup: "open" | "expired" | null;
}

/**
  * The result of verifying an email code or link (POST /auth/email-code/verify). name_required:
  * the code is right, and it is a new account that needs a name. The same code is sent again with
  * the name.
 */
export interface EmailCodeResult { status: "active" | "pending" | "name_required"; token?: string; user?: User }

/**
 * The total size of the originals the user uploaded (GET /me/storage). Files in Trash count
 * until they are deleted forever. limit_bytes is null when there is no limit.
 */
export interface StorageUse { used_bytes: number; limit_bytes: number | null; max_file_bytes: number }
