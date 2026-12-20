"""Shared by the scenario scripts: login, and the people made and deleted for each run.

Nothing relies on accounts made beforehand: a person who is not an admin is made for the run
by sign-up and approval, and deleted at the end. Approval creates the personal root, so they
have the same shape as a real person.
The current admin password comes from SERGO_E2E_ADMIN_PASSWORD: read the stack's `.env` and
pass it on.

The scripts run with `python -I`, so each puts this directory on sys.path before the import.
"""

import os
import random
import subprocess
import uuid
from pathlib import Path

import httpx

# The api to call: by default the compose stack on this machine. For a test stack on another
# port set SERGO_E2E_API (in that stack's `.env` it is read along with the admin password).
# psql always goes through the checkout's compose, so both have to point at the same stack.
HOST = os.environ.get("SERGO_E2E_API", "http://localhost:8000").rstrip("/")
API = f"{HOST}/v1"
ROOT = Path(__file__).parents[3]


def login(username: str, password: str, timeout: float = 30) -> httpx.Client | None:
    r = httpx.post(f"{API}/auth/login", json={"username": username, "password": password})
    if r.status_code != 200:
        return None
    return httpx.Client(base_url=API, headers={"Authorization": f"Bearer {r.json()['token']}"},
                        timeout=timeout)


def admin(timeout: float = 30) -> httpx.Client:
    c = login("admin", os.environ.get("SERGO_E2E_ADMIN_PASSWORD", ""), timeout)
    if c is None:
        raise SystemExit("admin login failed — set SERGO_E2E_ADMIN_PASSWORD (e.g. `set -a; . ./.env`)")
    return c


def psql(sql: str) -> str:
    cmd = ["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "sergo", "-d", "sergo",
           "-v", "ON_ERROR_STOP=1", "-tAc", sql]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=True)
    return r.stdout.strip()


class People:
    """The people of one run.

    make() creates them; the script deletes its own documents and folders and then calls
    cleanup(). Documents and folders refer to people, so it has to be in that order
    (registered separately with atexit, it would run the other way round).
    """

    def __init__(self, admin: httpx.Client, tag: str) -> None:
        self.admin = admin
        self.tag = tag
        self.ids: list[str] = []
        # once sign-up was opened for the run: per field, (original value, whether it was changed)
        self._signup: dict | None = None

    def make(self, name: str, password: str | None = None) -> tuple[str, str, str]:
        """Signs a person up and approves them. Returns (id, username, password)."""
        self._open_signup()
        username, password = f"{name}-{self.tag}", password or uuid.uuid4().hex
        # Sign-up is rate-limited per IP. Called straight from this machine every person has
        # the same IP, so each one sends a different address. The api trusts the compose
        # network as its proxy, so it accepts the header.
        ip = f"198.18.{random.randrange(256)}.{random.randrange(1, 255)}"
        # The name is the username, which is also what an empty name gives.
        r = httpx.post(f"{API}/auth/signup", json={"username": username, "password": password,
                                                   "name": username},
                       headers={"X-Forwarded-For": ip})
        assert r.status_code == 201, r.text
        listed = self.admin.get("/admin/users").json()["items"]
        user = next(u for u in listed if u["username"] == username)
        uid = user["id"]
        self.ids.append(uid)
        # With open sign-up the account is active right away: nothing to approve.
        if user["status"] == "pending":
            self.admin.post(f"/admin/users/{uid}/approve").raise_for_status()
        return uid, username, password

    def client(self, name: str) -> tuple[str, httpx.Client]:
        """Makes a person and logs them in. Returns (username, client)."""
        _, username, password = self.make(name)
        return username, login(username, password)

    def _open_signup(self) -> None:
        if self._signup is not None:
            return
        s = self.admin.get("/admin/settings").json()
        self._signup = {k: (s["values"][k], k in s["changed"])
                        for k in ("signup", "verify_email", "sign_in")}
        changes = {}
        if s["values"]["signup"] == "off":
            changes["signup"] = "approval"
        # The people of a run have no email address as username and open no mail: the
        # confirmation flow is covered by mail_scenarios.
        if s["mail"] and s["values"]["verify_email"]:
            changes["verify_email"] = False
        # An installation that signs in by email code has no password sign-up, and the people
        # of a run are made and logged in with a password.
        if s["values"]["sign_in"] == "email":
            changes["sign_in"] = "password"
        if changes:
            self.admin.patch("/admin/settings", json=changes).raise_for_status()

    def cleanup(self) -> None:
        if self._signup is not None:
            self.admin.patch("/admin/settings", json={k: v if changed else None
                                                      for k, (v, changed) in self._signup.items()})
        if not self.ids:
            return
        ids = ", ".join(f"'{u}'" for u in self.ids)
        try:
            psql(f"BEGIN; DELETE FROM folder_managers WHERE principal_id IN ({ids}) "
                 f"OR folder_id IN (SELECT id FROM folders WHERE created_by IN ({ids})); "
                 f"DELETE FROM document_managers WHERE principal_id IN ({ids}); "
                 f"DELETE FROM agent_key_managers WHERE user_id IN ({ids}); "
                 f"DELETE FROM agent_keys WHERE created_by IN ({ids}) OR issued_by IN ({ids}); "
                 f"DELETE FROM feedback WHERE created_by IN ({ids}); "
                 f"DELETE FROM folders WHERE created_by IN ({ids}) AND personal; "
                 f"DELETE FROM users WHERE id IN ({ids}); COMMIT;")
            print(f"deleted {len(self.ids)} test user(s)")
        except subprocess.CalledProcessError as exc:
            print(f"user cleanup failed: {exc.stderr.strip()[-300:]}")
