"""Search scenarios — embedding models and rerankers registered against a provider, their keys kept as a
reference to the provider, and a second index definition built beside the one in use, compared
and switched to. Run against the local dev stack with fake-llm up: it serves `fake-embed`
(/embeddings) and `fake-rerank` (/rerank) at no cost. Building the second definition embeds every chunk.

The second definition is on Postgres when it has pgvector, otherwise on OpenSearch (the compose profile
`opensearch`) — without pgvector, meaning search on Postgres must be refused. With both, an OpenSearch
definition is built too, reading the same vectors. OpenSearch is connected from the API (install settings,
no api restart) at http://opensearch:9200 when it isn't already, and disconnected again on exit.

What it makes (providers, models, a definition, two documents, a person) is removed on exit and the
definition in use is put back; pass --keep to leave it. Exit code = number of failures.

    uv run --package sergo-api python -I apps/api/scripts/search_scenarios.py [--keep]
"""

import atexit
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from scenario_kit import People, admin, psql  # noqa: E402

ROOT = Path(__file__).parents[3]

FAKE = "http://fake-llm:8080/v1"
# Another name of the same server (its compose container name), so that it still answers
# after the provider's address is changed
FAKE_AGAIN = "http://sergo-fake-llm-1:8080/v1"

tag = uuid.uuid4().hex[:5]
fails = 0
c = admin(timeout=60)
people = People(c, tag)
made: list[str] = []  # paths to delete, in the order they were made
folders: list[str] = []
# Whether a row chose the definition in use before the run. If not, the row is deleted at the
# end to get back to how it was (the env value, or the only definition)
chosen_before = psql("SELECT value #>> '{}' FROM settings WHERE key = 'search_index'")
listing = c.get("/admin/indexes").json()
in_use_before = next(d["id"] for d in listing["items"] if d["in_use"])
pgvector_problem = listing["pgvector_problem"]
os_row_before = psql("SELECT value::text FROM settings WHERE key = 'opensearch'")
connected_here = False
OS_URL = "http://opensearch:9200"


