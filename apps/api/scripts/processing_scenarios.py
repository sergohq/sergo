"""Processing scenarios — presets, rules and the confirm flow, run against the local dev stack.

Covers what is built so far: upload
without a preset stays Not processed, approving with a preset, per-file presets, free rows inside a
paid preset, Already processing, Cancel processing, Remove from search, restore without reprocessing,
the admin rule checks and the per-page estimates.
Each run makes a fresh folder; on exit it purges what it made and puts back any admin setting it
touched. Prints PASS/FAIL per check; exit code = failures.

    uv run --package sergo-api python -I apps/api/scripts/processing_scenarios.py [--keep]
"""

import atexit
import io
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path

import httpx
import pypdf

sys.path.insert(0, str(Path(__file__).parent))
from scenario_kit import ROOT, People, login, psql  # noqa: E402
from scenario_kit import admin as admin_client  # noqa: E402

fails = 0
tag = uuid.uuid4().hex[:6]
made_folders: list[str] = []
made_docs: list[str] = []
restore: list = []  # (method, path, body): undone in reverse order at the end


def check(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


c = admin_client(timeout=60)
people = People(c, tag)
# A person who is not an admin: made for the run and deleted at the end (scenario_kit)
_, member_name, member_password = people.make("member")

# Processing changes the admin's last choice: put back at the end
prefs_before = psql("SELECT preferences::text FROM users WHERE username = 'admin'")
# The credit ledger is append-only: the entries this run adds are deleted at the end and the
# account row is set back to the ledger total
ledger_from = psql("SELECT coalesce(max(id), 0) FROM credit_entries")
# The scenario starts from an admin balance of 0 ("no credits, no AI"). The admin of a test
# stack may hold credits, so they are revoked for the run. That entry comes after ledger_from
# as well, so it is deleted at the end and the balance returns to the ledger total
_admin_balance = c.get("/me/credits").json()["balance"]
if _admin_balance > 0:
    c.post(f"/admin/users/{c.get('/me').json()['user']['id']}/credits",
           json={"kind": "revoke", "amount": _admin_balance, "note": "scenario start"}).raise_for_status()


@atexit.register
def cleanup():
    for method, path, body in reversed(restore):
        c.request(method, path, json=body)
    psql(f"UPDATE users SET preferences = '{prefs_before}'::jsonb WHERE username = 'admin'")
    psql(f"DELETE FROM credit_entries WHERE id > {ledger_from}")
    psql("UPDATE credit_accounts a SET balance = coalesce(e.b, 0), reserved = coalesce(e.r, 0) FROM ("
         "  SELECT u.id, sum(x.delta_balance) AS b, sum(x.delta_reserved) AS r FROM users u "
         "  LEFT JOIN credit_entries x ON x.user_id = u.id GROUP BY u.id) e WHERE e.id = a.user_id")
    if "--keep" in sys.argv:
        print(f"kept {len(made_folders)} folder(s), {len(made_docs)} document(s) and "
              f"{member_name} / {member_password}")
        return
    if not (made_folders or made_docs):
        people.cleanup()
        return
    args = [a for f in made_folders for a in ("--folder", f)]
    args += [a for d in made_docs for a in ("--document", d)]
    cmd = ["docker", "compose", "exec", "-T", "api", "python", "-m", "sergo.housekeeping", "purge"]
    r = subprocess.run(cmd + args, cwd=ROOT, capture_output=True, text=True,
                       check=False)
    print(r.stdout.strip() or f"cleanup failed: {r.stderr.strip()[-300:]}")
    people.cleanup()


def docx(text: str, heading: str | None = None) -> bytes:
    """Builds the smallest docx that LibreOffice opens.

    With `heading`, a heading paragraph (Heading1) comes before the text.
    """
    head = (f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{heading}</w:t></w:r></w:p>'
            if heading else "")
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", (
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '</Types>'))
        z.writestr("_rels/.rels", (
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="word/document.xml"/></Relationships>'))
        z.writestr("word/document.xml", (
            '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
            f'2006/main"><w:body>{head}<w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>'))
    return b.getvalue()


PML = ('xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
       'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
OPC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def pptx(slides: list[tuple[str, str, bool]]) -> bytes:
    """Builds the smallest pptx that LibreOffice and python-pptx open.

    One slide per (title, body, hidden).
    """
    def sp(i: int, kind: str, text: str) -> str:
        return (f'<p:sp><p:nvSpPr><p:cNvPr id="{i}" name="s{i}"/><p:cNvSpPr/><p:nvPr><p:ph '
                f'type="{kind}"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="0" y="{i * 1000000}"/>'
                f'<a:ext cx="8000000" cy="900000"/></a:xfrm></p:spPr><p:txBody><a:bodyPr/><a:p><a:r>'
                f'<a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>')

    numbers = range(1, len(slides) + 1)
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", (
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/ppt/presentation.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
            + "".join(f'<Override PartName="/ppt/slides/slide{n}.xml" ContentType="application/vnd.'
                      'openxmlformats-officedocument.presentationml.slide+xml"/>' for n in numbers)
            + '</Types>'))
        z.writestr("_rels/.rels", (
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            f'relationships"><Relationship Id="r1" Type="{OPC}/officeDocument" Target="ppt/presentation.xml"/>'
            '</Relationships>'))
        ids = "".join(f'<p:sldId id="{255 + n}" r:id="s{n}"/>' for n in numbers)
        z.writestr("ppt/presentation.xml", (
            f'<?xml version="1.0"?><p:presentation {PML}><p:sldIdLst>{ids}</p:sldIdLst>'
            '<p:sldSz cx="9144000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>'))
        z.writestr("ppt/_rels/presentation.xml.rels", (
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships">' + "".join(f'<Relationship Id="s{n}" Type="{OPC}/slide" '
                                        f'Target="slides/slide{n}.xml"/>' for n in numbers)
            + '</Relationships>'))
        for n, (title, body, hidden) in zip(numbers, slides, strict=True):
            z.writestr(f"ppt/slides/slide{n}.xml", (
                f'<?xml version="1.0"?><p:sld {PML}{" show=\"0\"" if hidden else ""}><p:cSld><p:spTree>'
                '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
                f'{sp(2, "title", title)}{sp(3, "body", body)}</p:spTree></p:cSld></p:sld>'))
    return b.getvalue()


