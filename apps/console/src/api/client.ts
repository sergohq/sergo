import { useSyncExternalStore } from "react";
import type { AiModelList, CreditAccount, PresetList, ProcessOptions, PublicSettings, User } from "./types";

/**
 * API prefix. When the console is served under a sub-path (SERGO_BASE_PATH, for example
 * /sergo-app/), the API is requested under it too.
 */
export const V1 = `${import.meta.env.BASE_URL}v1`;

/**
  * The sign-in token is kept in localStorage so that tabs share it and a document opened in a new
  * tab does not ask to sign in again. How long it lasts is decided by the server's session length
  * ("Stay signed in for" in Admin > Settings). Exposure to JS is the same as with sessionStorage.
 */
const TOKEN = "sergo.token";
const USER = "sergo.user";

function stored(key: string, old: string): string | null {
  try {
    const v = localStorage.getItem(key);
    if (v !== null) return v;
    // A tab that signed in when the token was kept in sessionStorage: move it over once, so the
    // user is not asked to sign in again.
    const was = sessionStorage.getItem(old);
    if (was !== null) { localStorage.setItem(key, was); sessionStorage.removeItem(old); }
    return was;
  } catch {
    return null;
  }
}

let token: string | null = stored(TOKEN, "token");
let currentUser: User | null = JSON.parse(stored(USER, "user") ?? "null");

export function session() {
  return { token, user: currentUser };
}

// Notifies this tab when the session changes, so that places showing the user's name (the top
// strip) follow a rename made in Account right away.
const sessionListeners = new Set<() => void>();

/** The signed-in user. Re-renders when setSession changes it. */
export function useSessionUser(): User | null {
  return useSyncExternalStore((f) => {
    sessionListeners.add(f);
    return () => { sessionListeners.delete(f); };
  }, () => currentUser);
}

export function setSession(t: string | null, u: User | null) {
  token = t;
  currentUser = u;
  sessionListeners.forEach((f) => f());
  try {
    if (t && u) {
      localStorage.setItem(TOKEN, t);
      localStorage.setItem(USER, JSON.stringify(u));
    } else {
      // Not clear(): UI preferences such as the sidebar width and the details pane live here too.
      localStorage.removeItem(TOKEN);
      localStorage.removeItem(USER);
    }
  } catch { /* storage unavailable: this tab still works */ }
}

/**
 * Signs out: ends the session on the server first (ignoring failure), then clears it in this
 * browser. Other tabs follow through the storage event.
 */
/** The Authorization header for the session's token, or for `t`. Empty when there is none. */
export function bearer(t: string | null = token): Record<string, string> {
  return t ? { Authorization: `Bearer ${t}` } : {};
}

export async function signOut() {
  const t = token;
  setSession(null, null);
  if (t) {
    await fetch(`${V1}/auth/logout`, { method: "POST", headers: bearer(t) }).catch(() => {});
  }
}

// Follow other tabs when they sign out or sign in as someone else. Two sessions in one browser
// would be confusing.
window.addEventListener("storage", (e) => {
  if (e.key !== TOKEN || e.newValue === token) return;
  if (e.newValue === null) {
    const was = currentUser;
    token = null;
    currentUser = null;
    onExpired?.(was);
  } else {
    window.location.reload();
  }
});

/**
  * Handles requests made after the session has ended (expired, password set by an admin, account
  * deactivated). Leaving "Couldn't load … Try again" on each screen would not help, since retrying
  * fails the same way, so the session is cleared and App sends the user to the login screen.
 */
let onExpired: ((was: User | null) => void) | null = null;
/**
 * `was` is the user of the session that ended. It keeps a different person who signs in next from
 * being sent to where the previous one was.
 */
export function whenSessionExpires(f: ((was: User | null) => void) | null) {
  onExpired = f;
}
function checkExpired(status: number) {
  if (status === 401 && token) {
    const was = currentUser;
    setSession(null, null);
    onExpired?.(was);
  }
}

/**
  * The API always answers with JSON that has a `code`. A 5xx without one came from the proxy in
  * front, not the API (the API is restarting or down), so it is reported as unreachable instead of
  * as a server error.
 */
const noCode = (status: number) => (status >= 500 ? "unreachable" : status === 413 ? "file_too_large" : "error");

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    /** Retry-After of a 429, in seconds: how long to wait after hitting the rate limit. */
    public retryAfter?: number,
  ) {
    super(message);
  }
}

const seconds = (h: string | null) => (h && /^\d+$/.test(h) ? Number(h) : undefined);

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const isForm = init?.body instanceof FormData; // the browser sets the multipart boundary
  const res = await fetch(`${V1}${path}`, {
    ...init,
    headers: {
      ...(isForm ? {} : { "Content-Type": "application/json" }),
      ...bearer(),
      ...init?.headers,
    },
  });
  if (!res.ok) {
    checkExpired(res.status);
    const body = await res.json().catch(() => ({}));
    throw new ApiError(res.status, body.code ?? noCode(res.status), body.message ?? res.statusText,
      seconds(res.headers.get("Retry-After")));
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

/**
 * Uploads a file. Uses XHR because fetch does not report upload progress, which each row of the
 * upload dialog shows ("Uploading 62%").
 */
export function upload<T>(path: string, body: FormData, onProgress: (fraction: number) => void): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${V1}${path}`);
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onload = () => {
      let parsed: { code?: string; message?: string } = {};
      try { parsed = JSON.parse(xhr.responseText); } catch { /* no body */ }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(parsed as T);
      checkExpired(xhr.status);
      reject(new ApiError(xhr.status, parsed.code ?? noCode(xhr.status),
        parsed.message ?? xhr.statusText, seconds(xhr.getResponseHeader("Retry-After"))));
    };
    xhr.onerror = () => reject(new ApiError(0, "network", "The upload was cut off — check the connection"));
    xhr.send(body);
  });
}

/** Downloads the original and saves it as a file. A plain link cannot send the token. */
export async function downloadOriginal(doc: { id: string; name: string }): Promise<void> {
  const res = await fetch(`${V1}/documents/${doc.id}/original`, { headers: bearer() });
  if (!res.ok) throw new Error(res.statusText);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url; a.download = doc.name; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
  * Loads what the processing dialog needs: the presets and models the user can use, the credit
  * balance and the install's settings. Preselects the default model when there is no last choice.
 */
export async function loadProcessOptions(): Promise<ProcessOptions> {
  const [presets, models, credits, settings] = await Promise.all([
    api<PresetList>("/presets"), api<AiModelList>("/models"), api<CreditAccount>("/me/credits"),
    api<PublicSettings>("/settings"),
  ]);
  return {
    presets: presets.items,
    models: models.items,
    credits: { unit: credits.unit, balance: credits.balance, available: credits.available },
    last: { preset: presets.last_used_id, model: models.last_used_id ?? models.default_id },
    original_on_demand: settings.original_on_demand,
  };
}