def check(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


@atexit.register
def cleanup():
    c.patch(f"/admin/indexes/{in_use_before}", json={"in_use": True})
    if not chosen_before:
        psql("DELETE FROM settings WHERE key = 'search_index'")
    if "--keep" in sys.argv:
        print("kept: " + ", ".join(made + folders))
        return
    for path in reversed(made):
        c.delete(path)
    # Disconnecting leaves a row with a null url. If there was no row at the start (env),
    # delete it as well
    if connected_here and not os_row_before:
        psql("DELETE FROM settings WHERE key = 'opensearch'")
    if folders:
        cmd = ["docker", "compose", "exec", "-T", "api", "python", "-m", "sergo.housekeeping", "purge"]
        r = subprocess.run(cmd + [a for f in folders for a in ("--folder", f)], cwd=ROOT,
                           capture_output=True, text=True, check=False)
        print(r.stdout.strip() or f"purge failed: {r.stderr.strip()[-300:]}")
    people.cleanup()


def provider(kind: str, **body) -> dict:
    r = c.post("/admin/model-providers", json={"kind": kind, **body})
    r.raise_for_status()
    made.append(f"/admin/model-providers/{r.json()['id']}")
    return r.json()


# ── Provider kinds and uses ────────────────────────────────────

kinds = {k["kind"]: k for k in c.get("/admin/model-providers").json()["kinds"]}
check("provider kinds say what each can do",
      kinds["openai"]["uses"] == ["language", "embedding"]
      and kinds["openai-compatible"]["uses"] == ["language", "embedding", "rerank"]
      and kinds["cohere"]["uses"] == ["rerank"] and kinds["tei"]["uses"] == ["embedding", "rerank"]
      and kinds["tei"]["endpoint"] == "required" and kinds["cohere"]["endpoint"] == "optional", kinds)

fake = provider("openai-compatible", name=f"Fake search {tag}", endpoint=FAKE, api_key=f"sk-{tag}",
                external=False)
check("a provider has no use of its own — it counts what is registered on it",
      fake["used_for"] == {"language": 0, "embedding": 0, "rerank": 0}, fake)
names = c.get(f"/admin/model-providers/{fake['id']}/available-models",
              params={"use": "embedding"}).json()["items"]
check("the provider lists its models for an embedding", "fake-embed" in names, names)

cohere = provider("cohere", name=f"Rerank only {tag}", endpoint=FAKE, api_key="x")
r = c.post("/admin/models", json={"provider_id": cohere["id"], "name": "x", "provider_model": "fake",
                                  "input_cost": 0, "output_cost": 0})
check("a rerank-only provider can't hold a language model", r.status_code == 422, r.text)
r = c.get(f"/admin/model-providers/{cohere['id']}/available-models", params={"use": "embedding"})
check("…nor list embedding models", r.status_code == 422, r.text)

# ── Embedding models ────────────────────────────────────

r = c.post("/admin/embedding-models", json={"provider_id": fake["id"], "provider_model": "fake-embed",
                                            "id": f"emb_{tag}"})
e = r.json()
if r.status_code == 201:
    made.append(f"/admin/embedding-models/{e['id']}")
check("an embedding model is checked and measured when saved",
      r.status_code == 201 and e["dim"] == 16 and e["provider"]["id"] == fake["id"]
      and e["external"] is False and e["used_by"] == [] and e["batch_size"] == 64, r.text)
row = psql(f"SELECT api_key || ' ' || endpoint FROM embedders WHERE id = 'emb_{tag}'")
check("…and the row keeps a reference to the provider, not the key",
      row == f"provider:{fake['id']} {FAKE}", row)
r = c.post("/admin/embedding-models", json={"provider_id": fake["id"], "provider_model": "nope"})
check("a model the provider doesn't serve is refused",
      r.status_code == 422 and r.json()["code"] == "provider_check_failed", r.text)
r = c.post("/admin/embedding-models", json={"provider_id": fake["id"], "provider_model": "fake-embed",
                                            "id": "Bad-Id"})
check("an id follows the search package's rule", r.status_code == 422, r.text)
r = c.patch(f"/admin/embedding-models/emb_{tag}", json={"batch_size": 16})
check("the batch size can change", r.status_code == 200 and r.json()["batch_size"] == 16, r.text)
r = c.patch(f"/admin/embedding-models/emb_{tag}", json={"dim": 8})
check("…but nothing that makes the vectors", r.status_code == 422, r.text)

# ── Rerankers ──────────────────────────────────────

r = c.post("/admin/rerankers", json={"provider_id": fake["id"], "provider_model": "fake-rerank",
                                     "id": f"rr_{tag}"})
if r.status_code == 201:
    made.append(f"/admin/rerankers/rr_{tag}")
check("a reranker is checked when saved",
      r.status_code == 201 and r.json()["provider"]["id"] == fake["id"] and r.json()["used_by"] == [],
      r.text)
r = c.post("/admin/rerankers", json={"provider_id": fake["id"], "provider_model": "fake"})
check("…and refused when the server won't rerank with that model",
      r.status_code == 422 and r.json()["code"] == "provider_check_failed", r.text)
r = c.patch(f"/admin/rerankers/rr_{tag}", json={"provider_model": "fake"})
check("…the same when its model is changed", r.status_code == 422, r.text)

# ── Together with the provider ────────────────────────────

got = c.get("/admin/model-providers").json()["items"]
mine = next(p for p in got if p["id"] == fake["id"])
check("the provider counts what uses it", mine["used_for"] == {"language": 0, "embedding": 1, "rerank": 1},
      mine)
r = c.delete(f"/admin/model-providers/{fake['id']}")
check("a provider in use can't be deleted",
      r.status_code == 409 and r.json()["code"] == "provider_in_use", r.text)
r = c.patch(f"/admin/model-providers/{fake['id']}", json={"endpoint": FAKE_AGAIN})
row = psql(f"SELECT endpoint FROM embedders WHERE id = 'emb_{tag}'") + " " + \
    psql(f"SELECT endpoint FROM rerankers WHERE id = 'rr_{tag}'")
check("changing the provider's address moves its models along",
      r.status_code == 200 and row == f"{FAKE_AGAIN} {FAKE_AGAIN}", (r.text, row))
# With the key "revoked" fake-llm still answers /models but returns 401 to calls: this checks
# that a new key is used from the next call on
c.patch(f"/admin/model-providers/{fake['id']}", json={"api_key": "revoked"}).raise_for_status()
r = c.post("/admin/embedding-models", json={"provider_id": fake["id"], "provider_model": "fake-embed"})
check("a new key on the provider is what the next call sends",
      r.status_code == 422 and "rejected the API key" in r.json()["message"], r.text)
if r.status_code == 201:
    made.append(f"/admin/embedding-models/{r.json()['id']}")
c.patch(f"/admin/model-providers/{fake['id']}", json={"api_key": f"sk-{tag}"}).raise_for_status()

# ── Building a definition alongside and switching to it ──────────────

folder = c.post("/folders", json={"name": f"search-{tag}", "parent_id": None}).json()["id"]
folders.append(folder)
docs = {}
for key, body in (("fruit", f"apple banana cherry orchard {tag}"), ("zoo", f"zebra yak walrus {tag}")):
    r = c.post("/documents", data={"folder_id": folder, "preset_id": "basic"},
               files={"file": (f"{key}-{tag}.txt", body.encode(), "text/plain")})
    r.raise_for_status()
    docs[key] = r.json()["id"]
for _ in range(90):
    if all(c.get(f"/documents/{d}").json()["indexed"] for d in docs.values()):
        break
    time.sleep(1)


def search(query: str, **kw) -> dict:
    r = c.post("/search", json={"query": query, "filter": {"folder_ids": [folder]}, **kw})
    r.raise_for_status()
    return r.json()


def names(res: dict) -> list[str]:
    return [x["document"]["name"].split("-")[0] for x in res["results"]]


def found(res: dict, how: str) -> int:
    """Returns the number the "Matched" step gives for `how`.

    In "2 passages by keywords · 1 by meaning" that is the number before `how`.
    """
    detail = next(s["detail"] for s in res["steps"] if s["name"] == "Matched")
    m = re.search(rf"(\d+)(?: passages?)? by {how}", detail)
    return int(m[1]) if m else -1


def built(name: str) -> dict:
    for _ in range(180):
        d = next(x for x in c.get("/admin/indexes").json()["items"] if x["id"] == name)
        if d["status"] == "ready" and not d["building"]:
            break
        time.sleep(1)
    return d


# ── OpenSearch connection: the address is an installation setting, saved only once tried ──
os_before = c.get("/admin/opensearch").json()
check("the OpenSearch connection says where it points and whether it answers",
      {"url", "source", "problem", "missing"} <= set(os_before), os_before)
r = c.put("/admin/opensearch", json={"url": "http://reader:pw@opensearch:9200"})
check("credentials don't go in the address",
      r.status_code == 422 and r.json()["code"] == "invalid_opensearch", r.text)
r = c.put("/admin/opensearch", json={"url": "http://127.0.0.1:1"})
check("an address that doesn't answer isn't saved",
      r.status_code == 422 and r.json()["code"] == "opensearch_check_failed"
      and c.get("/admin/opensearch").json()["url"] == os_before["url"], r.text)
if not os_before["url"]:
    r = c.put("/admin/opensearch", json={"url": OS_URL})
    if r.status_code == 200:
        connected_here = True
        made.append("/admin/opensearch")
        listing = c.get("/admin/indexes").json()
        check("connecting offers OpenSearch for new definitions, with no api restart",
              "opensearch" in listing["backends"] and r.json()["source"] == "settings", listing["backends"])
    else:
        print(f"SKIP connecting OpenSearch — {r.json().get('message')}")
has_opensearch = "opensearch" in listing["backends"]

if pgvector_problem:
    r = c.post("/admin/indexes", json={"id": f"pg_{tag}", "backend": "postgres",
                                       "dense_embedder_id": f"emb_{tag}"})
    if r.status_code == 201:
        made.append(f"/admin/indexes/pg_{tag}")
    check("without pgvector, meaning search on Postgres is refused before anything is embedded",
          r.status_code == 422 and "pgvector" in r.json()["message"], r.text)
if not has_opensearch:
    r = c.post("/admin/indexes", json={"id": f"os_{tag}", "backend": "opensearch"})
    check("OpenSearch only once it is connected", r.status_code == 422, r.text)
backend = "postgres" if not pgvector_problem else "opensearch" if has_opensearch else None
if backend is None:
    print(f"SKIP side by side — {pgvector_problem}, and OpenSearch isn't set up")
    print(f"\n{fails} failure(s)")
    sys.exit(fails)

hybrid = f"hy_{tag}"
r = c.post("/admin/indexes", json={"id": hybrid, "backend": backend, "dense_embedder_id": f"emb_{tag}"})
d = r.json()
if r.status_code == 201:
    made.append(f"/admin/indexes/{hybrid}")
check(f"a new definition copies the one in use with the embedding model added ({backend})",
      r.status_code == 201 and d["dense_embedder_id"] == f"emb_{tag}" and not d["in_use"]
      and d["query_defaults"]["dense"]["weight"] > 0, r.text)
if d.get("status") != "ready":
    r = c.patch(f"/admin/indexes/{hybrid}", json={"in_use": True})
    check("…and can't be used before it is built", r.status_code == 409, r.text)
d = built(hybrid)
check("it is built in the background, every chunk embedded",
      d["status"] == "ready" and d["build_error"] is None
      and d["vectors"]["done"] == d["vectors"]["total"] > 0, d)
store = psql("SELECT format_type(atttypid, atttypmod) FROM pg_attribute WHERE attname = 'vec' "
             "AND attrelid = (SELECT c.oid FROM pg_class c JOIN pg_description x ON x.objoid = c.oid "
             "WHERE c.relname LIKE 'chunk_dense_%' AND x.description LIKE '%fake-embed%' LIMIT 1)")
check("…its vectors kept as real[] without pgvector, as pgvector's type with it",
      store == ("real[]" if pgvector_problem else "vector(16)"), store)
r = c.post("/admin/indexes", json={"id": hybrid})
check("a name is taken once", r.status_code == 409, r.text)

# ── Index settings: only when a definition is created; the changed keys are merged over
#    the copied settings ──
r = c.post("/admin/indexes", json={"id": f"ix_{tag}", "index_config": {"lexical": {"nope": 1}}})
bad = r.json()
check("index settings are checked before anything is made",
      r.status_code == 422 and bad["code"] == "invalid_index" and "nope" in bad["message"], r.text)
r = c.post("/admin/indexes", json={"id": f"ix_{tag}", "backend": "postgres",
                                   "index_config": {"lexical": {"config": "klingon"}}})
check("…and a text search config Postgres doesn't have is refused",
      r.status_code == 422 and "klingon" in r.json()["message"], r.text)
listing = c.get("/admin/indexes").json()
check("the list says where each backend's settings start and which languages Postgres has",
      set(listing["index_config_defaults"]) == set(listing["backends"])
      and "simple" in listing["text_search_configs"], listing)
# When the definition it is modelled on (the one in use) is on Postgres, it starts from that
# definition's settings, otherwise from the Postgres defaults
source = next(x for x in listing["items"] if x["in_use"])
start = (source if source["backend"] == "postgres"
         else {"index_config": listing["index_config_defaults"]["postgres"]})["index_config"]
r = c.post("/admin/indexes", json={"id": f"ix_{tag}", "backend": "postgres",
                                   "index_config": {"lexical": {"config": "simple"}}})
d = r.json()
if r.status_code == 201:
    made.append(f"/admin/indexes/ix_{tag}")
check("a definition is made with only the index settings that change",
      r.status_code == 201 and d["index_config"]["lexical"]["config"] == "simple"
      and d["index_config"]["dense"] == start["dense"], r.text)
d = built(f"ix_{tag}")
check("…and built with them", d["status"] == "ready" and d["build_error"] is None, d)
if backend == "postgres" and has_opensearch:
    beside = f"os_{tag}"
    r = c.post("/admin/indexes", json={"id": beside, "backend": "opensearch",
                                       "dense_embedder_id": f"emb_{tag}"})
    if r.status_code == 201:
        made.append(f"/admin/indexes/{beside}")
    d = built(beside)
    check("OpenSearch builds from the same vectors", d["status"] == "ready" and d["build_error"] is None
          and d["vectors"]["done"] == d["vectors"]["total"] > 0, d)
    res = search(f"apple {tag}", index=beside)
    check("…and searches by meaning too, saying which signals found each", names(res)[:1] == ["fruit"]
          and found(res, "keywords") > 0 and found(res, "meaning") > 0
          and res["results"][0]["scores"].get("lexical_rank") == 1, res)
    r = c.delete("/admin/opensearch")
    check("OpenSearch can't be disconnected while a definition is on it",
          r.status_code == 409 and r.json()["code"] == "opensearch_in_use", r.text)
    if connected_here:
        r = c.put("/admin/opensearch", json={"url": OS_URL + "/"})
        check("reconnecting to the same cluster keeps its definitions",
              r.status_code == 200 and r.json()["url"] == OS_URL and r.json()["missing"] == [], r.text)
        res = search(f"apple {tag}", index=beside)
        check("…and search goes through the new connection", names(res)[:1] == ["fruit"], res)

res = search(f"apple {tag}", index=hybrid)
check("an admin searches with the new definition before switching",
      names(res)[:1] == ["fruit"] and any(hybrid in s["detail"] for s in res["steps"])
      and found(res, "keywords") > 0 and found(res, "meaning") > 0, res["steps"])
first = res["results"][0]["scores"]
check("…and the result says which signals found it",
      first.get("lexical_rank") == 1 and first.get("dense_rank", 0) >= 1, first)
res = search(f"apple {tag}")
check("…while everyone else still gets the one in use",
      any(in_use_before in s["detail"] for s in res["steps"]), res["steps"])
res = search(f"apple {tag}", index=hybrid, overrides={"dense": {"weight": 0}})
check("search settings can be tried without saving them",
      "by meaning" not in next(s["detail"] for s in res["steps"] if s["name"] == "Matched"), res["steps"])
r = c.post("/search", json={"query": "x", "index": hybrid, "overrides": {"dense": {"weight": -1}}})
check("…and a setting out of range is refused", r.status_code == 422, r.text)
_, member = people.client("member")
r = member.post("/search", json={"query": "x", "index": hybrid})
check("only an admin picks a definition", r.status_code == 403 and r.json()["code"] == "admin_only", r.text)

r = c.patch(f"/admin/indexes/{hybrid}",
            json={"query_defaults": {"rerank": {"reranker": f"rr_{tag}", "candidates": 10}}})
check("search settings change in place", r.status_code == 200 and r.json()["reranker_id"] == f"rr_{tag}"
      and r.json()["status"] == "ready", r.text)
res = search(f"apple banana {tag}", index=hybrid)
check("…and the reranker reorders the results", names(res)[:1] == ["fruit"], res)
r = c.delete(f"/admin/rerankers/rr_{tag}")
check("a reranker a definition uses can't be deleted", r.status_code == 409, r.text)
r = c.delete(f"/admin/embedding-models/emb_{tag}")
check("…nor an embedding model", r.status_code == 409, r.text)

r = c.patch(f"/admin/indexes/{hybrid}", json={"in_use": True})
listed = {x["id"]: x["in_use"] for x in c.get("/admin/indexes").json()["items"]}
check("switching is one call — the old one stays",
      r.status_code == 200 and listed[hybrid] and not listed[in_use_before], listed)
res = search(f"apple {tag}")
check("…and search uses the new one from the next query", any(hybrid in s["detail"] for s in res["steps"]),
      res["steps"])
r = c.delete(f"/admin/indexes/{hybrid}")
check("the definition in use can't be deleted", r.status_code == 409, r.text)
r = c.patch(f"/admin/indexes/{in_use_before}", json={"in_use": True})
check("switching back is the same call", r.status_code == 200 and r.json()["in_use"], r.text)
r = c.delete(f"/admin/indexes/{hybrid}")
check("a definition not in use can be deleted", r.status_code == 204, r.text)
if r.status_code == 204:
    made.remove(f"/admin/indexes/{hybrid}")

print(f"\n{fails} failure(s)")
sys.exit(fails)