def upload(name: str, body: bytes, preset: str | None = None) -> str:
    data = {"folder_id": folder, **({"preset_id": preset} if preset else {})}
    r = c.post("/documents", data=data, files={"file": (name, body, "application/octet-stream")})
    r.raise_for_status()
    made_docs.append(r.json()["id"])
    return made_docs[-1]


def doc(d: str) -> dict:
    return c.get(f"/documents/{d}").json()


def wait(d: str, secs: int = 90) -> dict:
    """Waits until processing has finished and the index has caught up."""
    for _ in range(secs):
        x = doc(d)
        p = x["processing"]["status"]
        if p == "failed" or (p == "done" and (x["indexed"] or x["chunk_count"] == 0)):
            return x
        time.sleep(1)
    return x


def batch(action: str, ids=(), folders=(), **kw) -> httpx.Response:
    return c.post(f"/batch/{action}", json={"document_ids": list(ids), "folder_ids": list(folders), **kw})


def in_search(d: str) -> bool:
    return d in str(c.post("/search", json={"query": f"marker{tag}"}).json())


folder = c.post("/folders", json={"name": f"proc-{tag}", "parent_id": None}).json()["id"]
made_folders.append(folder)

# ── Presets for this scenario only ─────────────────────────────────
# The checks of the flow use these, so that a change to the rules of the default presets
# (Basic, Standard (AI)) does not break them. They are for admins only, so nobody else sees
# them. The default presets are only checked for what they read with, in the section
# "Default presets" below
FLOW, AI = f"s-{tag}", f"s-ai-{tag}"
for pid, label, rules in [
    # docx goes through a PDF rendition, to cover waiting for a rendition and cancelling
    # during the conversion
    (FLOW, f"Scenario {tag}", [{"formats": ["txt", "md"], "processor_id": "read-text.plain"},
                               {"formats": ["docx"], "processor_id": "read-pdf.pypdfium2"}]),
    # rows that use a model, and free rows in the same preset
    (AI, f"Scenario AI {tag}", [{"formats": ["pdf"], "processor_id": "transcribe-page.llm"},
                                {"formats": ["docx"], "processor_id": "transcribe-page.llm"},
                                {"formats": ["txt"], "processor_id": "read-text.plain"}]),
]:
    c.post("/admin/presets", json={"id": pid, "name": label}).raise_for_status()
    restore.append(("DELETE", f"/admin/presets/{pid}", None))
    c.put(f"/admin/presets/{pid}/rules", json={"rules": rules}).raise_for_status()

# ── Default presets: what they read with ──────────────────────────
# These expectations follow the default rules: when the defaults change, change them here
# too. They do not hold on a stack whose admin edited the rules


def reads(preset_id: str) -> dict:
    p = next(p for p in c.get("/admin/presets").json()["items"] if p["id"] == preset_id)
    return {f: (r["processor"]["id"], r["read_as"]) for r in p["rules"] for f in r["formats"]}


OFFICE = ["docx", "pptx", "xlsx", "doc", "ppt", "xls", "odt", "odp", "ods"]
want = {"pdf": ("read-pdf.pypdfium2", None), "txt": ("read-text.plain", None), "md": ("read-text.plain", None),
        **{f: ("read-pdf.pypdfium2", "pdf") for f in OFFICE}, "docx": ("read-docx.python-docx", None),
        "pptx": ("read-pptx.python-pptx", None)}
got = reads("basic")
check("Basic reads each format as documented", got == want,
      {f: (got.get(f), want.get(f)) for f in want.keys() | got.keys() if got.get(f) != want.get(f)})
want = {"pdf": ("transcribe-page.llm", None), "txt": ("read-text.plain", None), "md": ("read-text.plain", None),
        **{f: ("transcribe-page.llm", "pdf") for f in OFFICE}}
got = reads("standard-ai")
check("Standard (AI) reads each format as documented", got == want,
      {f: (got.get(f), want.get(f)) for f in want.keys() | got.keys() if got.get(f) != want.get(f)})

# Presets the installation suggests: only edits are stored, and Use the default goes back.
# This touches only rare formats (.ods, .odp) and the description, briefly, and undoes it at
# once. If an admin already edited those formats it is skipped, so their values are not
# overwritten


def basic() -> dict:
    return next(p for p in c.get("/admin/presets").json()["items"] if p["id"] == "basic")


def rows_of(preset_id: str) -> set[str]:
    """Returns the rule rows stored for the preset, as format:removed.

    For a default preset these are exactly what an admin changed.
    """
    out = psql(f"SELECT string_agg(format || ':' || removed, ',') FROM processing_preset_rules "
               f"WHERE preset_id = '{preset_id}'")
    return set(out.split(",")) if out else set()


def rules_body(groups: list[dict], drop: str | None = None) -> list[dict]:
    """Shapes the groups the console received for sending back as they are, without `drop`."""
    out = []
    for g in groups:
        formats = [f for f in g["formats"] if f != drop]
        if formats:
            out.append({"formats": formats, "read_as": g["read_as"], "processor_id": g["processor"]["id"],
                        "options": g["options"]})
    return out


