"""Admin scenarios — install settings, editing people, password reset, handing over a leaver's documents,
browsing every folder and file, request limits, finding people and notices. Run against the local dev stack.

Settings are shared with whoever else uses the stack: the run reads them first and puts them back on
exit. People it makes (sign-up → approve, scenario_kit — no demo account needed) are deleted on exit
with their folders; pass --keep to leave them.
Exit code = number of failures.

    uv run --package sergo-api python -I apps/api/scripts/admin_scenarios.py [--keep]
"""

import atexit
import os
import random
import re
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
from scenario_kit import API, People, login, psql  # noqa: E402
from scenario_kit import admin as admin_client  # noqa: E402

ROOT = Path(__file__).parents[3]
tag = uuid.uuid4().hex[:5]
fails = 0
made_folders: list[str] = []
made_notices: list[str] = []


def check(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


admin = admin_client()
people = People(admin, tag)
before = admin.get("/admin/settings").json()


@atexit.register
def cleanup():
    # Test notices show to everyone else on the stack too, so they are removed first.
    for nid in made_notices:
        admin.delete(f"/admin/notices/{nid}")
    # Settings go back to what they were: a changed field to its value, the others to the
    # environment variable.
    restore = {k: (before["values"][k] if k in before["changed"] else None) for k in before["values"]}
    r = admin.patch("/admin/settings", json=restore)
    print("settings restored" if r.status_code == 200 else f"settings restore failed: {r.text}")
    if "--keep" in sys.argv:
        return
    args = [x for f in made_folders for x in ("--folder", f)]
    if args:
        cmd = ["docker", "compose", "exec", "-T", "api", "python", "-m", "sergo.housekeeping", "purge"]
        r = subprocess.run(cmd + args, cwd=ROOT, capture_output=True, text=True, check=False)
        print(r.stdout.strip() or f"purge failed: {r.stderr.strip()[-300:]}")
    people.cleanup()


def new_person(name):
    """Signs a person up and approves them. Returns (id, username). The password is first-pass-1."""
    uid, username, _ = people.make(f"ui-{name}", "first-pass-1")
    return uid, username


print(f"run {tag}")
# Two people who are not admins: one who takes documents over, and one ordinary person
_, MIA, mia_password = people.make("mia")
_, NOAH, noah_password = people.make("noah")

# ── A1 installation settings: only the fields sent, bad values refused, null = environment ──
r = admin.patch("/admin/settings", json={"signup": "approval", "session_hours": 6})
check("A1 settings change", r.status_code == 200 and r.json()["values"]["session_hours"] == 6
      and "session_hours" in r.json()["changed"], r.text)
check("A1 the sign-in page sees the sign-up mode", httpx.get(f"{API}/settings").json()["signup"] == "approval")
r = admin.patch("/admin/settings", json={"session_hours": 0})
check("A1 out-of-range value refused", r.status_code == 422 and "invalid_setting" in r.text, r.text)
r = admin.patch("/admin/settings", json={"nope": 1})
check("A1 unknown setting refused", r.status_code == 422, r.text)
r = admin.patch("/admin/settings", json={"session_hours": None})
check("A1 null goes back to the environment value",
      r.status_code == 200 and "session_hours" not in r.json()["changed"]
      and r.json()["values"]["session_hours"] == r.json()["defaults"]["session_hours"], r.text)
member = login(NOAH, noah_password)
check("A1 a member can't read settings", member.get("/admin/settings").status_code == 404)

# ── A2 editing a person, password ────────────────────────────────────────
uid, username = new_person("edit")
r = admin.patch(f"/admin/users/{uid}", json={"name": f"Edit Person {tag}", "title": "Testing"})
check("A2 rename and title", r.status_code == 200 and r.json()["name"] == f"Edit Person {tag}"
      and r.json()["title"] == "Testing", r.text)
roots = admin.get("/admin/browse").json()["folders"]
check("A2 their documents follow the new name",
      any(f["name"] == f"Edit Person {tag}'s documents" for f in roots), [f["name"] for f in roots][:5])
person = login(username, "first-pass-1")
r = admin.post(f"/admin/users/{uid}/password", json={"new_password": "short"})
check("A2 weak password refused", r.status_code == 422 and "weak_password" in r.text, r.text)
r = admin.post(f"/admin/users/{uid}/password", json={"new_password": "second-pass-2"})
check("A2 password reset", r.status_code == 204, r.text)
check("A2 old sessions end", person.get("/me").status_code == 401)
check("A2 old password stops working", login(username, "first-pass-1") is None)
check("A2 new password works", login(username, "second-pass-2") is not None)

# ── A2b changing my own password, logout: only this session stays; logout ends its token ──
mine = login(username, "second-pass-2")
other = login(username, "second-pass-2")
r = mine.post("/me/password", json={"current_password": "wrong-pass-0", "new_password": "third-pass-3"})
check("A2b wrong current password is 422, not 401", r.status_code == 422 and "wrong_password" in r.text, r.text)
r = mine.post("/me/password", json={"current_password": "second-pass-2", "new_password": "short"})
check("A2b weak new password refused", r.status_code == 422 and "weak_password" in r.text, r.text)
r = mine.post("/me/password", json={"current_password": "second-pass-2", "new_password": "third-pass-3"})
check("A2b password changed", r.status_code == 204, r.text)
check("A2b this session stays", mine.get("/me").status_code == 200)
check("A2b other sessions end", other.get("/me").status_code == 401)
check("A2b new password works", login(username, "third-pass-3") is not None)
r = mine.post("/auth/logout")
check("A2b logout", r.status_code == 204, r.text)
check("A2b the token stops working after logout", mine.get("/me").status_code == 401)
check("A2b logging out again is fine", mine.post("/auth/logout").status_code == 204)

# ── A2c a password someone else set (marked like the bootstrap admin's): until a new one is
#    set, only /me and the password change work ──
fid, fname = new_person("first")
psql(f"UPDATE users SET password_change_required = true WHERE id = '{fid}'")
r = httpx.post(f"{API}/auth/login", json={"username": fname, "password": "first-pass-1"})
check("A2c sign-in says a new password is needed",
      r.status_code == 200 and r.json()["user"]["password_change_required"], r.text)
first = login(fname, "first-pass-1")
r = first.get("/folders")
check("A2c anything else is 403 until then",
      r.status_code == 403 and r.json()["code"] == "password_change_required", r.text)
check("A2c /me still answers", first.get("/me").json()["user"]["password_change_required"])
r = first.post("/me/password", json={"current_password": "first-pass-1", "new_password": "first-pass-1"})
check("A2c the same password again is refused", r.status_code == 422 and "same_password" in r.text, r.text)
r = first.post("/me/password", json={"current_password": "first-pass-1", "new_password": "own-pass-22"})
check("A2c a new password clears it", r.status_code == 204 and first.get("/folders").status_code == 200
      and not first.get("/me").json()["user"]["password_change_required"], r.text)
check("A2c the demo accounts surface is gone", httpx.get(f"{API}/auth/demo-accounts").status_code == 404)

# ── A2d setting a password on the server (python -m sergo.users): for when nobody can fix it
#    in the console, as when the only admin forgot theirs ──
sid, sname = new_person("server")
earlier = login(sname, "first-pass-1")
users_cli = ["docker", "compose", "exec", "-T", "api", "python", "-m", "sergo.users", "set-password"]
r = subprocess.run(users_cli + [sname.upper(), "--random"], cwd=ROOT, capture_output=True, text=True, check=False)
made = re.search(r"password: (\S+)", r.stdout)
check("A2d the server makes up a password", r.returncode == 0 and made is not None, r.stdout + r.stderr)
check("A2d their sessions end", earlier.get("/me").status_code == 401)
r = httpx.post(f"{API}/auth/login", json={"username": sname, "password": made[1] if made else ""})
check("A2d a made-up password signs in and asks for their own",
      r.status_code == 200 and r.json()["user"]["password_change_required"], r.text)
# Without a terminal getpass reads from stdin: twice, the second time to confirm
r = subprocess.run(users_cli + [sname], cwd=ROOT, input="typed-pass-1\ntyped-pass-1\n",
                   capture_output=True, text=True, check=False)
r2 = httpx.post(f"{API}/auth/login", json={"username": sname, "password": "typed-pass-1"})
check("A2d a typed password works without asking again", r.returncode == 0 and r2.status_code == 200
      and not r2.json()["user"]["password_change_required"], r.stdout + r.stderr + r2.text)
r = subprocess.run(users_cli + [f"nobody-{tag}", "--random"], cwd=ROOT, capture_output=True, text=True,
                   check=False)
check("A2d an unknown name fails", r.returncode == 1 and "no account" in r.stderr, r.stdout + r.stderr)
actions = [e["action"] for e in admin.get("/admin/audit", params={"q": sname}).json()["items"]]
check("A2d the audit log says so", "password set on the server" in actions, actions)

# ── A3 handing over the documents of a person who left ───────────────────
lid, lname = new_person("leaver")
leaver = login(lname, "first-pass-1")
lroot = next(f for f in leaver.get("/folders").json()["items"] if f.get("own_root"))["id"]
made_folders.append(lroot)
sub = leaver.post("/folders", json={"name": "contracts", "parent_id": lroot}).json()["id"]
leaver.post("/documents", data={"folder_id": lroot}, files={"file": ("note.txt", b"hello", "text/plain")}).raise_for_status()
leaver.post("/documents", data={"folder_id": sub}, files={"file": ("deal.txt", b"terms", "text/plain")}).raise_for_status()
r = admin.post(f"/admin/users/{lid}/hand-over", json={"to": MIA})
check("A3 an active person's documents aren't handed over", r.status_code == 422 and "still_active" in r.text, r.text)
admin.post(f"/admin/users/{lid}/deactivate").raise_for_status()
counts = admin.get(f"/admin/users/{lid}").json()
check("A3 what would move", counts["folder_count"] == 1 and counts["document_count"] == 2, counts)
r = admin.post(f"/admin/users/{lid}/hand-over", json={"to": MIA})
check("A3 handed over", r.status_code == 200 and r.json()["folder_count"] == 1
      and r.json()["document_count"] == 2, r.text)
moved = r.json()["folder"]
made_folders.append(moved["id"])
mia = login(MIA, mia_password)
here = mia.get("/documents", params={"folder_id": moved["id"]}).json()["items"]
check("A3 the new owner sees them", [d["name"] for d in here] == ["note.txt"], here)
check("A3 and owns them", mia.get(f"/folders/{sub}").status_code == 200)
check("A3 their documents are empty now", admin.get(f"/admin/users/{lid}").json()["document_count"] == 0)
r = admin.post(f"/admin/users/{lid}/hand-over", json={"to": MIA})
check("A3 nothing left to hand over", r.status_code == 422 and "nothing_to_hand_over" in r.text, r.text)

# ── A4 browsing all folders and files: metadata only ───────────────────────
b = admin.get("/admin/browse", params={"folder_id": moved["id"]}).json()
check("A4 browse a folder", b["folder"]["id"] == moved["id"] and len(b["crumbs"]) == 2
      and [f["id"] for f in b["folders"]] == [sub] and [d["name"] for d in b["documents"]] == ["note.txt"], b)
check("A4 the owner is the new owner", b["folder"]["owner"]["username"] == MIA, b["folder"])
check("A4 no document text in the listing",
      all("preview" not in k and k != "text" for d in b["documents"] for k in d), b["documents"])
doc = admin.get(f"/admin/documents/{b['documents'][0]['id']}").json()
check("A4 document details with managers", doc["managers"][0]["username"] == MIA
      and not any("preview" in k for k in doc), doc)
check("A4 a member can't browse", member.get("/admin/browse").status_code == 404)

# ── A5 feedback: the same one sent again stays one row; a person reads their own back ──
note = here[0]["id"]
body = {"query": f"hello {tag}", "document_id": note, "excerpt": "hello", "page": 1, "verdict": "up"}
first = mia.post("/feedback", json=body)
again = mia.post("/feedback", json=body)
check("A5 the same feedback twice is one row", first.status_code == 201 and again.json()["id"] == first.json()["id"],
      (first.text, again.text))
mine = mia.get("/me/feedback", params={"query": f"hello {tag}"}).json()["items"]
check("A5 my feedback for a query", [f["id"] for f in mine] == [first.json()["id"]], mine)
check("A5 my feedback for a document", any(f["id"] == first.json()["id"]
      for f in mia.get("/me/feedback", params={"document_id": note}).json()["items"]))
check("A5 someone else doesn't see it", member.get("/me/feedback", params={"query": f"hello {tag}"}).json()["items"] == [])
check("A5 asking for everything is refused", mia.get("/me/feedback").status_code == 422)
other = mia.post("/feedback", json={**body, "verdict": "down"})
check("A5 a different verdict is its own row", other.json()["id"] != first.json()["id"])
for f in (first, other):
    mia.delete(f"/feedback/{f.json()['id']}")
check("A5 undo removes it", mia.get("/me/feedback", params={"query": f"hello {tag}"}).json()["items"] == [])

# ── A7 upload limits: per file, and per person in total (trash included). Over the limit is
#    413 and nothing stays in storage ──
KB, MB = 1024, 1024 * 1024
admin.patch("/admin/settings", json={"max_file_mb": 1, "user_storage_mb": 2}).raise_for_status()
_, qname, qpass = people.make("quota")
q = login(qname, qpass)
qroot = next(f for f in q.get("/folders").json()["items"] if f.get("own_root"))["id"]
made_folders.append(qroot)


def put(c, size, name):
    return c.post("/documents", data={"folder_id": qroot}, files={"file": (name, b"x" * size, "text/plain")})


# Number of documents that have an original, whether storage is a volume or a bucket
# (sergo_processor.storage)
COUNT_ORIGINALS = """
from sergo.core.storage import store
s = store()
if hasattr(s, "bucket"):
    pages = s.client.get_paginator("list_objects_v2").paginate(
        Bucket=s.bucket, Prefix="originals/", Delimiter="/")
    print(sum(len(p.get("CommonPrefixes", [])) for p in pages))
else:
    d = s.root / "originals"
    print(sum(1 for _ in d.iterdir()) if d.is_dir() else 0)
"""


def originals():
    cmd = ["docker", "compose", "exec", "-T", "api", "python", "-c", COUNT_ORIGINALS]
    return int(subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=True).stdout)


