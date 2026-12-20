"""MCP surface (/mcp) against the local dev stack — raw JSON-RPC over Streamable HTTP.

Makes an agent key with a name and description, checks that the server introduces itself with
them, that tools work inside the key's scope, and that personal keys and bad keys are refused.
People are made for the run (sign-up → approve, scenario_kit — no demo account needed). Cleans up
what it made on exit, people last (--keep to leave it). Exit code = number of failures.

    uv run --package sergo-api python -I apps/api/scripts/mcp_scenarios.py [--keep]
"""

import atexit
import base64
import io
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import pypdf

sys.path.insert(0, str(Path(__file__).parent))
import scenario_kit  # noqa: E402
from scenario_kit import People, psql  # noqa: E402

HOST = scenario_kit.HOST
API = f"{HOST}/v1"
MCP = f"{HOST}/mcp"
REPO = scenario_kit.ROOT
tag = uuid.uuid4().hex[:5]
fails = 0
made_folders: list[str] = []
made_docs: list[str] = []
made_accounts: list[tuple[httpx.Client, str]] = []
made_keys: list[tuple[httpx.Client, str]] = []


def check(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


@atexit.register
def cleanup():
    if "people" not in globals():
        return
    if "--keep" in sys.argv:
        print("kept test data and " + ", ".join(f"{u} / {p}" for u, p in passwords.items()))
        return
    for c, a in made_accounts:
        c.delete(f"/agent-keys/{a}")
    for c, k in made_keys:
        c.delete(f"/personal-keys/{k}")
    args = [x for f in made_folders for x in ("--folder", f)] + [
        x for d in made_docs for x in ("--document", d)
    ]
    if args:
        cmd = [
            "docker",
            "compose",
            "exec",
            "-T",
            "api",
            "python",
            "-m",
            "sergo.housekeeping",
            "purge",
        ]
        r = subprocess.run(
            cmd + args, cwd=REPO, capture_output=True, text=True, check=False
        )
        print(r.stdout.strip() or f"cleanup failed: {r.stderr.strip()[-300:]}")
    people.cleanup()


def login(username):
    c = scenario_kit.login(username, passwords[username])
    assert c is not None, username
    c.root = next(f for f in c.get("/folders").json()["items"] if f.get("own_root"))["id"]
    return c


def rpc(key, method, params=None, rid=1):
    """One JSON-RPC call. Stateless server: no session id to carry between calls."""
    r = httpx.post(
        MCP,
        timeout=60,
        headers={
            "Authorization": f"Bearer {key}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": "2025-06-18",
        },
        json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}},
    )
    return r


def init(key):
    return rpc(
        key,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "mcp-scenarios", "version": "0"},
        },
    )


def call_raw(key, tool, args):
    """Returns (isError, content blocks), to look at image and resource blocks as they are."""
    res = rpc(key, "tools/call", {"name": tool, "arguments": args}).json().get("result", {})
    return res.get("isError", False), res.get("content", [])


def call(key, tool, args):
    r = rpc(key, "tools/call", {"name": tool, "arguments": args})
    res = r.json().get("result", {})
    body = res.get("content", [{}])[0].get("text", "")
    try:
        body = json.loads(body)
    except ValueError:
        pass
    return res.get("isError", False), body


# Three people who are not admins, made for the run. A principal in a response is a username
people = People(scenario_kit.admin(), tag)
passwords = {"admin": os.environ.get("SERGO_E2E_ADMIN_PASSWORD", "")}
made = [people.make(n) for n in ("noah", "ava", "mia")]
passwords.update({username: password for _, username, password in made})
NOAH, AVA, MIA = (username for _, username, _ in made)
noah = login(NOAH)
NOAH_NAME = noah.get("/me").json()["user"]["name"]  # the name in folder paths and the audit log
print(f"run {tag}")

# ── Setup: two folders (only one in the key), three documents ──────────
IN = noah.post("/folders", json={"name": f"mcp-in-{tag}", "parent_id": noah.root}).json()["id"]
SUB = noah.post("/folders", json={"name": f"mcp-sub-{tag}", "parent_id": IN}).json()["id"]
OUT = noah.post("/folders", json={"name": f"mcp-out-{tag}", "parent_id": noah.root}).json()["id"]
made_folders += [IN, OUT]