b0 = basic()
check("Basic is one the install suggests", b0["builtin"] and not b0["removed"], b0)
if any(g["source"] != "default" for g in b0["rules"] if {"ods", "odp"} & set(g["formats"])):
    print("SKIP default tracking — Basic's .ods/.odp rules are already changed here")
else:
    restore.append(("POST", "/admin/presets/basic/use-default", {"formats": ["ods", "odp"]}))
    before_rows = rows_of("basic")
    # take .ods out of its group and change only its options
    ods_group = next(g for g in b0["rules"] if "ods" in g["formats"])
    body = rules_body(b0["rules"], drop="ods") + [{
        "formats": ["ods"], "read_as": ods_group["read_as"], "processor_id": ods_group["processor"]["id"],
        "options": {"chunk_size": 900}}]
    r = c.put("/admin/presets/basic/rules", json={"rules": body})
    ods = next((g for g in basic()["rules"] if g["formats"] == ["ods"]), None)
    check("changing a suggested rule marks it Changed, with the suggestion beside it",
          r.status_code == 200 and ods and ods["source"] == "changed" and ods["default"]["options"] == {},
          (r.text[:200], ods))
    check("…and only that file type is kept as a change", rows_of("basic") == before_rows | {"ods:false"},
          rows_of("basic"))
    c.put("/admin/presets/basic/rules", json={"rules": rules_body(basic()["rules"])})
    check("saving the rules back as they are doesn't pin the untouched ones",
          rows_of("basic") == before_rows | {"ods:false"}, rows_of("basic"))
    r = c.put("/admin/presets/basic/rules", json={"rules": rules_body(basic()["rules"], drop="odp")})
    b1 = basic()
    check("taking a suggested file type out keeps it out — shown as taken out",
          r.status_code == 200 and any("odp" in d["formats"] for d in b1["dropped"])
          and "odp:true" in rows_of("basic"), (b1["dropped"], rows_of("basic")))
    r = c.post("/admin/presets/basic/use-default", json={"formats": ["ods", "odp"]})
    b2 = basic()
    check("Use the default puts the suggestion back and forgets the change",
          r.status_code == 200 and rows_of("basic") == before_rows and not b2["dropped"]
          and all(g["source"] == "default" for g in b2["rules"] if {"ods", "odp"} & set(g["formats"])),
          (rows_of("basic"), b2["dropped"]))

desc = b0["description"]
restore.append(("PATCH", "/admin/presets/basic", {"description": desc}))
c.patch("/admin/presets/basic", json={"description": desc})
check("saving a field as it is keeps following the suggestion", "description" not in basic()["changed"])
c.patch("/admin/presets/basic", json={"description": desc + f" ({tag})"})
check("…a changed field is marked", "description" in basic()["changed"])
c.patch("/admin/presets/basic", json={"description": desc})
r = c.post("/admin/presets", json={"id": "basic", "name": "Mine"})
check("a new preset can't take a suggested preset's id", r.status_code == 409, r.text)

# Basic reads a docx straight from the original with python-docx: checked on a real file, not
# only in the rule. The PDF copy that gives it pages is made alongside at low priority
w = upload("w.docx", docx(f"whiskey marker{tag}", heading="Budget"))
batch("process", [w], preset_id="basic")
x = wait(w)
jobs = c.get(f"/documents/{w}/jobs").json()["items"]
process = [j for j in jobs if j["kind"] == "process"]
check("Basic reads a docx straight from the file — not from the PDF copy",
      x["processing"]["status"] == "done"
      and [(j["rendition_format"], j["processor"]["id"]) for j in process]
      == [(None, "read-docx.python-docx")], jobs)
check("…and asks for a PDF copy at low priority, for its pages",
      psql(f"SELECT string_agg(rendition_format || ':' || priority, ',') FROM processor_jobs "
           f"WHERE document_id = '{w}' AND kind = 'render'") == "pdf:1", jobs)
check("…and it is searchable", in_search(w))
hit = next((r for r in c.post("/search", json={"query": f"whiskey marker{tag}"}).json()["results"]
            if r["document"]["id"] == w), None)
check("…with a page and its section heading",
      hit is not None and (hit["page"], hit["heading"]) == (1, "Budget"), hit)
for _ in range(120):
    if c.get(f"/documents/{w}/renditions/pdf").json()["status"] in ("done", "failed"):
        break
    time.sleep(1)
time.sleep(1)
check("…whose pages are matched to the PDF copy once it is made",
      c.get(f"/documents/{w}").json()["pages_estimated"] is False
      and c.get(f"/documents/{w}/chunks?page=1").json()["pages_estimated"] is False)

# Basic reads a pptx straight from the original too, with python-pptx: a page is a slide
# number, and a hidden slide keeps its place. The PDF copy is made alongside at low priority
# and exports hidden slides as well, so its pages are the slide numbers
deck = [("Plan", f"papa marker{tag}", False), ("Spare", f"quebec marker{tag}", True),
        ("Budget", f"romeo marker{tag}", False)]
sl = upload("s.pptx", pptx(deck))
batch("process", [sl], preset_id="basic")
x = wait(sl)
jobs = c.get(f"/documents/{sl}/jobs").json()["items"]
check("Basic reads a pptx straight from the file — not from the PDF copy",
      x["processing"]["status"] == "done"
      and [(j["rendition_format"], j["processor"]["id"]) for j in jobs if j["kind"] == "process"]
      == [(None, "read-pptx.python-pptx")], jobs)
check("…and asks for a PDF copy at low priority",
      psql(f"SELECT string_agg(rendition_format || ':' || priority, ',') FROM processor_jobs "
           f"WHERE document_id = '{sl}' AND kind = 'render'") == "pdf:1", jobs)
