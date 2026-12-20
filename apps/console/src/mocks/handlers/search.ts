/** Search and feedback on results. */
import { HttpResponse, http } from "msw";
import type { Feedback } from "../../api/types";
import { docs } from "../data";
import { feedback, userOf } from "./kit";

export const searchHandlers = [

  // ── measure · admin ──────────────────────────────────
  // The real server returns the created verdict, and Undo calls DELETE with its id.
  http.post("/v1/feedback", async ({ request }) => {
    const me = userOf(request)!;
    const b = (await request.json()) as {
      query: string; document_id: string; excerpt?: string | null; page?: number | null; verdict: "up" | "down";
      ranking?: Record<string, unknown> | null;
    };
    const d = docs.find((x) => x.id === b.document_id);
    const f: Feedback = {
      id: `fb-${Date.now()}`, query: b.query, document: d ? { id: d.id, name: d.name } : null,
      excerpt: b.excerpt ?? null, page: b.page ?? null, verdict: b.verdict, ranking: b.ranking ?? null,
      settings_fp: null, created_by: { username: me.username, name: me.name },
      created_at: new Date().toISOString(),
    };
    feedback.push(f);
    return HttpResponse.json(f, { status: 201 });
  }),
  http.delete("/v1/feedback/:id", ({ params }) => {
    const at = feedback.findIndex((f) => f.id === params.id);
    if (at >= 0) feedback.splice(at, 1);
    return new HttpResponse(null, { status: 204 });
  }),
];
