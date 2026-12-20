import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { OAuthProvider, PublicSettings } from "../api/types";

export type SignupMode = "off" | "approval" | "open";

export type SignInMode = "password" | "email";

/** What the signed-out screens need from GET /settings — the sign-up door, how people sign in, and the email paths. */
export type SignupPolicy = {
  mode: SignupMode; confirmEmail: boolean; passwordReset: boolean;
  /** "email": one email field, then a code — the same flow signs in or creates the account */
  signIn: SignInMode; requireName: boolean;
  /** GitHub · Google buttons — only the providers the install set up */
  oauth: OAuthProvider[];
  /** Where the sign-up notice links. Each is null when the install has no such page. */
  termsUrl: string | null; privacyUrl: string | null;
  /** The user docs (ends with /) — the Docs menu and help links. Null hides them. */
  docsUrl: string | null;
  /** The first admin is still to be created (GET /settings `setup`). Never remembered: it lasts
   *  only minutes, and a stale "open" would send people to a screen that is gone. */
  setup: "open" | "expired" | null;
};

const REMEMBERED = "sergo.signup-policy";

function remembered(): SignupPolicy | null {
  try {
    const v = JSON.parse(localStorage.getItem(REMEMBERED) ?? "null") as SignupPolicy | null;
    // A policy remembered by an older version has no signIn or requireName: assume password
    // sign-in and a required name, which are the server defaults.
    return v && ["off", "approval", "open"].includes(v.mode)
      ? { ...v, signIn: v.signIn === "email" ? "email" : "password", requireName: v.requireName ?? true,
        oauth: Array.isArray(v.oauth) ? v.oauth : [], docsUrl: v.docsUrl ?? null, setup: null }
      : null;
  } catch {
    return null;
  }
}

// What this browser last heard from the server. Kept so a workspace with
// sign-up off doesn't have to re-learn it on every load — the footer can be
// right in the first paint instead of correcting itself.
let known: SignupPolicy | null = remembered();
let settled = false;
let asked: Promise<SignupPolicy | null> | null = null;

/**
 * Asks the server once per page load; every later caller reuses the answer.
 * Resolves to `null` when the server didn't answer and this browser has
 * nothing remembered — unknown, which is not the same as off.
 */
export function loadSignupPolicy(): Promise<SignupPolicy | null> {
  asked ??= api<PublicSettings>("/settings")
    .then((s) => {
      const p: SignupPolicy = {
        mode: s.signup, confirmEmail: s.confirm_email, passwordReset: s.password_reset,
        signIn: s.sign_in, requireName: s.require_name, oauth: s.oauth ?? [],
        termsUrl: s.terms_url, privacyUrl: s.privacy_url, docsUrl: s.docs_url ?? null,
        setup: s.setup ?? null,
      };
      localStorage.setItem(REMEMBERED, JSON.stringify({ ...p, setup: null }));
      return p as SignupPolicy | null;
    })
    // A server we can't reach says nothing about the policy — keep what we were
    // told last time rather than remembering a guess.
    .catch(() => known)
    .then((p) => {
      known = p;
      settled = true;
      return p;
    });
  return asked;
}

/**
 * Starts the policy request and gives it a short head start, so a signed-out
 * load can paint the sign-up footer already knowing the answer. Capped: a slow
 * or dead server delays the login form by `ms`, never longer.
 */
export function warmSignupMode(ms = 400): Promise<void> {
  return new Promise((done) => {
    const late = setTimeout(done, ms);
    loadSignupPolicy().finally(() => {
      clearTimeout(late);
      done();
    });
  });
}

/**
 * The workspace's sign-up mode. `mode` is `null` while unknown — either the
 * first answer is still in flight (`ready` false) or the server never gave one.
 * Only an explicit "off" closes the sign-up door; unknown leaves it open, since
 * the server refuses the request anyway if it isn't. The email paths stay
 * hidden while unknown — a link to a page the server then refuses is worse
 * than no link.
 */
export function useSignupPolicy(): {
  mode: SignupMode | null; confirmEmail: boolean; passwordReset: boolean;
  signIn: SignInMode | null; requireName: boolean; oauth: OAuthProvider[];
  termsUrl: string | null; privacyUrl: string | null; docsUrl: string | null;
  setup: "open" | "expired" | null; ready: boolean;
} {
  const view = (p: SignupPolicy | null, ready: boolean) => ({
    mode: p?.mode ?? null, confirmEmail: !!p?.confirmEmail, passwordReset: !!p?.passwordReset,
    signIn: p?.signIn ?? null, requireName: p?.requireName ?? true, oauth: p?.oauth ?? [],
    termsUrl: p?.termsUrl ?? null, privacyUrl: p?.privacyUrl ?? null, docsUrl: p?.docsUrl ?? null,
    setup: p?.setup ?? null, ready,
  });
  const [state, setState] = useState(() => view(known, settled));
  useEffect(() => {
    let live = true;
    loadSignupPolicy().then((p) => live && setState(view(p, true)));
    return () => {
      live = false;
    };
  }, []);
  return state;
}

/** After the setup screen created the admin: later screens of this page load must not see the
 *  "open" answer that was fetched before. */
export function setupDone(): void {
  if (known) known = { ...known, setup: null };
  asked = Promise.resolve(known);
}

const UPDATES = "sergo.signup-updates";
const UPDATES_HOURS = 24;

/**
  * Keeps the "Email me occasional product updates" checkbox of the sign-up screen in this browser for a
  * while. The server takes that consent only when the confirmation link or code is used, because
  * the sign-up form and the code request can be sent by someone who does not own the address. When
  * the link is opened in the same browser the checkbox is prefilled; in another browser it starts
  * unchecked.
 */
export function rememberUpdates(email: string, on: boolean): void {
  try {
    if (on) localStorage.setItem(UPDATES, JSON.stringify({ email: email.trim().toLowerCase(), at: Date.now() }));
    else localStorage.removeItem(UPDATES);
  } catch {
    // If storage is unavailable, the user can tick the checkbox again on the link screen.
  }
}

/**
 * The remembered checkbox. With `email`, only if it was remembered for that address. It expires
 * after a day.
 */
export function rememberedUpdates(email?: string): boolean {
  try {
    const v = JSON.parse(localStorage.getItem(UPDATES) ?? "null") as { email: string; at: number } | null;
    if (!v || Date.now() - v.at > UPDATES_HOURS * 3600_000) return false;
    return email === undefined || v.email === email.trim().toLowerCase();
  } catch {
    return false;
  }
}

export function forgetUpdates(): void {
  try {
    localStorage.removeItem(UPDATES);
  } catch {
    // Same as above.
  }
}