check("A7 the console can read the file limit", httpx.get(f"{API}/settings").json()["max_file_mb"] == 1)
on_disk = originals()
r = put(q, MB + 10, "just-over.txt")
check("A7 a file over the limit is 413 file_too_large",
      r.status_code == 413 and r.json()["code"] == "file_too_large", r.text)
r = put(q, 3 * MB, "far-over.txt")
check("A7 far over is refused before the body is read",
      r.status_code == 413 and r.json()["code"] == "file_too_large", r.text)
a, b = put(q, 900 * KB, "a.txt"), put(q, 900 * KB, "b.txt")
check("A7 files under the limits go in", a.status_code == b.status_code == 201, (a.text, b.text))
r = put(q, 400 * KB, "c.txt")
check("A7 past the total is 413 storage_full", r.status_code == 413 and r.json()["code"] == "storage_full", r.text)
check("A7 nothing refused is left in storage", originals() == on_disk + 2)
use = q.get("/me/storage").json()
check("A7 /me/storage", use == {"used_bytes": 1800 * KB, "limit_bytes": 2 * MB, "max_file_bytes": MB}, use)
q.delete(f"/documents/{a.json()['id']}")
check("A7 the trash still counts", put(q, 400 * KB, "c.txt").json().get("code") == "storage_full")
check("A7 someone else can't delete it forever", mia.delete(f"/trash/{a.json()['id']}").status_code == 404)
r = q.delete(f"/trash/{a.json()['id']}")
check("A7 delete forever frees the room", r.status_code == 204 and put(q, 400 * KB, "c.txt").status_code == 201,
      r.text)
