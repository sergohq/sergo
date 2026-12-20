"""Sharing scenarios across three people — run against the local dev stack.

Each run makes fresh people (sign-up → approve, scenario_kit), folders and files under unique
names, so runs don't collide and no demo account is needed. On exit it purges what it made
(skipping the trash) through the api container, then deletes the people; pass --keep to leave
everything for a look (it prints how to sign in as them).
Prints PASS/FAIL per check; exit code = failures.

    uv run --package sergo-api python -I apps/api/scripts/share_scenarios.py [--keep]
"""

import atexit
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
from scenario_kit import API, ROOT, People, login, psql  # noqa: E402
from scenario_kit import admin as admin_client  # noqa: E402

fails = 0
tag = uuid.uuid4().hex[:5]
made_folders: list[str] = []
made_docs: list[str] = []


@atexit.register
def cleanup():
    """Deletes what the run made.

    The originals sit in the api container's storage, so this runs a command inside it instead
    of calling the API. Everything is deleted by id, so it does not matter where it was moved
    or who owns it now.
    """
    if "people" not in globals():
        return
    if "--keep" in sys.argv:
        print(f"kept {len(made_folders)} folder(s), {len(made_docs)} document(s) and the people:")
        for u in (ava, noah, mia):
            print(f"  {u.username} / {u.password}")
        return
    if not (made_folders or made_docs):
        people.cleanup()
        return
    args = [a for f in made_folders for a in ("--folder", f)]
    args += [a for d in made_docs for a in ("--document", d)]
    cmd = ["docker", "compose", "exec", "-T", "api", "python", "-m", "sergo.housekeeping", "purge"]
    r = subprocess.run(
        cmd + args, cwd=ROOT, capture_output=True, text=True, check=False
    )
    print(r.stdout.strip() or f"cleanup failed: {r.stderr.strip()[-300:]}")
    people.cleanup()