hit = next((r for r in c.post("/search", json={"query": f"romeo marker{tag}"}).json()["results"]
            if r["document"]["id"] == sl), None)
check("…a page is the slide number — the hidden slide before it counts, and the title is its heading",
      hit is not None and (hit["page"], hit["heading"]) == (3, "Budget"), hit)
check("…the hidden slide is read too", in_search(sl)
      and any(r["document"]["id"] == sl for r in c.post(
          "/search", json={"query": f"quebec marker{tag}"}).json()["results"]))


def copy_of(d: str) -> str:
    """Waits for the PDF copy to finish.

    Returns "<page count>,<version of the converter that made it, up to the +>".
    """
    for _ in range(120):
        if c.get(f"/documents/{d}/renditions/pdf").json()["status"] in ("done", "failed"):
            break
        time.sleep(1)
    return psql(f"SELECT page_count || ',' || split_part(processor_version, '+', 1) "
                f"FROM processor_renditions WHERE document_id = '{d}' AND format = 'pdf'")


got = copy_of(sl)
check("…its PDF copy keeps the hidden slide, so the copy's pages are the slide numbers",
      got == "3,1.1", got)
# The old converter (1.0) left hidden slides out of the export: such a copy is made anew when
# the document is processed with Basic again
psql(f"UPDATE processor_renditions SET page_count = 2, processor_version = '1.0+old' "
     f"WHERE document_id = '{sl}' AND format = 'pdf'")
batch("process", [sl], preset_id="basic")
wait(sl)
time.sleep(1)
got = copy_of(sl)
check("…a copy from the old converter that dropped hidden slides is made again",
      got == "3,1.1" and psql(f"SELECT count(*) FROM processor_jobs WHERE document_id = '{sl}' "
                              f"AND kind = 'render'") == "2", got)

# ── Upload, process ──────────────────────────────────────────────

a = upload("a.txt", f"alpha marker{tag}".encode())
check("upload without a preset stays Not processed", doc(a)["processing"]["status"] == "none")
check("…and no job was made", c.get(f"/documents/{a}/jobs").json()["items"] == [])

r = c.post("/documents", data={"folder_id": folder, "preset_id": "nope"},
           files={"file": ("x.txt", b"x", "text/plain")})
check("upload with an unknown preset is refused", r.status_code == 422, r.text)

k = upload("k.txt", f"kilo marker{tag}".encode(), preset=FLOW)
x = wait(k)
# Default options of the processors that use split_pages (SplitOptions): a job's options are
# these defaults with the rule's values on top
DEFAULT_SPLIT = {"splitter": "page", "chunk_tokens": 512, "chunk_size": 1200, "overlap": 100}
check("upload with a preset processes right away",
      (x["processing"]["status"], x["processing"]["preset"]["id"], x["processing"]["processor"]["id"])
      == ("done", FLOW, "read-text.plain"), x["processing"])
jk = c.get(f"/documents/{k}/jobs").json()["items"][0]
check("the job keeps what ran — processor version and the full options",
      jk["processor_version"] and jk["options"] == DEFAULT_SPLIT, jk)

p = batch("process", [a], dry_run=True).json()["documents"]
check("preview lists the file with its format and state",
      [(t["name"], t["format"], t["status"]) for t in p] == [("a.txt", "txt", "none")], p)
p = batch("process", [], [folder], dry_run=True).json()["documents"]
check("preview expands a folder", {t["id"] for t in p} == {w, sl, a, k}, p)

r = batch("process", [a])
check("process needs a preset", r.status_code == 422 and r.json()["code"] == "unknown_preset", r.text)
r = batch("process", [a], preset_id=FLOW)
check("process with a preset is accepted", r.status_code == 200, r.text)
r = batch("process", [a], preset_id=FLOW)
check("approving again while it runs is Already processing",
      r.status_code == 409 and r.json()["code"] == "already_processing", r.text)
x = wait(a)
check("approved file is processed and searchable",
      x["processing"]["status"] == "done" and in_search(a), x["processing"])
last = c.get("/presets").json()["last_used_id"]
check("the choice is remembered for the next dialog", last == FLOW, last)

# A different preset per row: make a test preset and use it for one file only
r = c.post("/admin/presets", json={"id": f"t-{tag}", "name": f"Small chunks {tag}"})
check("admin can add a preset — admins only until opened",
      r.status_code == 201 and r.json()["availability"] == "admins" and r.json()["name"] == f"Small chunks {tag}",
      r.text)
restore.append(("DELETE", f"/admin/presets/t-{tag}", None))
r = c.put(f"/admin/presets/t-{tag}/rules", json={"rules": [
    {"formats": ["txt"], "processor_id": "read-text.plain", "options": {"chunk_size": 300}}]})
check("…and give it a rule — the preset comes back",
      r.status_code == 200 and r.json()["rules"][0]["processor"] == {"id": "read-text.plain", "name": "Plain text"}, r.text)
r = c.put(f"/admin/presets/t-{tag}/rules", json={"rules": [
    {"formats": ["docx"], "processor_id": "read-text.plain"}]})
check("a rule whose processor can't read the format is refused",
      r.status_code == 422 and "cannot read .docx" in r.json()["message"], r.text)
r = c.put(f"/admin/presets/t-{tag}/rules", json={"rules": [
    {"formats": ["txt"], "processor_id": "read-text.plain"}, {"formats": ["txt", "md"], "processor_id": "read-text.plain"}]})
check("a format in two rules is refused", r.status_code == 422 and "more than one" in r.json()["message"], r.text)
r = c.put(f"/admin/presets/t-{tag}/rules", json={"rules": [
    {"formats": ["txt"], "processor_id": "read-text.plain", "options": {"chunk_size": 10}}]})