def upload(name, folder, body):
    d = noah.post(
        # Uploaded without a preset a file stays Not processed. The key has to read and find
        # these, so they are processed with basic.
        "/documents",
        data={"folder_id": folder, "preset_id": "basic"},
        files={"file": (name, body.encode(), "text/plain")},
    )
    made_docs.append(d.json()["id"])
    return made_docs[-1]


D_IN = upload(f"in-{tag}.txt", IN, f"walrus lantern {tag} inside the key")
D_SUB = upload(f"sub-{tag}.txt", SUB, f"walrus lantern {tag} in a subfolder")
D_OUT = upload(f"out-{tag}.txt", OUT, f"walrus lantern {tag} outside the key")

desc = f"Product notes for test {tag}"
r = noah.post(
    "/agent-keys",
    json={"name": f"mcp-bot-{tag}", "description": desc, "folder_ids": [IN]},
)
check("M0 agent key with a description", r.status_code == 201, r.text)
acc, KEY = r.json(), r.json()["value"]
made_accounts.append((noah, acc["id"]))
check("M0 description comes back", acc.get("description") == desc, acc)

# ── M1 what the server says about itself: name, description, folders it reads ──
r = init(KEY)
res = r.json().get("result", {})
info, about = res.get("serverInfo", {}), res.get("instructions", "")
check("M1 initialize ok", r.status_code == 200 and "result" in r.json(), r.text[:300])
check("M1 serverInfo name is the key's name", info.get("name") == f"mcp-bot-{tag}", info)
check("M1 instructions carry the description", desc in about, about)
check("M1 instructions don't carry the owner's name", NOAH_NAME not in about, about)

# ── M2 tool list, with the key's name and description in search's description ──
tools = {t["name"]: t for t in rpc(KEY, "tools/list").json()["result"]["tools"]}
check("M2 four tools", set(tools) == {"search", "list_documents", "read_document", "view_page"}, list(tools))
check(
    "M2 search description names the key",
    desc in tools["search"].get("description", ""),
    tools["search"],
)
fhint = tools["search"]["inputSchema"]["properties"]["folders"]["description"]
check("M2 folders param lists the folder it reads", f"mcp-in-{tag}" in fhint, fhint)
check(
    "M2 read_document names the key too",
    f"mcp-bot-{tag}" in tools["read_document"].get("description", ""),
    tools["read_document"],
)

# ── M3 search: only inside the scope, subfolders included, narrowing by folder name ──
hits = []
for _ in range(30):
    err, hits = call(KEY, "search", {"query": f"walrus lantern {tag}"})
    if isinstance(hits, list) and {h["document"]["id"] for h in hits} >= {D_IN, D_SUB}:
        break
    time.sleep(2)
ids = {h["document"]["id"] for h in hits} if isinstance(hits, list) else set()
check("M3 finds documents in its folder and subfolder", {D_IN, D_SUB} <= ids, hits)
check("M3 never the one outside", D_OUT not in ids, hits)
err, hits = call(KEY, "search", {"query": f"walrus lantern {tag}", "folders": [f"mcp-sub-{tag}"]})
check(
    "M3 narrowed by folder name",
    isinstance(hits, list) and {h["document"]["id"] for h in hits} == {D_SUB},
    hits,
)
# Narrowing by the top folder's name still finds documents further down: the same meaning as
# folders in list_documents
err, hits = call(KEY, "search", {"query": f"walrus lantern {tag}", "folders": [f"mcp-in-{tag}"]})
check(
    "M3 narrowing by a folder takes its subfolders too",
    isinstance(hits, list) and {h["document"]["id"] for h in hits} == {D_IN, D_SUB},
    hits,
)
# A path is accepted too: from the top folder on, or the folder_path value of a result as it is.
# It fails when a leading part is not really a folder above
for path in (f"mcp-in-{tag}/mcp-sub-{tag}", f"{NOAH_NAME}'s documents/mcp-in-{tag}/mcp-sub-{tag}"):
    err, hits = call(KEY, "search", {"query": f"walrus lantern {tag}", "folders": [path]})
    check(f"M3 narrowed by a path: {path.split('/')[0][:12]}…",
          isinstance(hits, list) and {h["document"]["id"] for h in hits} == {D_SUB}, hits)
err, body = call(KEY, "search", {"query": "x", "folders": [f"mcp-out-{tag}/mcp-sub-{tag}"]})
check("M3 a path through the wrong parent fails", err and "No folder named" in str(body), body)
err, body = call(KEY, "search", {"query": "x", "folders": ["no-such-folder"]})
check("M3 unknown folder fails and lists the real ones", err and f"mcp-in-{tag}" in str(body), body)

