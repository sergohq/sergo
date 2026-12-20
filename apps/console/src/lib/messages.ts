import { ApiError } from "../api/client";

/**
 * The console owns its copy; the API owns codes. Every user-facing failure
 * message is written here, so a Korean server message never reaches an English
 * screen and the same failure reads the same way everywhere.
 *
 * Unmapped codes fall back to a generic line rather than leaking whatever the
 * server said — if a code shows up often enough to need better wording, it
 * belongs in this table.
 */
const MESSAGES: Record<string, string> = {
  // auth
  bad_login: "Incorrect username or password.",
  pending_approval: "Your account is still waiting for an admin to approve it.",
  inactive: "This account has been deactivated. Ask an admin to restore it.",
  email_required: "Sign up with your email address — we send a link there to confirm it.",
  bad_link: "This link has expired or was already used.",
  bad_code: "That code is wrong or has expired. Check the latest email, or send a new code.",
  invalid_email: "Enter a valid email address.",
  name_required: "Enter your name.",
  username_taken: "That username is already taken.",
  invalid_username: "Use a short handle or an email address — letters, numbers, and . + - _ only.",
  weak_password: "Use at least 8 characters.",
  wrong_password: "The current password is wrong.",
  file_too_large: "This file is over the size limit for one file.",
  storage_full:
    "You're out of storage. To make room, move files to Trash and use Delete forever there.",
  same_password: "Pick a new password — not the one you have now.",
  password_change_required: "Set your own password first.",
  setup_expired: "The time to create the admin account has passed. Restart the api and open this page again.",
  no_auth: "Your session has expired. Sign in again.",

  // folders and documents
  invalid_name: "Enter a name.",
  personal_root: "“My documents” is your one root — it can't be renamed or deleted.",
  synced_folder: "This folder is synced. Its structure belongs to the source.",
  unknown_person: "No one by that username.",
  invalid_target: "Pick a folder to move into.",
  last_manager: "A folder can't be left without a manager. Add another one first.",
  cannot_remove_owner: "The owner can't be removed — it's their space.",
  not_direct: "That access comes from a folder above — remove it there.",
  name_taken: "Something here already has that name. Pick another one.",
  not_manager: "You can only act on what you manage.",

  // scopes and keys
  invalid_agent_name: "Use 2–32 lowercase letters, numbers and dashes, starting with a letter.",
  roll_in_progress: "The old value still works. End it first, or wait until it stops.",
  cannot_deactivate_admin: "Admin accounts can't be deactivated.",

  // processing presets
  invalid_preset_id: "Use lowercase letters, digits and dashes, starting with a letter or digit.",
  preset_exists: "That id is taken — by another preset or one the install suggests.",

  // indexes
  no_index: "No index definition yet — the api seeds one at startup.",
  ambiguous_index: "Several index definitions exist. Set SERGO_SEARCH_INDEX to the one search should use.",

  // search
  internal: "The server hit an unexpected error while searching.",
  offline: "Can't reach the server. Try again in a moment.",
  empty_scope: "There's nothing in scope to search. Ask an admin to give you access to a folder.",

  not_found: "This doesn't exist, or you don't have access to it.",
};

/** For failures that arrive as a code without an ApiError — SSE events, mostly. */
export function messageForCode(code: string): string {
  return MESSAGES[code] ?? "Something went wrong. Try again.";
}

/** Failures that editing the name field resolves. Shown next to the field so the fix is clear. */
export function isNameError(err: unknown): boolean {
  return err instanceof ApiError && (err.code === "name_taken" || err.code === "invalid_name");
}

export function messageFor(err: unknown): string {
  if (!(err instanceof ApiError)) return "Can't reach the server. Try again in a moment.";
  // Answered by the gateway (the API is restarting or down) or the upload was cut off: the server
  // was not reached, which is not a server error.
  if ([0, 502, 503, 504].includes(err.status) || ["network", "unreachable"].includes(err.code)) {
    return MESSAGES.offline;
  }
  // Rate limited. Only Retry-After says how long to wait.
  if (err.code === "rate_limited") {
    const s = err.retryAfter ?? 60;
    return `Too many tries. Wait ${s < 120 ? `${s} seconds` : `${Math.ceil(s / 60)} minutes`} and try again.`;
  }
  return MESSAGES[err.code] ?? "Something went wrong. Try again.";
}