check("options must fit the processor's schema", r.status_code == 422 and "chunk_size" in r.json()["message"],
      r.text)
r = c.put(f"/admin/presets/t-{tag}/rules", json={"rules": [
    {"formats": ["docx"], "processor_id": "read-pdf.pypdfium2"}]})
saved = next(p for p in c.get("/admin/presets").json()["items"] if p["id"] == f"t-{tag}")["rules"]
check("a rule left without read_as gets the conversion it needs",
      r.status_code == 200 and saved[0]["read_as"] == "pdf", saved)
c.put(f"/admin/presets/t-{tag}/rules", json={"rules": [
    {"formats": ["txt"], "processor_id": "read-text.plain", "options": {"chunk_size": 300}}]})
b = upload("b.txt", f"bravo marker{tag}".encode())
r = batch("process", [a, b], preset_id=FLOW, overrides={b: {"preset_id": f"t-{tag}"}})
check("a done file can be processed again", r.status_code == 200, r.text)
wait(a)
wait(b)
jb = c.get(f"/documents/{b}/jobs").json()["items"][0]
ja = c.get(f"/documents/{a}/jobs").json()["items"][0]
check("the per-file preset ran with its options over the processor's defaults",
      (jb["preset"]["id"], jb["options"]) == (f"t-{tag}", {**DEFAULT_SPLIT, "chunk_size": 300}), jb)
check("the other file used the preset above", (ja["preset"]["id"], ja["processor"]["id"]) == (FLOW, "read-text.plain"), ja)
r = batch("process", [a], preset_id=FLOW, overrides={b: {"preset_id": f"t-{tag}"}})
check("per-file choices must name selected files", r.status_code == 422, r.text)

# Office: waits for the rendition, then processes
d = upload("d.docx", docx(f"delta marker{tag}"))
batch("process", [d], preset_id=FLOW)
x = wait(d)
jobs = c.get(f"/documents/{d}/jobs").json()["items"]
check("docx waits for its pdf rendition, then is read",
      x["processing"]["status"] == "done"
      and [(j["kind"], j["rendition_format"], j["processor"]["id"]) for j in jobs]
      == [("process", "pdf", "read-pdf.pypdfium2"), ("render", "pdf", "convert-office.libreoffice")], jobs)

h = upload("h.hwp", b"x")
batch("process", [h], preset_id=FLOW)
x = doc(h)
check("a type with no rule fails with the reason",
      (x["processing"]["status"], x["processing"]["error"]) == ("failed", f"Scenario {tag} can't read .hwp"),
      x["processing"])

# ── Cancel processing, remove from search, restore ───────────────

# While the job waits for the conversion a cancel is sure to land. No processing had finished
# before, so the document goes back to Not processed
e = upload("e.docx", docx(f"echo marker{tag}"))
batch("process", [e], preset_id=FLOW)
r = batch("cancel-processing", [e])
x = doc(e)
check("Cancel processing stops it; with nothing finished before, it is Not processed",
      r.json().get("count") == 1 and x["processing"]["status"] == "none", (r.text, x["processing"]))
r = batch("process", [e], preset_id=FLOW)
check("…and it can be approved again", r.status_code == 200, r.text)

r = batch("remove-from-search", [a])
x = doc(a)
check("Remove from search leaves the file Not processed with no chunks",
      (x["processing"]["status"], x["chunk_count"]) == ("none", 0), x["processing"])
check("…and it is out of search", not in_search(a))
check("…the history marks the finished job as removed",
      c.get(f"/documents/{a}/jobs").json()["items"][0]["status"] == "removed")

n = len(c.get(f"/documents/{k}/jobs").json()["items"])
batch("trash", [k])
c.post(f"/trash/{k}/restore")
x = doc(k)
check("restoring from the trash does not process again",
      x["processing"]["status"] == "done" and len(c.get(f"/documents/{k}/jobs").json()["items"]) == n, x["processing"])

# ── Admin: turning a preset off ──────────────────────────────────

# Done with the scenario preset: turning a default preset off would take it out of other
# people's confirm dialogs for that time
c.patch(f"/admin/presets/{FLOW}", json={"availability": "off"})
opts = c.get("/presets").json()
check("a preset turned off is not offered and not preselected",
      FLOW not in [p["id"] for p in opts["items"]] and opts["last_used_id"] is None, opts["last_used_id"])
r = batch("process", [a], preset_id=FLOW)
check("processing with a preset that is off is refused", r.status_code == 422, r.text)
c.patch(f"/admin/presets/{FLOW}", json={"availability": "admins"})

# ── AI (admins only), with the fake provider ──────────────────────────
# fake-llm has to be running: copy compose.override.example.yaml to compose.override.yaml
# and start the stack


def pdf(pages: int) -> bytes:
    w = pypdf.PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=300, height=300)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def measure(ids, secs=60):
    for _ in range(secs):
        ms = c.post("/batch/measure", json={"document_ids": ids}).json()["items"]
        if all(m["status"] not in ("queued", "running") for m in ms):
            return ms
        time.sleep(1)
    return ms


def job_row(d: str) -> str:
    return psql(f"SELECT status || ',' || attempts || ',' || coalesce(provider_model, '') || ',' || input_tokens "
                f"FROM processor_jobs WHERE document_id = '{d}' AND kind = 'process' ORDER BY id DESC LIMIT 1")


# A provider is made by picking a kind, and the api gives it an id. On save the key is checked
# by fetching the provider's model list
r = c.post("/admin/model-providers", json={"kind": "openai", "api_key": ""})
check("OpenAI needs a key", r.status_code == 422, r.text)
r = c.post("/admin/model-providers", json={"kind": "openai-compatible", "name": f"Bad {tag}",
                                            "endpoint": "http://fake-llm:8080/v1", "api_key": "bad"})