# ── M4 reading: the text inside the scope, not found outside ─────────────
err, body = call(KEY, "read_document", {"document_id": D_SUB})
check(
    "M4 read a document in scope", not err and f"walrus lantern {tag}" in body.get("text", ""), body
)
check(
    "M4 folder path starts with the owner's documents",
    body.get("folder_path") == f"{NOAH_NAME}'s documents/mcp-in-{tag}/mcp-sub-{tag}",
    body,
)
r = httpx.post(
    f"{API}/search",
    headers={"Authorization": f"Bearer {KEY}"},
    json={"query": f"walrus lantern {tag}"},
)
folders_seen = {x["document"]["folder_path"] for x in r.json().get("results", [])}
check(
    "M4 the REST API gives the same paths to a key",
    f"{NOAH_NAME}'s documents/mcp-in-{tag}/mcp-sub-{tag}" in folders_seen,
    folders_seen,
)
err, body = call(KEY, "read_document", {"document_id": D_OUT})
check("M4 a document out of scope reads as not found", err, body)

# ── M13 listing: everything in scope (subfolders included), narrowing by folder name,
#    paging, marking what is not processed ──
err, body = call(KEY, "list_documents", {})
listed = {d["id"]: d for d in body.get("items", [])} if isinstance(body, dict) else {}
check("M13 lists the documents in its folder and subfolder", {D_IN, D_SUB} <= set(listed), body)
check("M13 never the one outside", D_OUT not in listed and body.get("total") == 2, body)
check("M13 each item has name, folder path and upload date",
      listed.get(D_SUB, {}).get("name") == f"sub-{tag}.txt"
      and listed.get(D_SUB, {}).get("folder_path") == f"{NOAH_NAME}'s documents/mcp-in-{tag}/mcp-sub-{tag}"
      and len(listed.get(D_SUB, {}).get("uploaded_at", "")) == 10, listed.get(D_SUB))
check("M13 indexed documents carry neither indexed nor processing",
      not {"indexed", "processing"} & set(listed.get(D_IN, {})), listed.get(D_IN))
err, body = call(KEY, "list_documents", {"folders": [f"mcp-sub-{tag}"]})
check("M13 narrowed by folder name", not err and [d["id"] for d in body.get("items", [])] == [D_SUB], body)
err, body = call(KEY, "list_documents", {"folders": [f"mcp-in-{tag}/mcp-sub-{tag}"]})
check("M13 narrowed by a path", not err and [d["id"] for d in body.get("items", [])] == [D_SUB], body)
err, body = call(KEY, "list_documents", {"folders": ["no-such-folder"]})
check("M13 unknown folder fails and lists the real ones", err and f"mcp-in-{tag}" in str(body), body)
err, first = call(KEY, "list_documents", {"limit": 1})
err2, second = call(KEY, "list_documents", {"limit": 1, "offset": first.get("next_offset", 0)})
check("M13 pages through with next_offset",
      first.get("next_offset") == 1 and "next_offset" not in second
      and {first["items"][0]["id"], second["items"][0]["id"]} == {D_IN, D_SUB}, (first, second))
err, body = call(KEY, "list_documents", {"offset": 10})
check("M13 past the end says so", not err and body == "Nothing past this point.", body)
# Uploaded without a preset a file stays Not processed. upload() processes with basic, so
# this one is uploaded directly
r = noah.post("/documents", data={"folder_id": IN}, files={"file": (f"raw-{tag}.txt", b"never processed", "text/plain")})
D_RAW = r.json()["id"]
made_docs.append(D_RAW)
err, body = call(KEY, "list_documents", {})
raw = next((d for d in body.get("items", []) if d["id"] == D_RAW), None)
check("M13 a document that was never processed is listed as indexed false, not processing",
      raw is not None and raw.get("indexed") is False and "processing" not in raw, body)
rows = scenario_kit.admin().get("/admin/audit", params={"q": "mcp listing"}).json().get("items", [])
check("M13 listing is audited as 'mcp listing'",
      any(x["action"] == "mcp listing" and "whole scope" in x["target"] for x in rows), rows[:3])

# ── M14 page view: picture (the default) and one-page PDF; past the last page, a file
#    without a PDF, out of scope; the same over REST ──
two = pypdf.PdfWriter()
for _ in range(2):
    two.add_blank_page(width=300, height=300)