check("A7 delete forever leaves the trash", all(t["id"] != a.json()["id"] for t in q.get("/trash").json()["items"]))
key = q.post("/personal-keys", json={"access": "read_write"}).json()
by_key = httpx.Client(base_url=API, headers={"Authorization": f"Bearer {key['value']}"})
r = put(by_key, 900 * KB, "by-key.txt")
check("A7 a write key takes the same path", r.status_code == 413 and r.json()["code"] == "storage_full", r.text)
check("A7 admins have no total", admin.get("/me/storage").json()["limit_bytes"] is None)

# ── A8 rate limits: over the limit is 429 with Retry-After. The limits come from the same
#    .env as the stack (or the defaults) ──
def allowed(env, default):
    spec = (os.environ.get(env) or default).strip().lower()
    return None if spec in ("0", "off") else int(spec.split("/")[0])


def somewhere():
    """Returns headers of a fake client, a different one each time.

    The api trusts the compose network as its proxy, so it accepts X-Forwarded-For.
    """
    return {"X-Forwarded-For": f"198.19.{random.randrange(256)}.{random.randrange(1, 255)}"}


def until_refused(call, n):
    """Calls until a 429. Returns (that response, how many calls succeeded before it).

    The bucket refills while this runs, so the 429 does not come exactly after the nth call.
    """
    for ok in range(2 * n):
        r = call()
        if r.status_code == 429:
            return r, ok
    return r, 2 * n