check("a key the provider rejects isn't saved",
      r.status_code == 422 and r.json()["code"] == "provider_check_failed", r.text)
r = c.post("/admin/model-providers", json={"kind": "openai-compatible", "name": f"Fake {tag}",
                                            "endpoint": "http://fake-llm:8080/v1", "external": False})
check("admin can add a compatible server without a key",
      r.status_code == 201 and r.json()["name"] == f"Fake {tag}", r.text)
prov = r.json()["id"]
r = c.post("/admin/model-providers", json={"kind": "openai-compatible", "name": f"Revoked {tag}",
                                            "endpoint": "http://fake-llm:8080/v1", "api_key": "revoked"})
revoked = r.json()["id"]
shown = r.json()
check("the key is kept but only its masked value is shown", shown["masked"] and "api_key" not in shown, shown)
check("the key is sealed in the database",
      psql(f"SELECT api_key FROM model_providers WHERE id = '{revoked}'") not in ("", "revoked"))
r = c.get(f"/admin/model-providers/{prov}/available-models")
check("the provider lists its models for the model form", "fake" in r.json().get("items", []), r.text)
restore.append(("DELETE", f"/admin/model-providers/{revoked}", None))
c.post("/admin/models", json={"id": f"revoked-{tag}", "provider_id": revoked, "name": "Revoked",
                              "provider_model": "fake", "input_cost": 1, "output_cost": 1})
restore.append(("DELETE", f"/admin/models/revoked-{tag}", None))
restore.append(("DELETE", f"/admin/model-providers/{prov}", None))
for mid, name, cap in [("fast", "fake", 4), ("slow", "fake-slow", 1), ("busy", "fake-429", 2),
                       ("broken", "fake-500", 2)]:
    r = c.post("/admin/models", json={"id": f"{mid}-{tag}", "provider_id": prov, "name": f"{name} {tag}",
                                      "provider_model": name, "input_cost": 3, "output_cost": 15, "max_concurrency": cap})
    restore.append(("DELETE", f"/admin/models/{mid}-{tag}", None))
check("admin can add models", r.status_code == 201
      and len([m for m in c.get("/admin/models").json()["items"] if m["provider"]["id"] == prov]) == 4, r.text)
r = c.patch(f"/admin/models/busy-{tag}", json={"enabled": None})
check("a model field the table needs can't be emptied with null",
      r.status_code == 422 and "invalid_request" in r.text, r.text)
was_default = [m["id"] for m in c.get("/admin/models").json()["items"] if m["is_default"]]
r = c.patch(f"/admin/models/busy-{tag}", json={"is_default": True})
d1 = {m["id"]: m["is_default"] for m in c.get("/admin/models").json()["items"]}
r2 = c.patch(f"/admin/models/busy-{tag}", json={"is_default": False})
for mid in was_default:  # back to the original default model
    c.patch(f"/admin/models/{mid}", json={"is_default": True})
check("a model is made default with PATCH, one at a time",
      r.status_code == 200 and d1[f"busy-{tag}"] and sum(d1.values()) == 1 and not r2.json()["is_default"], r.text)

opts = c.get("/presets").json()["items"]
models = c.get("/models").json()["items"]
check("admins see Standard (AI) and the models",
      "standard-ai" in [p["id"] for p in opts] and f"fast-{tag}" in [m["id"] for m in models], opts)
ai = next(p for p in opts if p["id"] == "standard-ai")
check("Standard (AI) is marked as using a model, and its plain-text rule is free",
      ai["uses_model"] and any("txt" in r["formats"] and not r["uses_model"] for r in ai["rules"]), ai["rules"])
check("t-preset is shown to admins only", f"t-{tag}" in [p["id"] for p in opts])
fm = next(m for m in models if m["id"] == f"fast-{tag}")
check("a model carries its price and the tokens per page for each model-reading processor",
      fm["input_price"] > 0 and [e["processor_id"] for e in fm["estimates"]] == ["transcribe-page.llm"]
      and "input_cost" not in fm, fm)
member = login(member_name, member_password, timeout=60)
opts = member.get("/presets").json()["items"]
check("everyone sees Standard (AI) now",
      "standard-ai" in [p["id"] for p in opts] and member.get("/models").json()["items"], [p["id"] for p in opts])
check("…but not a preset for admins", f"t-{tag}" not in [p["id"] for p in opts])
r = member.post("/batch/process", json={"document_ids": [], "folder_ids": [], "preset_id": f"t-{tag}"})
check("…nor can they process with it", r.status_code == 422, r.text)
mc = member.get("/me/credits").json()
check("…with their balance", mc["balance"] == mc["available"], mc)

p3 = upload("three.pdf", pdf(3))
dx = upload("memo.docx", docx(f"memo marker{tag}"))
ms = {m["id"]: m for m in measure([p3, dx])}
check("a pdf is measured right away", (ms[p3]["status"], ms[p3]["page_count"]) == ("done", 3), ms[p3])
check("a docx is measured from its pdf rendition", (ms[dx]["status"], ms[dx]["page_count"]) == ("done", 1), ms[dx])

r = batch("process", [p3], preset_id=AI)
check("a model-reading preset needs a model for a pdf", r.status_code == 422 and r.json()["code"] == "unknown_model", r.text)