buf = io.BytesIO()
two.write(buf)
r = noah.post("/documents", data={"folder_id": SUB, "preset_id": "basic"},
              files={"file": (f"two-{tag}.pdf", buf.getvalue(), "application/pdf")})
D_PDF = r.json()["id"]
made_docs.append(D_PDF)
err, blocks = call_raw(KEY, "view_page", {"document_id": D_PDF, "page": 2})
img = blocks[1] if len(blocks) > 1 else {}
check("M14 view_page gives a caption and a PNG",
      not err and f"two-{tag}.pdf — page 2 of 2" in blocks[0].get("text", "")
      and img.get("type") == "image" and img.get("mimeType") == "image/png"
      and base64.b64decode(img.get("data", "")).startswith(b"\x89PNG"), blocks[:1])
err, blocks = call_raw(KEY, "view_page", {"document_id": D_PDF, "page": 1, "format": "pdf"})
res = blocks[1].get("resource", {}) if len(blocks) > 1 else {}
check("M14 format pdf gives a one-page PDF resource",
      not err and blocks[1].get("type") == "resource" and res.get("mimeType") == "application/pdf"
      and base64.b64decode(res.get("blob", "")).startswith(b"%PDF"), blocks[:1])
err, body = call(KEY, "view_page", {"document_id": D_PDF, "page": 3})
check("M14 a page past the end says how many there are", err and "2 pages" in str(body), body)
err, body = call(KEY, "view_page", {"document_id": D_IN, "page": 1})
check("M14 a file without a PDF copy says so", err and "No page view" in str(body), body)
err, body = call(KEY, "view_page", {"document_id": D_OUT, "page": 1})
check("M14 out of scope is not found", err, body)
r = httpx.get(f"{API}/documents/{D_PDF}/pages/1", params={"format": "png"},
              headers={"Authorization": f"Bearer {KEY}"})
check("M14 REST gives the same page as PNG with the page count",
      r.status_code == 200 and r.headers.get("content-type") == "image/png"
      and r.headers.get("x-page-count") == "2" and r.content.startswith(b"\x89PNG"), r.status_code)
check("M14 the page forbids sniffing and runs sandboxed",
      r.headers.get("x-content-type-options") == "nosniff" and r.headers.get("content-security-policy") == "sandbox",
      dict(r.headers))
rows = scenario_kit.admin().get("/admin/audit", params={"q": f"two-{tag}.pdf"}).json().get("items", [])
acts = {x["action"] for x in rows}
check("M14 audited as mcp page viewed and page viewed", {"mcp page viewed", "page viewed"} <= acts, acts)
r = noah.post("/documents", data={"folder_id": SUB},
              files={"file": (f"두쪽-{tag}.pdf", buf.getvalue(), "application/pdf")})
made_docs.append(r.json()["id"])
r = httpx.get(f"{API}/documents/{made_docs[-1]}/pages/1", headers={"Authorization": f"Bearer {KEY}"})
check("M14 a page of a file with a Korean name comes with the name encoded",
      r.status_code == 200 and "filename*=utf-8''" in r.headers.get("content-disposition", ""), r.status_code)
err, body = call(KEY, "read_document", {"document_id": D_SUB})
check("M14 read_document without page gives the whole text",
      not err and "page" not in body and body.get("page_count") == 1 and f"walrus lantern {tag}" in body.get("text", ""), body)

# ── M15 pages to view: a page with only a picture is in pages_to_view (an empty page is
# not) and is flagged by three tools and in search results. Search groups several passages
# per document; read_document also takes a page range ──


def text_pdf(pages: list[str | None]) -> bytes:
    """Builds a small PDF by hand, since pypdf cannot add text.

    A page is text (one line of Helvetica), "#rect" for a rectangle and no text, or None for
    an empty page.
    """
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for t in pages:
        stream = "0.2 0.4 0.8 rg 100 300 400 300 re f" if t == "#rect" else (
            f"BT /F1 24 Tf 72 700 Td ({t}) Tj ET" if t else "")
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        content = len(objs)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content} 0 R "
                    f"/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offsets = "%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out.encode()))
        out += f"{i} 0 obj\n{body}\nendobj\n"
    xref = len(out.encode())
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode()


r = noah.post("/documents", data={"folder_id": SUB, "preset_id": "basic"},
              files={"file": (f"mixed-{tag}.pdf", text_pdf([f"zebra kettle {tag}", "#rect", None]), "application/pdf")})