def refused(r):
    return r.status_code == 429 and r.json()["code"] == "rate_limited" and int(r.headers["Retry-After"]) >= 1


if n := allowed("SERGO_RATE_LOGIN", "10/15m"):
    _, rname, rpass = people.make("rate", "rate-pass-1")
    here, there = somewhere(), somewhere()
    bad = [httpx.post(f"{API}/auth/login", json={"username": rname, "password": "nope-nope"}, headers=here)
           for _ in range(n)]
    r = httpx.post(f"{API}/auth/login", json={"username": rname, "password": "rate-pass-1"}, headers=here)
    check("A8 after the failed sign-ins run out, even the right password waits",
          all(x.status_code == 401 for x in bad) and refused(r), r.text)
    r = httpx.post(f"{API}/auth/login", json={"username": rname, "password": "rate-pass-1"}, headers=there)
    check("A8 the same account from elsewhere still signs in", r.status_code == 200, r.text)
    # Sent all at once, still only as many attempts as the limit allows get to fail: an
    # attempt is counted before the wait on the DB and argon2.
    burst_from = somewhere()
    with ThreadPoolExecutor(3 * n) as pool:
        burst = list(pool.map(lambda _: httpx.post(f"{API}/auth/login", headers=burst_from, timeout=60,
                                                   json={"username": rname, "password": "nope-nope"}), range(3 * n)))
    got = [x.status_code for x in burst]
    check("A8 failed sign-ins sent at once still stop at the limit", got.count(401) <= n and 429 in got,
          sorted(got))
    ok_from = somewhere()
    ok = [httpx.post(f"{API}/auth/login", json={"username": rname, "password": "rate-pass-1"},
                     headers=ok_from).status_code for _ in range(n + 2)]
    check("A8 the right password doesn't use up the failures", set(ok) == {200}, ok)