# A free row of the same preset: processed right away, without model, measuring or credits
tx = upload("tx.txt", f"texty marker{tag}".encode())
r = batch("process", [tx], preset_id=AI)
x = wait(tx)
check("a plain-text file in a model-reading preset needs no model and no credits",
      r.status_code == 200 and x["processing"]["status"] == "done"
      and x["processing"]["processor"]["id"] == "read-text.plain"
      and psql(f"SELECT count(*) FROM processor_jobs WHERE document_id = '{tx}' AND billed_to IS NULL") == "1", (r.text, x["processing"]))
jt = c.get(f"/documents/{tx}/jobs").json()["items"][0]
check("…and it is free in the job history", jt["estimate"] is None and jt["cost"] is None, jt)
check("…without any conversion", [j["kind"] for j in c.get(f"/documents/{tx}/jobs").json()["items"]] == ["process"])

def estimates(model_id: str) -> dict:
    return {e["processor"]["id"]: e for e in c.get(f"/admin/models/{model_id}/token-estimates").json()["items"]}


only = c.get(f"/admin/models/slow-{tag}/token-estimates").json()["items"]
check("token estimates for one model", only and all(e["model"]["id"] == f"slow-{tag}" for e in only), only)
check("…of a model that exists", c.get("/admin/models/nope/token-estimates").status_code == 404)
e = estimates(f"fast-{tag}").get("transcribe-page.llm")
check("a new model starts from the processor's default tokens per page",
      e and e["source"] == "default"
      and e["used"] == {"input_tokens_per_page": 3100, "output_tokens_per_page": 1200}, e)
r = c.put(f"/admin/models/slow-{tag}/token-estimates/transcribe-page.llm",
          json={"input_tokens_per_page": 1000, "output_tokens_per_page": 200})
e = r.json()
check("a manual value wins over the default",
      e["source"] == "manual" and e["used"]["input_tokens_per_page"] == 1000, e)
r = c.put(f"/admin/models/slow-{tag}/token-estimates/read-text.plain",
          json={"input_tokens_per_page": 1, "output_tokens_per_page": 1})
check("…but only for a processor that uses a model", r.status_code == 422, r.text)
fast_ai = f"/admin/models/fast-{tag}/token-estimates/transcribe-page.llm"
c.put(fast_ai, json={"input_tokens_per_page": 1, "output_tokens_per_page": 1}).raise_for_status()
r = c.delete(fast_ai)
check("…and removing it goes back to the default",
      r.status_code == 204 and estimates(f"fast-{tag}")["transcribe-page.llm"]["source"] == "default", r.text)

r = batch("process", [p3, dx], preset_id=AI, model_id=f"fast-{tag}")
check("no credits, no AI", r.status_code == 422 and r.json()["code"] in ("insufficient_credits", "negative_balance"), r.text)
admin_id = psql("SELECT id FROM users WHERE username = 'admin'")
r = c.post(f"/admin/users/{admin_id}/credits", json={"kind": "grant", "amount": 1, "note": f"scenario {tag}"})
check("admin grants credits with a reason — the ledger line comes back",
      r.status_code == 201 and r.json()["kind"] == "grant" and r.json()["delta_balance"] == 1
      and c.get(f"/admin/users/{admin_id}/credits").json()["balance"] >= 1, r.text)
r = c.post(f"/admin/users/{admin_id}/credits", json={"kind": "grant", "amount": 1, "note": " "})
check("…or without one", r.status_code == 201 and r.json()["note"] is None, r.text)
before = c.get("/me/credits").json()
r = batch("process", [p3, dx, tx], preset_id=AI, model_id=f"fast-{tag}")
check("approve with a model — the free row rides along", r.status_code == 200, r.text)
held = c.get("/me/credits").json()
fast = next(m for m in c.get("/models").json()["items"] if m["id"] == f"fast-{tag}")
want = round(3 * (3100 * fast["input_price"] + 1200 * fast["output_price"])) / 1e6 \
    + round(1 * (3100 * fast["input_price"] + 1200 * fast["output_price"])) / 1e6
check("approval holds the estimate (pages × tokens per page × price with margin)",
      abs((held["reserved"] - before["reserved"]) - want) < 2e-6, (held["reserved"], want))
x = wait(p3)
check("the model read each page", x["processing"]["status"] == "done"
      and x["processing"]["processor"]["id"] == "transcribe-page.llm" and x["chunk_count"] > 0, x["processing"])
check("…usage adds up per page (1000 in per page)", job_row(p3) == "done,1,fake,3000", job_row(p3))


def settled(d: str, secs: int = 30) -> dict:
    for _ in range(secs):
        j = c.get(f"/documents/{d}/jobs").json()["items"][0]
        if j.get("settled"):
            return j
        time.sleep(1)
    return j


j3 = settled(p3)
check("the settle loop charges what was used at the approved price",
      j3["settled"] and abs(j3["cost"] - (3000 * fast["input_price"] + 600 * fast["output_price"]) / 1e6) < 2e-6, j3)
check("…pages are kept per job as parts",
      psql(f"SELECT count(*) || ',' || min(p.page) FROM processor_job_parts p "
           f"JOIN processor_jobs j ON j.id = p.job_id WHERE j.document_id = '{p3}'") == "3,1")
e = estimates(f"fast-{tag}")["transcribe-page.llm"]
check("the parts feed the observed estimate (below the threshold it isn't used yet)",
      e["observed"] and e["observed"]["input_tokens_per_page"] == 1000 and e["source"] == "default", e)
wait(dx)
check("a docx goes through its pdf rendition to the model", job_row(dx).startswith("done,1,fake,"), job_row(dx))
last = (c.get("/presets").json()["last_used_id"], c.get("/models").json()["last_used_id"])
check("the model is remembered too", last == (AI, f"fast-{tag}"), last)