D_MIX = r.json()["id"]
made_docs.append(D_MIX)
for _ in range(30):
    d = noah.get(f"/documents/{D_MIX}").json()
    if d.get("indexed"):
        break
    time.sleep(2)
check("M15 the text page is indexed, pages without text are not counted, only the drawing is to view",
      d.get("indexed") and d.get("chunk_count") == 1 and d.get("pages_to_view") == [2], d)
err, body = call(KEY, "list_documents", {"folders": [f"mcp-sub-{tag}"]})
mix = next((x for x in body.get("items", []) if x["id"] == D_MIX), {}) if isinstance(body, dict) else {}
check("M15 list_documents shows the pages to view", mix.get("pages_to_view") == [2] and mix.get("page_count") == 3, mix)
err, body = call(KEY, "read_document", {"document_id": D_MIX, "page": 2})
check("M15 read_document on that page says to view it",
      not err and body.get("view_page_may_help") is True and body.get("pages_to_view") == [2]
      and body.get("text") == "(nothing on this page)", body)
err, body = call(KEY, "read_document", {"document_id": D_MIX, "page": 3})
check("M15 a blank page has nothing to view",
      not err and "view_page_may_help" not in body and body.get("text") == "(nothing on this page)", body)
err, body = call(KEY, "read_document", {"document_id": D_MIX, "page": 1, "to_page": 9})
text_ = body.get("text", "") if isinstance(body, dict) else ""
check("M15 a page range reads each page under its own head, up to the last page",
      not err and body.get("pages_read") == "1-3" and "more" not in body
      and f"--- page 1 ---\nzebra kettle {tag}" in text_
      and "--- page 3 ---\n(nothing on this page)" in text_, body)
check("M15 the range says at the picture-only page itself that view_page shows it",
      "--- page 2 (no text, only a picture — view_page shows it) ---" in text_, text_)
err, body = call(KEY, "read_document", {"document_id": D_MIX, "page": 3, "to_page": 2})
check("M15 a range that runs backwards fails", err and "to_page" in str(body), body)
err, body = call(KEY, "read_document", {"document_id": D_MIX, "page": 4, "to_page": 5})
check("M15 a range past the end says how many pages", err and "3 pages" in str(body), body)
err, body = call(KEY, "read_document", {"document_id": D_MIX})
check("M15 the whole-document read lists the pages to view",
      not err and body.get("pages_to_view") == [2] and f"zebra kettle {tag}" in body.get("text", ""), body)
err, hits = call(KEY, "search", {"query": f"zebra kettle {tag}"})
hit = next((h for h in hits if h["document"]["id"] == D_MIX), {}) if isinstance(hits, list) else {}
first = (hit.get("hits") or [{}])[0]
check("M15 a search hit on a text page carries no view flag",
      first.get("page") == 1 and "view_page_may_help" not in first and "excerpt" in first, hit)
check("M15 the result names the document's picture-only pages",
      hit.get("document", {}).get("image_only_pages") == [2], hit)
r = noah.post("/documents", data={"folder_id": SUB, "preset_id": "basic"},
              files={"file": (f"heron-{tag}.pdf",
                              text_pdf([f"heron quill {tag} one", f"heron quill {tag} two",
                                        f"heron quill {tag} three"]), "application/pdf")})
D_HERON = r.json()["id"]
made_docs.append(D_HERON)
for _ in range(30):
    if noah.get(f"/documents/{D_HERON}").json().get("indexed"):
        break
    time.sleep(2)
err, hits = call(KEY, "search", {"query": f"heron quill {tag}"})
heron = [h for h in hits if h["document"]["id"] == D_HERON] if isinstance(hits, list) else []
check("M15 several excerpts of one document come grouped under it, without scores",
      len(heron) == 1 and sorted(x.get("page") for x in heron[0]["hits"]) == [1, 2, 3]
      and not any("score" in x for x in heron[0]["hits"]), hits)
err, hits = call(KEY, "search", {"query": f"heron quill {tag}", "limit": 4})
heron = [h for h in hits if h["document"]["id"] == D_HERON] if isinstance(hits, list) else []
check("M15 limit counts excerpts, and one document gets at most half of them",
      len(heron) == 1 and len(heron[0]["hits"]) == 2
      and sum(len(h["hits"]) for h in hits) <= 4, hits)