if n := allowed("SERGO_RATE_SIGNUP", "20/1h"):
    here = somewhere()
    tries = [httpx.post(f"{API}/auth/signup", json={"username": "x", "password": "short"}, headers=here)
             for _ in range(n + 1)]
    check("A8 sign-ups from one place are counted, refused ones too",
          all(x.status_code == 422 for x in tries[:n]) and refused(tries[n]), tries[n].text)
if n := allowed("SERGO_RATE_KEY_IP", "300/1m"):
    key = mia.post("/personal-keys", json={"access": "read"}).json()
    auth = {"Authorization": f"Bearer {key['value']}"}
    here, there = {**auth, **somewhere()}, {**auth, **somewhere()}
    r, ok = until_refused(lambda: httpx.get(f"{API}/me", headers=here), n)
    check("A8 a key gets its share from one place, then 429", ok >= n and refused(r), (ok, r.text))
    # The bucket refills even while it is used up (300/1m is 5 a second), so call a few times
    # until one is refused.
    r, _ = until_refused(lambda: httpx.post(f"{API.removesuffix('/v1')}/mcp", json={}, headers=here), 10)
    check("A8 MCP answers 429 with Retry-After too", refused(r), r.text)
    if not allowed("SERGO_RATE_KEY", "0"):
        check("A8 the same key from elsewhere still works", httpx.get(f"{API}/me", headers=there).status_code == 200)
    mia.delete(f"/personal-keys/{key['id']}")
