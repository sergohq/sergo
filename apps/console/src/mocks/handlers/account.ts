/** Signing in and up, the public settings, the signed-in person, people search. */
import { HttpResponse, http } from "msw";
import type { CreditAccount, PersonList, PublicSettings } from "../../api/types";
import { users } from "../data";
import {
  deactivatedUsers,
  err,
  feedback,
  installNow,
  isAdmin,
  pendingUsers,
  principal,
  userOf,
} from "./kit";

export const accountHandlers = [
  http.post("/v1/auth/login", async ({ request }) => {
    const body = (await request.json()) as { username: string };
    const u = users.find((x) => x.username === body.username);
    if (!u) return err(401, "bad_login", "Wrong username or password");
    if (pendingUsers.has(u.id)) return err(401, "pending_approval", "This account is waiting for an admin to approve it");
    if (deactivatedUsers.has(u.id)) return err(401, "bad_login", "This account has been deactivated");
    return HttpResponse.json({ token: `tok_${u.id}`, user: u });
  }),

  // The mock uses sign-up with approval, so the pending, approve and reject paths can be seen.
  http.get("/v1/settings", () => {
    const now = installNow();
    return HttpResponse.json({ signup: now.signup, confirm_email: false, password_reset: true,
      sign_in: now.sign_in, require_name: now.require_name, oauth: [], max_file_mb: 100,
      terms_url: null, privacy_url: null, docs_url: null, original_on_demand: now.original_on_demand,
      setup: null } as PublicSettings);
  }),

  // Email codes: the mock has no email, so any six digits are right and only 000000 is wrong.
  // The link token "expired" is an expired link.
  http.post("/v1/auth/email-code", () => new HttpResponse(null, { status: 204 })),
  http.post("/v1/auth/email-code/verify", async ({ request }) => {
    const b = (await request.json()) as { email?: string; code?: string; token?: string; name?: string };
    if (b.token === "expired") return err(422, "bad_link", "This link has expired or was already used — ask for a new code");
    if (!b.token && b.code === "000000") return err(422, "bad_code", "That code is wrong or has expired — ask for a new one");
    const email = (b.email ?? "link@example.com").trim().toLowerCase();
    const u = users.find((x) => x.username === email);
    if (u) return HttpResponse.json(pendingUsers.has(u.id) ? { status: "pending" }
      : { status: "active", token: `tok_${u.id}`, user: u });
    if (installNow().require_name && !b.name?.trim()) return HttpResponse.json({ status: "name_required" });
    users.push({ id: email, username: email, name: b.name?.trim() || email, role: "user", title: "" });
    pendingUsers.add(email);
    return HttpResponse.json({ status: "pending" });
  }),

  // Password reset: 204 whether or not the account exists, as on the server. The token
  // "expired" is an expired link.
  http.post("/v1/auth/password-reset", () => new HttpResponse(null, { status: 204 })),
  http.post("/v1/auth/password-reset/confirm", async ({ request }) => {
    const b = (await request.json()) as { token: string };
    return b.token === "expired" ? err(422, "bad_link", "This link has expired or was already used — ask for a new one") : new HttpResponse(null, { status: 204 });
  }),
  // Sign-up confirmation: the password is set here (8 characters at least, as on the server).
  http.post("/v1/auth/signup/confirm", async ({ request }) => {
    const b = (await request.json()) as { token: string; password?: string };
    if (b.token === "expired") return err(422, "bad_link", "This link has expired or was already used — sign up again to get a new one");
    if ((b.password ?? "").length < 8) return err(422, "weak_password", "Password must be at least 8 characters");
    return HttpResponse.json({ status: "pending" });
  }),

  http.post("/v1/auth/signup", async ({ request }) => {
    const b = (await request.json()) as { username: string };
    if (users.some((u) => u.id === b.username))
      return err(409, "username_taken", "That username is taken");
    users.push({ id: b.username, username: b.username, name: b.username, role: "user", title: "" });
    pendingUsers.add(b.username);
    return HttpResponse.json({ status: "pending" }, { status: 201 });
  }),

  http.get("/v1/me", ({ request }) => {
    const uid = principal(request);
    const u = users.find((x) => x.id === uid);
    // The mock is never called with a key: a console session is always a person.
    return u ? HttpResponse.json({ user: u, key: null }) : err(401, "no_auth", "Session missing or expired — sign in again");
  }),
  http.patch("/v1/me", async ({ request }) => {
    const u = users.find((x) => x.id === principal(request));
    if (!u) return err(401, "no_auth", "Session missing or expired — sign in again");
    const b = (await request.json()) as { name?: string; subscribed?: boolean };
    const name = b.name?.trim();
    if (name === "" && installNow().require_name) return err(422, "name_required", "Enter your name");
    if (name !== undefined) u.name = name || u.username;
    if (b.subscribed !== undefined) u.subscribed = b.subscribed;
    return HttpResponse.json({ user: u, key: null });
  }),
  http.post("/v1/me/password", async ({ request }) => {
    const b = (await request.json()) as { current_password: string; new_password: string };
    if (b.new_password.length < 8) return err(422, "weak_password", "Password must be at least 8 characters");
    return new HttpResponse(null, { status: 204 });
  }),
  // The mock has a balance only, no ledger entries.
  http.get("/v1/me/credits", () =>
    HttpResponse.json({ unit: "$", balance: 5, reserved: 0, available: 5, entries: [] } as CreditAccount)),
  http.get("/v1/me/feedback", ({ request }) => {
    const me = userOf(request);
    const q = new URL(request.url).searchParams;
    const query = q.get("query"), documentId = q.get("document_id");
    return HttpResponse.json({
      items: feedback.filter((f) => f.created_by.username === me?.username
        && (query === null || f.query === query) && (documentId === null || f.document?.id === documentId)),
    });
  }),

  // ── people: picked from a search. An empty q returns an empty list, never the whole directory.
  // With exact, only whole usernames match (except for admins) ──
  http.get("/v1/people", ({ request }) => {
    const q = (new URL(request.url).searchParams.get("q") ?? "").trim().toLowerCase();
    const exact = installNow().people_search === "exact" && !isAdmin(request);
    if (!q) return HttpResponse.json({ items: [], exact } as PersonList);
    return HttpResponse.json({
      items: users
        .filter((u) => (exact ? u.username.toLowerCase() === q
          : u.username.toLowerCase().includes(q) || u.name.toLowerCase().includes(q)))
        .slice(0, 20)
        .map((u) => ({ username: u.username, name: u.name, title: u.title || null })),
      exact,
    } as PersonList);
  }),
];