# The next page: the result list as usual, followed by one line giving the offset when there
# is more. With limit 2 a document gives one passage
_, first_page = call_raw(KEY, "search", {"query": tag, "limit": 2})
_, second_page = call_raw(KEY, "search", {"query": tag, "limit": 2, "offset": 2})
docs_of = lambda blocks: {h["document"]["id"] for h in json.loads(blocks[0]["text"])}
check("M16 a search with more says the next offset after the results",
      len(first_page) == 2 and "offset 2" in first_page[1]["text"], first_page)
check("M16 the next page holds other excerpts",
      second_page and second_page[0]["text"].startswith("[") and not docs_of(first_page) & docs_of(second_page),
      second_page)
err, body = call(KEY, "search", {"query": tag, "offset": 80})
check("M16 past the end says so", not err and body == "Nothing past this point.", body)
err, body = call(KEY, "read_document", {"document_id": D_MIX, "page": 4})
check("M15 read_document past the end says how many pages, like view_page", err and "3 pages" in str(body), body)
r = noah.get(f"/documents/{D_MIX}/chunks", params={"page": 2})
check("M15 REST chunks of the empty page: no items, pages_to_view",
      r.status_code == 200 and r.json()["items"] == [] and r.json()["pages_to_view"] == [2]
      and r.json()["page_count"] == 3, r.text[:200])

# ── M5 a changed name or description shows from the next connection on ─────
r = noah.patch(
    f"/agent-keys/{acc['id']}", json={"name": f"mcp-renamed-{tag}", "description": "Renamed bot"}
)
check(
    "M5 rename and re-describe",
    r.status_code == 200 and r.json()["name"] == f"mcp-renamed-{tag}",
    r.text,
)
res = init(KEY).json()["result"]
check(
    "M5 serverInfo follows the new name",
    res["serverInfo"]["name"] == f"mcp-renamed-{tag}",
    res["serverInfo"],
)
check(
    "M5 instructions follow the new description", "Renamed bot" in res.get("instructions", ""), res
)