if n := allowed("SERGO_RATE_SEARCH", "300/1m"):
    _, sname, spass = people.make("rate-search")
    searcher = login(sname, spass)
    r, ok = until_refused(lambda: searcher.post("/search", json={"query": "x"}), n)
    check("A8 a person's searches, then 429", ok >= n and refused(r), (ok, r.text))
    check("A8 admins aren't held to it", all(admin.post("/search", json={"query": "x"}).status_code != 429
                                              for _ in range(n + 1)))
if n := allowed("SERGO_RATE_PEOPLE", "300/1m"):
    _, fname, fpass = people.make("rate-people")
    finder = login(fname, fpass)
    r, ok = until_refused(lambda: finder.get("/people", params={"q": "x"}), n)
    check("A8 a person's people searches, then 429", ok >= n and refused(r), (ok, r.text))
    check("A8 the empty lookup the console makes first isn't counted", finder.get("/people").status_code == 200)
    check("A8 admins search people without a limit",
          all(admin.get("/people", params={"q": "x"}).status_code != 429 for _ in range(n + 1)))

# ── A9 people search: directory matches part of a name or username, exact only a whole
#    username. Admins always search by part ──
def found(c, q):
    """Returns (whether the search was exact, the usernames found)."""
    body = c.get("/people", params={"q": q}).json()
    return body["exact"], [p["username"] for p in body["items"]]


fid, FIND, _ = people.make("find")
admin.patch(f"/admin/users/{fid}", json={"name": f"Find Me {tag}"}).raise_for_status()
admin.patch("/admin/settings", json={"people_search": "directory"}).raise_for_status()
check("A9 directory finds part of a username", found(mia, FIND[:-1]) == (False, [FIND]))
check("A9 directory finds by name", found(mia, f"find me {tag}") == (False, [FIND]))
r = admin.patch("/admin/settings", json={"people_search": "everyone"})
check("A9 an unknown mode is refused", r.status_code == 422, r.text)
admin.patch("/admin/settings", json={"people_search": "exact"}).raise_for_status()
check("A9 exact finds no one from part of a username", found(mia, FIND[:-1]) == (True, []))
check("A9 exact doesn't search names", found(mia, f"Find Me {tag}") == (True, []))
check("A9 exact finds the whole username, in any case", found(mia, f" {FIND.upper()} ") == (True, [FIND]))
check("A9 the console learns the mode before anyone types",
      mia.get("/people").json() == {"items": [], "exact": True})
check("A9 admins still search by part", found(admin, FIND[:-1]) == (False, [FIND]))

# ── A10 notices: only those that fit the audience and the period show; the storage and
#    balance alerts are worked out from the state at that moment ──
def notice(**body):
    r = admin.post("/admin/notices", json={"title": f"scenario {tag} {body.pop('t')}", **body})
    if r.status_code == 201:
        made_notices.append(r.json()["id"])
    return r


def mine(c):
    return {n["id"]: n for n in c.get("/me/notices").json()["items"]}


r = notice(t="everyone", body="first\n\n- one\n- two", link_url="/search")
n_all = r.json()
check("A10 a notice with defaults", r.status_code == 201 and n_all["placement"] == "both"
      and n_all["audience"] == "all" and n_all["kind"] == "info" and n_all["ends_at"] is None, r.text)
check("A10 a link gets default text", n_all.get("link_label") == "Learn more")
got = mine(member).get(n_all["id"])
check("A10 a member sees it, by whom, and can dismiss it",
      got is not None and got["dismissible"] and got["created_by"]["username"] == "admin", got)
n_admins = notice(t="admins", audience="admins", kind="warning").json()
check("A10 admins-only stays with admins",
      n_admins["id"] not in mine(member) and n_admins["id"] in mine(admin))
soon = notice(t="later", starts_at="2099-01-01T00:00:00Z").json()
check("A10 a scheduled one isn't shown yet", soon["id"] not in mine(member))
r = admin.patch(f"/admin/notices/{n_all['id']}", json={"ends_at": "2000-01-01T00:00:00Z"})
check("A10 an end before the start is refused", r.status_code == 422 and r.json()["code"] == "invalid_notice", r.text)
r = admin.patch(f"/admin/notices/{n_all['id']}", json={"title": f"scenario {tag} renamed", "link_url": None})
check("A10 a change keeps the rest", r.status_code == 200 and r.json()["title"].endswith("renamed")
      and r.json()["link_url"] is None and r.json()["link_label"] is None and r.json()["body"] == n_all["body"], r.text)
