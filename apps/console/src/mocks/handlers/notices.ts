/** Notices: what everyone sees, and what an admin edits. */
import { HttpResponse, http } from "msw";
import type { AdminNotice, Notice } from "../../api/types";
import { STORAGE_NOTICE, err, isAdmin, notFound, notices } from "./kit";

export const noticesHandlers = [
  http.get("/v1/me/notices", ({ request }) => {
    const now = Date.now(), admin = isAdmin(request);
    const mine: Notice[] = notices
      .filter((n) => Date.parse(n.starts_at) <= now && (!n.ends_at || Date.parse(n.ends_at) > now))
      .filter((n) => n.audience === "all" || admin)
      .map(({ audience: _a, ends_at: _e, created_at: _c, ...n }) => ({ ...n, dismissible: true }));
    return HttpResponse.json({ items: admin ? mine : [STORAGE_NOTICE, ...mine] });
  }),
  http.get("/v1/admin/notices", ({ request }) => isAdmin(request)
    ? HttpResponse.json({ items: notices }) : notFound()),
  http.post("/v1/admin/notices", async ({ request }) => {
    if (!isAdmin(request)) return notFound();
    const b = (await request.json()) as Partial<AdminNotice>;
    if (!b.title?.trim()) return err(422, "invalid_notice", "Give it a title");
    const now = new Date().toISOString();
    const n: AdminNotice = {
      id: `n${Date.now().toString(36)}`, kind: b.kind ?? "info", title: b.title.trim(), body: b.body ?? "",
      placement: b.placement ?? "both", audience: b.audience ?? "all", link_url: b.link_url ?? null,
      link_label: b.link_url ? b.link_label || "Learn more" : null, starts_at: b.starts_at ?? now,
      ends_at: b.ends_at ?? null, created_by: { username: "admin", name: "Site Admin" }, created_at: now,
    };
    notices.unshift(n);
    return HttpResponse.json(n, { status: 201 });
  }),
  http.patch("/v1/admin/notices/:id", async ({ request, params }) => {
    const n = notices.find((x) => x.id === params.id);
    if (!isAdmin(request) || !n) return notFound();
    Object.assign(n, (await request.json()) as Partial<AdminNotice>);
    return HttpResponse.json(n);
  }),
  http.delete("/v1/admin/notices/:id", ({ request, params }) => {
    const i = notices.findIndex((x) => x.id === params.id);
    if (!isAdmin(request) || i < 0) return notFound();
    notices.splice(i, 1);
    return new HttpResponse(null, { status: 204 });
  }),
];