def check(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


class U:
    def __init__(self, username, password, uid):
        self.username, self.password, self.id = username, password, uid
        self.c = login(username, password)
        assert self.c is not None, username
        self.root = next(f for f in self.folders() if f.get("own_root"))["id"]

    def folders(self):
        return self.c.get("/folders").json()["items"]

    def folder_ids(self):
        return {f["id"] for f in self.folders()}

    def mkdir(self, name, parent=None):
        r = self.c.post("/folders", json={"name": name, "parent_id": parent})
        r.raise_for_status()
        made_folders.append(r.json()["id"])
        return made_folders[-1]

    def upload(self, name, folder, text="hello", preset=None, ctype="text/plain"):
        r = self.c.post(
            "/documents",
            # Uploaded without a preset a file stays Not processed: only files that have to
            # show up in search are processed with basic
            data={"folder_id": folder, **({"preset_id": preset} if preset else {})},
            files={"file": (name, text.encode(), ctype)},
        )
        r.raise_for_status()
        made_docs.append(r.json()["id"])
        return made_docs[-1]

    def batch(self, action, docs=(), folders=(), **kw):
        return self.c.post(
            f"/batch/{action}",
            json={"document_ids": list(docs), "folder_ids": list(folders), **kw},
        )

    def share(self, who, docs=(), folders=()):
        return self.batch("share", docs, folders, username=who)

    def unshare(self, who, docs=(), folders=()):
        return self.batch("unshare", docs, folders, username=who)

    def shared_docs(self):
        return {d["id"] for d in self.c.get("/documents", params={"shared_with_me": "true"}).json()["items"]}

    def can_see_doc(self, doc):
        return self.c.get(f"/documents/{doc}").status_code == 200

    def doc_managers(self, doc):
        return self.c.get(f"/documents/{doc}/managers").json()["items"]


def users_of(res, key):
    """Returns the people in a move response, as usernames only."""
    v = res.get(key)
    return [u["username"] for u in v] if isinstance(v, list) else (v or {}).get("username")


def via_of(m):
    return (m.get("inherited_from") or {}).get("id")


# Three people who are not admins, made for the run. Share targets and the principals in
# responses are usernames
people = People(admin_client(), tag)
ava, noah, mia = (U(n, p, i) for i, n, p in (people.make(x) for x in ("ava", "noah", "mia")))
AVA, NOAH, MIA = ava.username, noah.username, mia.username
admin = U("admin", os.environ.get("SERGO_E2E_ADMIN_PASSWORD", ""), "admin")
print(f"run {tag}")

# ── S1 sharing a folder: its subfolders and documents become visible ─────
F = ava.mkdir(f"S-Folder-{tag}", ava.root)
SUB = ava.mkdir(f"S-Sub-{tag}", F)
A = ava.upload(f"a-{tag}.txt", SUB, "inside the shared folder")
check("S1 noah can't see folder before share", F not in noah.folder_ids())
r = ava.share(NOAH, folders=[F])
check("S1 share folder ok", r.status_code == 200, r.text)
nf = noah.folder_ids()
check("S1 noah sees folder", F in nf)
check("S1 noah sees subfolder", SUB in nf)
check(
    "S1 noah sees doc inside subfolder",
    A in {d["id"] for d in noah.c.get(f"/documents?folder_id={SUB}").json()["items"]},
)
check("S1 noah can open doc", noah.can_see_doc(A))
check("S1 mia still can't", F not in mia.folder_ids() and not mia.can_see_doc(A))

# ── S2 sharing a file: only that file, under Shared with me ──────────────
B = ava.upload(f"b-{tag}.txt", ava.root, "a file shared on its own")
r = ava.share(MIA, docs=[B])
check("S2 share file ok", r.status_code == 200, r.text)
check("S2 mia sees file in shared list", B in mia.shared_docs())
check("S2 mia can open file", mia.can_see_doc(B))
check("S2 mia can't see ava's root", ava.root not in mia.folder_ids())
check("S2 mia can't list ava's root", mia.c.get(f"/documents?folder_id={ava.root}").status_code == 404)
check("S2 mia can't see sibling file", not mia.can_see_doc(A))
r = mia.batch("move", [B], target_folder_id=mia.root)
check(
    "S2 mia can't move shared file (403 file_only_share)",
    r.status_code == 403 and "file_only_share" in r.text,
    r.text,
)
r = mia.batch("trash", [B])
check("S2 mia can't trash shared file", r.status_code == 403 and "file_only_share" in r.text, r.text)
r = mia.share(NOAH, docs=[B])
check("S2 mia can share the file further", r.status_code == 200, r.text)
check("S2 noah now sees file", B in noah.shared_docs())
doc_b = ava.c.get(f"/documents/{B}").json()
check(
    "S2 shared_with on doc",
    {u["username"] for u in doc_b.get("shared_with", [])} == {MIA, NOAH},
    doc_b.get("shared_with"),
)

# ── S3 manager list: owner, then direct, then inherited from a folder (via) ──
ms = ava.doc_managers(B)
direct = [m["username"] for m in ms if not via_of(m)]
via = {m["username"]: via_of(m) for m in ms if via_of(m)}
check("S3 owner first", ms[0]["username"] == AVA and ms[0]["owner"], ms)
check("S3 then direct managers", direct == [MIA, NOAH], ms)
check("S3 ava listed as from her root", via.get(AVA) == ava.root, ms)
check("S3 recipient can read managers", mia.c.get(f"/documents/{B}/managers").status_code == 200)

# ── S4 unsharing ────────────────────────────────────────────────────────
r = ava.unshare(MIA, docs=[B])
check("S4 unshare file ok", r.status_code == 200, r.text)
check("S4 mia lost file", B not in mia.shared_docs() and not mia.can_see_doc(B))
r = ava.unshare(AVA, folders=[ava.root])
check(
    "S4 owner can't be removed from own root",
    r.status_code == 422 and "cannot_remove_owner" in r.text,
    r.text,
)
r = ava.unshare(NOAH, folders=[SUB])
check(
    "S4 inherited can't be removed here (not_direct)",
    r.status_code == 422 and "not_direct" in r.text,
    r.text,
)

# ── S5 a file shared directly stays shared when it is moved ──────────────
r = ava.batch("move", [B], target_folder_id=F, dry_run=True)
pv = r.json()
check(
    "S5 move preview: noah kept (direct) → not in gains",
    NOAH not in users_of(pv, "gains_access"),
    pv,
)
r = ava.batch("move", [B], target_folder_id=F)
check("S5 move ok", r.status_code == 200, r.text)
check(
    "S5 noah still direct manager after move",
    NOAH in {u["username"] for u in ava.c.get(f"/documents/{B}").json().get("shared_with", [])},
)
check("S5 noah still sees B", noah.can_see_doc(B))

# ── S6 a file taken out of a shared folder follows the new folder's access, and the
#    preview says so ──
pv = ava.batch("move", [A], target_folder_id=ava.root, dry_run=True).json()
check("S6 preview says noah loses access", NOAH in users_of(pv, "loses_access"), pv)
ava.batch("move", [A], target_folder_id=ava.root)
check("S6 noah lost A after move out", not noah.can_see_doc(A))

# ── S7 a moved folder keeps what was shared directly on it ───────────────
ava.share(MIA, folders=[SUB])
pv = ava.batch("move", folders=[SUB], target_folder_id=ava.root, dry_run=True).json()
check(
    "S7 preview: noah (inherited) loses, mia (direct) stays",
    NOAH in users_of(pv, "loses_access")
    and MIA not in users_of(pv, "loses_access"),
    pv,
)
ava.batch("move", folders=[SUB], target_folder_id=ava.root)
check("S7 mia still sees SUB", SUB in mia.folder_ids())
check("S7 noah no longer sees SUB", SUB not in noah.folder_ids())

# ── S8 the top level of Shared with me, as the recipient sees it ─────────
mia_folders = {f["id"]: f for f in mia.folders()}
check(
    "S8 SUB is a top-level share for mia (parent not visible)",
    SUB in mia_folders and mia_folders[SUB]["parent_id"] not in mia_folders,
)

# ── S9 the folder's owner sees a file the recipient uploads into a shared folder ──
C = mia.upload(f"c-by-mia-{tag}.txt", SUB, "uploaded by the recipient")
check(
    "S9 ava sees mia's upload in her folder",
    C in {d["id"] for d in ava.c.get(f"/documents?folder_id={SUB}").json()["items"]},
)

# ── S10 a recipient cannot move or delete the top of a shared folder, but can reorganize
#    inside it ──
G = ava.mkdir(f"S-Team-{tag}", ava.root)
G1 = ava.mkdir(f"G1-{tag}", G)
G2 = ava.mkdir(f"G2-{tag}", G)
G3 = ava.mkdir(f"G3-{tag}", ava.root)
ava.share(NOAH, folders=[G, G3])
# This stays inside the space of one owner (Ava), so it is shared_folder_top that applies and
# not owner_only_move
r = noah.batch("move", folders=[G], target_folder_id=G3)
check(
    "S10 noah can't move shared top folder",
    r.status_code == 422 and "shared_folder_top" in r.text,
    r.text,
)
r = noah.batch("trash", folders=[G])
check(
    "S10 noah can't trash shared top folder",
    r.status_code == 422 and "shared_folder_top" in r.text,
    r.text,
)
r = noah.batch("move", folders=[G2], target_folder_id=G1)
check("S10 noah can reorganize inside shared folder", r.status_code == 200, r.text)
check(
    "S10 ava sees the reorganized tree", {f["id"]: f for f in ava.folders()}[G2]["parent_id"] == G1
)

# ── S11 a shared file shows up in search ─────────────────────────────────
H = ava.upload(f"h-{tag}.txt", ava.root, f"zebra quartz {tag} searchable shared text", preset="basic")
ava.share(MIA, docs=[H])
found = False
for _ in range(30):
    hits = mia.c.post("/search", json={"query": f"zebra quartz {tag}"}).json()
    ids = {x["document"]["id"] for x in hits.get("results", [])}
    if H in ids:
        found = True
        break
    time.sleep(2)
check("S11 mia finds the shared file by search", found)
other = ava.upload(f"h2-{tag}.txt", ava.root, f"zebra quartz {tag} not shared", preset="basic")
time.sleep(4)
hits = mia.c.post("/search", json={"query": f"zebra quartz {tag}"}).json()
ids = {x["document"]["id"] for x in hits.get("results", [])}
check("S11 mia doesn't find the unshared sibling", other not in ids, ids)

# ── S11b the scope is filtered inside the index ──────────────────────────
def mia_finds(text_, top=10):
    hits = mia.c.post("/search", json={"query": text_, "limit": top}).json()
    return [x["document"]["id"] for x in hits.get("results", [])]


def eventually(cond, secs=40):
    for _ in range(secs):
        if cond():
            return True
        time.sleep(1)
    return False


# A shared file still comes up when higher-ranked files that were not shared fill the top.
# Filtering after the fetch would push it out even when several times `top` are fetched. The
# shared file has long filler after the same words, which ranks it last (shorter ranks higher)
crowd = f"crowd{tag} boost{tag} lift{tag}"
for i in range(8):
    ava.upload(f"crowd-{i}-{tag}.txt", ava.root, crowd, preset="basic")
filler = " ".join(f"filler{i}" for i in range(300))
C = ava.upload(f"crowd-shared-{tag}.txt", ava.root, f"{crowd} {filler}", preset="basic")
ava.share(MIA, docs=[C])
check("S11b a shared file isn't crowded out by higher-ranked ones mia can't read",
      eventually(lambda: mia_finds(crowd, top=1) == [C]), mia_finds(crowd, top=1))
# A move takes the chunks' folder along: visible once inside the shared folder, gone once out
MF = ava.mkdir(f"MF-{tag}", ava.root)
ava.share(MIA, folders=[MF])
moving = f"moving{tag}"
M = ava.upload(f"move-{tag}.txt", ava.root, f"{moving} file", preset="basic")
check("S11b not found while outside the shared folder", not eventually(
    lambda: M in mia_finds(moving), secs=12))
ava.batch("move", [M], target_folder_id=MF)
check("S11b found once moved into the shared folder", eventually(lambda: M in mia_finds(moving)))
ava.batch("move", [M], target_folder_id=ava.root)
check("S11b gone again once moved out", eventually(lambda: M not in mia_finds(moving)))

# ── S12 sharing documents and folders in one call ────────────────────────
K = ava.upload(f"k-{tag}.txt", ava.root, "multi")
KF = ava.mkdir(f"KF-{tag}", ava.root)
r = ava.share(NOAH, docs=[K], folders=[KF])
check("S12 share doc + folder at once", r.status_code == 200 and r.json().get("count") == 2, r.text)
check("S12 noah got both", K in noah.shared_docs() and KF in noah.folder_ids())

# ── S13 a recipient cannot remove the owner ─────────────────────────────
r = mia.unshare(AVA, docs=[H])
check("S13 recipient can't remove owner", r.status_code == 422 and "cannot_remove_owner" in r.text, r.text)

# ── S14 a shared folder in the trash is gone for the recipient too, and back after a
#    restore ──
ava.batch("trash", folders=[G])
check("S14 noah lost trashed shared folder", G not in noah.folder_ids())
ava.c.post(f"/trash/{G}/restore")
check("S14 noah sees it again after restore", G in noah.folder_ids())

# ── S15 a document shared both as a file and through a folder shows only in the folder;
#    when the folder share ends it is a file share again ──
PF = ava.mkdir(f"PF-{tag}", ava.root)
P1 = ava.upload(f"p1-{tag}.txt", PF, "doc in folder")
ava.share(MIA, docs=[P1])
check("S15 file-only share shows in mia's shared list", P1 in mia.shared_docs())
ava.share(MIA, folders=[PF])
check("S15 once the folder is shared too, the file isn't listed twice", P1 not in mia.shared_docs())
ava.unshare(MIA, folders=[PF])
check("S15 folder unshared → file share remains", P1 in mia.shared_docs() and mia.can_see_doc(P1))

# ── S16 a personal key sees shared files too; a key narrowed to folders does not ──
k = mia.c.post("/personal-keys", json={"access": "read"}).json()
kc = httpx.Client(base_url=API, headers={"Authorization": f"Bearer {k['value']}"}, timeout=30)
check("S16 mia's user key can open the shared file", kc.get(f"/documents/{P1}").status_code == 200)
# A key gets only people's names, because a username is usually an email address. A person
# (session) gets both
d = kc.get(f"/documents/{P1}").json()
listed = next((x for x in kc.get("/documents").json()["items"] if x["id"] == P1), {})
managers = kc.get(f"/documents/{P1}/managers").json()["items"]
people_seen = [d["uploaded_by"], *d["shared_with"], listed.get("uploaded_by", {}), *managers]
check("S16 a key sees people's names, not their usernames",
      all(x.get("username") is None and x.get("name") for x in people_seen), people_seen)
check("S16 the person still sees usernames", mia.c.get(f"/documents/{P1}").json()["uploaded_by"]["username"] == AVA)
k2 = mia.c.post("/personal-keys", json={"access": "read", "folder_ids": [mia.root]}).json()
kc2 = httpx.Client(base_url=API, headers={"Authorization": f"Bearer {k2['value']}"}, timeout=30)
check(
    "S16 a folder-narrowed key doesn't see shared files",
    kc2.get(f"/documents/{P1}").status_code == 404,
)
for kk in (k, k2):
    mia.c.delete(f"/personal-keys/{kk['id']}")

# ── S17 the admin shares one folder and one file with Ava: both lists have the same
#    shape, with the owner on top ──
AF = admin.mkdir(f"AF-{tag}", admin.root)
AD = admin.upload(f"ad-{tag}.txt", admin.root, "a file the admin shares")
admin.share(AVA, folders=[AF])
admin.share(AVA, docs=[AD])


def shape(ms):
    """Returns (who, is the owner, inherited) for each manager.

    This is what decides the right-hand column in the console (Owner, ?, empty).
    """
    return [(m["username"], m["owner"], bool(via_of(m))) for m in ms]


for who in (admin, ava):
    fm = next(f for f in who.folders() if f["id"] == AF)["managers"]
    dm = who.doc_managers(AD)
    want = [("admin", True, True), (AVA, False, False)]
    check(f"S17 [{who.username}] folder: owner first, then ava direct", shape(fm) == want, fm)
    check(f"S17 [{who.username}] file: same shape as the folder", shape(dm) == want, dm)

# ── S18 a subfolder made inside a shared folder follows the folder too (no direct row for
#    its creator) ──
AS = ava.mkdir(f"AS-{tag}", AF)
sm = next(f for f in ava.folders() if f["id"] == AS)["managers"]
check(
    "S18 creator inherits the subfolder instead of a direct row",
    shape(sm) == [("admin", True, True), (AVA, False, True)],
    sm,
)

# ── S19 the owner cannot be removed anywhere, even with a direct row on a subfolder ──
AF2 = admin.mkdir(f"AF2-{tag}", admin.root)
admin.share("admin", folders=[AF2])
admin.share(AVA, folders=[AF2])
r = ava.unshare("admin", folders=[AF2])
check(
    "S19 recipient can't remove the owner's direct row",
    r.status_code == 422 and "cannot_remove_owner" in r.text,
    r.text,
)
r = ava.unshare("admin", docs=[AD])
check(
    "S19 recipient can't remove the owner from a file",
    r.status_code == 422 and "cannot_remove_owner" in r.text,
    r.text,
)

# ── S20 a recipient can leave on their own ──────────────────────────────
r = ava.unshare(AVA, docs=[AD])
check("S20 ava leaves the file", r.status_code == 200 and not ava.can_see_doc(AD), r.text)
r = ava.unshare(AVA, folders=[AF])
af_now = ava.folder_ids()
check("S20 ava leaves the folder", r.status_code == 200 and AF not in af_now, r.text)
check("S20 the subfolder she made goes with it", AS not in af_now)

# ── S21 taking something out of a shared folder into my own space moves the ownership,
#    and the previous owner no longer sees it ──
X = ava.mkdir(f"X-{tag}", ava.root)
XS = ava.mkdir(f"XS-{tag}", X)
XS2 = ava.mkdir(f"XS2-{tag}", X)
XD = ava.upload(f"xd-{tag}.txt", X, "owner's file in a shared folder")
XD2 = ava.upload(f"xd2-{tag}.txt", X, "stays with the owner")
ava.share(NOAH, folders=[X])
pv = noah.batch("move", [XD], target_folder_id=noah.root, dry_run=True).json()
check(
    "S21 preview warns: ownership ava → noah, ava loses access",
    users_of(pv, "owners_from") == [AVA]
    and users_of(pv, "owner_to") == NOAH
    and AVA in users_of(pv, "loses_access"),
    pv,
)
r = noah.batch("move", [XD], folders=[XS], target_folder_id=noah.root)
check("S21 noah takes the file and subfolder", r.status_code == 200, r.text)
check("S21 ava can't see them anymore", not ava.can_see_doc(XD) and XS not in ava.folder_ids())
xd_m = noah.doc_managers(XD)
check(
    "S21 noah owns the file now",
    xd_m[0]["username"] == NOAH and xd_m[0]["owner"],
    xd_m,
)
pv = noah.batch("move", [XD2], target_folder_id=XS2, dry_run=True).json()
check("S21 moving inside the same space changes no owner", not users_of(pv, "owners_from"), pv)
ND = noah.upload(f"nd-{tag}.txt", noah.root, "noah gives this to the team")
pv = noah.batch("move", [ND], target_folder_id=X, dry_run=True).json()
check(
    "S21 giving my own file to her folder: ownership noah → ava, noah keeps access",
    users_of(pv, "owners_from") == [NOAH]
    and users_of(pv, "owner_to") == AVA
    and NOAH not in users_of(pv, "loses_access"),
    pv,
)
mine_dir = noah.mkdir(f"mine-{tag}", noah.root)
r = noah.batch("move", [XD2], target_folder_id=mine_dir, dry_run=True)
check(
    "S21 a folder of his own also takes ownership",
    users_of(r.json(), "owner_to") == NOAH,
    r.text,
)

# ── S22 a file a recipient uploaded is gone for the uploader too once the share ends: it
#    follows the folder ──
ava.share(MIA, folders=[X])
MD = mia.upload(f"md-{tag}.txt", X, "mia's upload into ava's folder")
ava.unshare(MIA, folders=[X])
check("S22 mia loses her own upload with the folder", not mia.can_see_doc(MD))
check("S22 ava keeps it", ava.can_see_doc(MD))

# ── S23 the owner cannot leave their own file either ────────────────────
r = ava.unshare(AVA, docs=[XD2])
check("S23 owner can't remove herself from a file", "cannot_remove_owner" in r.text, r.text)

# ── S24 one name per place: a typed name is refused, any other gets a number ──
N1 = ava.mkdir(f"Names-{tag}", ava.root)
N2 = ava.mkdir(f"Names2-{tag}", ava.root)
n_a = ava.upload("same.txt", N1, "first")
n_b = ava.upload("same.txt", N1, "second")
n_c = ava.upload("SAME.TXT", N1, "third")
names_now = {d["id"]: d["name"] for d in ava.c.get(f"/documents?folder_id={N1}").json()["items"]}
check(
    "S24 a second upload of the same name gets a number",
    names_now.get(n_a) == "same.txt" and names_now.get(n_b) == "same (1).txt",
    names_now,
)
check("S24 case doesn't make a different name", names_now.get(n_c) == "SAME (2).TXT", names_now)
r = ava.c.post("/folders", json={"name": f"Names-{tag}", "parent_id": ava.root})
check("S24 a new folder with a taken name is refused", "name_taken" in r.text, r.text)
r = ava.c.patch(f"/folders/{N2}", json={"name": f"names-{tag}"})
check("S24 renaming onto a taken name is refused", "name_taken" in r.text, r.text)
n_d = ava.upload("same.txt", N2, "in the other folder")
ava.batch("move", [n_d], target_folder_id=N1)
moved = ava.c.get(f"/documents/{n_d}").json()["name"]
check("S24 moving into a folder with that name numbers it", moved == "same (3).txt", moved)
S1F = ava.mkdir(f"Inner-{tag}", N1)
S2F = ava.mkdir(f"Inner-{tag}", N2)
ava.batch("move", folders=[S2F], target_folder_id=N1)
inner = {f["id"]: f["name"] for f in ava.folders()}
check(
    "S24 moving a folder next to its namesake numbers it",
    inner.get(S2F) == f"Inner-{tag} (1)",
    inner.get(S2F),
)
ava.batch("trash", [n_a])
n_e = ava.upload("same.txt", N1, "after the first went to trash")
check(
    "S24 a name in the trash is free again",
    ava.c.get(f"/documents/{n_e}").json()["name"] == "same.txt",
)
ava.c.post(f"/trash/{n_a}/restore")
back = ava.c.get(f"/documents/{n_a}").json()["name"]
check("S24 restoring next to a namesake numbers it", back == "same (4).txt", back)

# ── S25 renaming a document: folder managers only, the extension is kept, and search finds
#    the new name ──
r_a = ava.upload(f"plan-{tag}.txt", N1, "quarterly zebracorn plan", preset="basic")
r = ava.c.patch(f"/documents/{r_a}", json={"name": f"Budget {tag} v1.2"})
check("S25 rename keeps the extension", r.json().get("name") == f"Budget {tag} v1.2.txt", r.text)
r = ava.c.patch(f"/documents/{r_a}", json={"name": "SAME.txt"})
check("S25 renaming onto a taken name is refused", "name_taken" in r.text, r.text)
r = ava.c.patch(f"/documents/{r_a}", json={"name": "  "})
check("S25 an empty name is refused", r.status_code == 422, r.text)
ava.share(MIA, docs=[r_a])
r = mia.c.patch(f"/documents/{r_a}", json={"name": "mine"})
check("S25 a file-only share can't rename", r.status_code == 403 and "file_only_share" in r.text, r.text)
r = noah.c.patch(f"/documents/{r_a}", json={"name": "nope"})
check("S25 someone who can't see it gets not found", r.status_code == 404, r.text)
hits = []
for _ in range(30):  # wait for processing and indexing: the name is the chunk title, so indexed
    hits = ava.c.post("/search", json={"query": f"Budget {tag}"}).json()["results"]
    if any(h["document"]["id"] == r_a for h in hits):
        break
    time.sleep(1)
check("S25 search finds the new name", any(h["document"]["id"] == r_a for h in hits), hits)
# Renaming again now that the chunks exist: their titles have to follow the document. Search
# also matches on other fields, so look at the chunks themselves
ava.c.patch(f"/documents/{r_a}", json={"name": f"Ledger {tag}"})
titles = psql(f"SELECT DISTINCT title FROM chunks WHERE document_id = '{r_a}'")
check("S25 the chunk titles follow a rename after indexing", titles == f"Ledger {tag}.txt", titles)

# ── S26 when a share ends, that person's agent key stops reading the folder too ──
K_SHARED = ava.mkdir(f"KeyShared-{tag}")
K_OWN = noah.mkdir(f"KeyOwn-{tag}")
ks_doc = ava.upload("ks.txt", K_SHARED, f"keyprune{tag} shared plan", preset="basic")
ko_doc = noah.upload("ko.txt", K_OWN, f"keyprune{tag} own plan", preset="basic")
ava.share(NOAH, folders=[K_SHARED])
r = noah.c.post("/agent-keys", json={"name": f"prune-{tag}", "folder_ids": [K_SHARED, K_OWN]})
key_acc, key_tok = r.json()["id"], r.json()["value"]


def key_hits():
    res = httpx.post(f"{API}/search", headers={"Authorization": f"Bearer {key_tok}"},
                     json={"query": f"keyprune{tag}"}).json()
    return {x["document"]["id"] for x in res["results"]}


for _ in range(30):
    if key_hits() == {ks_doc, ko_doc}:
        break
    time.sleep(1)
check("S26 the key reads both folders while shared", key_hits() == {ks_doc, ko_doc}, key_hits())
ava.unshare(NOAH, folders=[K_SHARED])
check("S26 after unsharing the key reads only its owner's folder", key_hits() == {ko_doc}, key_hits())
reads = noah.c.get(f"/agent-keys/{key_acc}").json()["scope"]
check("S26 the key's scope drops the folder", K_SHARED not in str(reads) and K_OWN in str(reads), reads)
ava.share(NOAH, folders=[K_SHARED])
check("S26 sharing again doesn't put it back by itself", key_hits() == {ko_doc}, key_hits())
noah.c.delete(f"/agent-keys/{key_acc}")

# The same when access is lost through a move: a subfolder of a shared folder is in a key,
# and the owner moves it out of the share
K_CHILD = ava.mkdir(f"KeyChild-{tag}", K_SHARED)
r = noah.c.post("/agent-keys", json={"name": f"prune2-{tag}", "folder_ids": [K_CHILD, K_OWN]})
key2 = r.json()["id"]
ava.batch("move", folders=[K_CHILD], target_folder_id=ava.root)
reads = noah.c.get(f"/agent-keys/{key2}").json()["scope"]
check("S26 moving it out of the share drops it from the key", K_CHILD not in str(reads) and K_OWN in str(reads),
      reads)
noah.c.delete(f"/agent-keys/{key2}")

# ── S28 managers are a sub-resource of folders and documents, addressed by username ──
M_DIR = ava.mkdir(f"Mgr-{tag}", ava.root)
M_DOC = ava.upload(f"mgr-{tag}.txt", M_DIR, "managers sub-resource")
r = ava.c.post(f"/folders/{M_DIR}/managers", json={"username": f"nobody-{tag}"})
check("S28 someone who isn't there is refused", r.status_code == 422 and "unknown_person" in r.text, r.text)
r = ava.c.post(f"/folders/{M_DIR}/managers", json={"username": MIA})
check("S28 add a folder manager by username",
      r.status_code == 201 and r.json()["username"] == MIA and r.json()["inherited_from"] is None, r.text)
ms = {m["username"]: m for m in ava.c.get(f"/folders/{M_DIR}/managers").json()["items"]}
check("S28 the owner inherits from her root, mia is direct",
      ms[AVA]["owner"] and ms[AVA]["inherited_from"] and MIA in ms and ms[MIA]["inherited_from"] is None, ms)
dm = {m["username"]: m for m in ava.doc_managers(M_DOC)}
check("S28 the file inherits mia from the folder", via_of(dm.get(MIA, {})) == M_DIR, dm)
r = ava.c.delete(f"/documents/{M_DOC}/managers/{MIA}")
check("S28 an inherited manager can't be removed from the file", r.status_code == 422 and "not_direct" in r.text,
      r.text)
r = ava.c.post(f"/documents/{M_DOC}/managers", json={"username": NOAH})
shared = {u["username"] for u in ava.c.get(f"/documents/{M_DOC}").json()["shared_with"]}
check("S28 share the file alone", r.status_code == 201 and NOAH in shared and noah.can_see_doc(M_DOC), r.text)
r = ava.c.delete(f"/documents/{M_DOC}/managers/{NOAH}")
check("S28 and stop sharing it", r.status_code == 204 and not noah.can_see_doc(M_DOC), r.text)
r = ava.c.delete(f"/folders/{M_DIR}/managers/{MIA}")
check("S28 remove the folder manager", r.status_code == 204 and not mia.can_see_doc(M_DOC), r.text)
r = ava.c.delete(f"/folders/{M_DIR}/managers/{AVA}")
check("S28 the owner can't be removed", r.status_code == 422 and "cannot_remove_owner" in r.text, r.text)

# ── S29 deleting a folder trashes it with everything inside, as deleting one document does ──
r = ava.c.delete(f"/folders/{M_DIR}")
trash = {t["id"]: t for t in ava.c.get("/trash").json()["items"]}
check("S29 deleting a folder with a file in it puts both in the trash",
      r.status_code == 204 and M_DIR in trash and not ava.can_see_doc(M_DOC), r.text)
check("S29 the trash row says where it was and who deleted it",
      trash.get(M_DIR, {}).get("deleted_by", {}).get("username") == AVA
      and trash[M_DIR]["folder_path"] and trash[M_DIR]["kind"] == "folder", trash.get(M_DIR))
r = ava.c.post(f"/trash/{M_DIR}/restore")
check("S29 restoring the folder brings the file back", r.status_code == 204 and ava.can_see_doc(M_DOC), r.text)

# ── S27 concurrency: the same name uploaded several times at once; a document moved out
#    while its folder is being trashed ──
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

R_DIR = ava.mkdir(f"Race-{tag}", ava.root)
ava.share(NOAH, folders=[R_DIR])


def put(who, i):
    return who.c.post("/documents", data={"folder_id": R_DIR},
                      files={"file": ("same.md", f"race {i}".encode(), "text/markdown")})


with ThreadPoolExecutor(8) as pool:
    rs = list(pool.map(lambda a: put(*a), [(ava, i) for i in range(4)] + [(noah, i) for i in range(4)]))
got = [r.json()["name"] for r in rs if r.status_code == 201]
made_docs.extend(r.json()["id"] for r in rs if r.status_code == 201)
check("S27 same name at once: every upload lands", [r.status_code for r in rs] == [201] * 8,
      [r.status_code for r in rs])
check("S27 and each gets its own name", len({n.lower() for n in got}) == 8, got)
mover = rs[0].json()["id"]
with ThreadPoolExecutor(2) as pool:
    trash = pool.submit(ava.batch, "trash", folders=[R_DIR])
    move = pool.submit(noah.batch, "move", [mover], target_folder_id=noah.root)
    t, m = trash.result(), move.result()
after = noah.c.get(f"/documents/{mover}")
moved = m.status_code == 200
check("S27 trash vs move out: the moved document stays where it went",
      (after.status_code == 200 and after.json()["folder_id"] == noah.root) if moved else after.status_code == 404,
      (t.status_code, m.status_code, after.status_code))

# ── S30 the original of a shared file: only PDFs, pictures and text show in place; HTML and
# SVG lose their type and can only be saved. Opened with the type the uploader chose, a
# script would run in the origin of the recipient's console ──
SCRIPT = "<script>localStorage.setItem('x', 1)</script>"
risky = {
    "html": ava.upload(f"page-{tag}.html", ava.root, SCRIPT, ctype="text/html"),
    "a .pdf sent as text/html": ava.upload(f"report-{tag}.pdf", ava.root, SCRIPT, ctype="text/html"),
    "svg": ava.upload(f"logo-{tag}.svg", ava.root, f'<svg xmlns="http://www.w3.org/2000/svg">{SCRIPT}</svg>',
                      ctype="image/svg+xml"),
}
plain = ava.upload(f"notes-{tag}.txt", ava.root, "plain words")
ava.share(MIA, docs=[*risky.values(), plain])
for what, d in risky.items():
    r = mia.c.get(f"/documents/{d}/original")
    check(f"S30 {what} comes as a download, not a page",
          r.status_code == 200 and r.headers.get("content-type") == "application/octet-stream"
          and r.headers.get("content-disposition", "").startswith("attachment;"), dict(r.headers))
r = mia.c.get(f"/documents/{plain}/original")
check("S30 plain text shows in place as UTF-8 text",
      r.status_code == 200 and r.headers.get("content-type") == "text/plain; charset=utf-8"
      and r.headers.get("content-disposition", "").startswith("inline;"), dict(r.headers))
check("S30 file responses forbid sniffing and run sandboxed",
      r.headers.get("x-content-type-options") == "nosniff" and r.headers.get("content-security-policy") == "sandbox",
      dict(r.headers))

print(f"\n{fails} failure(s)")
sys.exit(fails)