admin.patch(f"/admin/notices/{n_all['id']}", json={"ends_at": "2026-01-01T00:00:00Z",
                                                    "starts_at": "2025-01-01T00:00:00Z"}).raise_for_status()
check("A10 an ended one goes away", n_all["id"] not in mine(member))
for bad, code in (({"title": "  "}, "invalid_notice"), ({"title": "x", "link_url": "javascript:alert(1)"}, "invalid_notice"),
                  ({"title": "x", "link_url": "//evil.example"}, "invalid_notice"),
                  ({"title": "x", "placement": "nowhere"}, "invalid_request")):
    r = admin.post("/admin/notices", json=bad)
    check(f"A10 refused: {bad}", r.status_code == 422 and r.json()["code"] == code, r.text)
check("A10 a member can't write one", member.post("/admin/notices", json={"title": "x"}).status_code == 404)
listed = [n["id"] for n in admin.get("/admin/notices").json()["items"]]
check("A10 the admin list has ended and scheduled ones", {n_all["id"], soon["id"]} <= set(listed))
r = admin.delete(f"/admin/notices/{soon['id']}")
check("A10 delete", r.status_code == 204 and admin.delete(f"/admin/notices/{soon['id']}").status_code == 404)
acts = [e["action"] for e in admin.get("/admin/audit", params={"q": f"scenario {tag}"}).json()["items"]]
check("A10 written to the audit log",
      {"notice created", "notice changed", "notice deleted"} <= set(acts), acts)

admin.patch("/admin/settings", json={"max_file_mb": 1, "user_storage_mb": 1}).raise_for_status()
nid_, nname, npass = people.make("notices")
nc = login(nname, npass)
nroot = next(f for f in nc.get("/folders").json()["items"] if f.get("own_root"))["id"]
made_folders.append(nroot)


def up(size, name):
    return nc.post("/documents", data={"folder_id": nroot}, files={"file": (name, b"x" * size, "text/plain")})


check("A10 nothing from Sergo at first", not any(k.startswith("storage") for k in mine(nc)))
up(950 * KB, "most.txt").raise_for_status()
got = mine(nc).get("storage-90")
check("A10 past 90% storage warns, and it can be closed",
      got is not None and got["dismissible"] and got["placement"] == "banner" and "92%" in got["title"], got)
up(74 * KB, "rest.txt").raise_for_status()
got = mine(nc)
check("A10 full storage can't be closed, and comes first",
      "storage-full" in got and "storage-90" not in got and not got["storage-full"]["dismissible"]
      and next(iter(got)) == "storage-full", list(got))
admin.post(f"/admin/users/{nid_}/credits", json={"kind": "revoke", "amount": 1}).raise_for_status()
got = mine(nc).get("credits-negative")
check("A10 a negative balance warns, and it can be closed", got is not None and got["dismissible"], got)
admin.post(f"/admin/users/{nid_}/credits", json={"kind": "grant", "amount": 1}).raise_for_status()
check("A10 the warning goes once the balance is back", "credits-negative" not in mine(nc))
nkey = nc.post("/personal-keys", json={"access": "read"}).json()
r = httpx.get(f"{API}/me/notices", headers={"Authorization": f"Bearer {nkey['value']}"})
check("A10 keys don't get notices", r.status_code == 404, r.text)

# A6: the lists the admin screens call when they open. If one fails, its whole screen shows
# an error (Presets calls processors too)
for path in ("/admin/agent-keys", "/admin/indexes", "/admin/models", "/admin/model-providers",
             "/admin/presets", "/admin/processors", "/admin/settings", "/admin/embedding-models",
             "/admin/rerankers",
             "/admin/personal-keys", "/admin/users", "/admin/orphans", "/admin/audit", "/admin/notices"):
    r = admin.get(path)
    check(f"A6 {path} loads", r.status_code == 200, r.text[:300])
check("A6 a member can't read the processor queue", member.get("/admin/processors").status_code == 404)

print(f"\n{fails} failure(s)")
sys.exit(fails)
