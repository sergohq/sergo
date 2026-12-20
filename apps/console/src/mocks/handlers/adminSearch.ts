/** Admin › Search: embedding and reranker models, index definitions, OpenSearch. */
import { HttpResponse, http } from "msw";
import { indexConfigDefaults, indexDefs } from "../data";
import { err, isAdmin, openSearch } from "./kit";

export const adminSearchHandlers = [
  http.get("/v1/admin/indexes", ({ request }) => isAdmin(request)
    ? HttpResponse.json({ items: indexDefs, backends: openSearch.url ? ["postgres", "opensearch"] : ["postgres"],
      chunks: 1240, pgvector_problem: null, index_config_defaults: indexConfigDefaults,
      text_search_configs: ["english", "simple"] }) : err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable")),
  http.get("/v1/admin/opensearch", ({ request }) => isAdmin(request)
    ? HttpResponse.json(openSearch) : err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable")),
  http.put("/v1/admin/opensearch", async ({ request }) => {
    if (!isAdmin(request)) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    const b = (await request.json()) as { url: string; username: string | null; password: string | null };
    if (!/^https?:\/\/[^/@\s]+$/.test(b.url.trim().replace(/\/$/, "")))
      return err(422, "invalid_opensearch", "Enter the address as http://host:9200 or https://host:9200");
    Object.assign(openSearch, {
      url: b.url.trim().replace(/\/$/, ""), username: b.username, source: "settings",
      masked: b.username ? (b.password ? "····" : openSearch.masked) : null,
    });
    return HttpResponse.json(openSearch);
  }),
  http.delete("/v1/admin/opensearch", ({ request }) => {
    if (!isAdmin(request)) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    if (indexDefs.some((d) => d.backend === "opensearch"))
      return err(409, "opensearch_in_use", "Remove the OpenSearch definitions first");
    Object.assign(openSearch, { url: null, username: null, masked: null, source: null });
    return new HttpResponse(null, { status: 204 });
  }),
  http.post("/v1/admin/indexes/:id/rebuild", ({ params }) => {
    const d = indexDefs.find((x) => x.id === params.id);
    if (!d) return err(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable");
    d.status = "ready";
    return HttpResponse.json({ id: d.id }, { status: 202 });
  }),
];