# ── M6 refusals: personal key, wrong key, no key, revoked key ─────────────
pk = noah.post("/personal-keys", json={"access": "read"}).json()
made_keys.append((noah, pk["id"]))
r = init(pk["value"])
check(
    "M6 personal key refused (403 personal_key)",
    r.status_code == 403 and "personal_key" in r.text,
    r.text,
)
r = init("sgk_s_not_a_real_key")
check("M6 malformed key refused (401)", r.status_code == 401, r.text)
r = httpx.post(MCP, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
check("M6 no key refused (401)", r.status_code == 401, r.text)
r = noah.post("/agent-keys", json={"name": f"mcp-gone-{tag}", "folder_ids": [IN]})
gone = r.json()["value"]
noah.delete(f"/agent-keys/{r.json()['id']}")
r = init(gone)
check("M6 a deleted key's value refused (401)", r.status_code == 401, r.text)

# ── M8 name rule: lowercase letters, digits and dashes, a letter first, 2–32 characters ──
for bad in ("HR Handbook", "hr_handbook", "1st-bot", "-x", "a", "x" * 33, "hr--handbook"):
    r = noah.post("/agent-keys", json={"name": bad, "folder_ids": [IN]})
    check(
        f"M8 {bad!r} refused (invalid_agent_name)",
        r.status_code == 422 and "invalid_agent_name" in r.text,
        r.text,
    )
    if r.status_code == 201:
        made_accounts.append((noah, r.json()["id"]))
r = noah.patch(f"/agent-keys/{acc['id']}", json={"name": "Bad Name"})
check("M8 rename to a bad name refused", r.status_code == 422 and "invalid_agent_name" in r.text, r.text)

# ── M9 a file that was shared on its own can go into a key too ─────────────
ava = login(AVA)
AF = ava.post("/folders", json={"name": f"mcp-ava-{tag}", "parent_id": ava.root}).json()["id"]
ad = ava.post(
    "/documents",
    data={"folder_id": AF, "preset_id": "basic"},
    files={"file": (f"ava-{tag}.txt", b"shared alone", "text/plain")},
).json()["id"]
r = ava.post(f"/documents/{ad}/managers", json={"username": NOAH})
check("M9 share one file with someone", r.status_code == 201 and r.json()["username"] == NOAH, r.text)
r = noah.post("/agent-keys", json={"name": f"mcp-file-{tag}", "document_ids": [ad]})
check("M9 a file shared alone can go into a key", r.status_code == 201, r.text)
if r.status_code == 201:
    made_accounts.append((noah, r.json()["id"]))
    for _ in range(30):  # not processed right after the upload: wait until there are chunks
        err, body = call(r.json()["value"], "read_document", {"document_id": ad})
        if err or "shared alone" in body.get("text", ""):
            break
        time.sleep(2)
    check("M9 and the key reads it", not err and "shared alone" in body.get("text", ""), body)
    # A key that reads only files: asked to narrow by folder, it says it has no folders
    # instead of offering an empty list
    err, body = call(r.json()["value"], "search", {"query": "x", "folders": ["anything"]})
    check("M9 a files-only key says it has no folders", err and "single files, not folders" in str(body), body)
    # For a file shared on its own the path still goes up to the owner's folder
    err, body = call(r.json()["value"], "read_document", {"document_id": ad})
    check("M9 the path still names the owner's folder", not err and f"mcp-ava-{tag}" in body.get("folder_path", ""), body)
made_folders.append(AF)

# ── M11 searching as an agent key from the console: the key's scope and the paths the key
#    sees; the audit entry carries the person's name ──
r = noah.post("/search", json={"query": f"walrus lantern {tag}", "agent_key_id": acc["id"]})
names = [x["document"]["name"] for x in r.json().get("results", [])] if r.status_code == 200 else []
check("M11 as the agent key, only what the key reads",
      r.status_code == 200 and f"out-{tag}.txt" not in names and f"in-{tag}.txt" in names, r.text[:300])
check("M11 paths are the key's (owner's documents)",
      all("'s documents" in x["document"]["folder_path"] for x in r.json().get("results", [])), r.text[:300])
mine = noah.post("/search", json={"query": f"walrus lantern {tag}"}).json()
check("M11 as yourself, everything you can read",
      f"out-{tag}.txt" in [x["document"]["name"] for x in mine["results"]], mine)
check("M11 search tells how many passages each signal found",
      any(a["name"] == "Matched" for a in mine["steps"]), mine["steps"])
r = login(MIA).post("/search", json={"query": "x", "agent_key_id": acc["id"]})
check("M11 someone who doesn't own the key can't", r.status_code == 404, r.text)
r = httpx.post(f"{API}/search", json={"query": "x", "agent_key_id": acc["id"]},
               headers={"Authorization": f"Bearer {KEY}"})
check("M11 a key can't borrow another key", r.status_code == 422, r.text)

# ── M10 admin: sees every key, changes the owner, revokes any key ──────────
admin = login("admin")
# ── M12 roll: the old value keeps working until the chosen time and ends right then ──
r = noah.post(f"/agent-keys/{acc['id']}/roll", json={})
check("M12 roll asks when the old value ends", r.status_code == 422, r.text)
r = noah.post(f"/agent-keys/{acc['id']}/roll", json={"expire_old": "1h"})
NEW = r.json().get("value", "")
prev = r.json().get("previous") or {}
check("M12 roll gives a new value and keeps the old one for an hour",
      r.status_code == 200 and NEW.startswith("sgk_s_") and NEW != KEY and prev.get("expires_at"), r.text)
check("M12 both values work meanwhile", init(KEY).status_code == 200 and init(NEW).status_code == 200)
ak = noah.get(f"/agent-keys/{acc['id']}").json()
check("M12 the old value's last use shows, to see whether anything still uses it",
      ak["previous"] and ak["previous"]["last_used_at"] and ak["masked"] != ak["previous"]["masked"], ak)
r = noah.post(f"/agent-keys/{acc['id']}/roll", json={"expire_old": "now"})
check("M12 another roll while the old value works is refused",
      r.status_code == 409 and "roll_in_progress" in r.text, r.text)
psql(f"UPDATE agent_keys SET previous_expires_at = now() - interval '1 second' WHERE id = '{acc['id']}'")
check("M12 the old value stops the moment its time passes", init(KEY).status_code == 401)
check("M12 …and isn't shown any more", noah.get(f"/agent-keys/{acc['id']}").json()["previous"] is None)
r = noah.post(f"/agent-keys/{acc['id']}/roll", json={"expire_old": "24h"})
NEWER = r.json()["value"]
r = noah.delete(f"/agent-keys/{acc['id']}/previous")
check("M12 ending the old value now", r.status_code == 204 and init(NEW).status_code == 401
      and init(NEWER).status_code == 200, r.text)
r = noah.post(f"/agent-keys/{acc['id']}/roll", json={"expire_old": "now"})
check("M12 a roll that ends the old value now", r.status_code == 200 and init(NEWER).status_code == 401
      and r.json()["previous"] is None, r.text)
KEY = r.json()["value"]

# ── M10 admin: sees every key, changes the owner, revokes any key ──────────
admin = login("admin")
row = next((a for a in admin.get("/admin/agent-keys").json()["items"] if a["id"] == acc["id"]), None)
check("M10 admin lists the agent key with its owner",
      row is not None and [o["username"] for o in row["managers"]] == [NOAH]
      and row["masked"] and not row["manager_left"], row)
d = admin.get(f"/admin/agent-keys/{acc['id']}").json()
check("M10 detail shows what it reads as the key's path",
      any(x["type"] == "folder" and "'s documents" in x["path"] and x["path"].endswith(x["name"])
          for x in d.get("can_read", [])), d)
r = admin.post(f"/admin/agent-keys/{acc['id']}/change-owner", json={"username": "nobody-" + tag})
check("M10 unknown owner refused", r.status_code == 422 and "unknown_person" in r.text, r.text)
r = admin.post(f"/admin/agent-keys/{acc['id']}/change-owner", json={"username": MIA})
check("M10 owner changed to one person",
      r.status_code == 200 and [o["username"] for o in r.json()["managers"]] == [MIA], r.text)
mia = login(MIA)
made_accounts[:] = [(mia if a == acc["id"] else c, a) for c, a in made_accounts]
check("M10 old owner can't see it anymore", noah.get(f"/agent-keys/{acc['id']}").status_code == 404)
check("M10 new owner manages it", mia.get(f"/agent-keys/{acc['id']}").status_code == 200)
check("M10 the key keeps working", init(KEY).status_code == 200)
r = admin.post(f"/admin/agent-keys/{acc['id']}/revoke")
check("M10 admin revokes an agent key — the key stays without a value",
      r.status_code == 200 and r.json()["masked"] is None and init(KEY).status_code == 401, r.text)
r = mia.post(f"/agent-keys/{acc['id']}/roll", json={"expire_old": "now"})
KEY = r.json().get("value", "")
check("M10 its manager rolls to get a new value", r.status_code == 200 and init(KEY).status_code == 200, r.text)
pk2 = noah.post("/personal-keys", json={"access": "read"}).json()
listed = admin.get("/admin/personal-keys").json()["items"]
check("M10 admin lists personal keys with their owner",
      any(k["id"] == pk2["id"] and k["owner"]["username"] == NOAH for k in listed),
      listed[:2])
r = admin.delete(f"/admin/personal-keys/{pk2['id']}")
check("M10 admin revokes a personal key", r.status_code == 204, r.text)
check("M10 and it stops working", noah.get("/personal-keys").status_code == 200
      and httpx.post(f"{API}/search", json={"query": "x"},
                     headers={"Authorization": f"Bearer {pk2['value']}"}).status_code == 401)
check("M10 non-admin can't change owners",
      noah.post(f"/admin/agent-keys/{acc['id']}/change-owner", json={"username": NOAH})
      .status_code == 404)

# ── M7 audit: a search made through MCP shows as such ────────────────────
audit = admin.get("/admin/audit", params={"limit": 200}).json()
rows = audit["items"]
keyed = admin.get("/admin/audit", params={"who": "keys", "q": "mcp search", "limit": 5}).json()
check("M7 a person's try as the key is under their name",
      any(e["action"] == "search as agent key" and e["actor"] == NOAH_NAME for e in rows), rows[:3])
check("M7 audit filters on the server (keys only, by text)",
      keyed["total"] >= 1 and all(e["actor"].startswith("sgk_") and "mcp search" in e["action"]
                                  for e in keyed["items"]), keyed)
check(
    "M7 audit shows mcp search", any(e.get("action") == "mcp search" for e in rows[:200]), rows[:3]
)
# read_document is one text read: the original was not opened, so it is not an original read
mine = [e for e in rows[:200] if e.get("actor") == acc["masked"]]  # first value: before the roll
check("M7 read_document shows as mcp text read",
      any(e.get("action") == "mcp text read" for e in mine), [e.get("action") for e in mine])
check("M7 and not as original read", not any(e.get("action") == "original read" for e in mine),
      [e.get("action") for e in mine])

print(f"\n{fails} failure(s)")
sys.exit(fails)