n = upload("n.pdf", pdf(1))
batch("process", [n], preset_id=AI, model_id=f"revoked-{tag}")
x = wait(n)
check("a key revoked after saving fails the job, saying so",
      x["processing"]["status"] == "failed" and "401" in x["processing"]["error"], x["processing"])
check("finished jobs don't keep the sealed key",
      psql(f"SELECT count(*) FROM processor_jobs WHERE document_id IN ('{n}', '{dx}') "
           "AND model_api_key IS NOT NULL") == "0")

# 429: the job waits and continues, without using up attempts
q = upload("q.pdf", pdf(2))
batch("process", [q], preset_id=AI, model_id=f"busy-{tag}")
x = wait(q, 90)
check("rate limits wait instead of failing", x["processing"]["status"] == "done" and job_row(q).split(",")[1] == "1",
      (x["processing"], job_row(q)))

# When a 5xx outlasts the SDK's retries the job tries again after a backoff. Meanwhile it is
# Queued and shows when it will retry and why
e5 = upload("e5.pdf", pdf(1))
batch("process", [e5], preset_id=AI, model_id=f"broken-{tag}")
p = {}
for _ in range(60):
    p = doc(e5)["processing"]
    if p["status"] not in ("queued", "running") or p["waiting_for"] == "retry":
        break
    time.sleep(1)
check("a job waiting to retry shows as queued with the time and the reason",
      (p["status"], p["waiting_for"]) == ("queued", "retry") and p["retry_at"]
      and "error 500" in (p["error"] or ""), p)
batch("cancel-processing", [e5])

# A concurrency limit of 1 for the model: with two documents started, one runs at a time
s1, s2 = upload("s1.pdf", pdf(2)), upload("s2.pdf", pdf(2))
batch("process", [s1, s2], preset_id=AI, model_id=f"slow-{tag}")
peak = 0
for _ in range(20):
    peak = max(peak, int(psql(f"SELECT count(*) FROM processor_jobs WHERE model_id = 'slow-{tag}' AND status = 'running'")))
    time.sleep(0.5)
check("a model with 1 at once runs one job at a time", peak == 1, peak)
wait(s1)
wait(s2)

# Cancel: noticed at the next page; usage covers only the pages that were paid for
k5 = upload("k5.pdf", pdf(5))
batch("process", [k5], preset_id=AI, model_id=f"slow-{tag}")
for _ in range(30):
    if psql(f"SELECT count(*) FROM processor_job_parts p JOIN processor_jobs j ON j.id = p.job_id "
            f"WHERE j.document_id = '{k5}'") != "0":
        break
    time.sleep(0.5)
batch("cancel-processing", [k5])
time.sleep(5)
st, _, _, used = job_row(k5).split(",")
check("cancel stops between pages and keeps what was spent",
      st == "cancelled" and 1000 <= int(used) < 5000, job_row(k5))
check("…and the runner let go of it",
      psql(f"SELECT count(*) FROM processor_jobs WHERE document_id = '{k5}' AND claimed_by IS NOT NULL") == "0")
jk = settled(k5)
check("cancelled work is charged up to where it stopped", jk["settled"] and 0 < jk["cost"] < jk["estimate"], jk)
jn = settled(n)
check("failed work isn't charged", jn["settled"] and jn["cost"] == 0, jn)
for d in (dx, q, s1, s2):
    settled(d)
acct = c.get("/me/credits").json()
check("everything settled leaves nothing held", acct["reserved"] == before["reserved"], acct)
check("the ledger has a line for each step",
      {e["kind"] for e in acct["entries"]} >= {"grant", "reserve", "settle"}, [e["kind"] for e in acct["entries"][:8]])

# As an API key would: upload with a preset. For a row that uses a model, an estimate above
# max_credits leaves the file Not processed, with the reason
r = c.post("/documents", data={"folder_id": folder, "preset_id": AI},
           files={"file": ("k.pdf", pdf(1), "application/pdf")})
check("a model-read file on upload needs model and max_credits", r.status_code == 422, r.text)
r = c.post("/documents", data={"folder_id": folder, "preset_id": AI},
           files={"file": ("free.txt", f"free marker{tag}".encode(), "text/plain")})
if r.status_code == 201:
    made_docs.append(r.json()["id"])
check("…but a free row in the same preset needs neither",
      r.status_code == 201 and wait(r.json()["id"])["processing"]["status"] == "done", r.text)


def upload_paid(name: str, body: bytes, limit: float) -> str:
    r = c.post("/documents", data={"folder_id": folder, "preset_id": AI, "model_id": f"fast-{tag}",
                                   "max_credits": str(limit)}, files={"file": (name, body, "application/octet-stream")})
    r.raise_for_status()
    made_docs.append(r.json()["id"])
    return made_docs[-1]


lo = upload_paid("over.pdf", pdf(4), 0.0001)
x = doc(lo)
check("over max_credits stays Not processed with the reason",
      x["processing"]["status"] == "none" and x["deferred_approval"]["status"] == "rejected"
      and "over max_credits" in x["deferred_approval"]["reason"], (x["processing"], x["deferred_approval"]))
ok = upload_paid("fits.pdf", pdf(2), 1)
x = wait(ok)
check("within max_credits is approved and processed", x["processing"]["status"] == "done" and x["deferred_approval"] is None,
      (x["processing"], x.get("deferred_approval")))
od = upload_paid("later.docx", docx(f"later marker{tag}"), 1)
check("an office file waits for its page count", doc(od)["deferred_approval"]["status"] == "measuring", doc(od).get("deferred_approval"))
x = wait(od, 90)
check("…then the loop approves it", x["processing"]["status"] == "done" and x["deferred_approval"] is None, x["processing"])
settled(ok)
settled(od)

print(f"\n{fails} failure(s)")
sys.exit(fails)
