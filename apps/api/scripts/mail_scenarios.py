"""Mail scenarios — confirming an email at sign-up, resetting a password by email, and signing in with
an email code, read back from Mailpit. Run against a stack whose api sends to Mailpit
(SERGO_SMTP_HOST=mailpit); MAILPIT_URL points at its API (default
http://127.0.0.1:8025).

Turns sign-up to approval with email confirmation, then to email-code sign-in, and puts the settings
back on exit. The people it makes and their mail in Mailpit are deleted on exit; pass --keep to leave
them.
Exit code = number of failures.

    uv run --package sergo-api python -I apps/api/scripts/mail_scenarios.py [--keep]
"""

import atexit
import os
import random
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
from scenario_kit import API, ROOT, People, login
from scenario_kit import admin as admin_client

MAILPIT = os.environ.get("MAILPIT_URL", "http://127.0.0.1:8025")
tag = uuid.uuid4().hex[:5]
fails = 0


def check(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


def somewhere():
    """Returns headers of a fake client, a different one each time.

    Sign-up and forgot-password are rate-limited per IP.
    """
    return {"X-Forwarded-For": f"198.19.{random.randrange(256)}.{random.randrange(1, 255)}"}


def post(path, body):
    return httpx.post(f"{API}{path}", json=body, headers=somewhere())


def mails(to):
    r = httpx.get(f"{MAILPIT}/api/v1/search", params={"query": f'to:"{to}"'})
    r.raise_for_status()
    return r.json()["messages"]


def next_mail(to, seen, wait=15.0):
    """Returns (subject, text) of a mail that arrived after the first `seen`.

    Mail goes out after the response, so this waits for it.
    """
    end = time.monotonic() + wait
    while time.monotonic() < end:
        got = mails(to)
        if len(got) > seen:
            newest = got[0]  # newest first
            text = httpx.get(f"{MAILPIT}/api/v1/message/{newest['ID']}").json()["Text"]
            return newest["Subject"], text
        time.sleep(0.3)
    return None, ""


def token_in(text, path):
    m = re.search(rf"https?://\S+/{re.escape(path)}#([A-Za-z0-9_-]+)", text)
    return m[1] if m else None


admin = admin_client()
people = People(admin, tag)
before = admin.get("/admin/settings").json()
addresses: list[str] = []


@atexit.register
def cleanup():
    restore = {k: (before["values"][k] if k in before["changed"] else None)
               for k in ("signup", "verify_email", "sign_in", "require_name")}
    r = admin.patch("/admin/settings", json=restore)
    print("settings restored" if r.status_code == 200 else f"settings restore failed: {r.text}")
    if "--keep" in sys.argv:
        return
    ids = [m["ID"] for a in addresses for m in mails(a)]
    if ids:
        httpx.request("DELETE", f"{MAILPIT}/api/v1/messages", json={"IDs": ids}).raise_for_status()
        print(f"deleted {len(ids)} mail(s)")
    people.cleanup()


if not before["mail"]:
    raise SystemExit("this api has no mail — set SERGO_SMTP_HOST=mailpit")
try:
    httpx.get(f"{MAILPIT}/api/v1/messages", params={"limit": 1}).raise_for_status()
except httpx.HTTPError as e:
    raise SystemExit(f"can't reach Mailpit at {MAILPIT}: {e}")

print(f"run {tag}")
# Password sign-in first: an installation that signs in by email code (SERGO_SIGN_IN=email in
# .env) has no password sign-up. Codes start at M8
admin.patch("/admin/settings", json={"signup": "approval", "verify_email": True, "sign_in": "password"}
            ).raise_for_status()
s = httpx.get(f"{API}/settings").json()
check("M1 the sign-in page sees email confirmation and password reset",
      s["confirm_email"] and s["password_reset"], s)

# M2: sign-up needs an email address, and there is no account until the link is opened
ava = f"ava-{tag}@example.test"
addresses.append(ava)
r = post("/auth/signup", {"username": f"ava-{tag}"})
check("M2 a handle can't sign up when emails are confirmed", r.status_code == 422 and r.json()["code"] == "email_required",
      r.text)
r = post("/auth/signup", {"username": ava.upper(), "name": "Ava"})
check("M2 an email signs up and waits for its link — no password yet", r.status_code == 201 and r.json() == {"status": "unconfirmed"},
      r.text)
subject, text = next_mail(ava, 0)
first = token_in(text, "signup/confirm")
check("M2 the confirmation mail carries a link with the token after #", subject and first, (subject, text[:300]))
listed = [u["username"] for u in admin.get("/admin/users").json()["items"]]
check("M2 there is no account before the link is opened", ava not in listed)
r = post("/auth/login", {"username": ava, "password": "first-pass-1"})
check("M2 signing in before the link says only that it failed", r.status_code == 401
      and r.json()["code"] == "bad_login", r.text)

# M3: signing up again sends a new link and cuts the earlier one. A link works once
r = post("/auth/signup", {"username": ava, "name": "Ava"})
_, text = next_mail(ava, 1)
second = token_in(text, "signup/confirm")
check("M3 signing up again sends a new link", r.status_code == 201 and second and second != first, r.text)
r = post("/auth/signup/confirm", {"token": first, "password": "second-pass-1"})
check("M3 the earlier link no longer works", r.status_code == 422 and r.json()["code"] == "bad_link", r.text)
r = post("/auth/signup/confirm", {"token": second, "password": "short"})
check("M3 the link page needs a password of 8 or more", r.status_code == 422
      and r.json()["code"] == "weak_password", r.text)
r = post("/auth/signup/confirm", {"token": second, "password": "second-pass-1", "subscribed": True})
check("M3 the password chosen on the link page makes the account — waiting for approval here",
      r.json() == {"status": "pending"}, r.text)
r = post("/auth/signup/confirm", {"token": second, "password": "second-pass-1"})
check("M3 a link works once", r.status_code == 422 and r.json()["code"] == "bad_link", r.text)
users = {u["username"]: u for u in admin.get("/admin/users").json()["items"]}
check("M3 the account waits in Users, named as signed up", users.get(ava, {}).get("status") == "pending"
      and users[ava]["name"] == "Ava", users.get(ava))
if ava in users:
    people.ids.append(users[ava]["id"])
    admin.post(f"/admin/users/{users[ava]['id']}/approve").raise_for_status()
    detail = admin.get(f"/admin/users/{users[ava]['id']}").json()
    check("M3 the box ticked on the link page becomes consent to updates",
          detail.get("subscribed_at") is not None, detail.get("subscribed_at"))
ava_client = login(ava, "second-pass-1")
check("M3 after approval the password from the link page works", ava_client is not None)

# M3b: when someone else signs up with my address, the password and updates by email are
# still set by whoever opens the link (the owner of the address)
vic = f"vic-{tag}@example.test"
addresses.append(vic)
r = post("/auth/signup", {"username": vic, "name": "Vic", "password": "taker-pass-1", "subscribed": True})
_, text = next_mail(vic, 0)
link = token_in(text, "signup/confirm")
r = post("/auth/signup/confirm", {"token": link, "password": "owner-pass-1"})
check("M3b the owner opens the link with their own password", r.json() == {"status": "pending"}, r.text)
users = {u["username"]: u for u in admin.get("/admin/users").json()["items"]}
if vic in users:
    people.ids.append(users[vic]["id"])
    admin.post(f"/admin/users/{users[vic]['id']}/approve").raise_for_status()
    check("M3b the box ticked by whoever filled the form isn't consent",
          admin.get(f"/admin/users/{users[vic]['id']}").json().get("subscribed_at") is None)
check("M3b the password sent with the form doesn't sign in, the owner's does",
      login(vic, "taker-pass-1") is None and login(vic, "owner-pass-1") is not None)

# M4: forgot password: the same answer whether or not the account exists, a new password
# through the link, and the sessions end
nobody = f"nobody-{tag}@example.test"
addresses.append(nobody)
r = post("/auth/password-reset", {"username": nobody})
check("M4 asking for an unknown address looks the same", r.status_code == 204, r.text)
r = post("/auth/password-reset", {"username": ava})
check("M4 asking for a known address", r.status_code == 204, r.text)
subject, text = next_mail(ava, 2)
reset = token_in(text, "reset-password")
check("M4 the reset mail carries a link", subject and reset, (subject, text[:300]))
time.sleep(1)
check("M4 nothing is sent to an unknown address", mails(nobody) == [])
r = post("/auth/password-reset/confirm", {"token": reset, "new_password": "short"})
check("M4 a short password is refused before the link is used", r.status_code == 422
      and r.json()["code"] == "weak_password", r.text)
r = post("/auth/password-reset/confirm", {"token": "x" * 43, "new_password": "third-pass-1"})
check("M4 a made-up link is refused", r.status_code == 422 and r.json()["code"] == "bad_link", r.text)
r = post("/auth/password-reset/confirm", {"token": reset, "new_password": "third-pass-1"})
check("M4 the link sets a new password", r.status_code == 204, r.text)
check("M4 sessions from before end", ava_client is not None and ava_client.get("/me").status_code == 401)
check("M4 the old password stops working", login(ava, "second-pass-1") is None)
check("M4 the new password works", login(ava, "third-pass-1") is not None)
r = post("/auth/password-reset/confirm", {"token": reset, "new_password": "fourth-pass-1"})
check("M4 a reset link works once", r.status_code == 422 and r.json()["code"] == "bad_link", r.text)

# M5: a new request cuts the earlier link, and so does changing the password oneself
post("/auth/password-reset", {"username": ava})
_, text = next_mail(ava, 3)
older = token_in(text, "reset-password")
post("/auth/password-reset", {"username": ava})
_, text = next_mail(ava, 4)
newer = token_in(text, "reset-password")
r = post("/auth/password-reset/confirm", {"token": older, "new_password": "fifth-pass-1"})
check("M5 asking again ends the earlier link", r.status_code == 422 and r.json()["code"] == "bad_link", r.text)
ava_client = login(ava, "third-pass-1")
ava_client.post("/me/password", json={"current_password": "third-pass-1", "new_password": "sixth-pass-1"})
r = post("/auth/password-reset/confirm", {"token": newer, "new_password": "seventh-pass-1"})
check("M5 changing the password yourself ends a link sent before", r.status_code == 422, r.text)

# M6: a limit per recipient address (SERGO_RATE_MAIL). What was sent above counts too, and
# it counts whether or not the account exists
limit = (os.environ.get("SERGO_RATE_MAIL") or "5/1h").strip().lower()
if limit not in ("0", "off"):
    n = int(limit.split("/")[0])
    tries = [post("/auth/password-reset", {"username": nobody}) for _ in range(n)]
    check("M6 an address gets a few mails, then 429 — known or not",
          tries[-1].status_code == 429 and tries[-1].json()["code"] == "rate_limited", tries[-1].text)

# M7: the audit log
actions = [e for e in admin.get("/admin/audit", params={"q": ava}).json()["items"]]
check("M7 the audit log has the sign-up and the reset by email",
      {"signup", "password reset by email"} <= {e["action"] for e in actions}, [e["action"] for e in actions])

# M8: email codes: once the setting changes, the sign-in screen knows and password sign-up
# is gone
admin.patch("/admin/settings", json={"sign_in": "email", "signup": "open", "require_name": False}
            ).raise_for_status()
s = httpx.get(f"{API}/settings").json()
check("M8 the sign-in page sees email codes", s["sign_in"] == "email" and s["require_name"] is False, s)
r = post("/auth/signup", {"username": f"pat-{tag}@example.test", "password": "first-pass-1", "name": "Pat"})
check("M8 password sign-up is gone with email codes", r.status_code == 404, r.text)
r = post("/auth/email-code", {"email": "admin"})
check("M8 a code needs an email address", r.status_code == 422 and r.json()["code"] == "invalid_email",
      r.text)


def code_mail(to, seen):
    """Returns (code, link token). The code is in the subject as well as in the text."""
    subject, text = next_mail(to, seen)
    m = re.search(r"code: (\d{6})", subject or "")
    code = m[1] if m and m[1] in text else None
    return code, token_in(text, "login/link")


def code_sign_in(email, code, **more):
    return post("/auth/email-code/verify", {"email": email, "code": code, **more})


def other(code):
    return f"{(int(code) + 1) % 10 ** 6:06d}"


def remember(username):
    """Remembers an account that a code created, so that it is deleted at the end."""
    for u in admin.get("/admin/users").json()["items"]:
        if u["username"] == username and u["id"] not in people.ids:
            people.ids.append(u["id"])


# M9: an unknown address: the code creates the account (open) and signs in at once. There is
# no password; it is set in Account
zoe = f"zoe-{tag}@example.test"
addresses.append(zoe)
# The checkbox sent with the request is not used: anyone can ask for a code for my address
r = post("/auth/email-code", {"email": f"  {zoe.upper()} ", "subscribed": True})
check("M9 asking for a code answers 204", r.status_code == 204, r.text)
code, link = code_mail(zoe, 0)
check("M9 one mail carries the code (in the subject too) and a link", code and link)
full = httpx.get(f"{MAILPIT}/api/v1/message/{mails(zoe)[0]['ID']}").json()
check("M9 it has an HTML part with the code, the link and the logo inline (not as an attachment)",
      code and code in (full["HTML"] or "") and "login/link#" in full["HTML"]
      and len(full["Inline"]) == 1 and not full["Attachments"],
      (len(full["HTML"] or ""), full["Inline"], full["Attachments"]))
r = code_sign_in(zoe, other(code))
check("M9 a wrong code is refused", r.status_code == 422 and r.json()["code"] == "bad_code", r.text)
r = code_sign_in(zoe.upper(), code[:3] + " " + code[3:])
body = r.json()
check("M9 the right code makes the account and signs in", r.status_code == 200
      and body.get("status") == "active" and body.get("token"), r.text)
remember(zoe)
user = body.get("user") or {}
check("M9 the new account has no password and is named after its address",
      user.get("has_password") is False and user.get("name") == zoe, user)
check("M9 a box sent when asking for the code isn't consent", user.get("subscribed") is False, user)
r = code_sign_in(zoe, code)
check("M9 a code works once", r.status_code == 422 and r.json()["code"] == "bad_code", r.text)
check("M9 no password signs in yet", login(zoe, "") is None and login(zoe, "zoe-pass-1") is None)
zoe_client = httpx.Client(base_url=API, headers={"Authorization": f"Bearer {body.get('token')}"})
r = zoe_client.post("/me/password", json={"new_password": "short"})
check("M9 a first password still needs 8 characters", r.status_code == 422, r.text)
r = zoe_client.post("/me/password", json={"new_password": "zoe-pass-1"})
check("M9 a first password needs no current one", r.status_code == 204, r.text)
check("M9 then the password signs in too", login(zoe, "zoe-pass-1") is not None)
me = zoe_client.get("/me").json()["user"]
check("M9 and the account says it has one", me["has_password"] is True, me)
r = zoe_client.post("/me/password", json={"new_password": "zoe-pass-2"})
check("M9 changing it again needs the current one", r.status_code == 422
      and r.json()["code"] == "wrong_password", r.text)
r = zoe_client.patch("/me", json={"name": "  Zoe Kim "})
check("M9 the account names itself", r.status_code == 200 and r.json()["user"]["name"] == "Zoe Kim", r.text)
listed = {u["username"]: u["name"] for u in admin.get("/admin/users").json()["items"]}
check("M9 and Users shows that name", listed.get(zoe) == "Zoe Kim", listed.get(zoe))
r = zoe_client.patch("/me", json={"name": ""})
check("M9 an empty name goes back to the address when names are optional",
      r.status_code == 200 and r.json()["user"]["name"] == zoe, r.text)
zoe_client.patch("/me", json={"name": "Zoe Kim"})
r = zoe_client.patch("/me", json={"subscribed": True})
check("M9 updates can be turned on in Account", r.status_code == 200 and r.json()["user"]["subscribed"] is True, r.text)
r = zoe_client.patch("/me", json={"subscribed": False})
check("M9 updates can be turned off in Account", r.status_code == 200 and r.json()["user"]["subscribed"] is False
      and r.json()["user"]["name"] == "Zoe Kim", r.text)
zoe_id = next(u["id"] for u in admin.get("/admin/users").json()["items"] if u["username"] == zoe)
check("M9 and the admin sees no consent", admin.get(f"/admin/users/{zoe_id}").json()["subscribed_at"] is None)
r = zoe_client.patch("/me", json={"subscribed": True})
check("M9 and back on", r.json()["user"]["subscribed"] is True
      and admin.get(f"/admin/users/{zoe_id}").json()["subscribed_at"] is not None, r.text)

# M10: an existing account: the link signs in too. A new request cuts the earlier code and link
post("/auth/email-code", {"email": zoe})
_, link = code_mail(zoe, 1)
r = post("/auth/email-code/verify", {"token": link})
check("M10 the link signs in to the account that exists", r.status_code == 200
      and r.json().get("status") == "active" and r.json()["user"]["username"] == zoe, r.text)
r = post("/auth/email-code/verify", {"token": link})
check("M10 a link works once", r.status_code == 422 and r.json()["code"] == "bad_link", r.text)
post("/auth/email-code", {"email": zoe})
older, older_link = code_mail(zoe, 2)
post("/auth/email-code", {"email": zoe})
newer, _ = code_mail(zoe, 3)
r = post("/auth/email-code/verify", {"token": older_link})
ok = r.status_code == 422
if older != newer:
    ok = ok and code_sign_in(zoe, older).status_code == 422
check("M10 asking again ends the earlier code and link", ok, r.text)
check("M10 the newest code works", code_sign_in(zoe, newer).json().get("status") == "active")

# M11: five wrong codes cut the right code off too
kai = f"kai-{tag}@example.test"
addresses.append(kai)
post("/auth/email-code", {"email": kai})
code, _ = code_mail(kai, 0)
wrong = [code_sign_in(kai, other(code)).status_code for _ in range(5)]
r = code_sign_in(kai, code)
check("M11 five wrong codes end the code", wrong == [422] * 5 and r.status_code == 422
      and r.json()["code"] == "bad_code", (wrong, r.text))

# M12: an installation that requires a name and approval: the name is asked for after the
# code, and the account waits for approval
admin.patch("/admin/settings", json={"signup": "approval", "require_name": True}).raise_for_status()
leo = f"leo-{tag}@example.test"
addresses.append(leo)
post("/auth/email-code", {"email": leo})
code, _ = code_mail(leo, 0)
r = code_sign_in(leo, code)
check("M12 a new account without a name is asked for one", r.json() == {"status": "name_required"},
      r.text)
check("M12 nothing is made yet", leo not in [u["username"] for u in admin.get("/admin/users").json()["items"]])
r = code_sign_in(leo, code, name="  Leo  ", subscribed=True)
check("M12 the same code with a name makes the account, waiting for approval",
      r.json() == {"status": "pending"}, r.text)
remember(leo)
users = {u["username"]: u for u in admin.get("/admin/users").json()["items"]}
check("M12 it waits in Users under that name", users.get(leo, {}).get("status") == "pending"
      and users[leo]["name"] == "Leo", users.get(leo))
if leo in users:
    detail = admin.get(f"/admin/users/{users[leo]['id']}").json()
    check("M12 the box sent with the code becomes consent", detail.get("subscribed_at") is not None, detail)
post("/auth/email-code", {"email": leo})
code, _ = code_mail(leo, 1)
check("M12 its next code says it's still waiting", code_sign_in(leo, code).json() == {"status": "pending"})
r = post("/auth/signup", {"username": f"pat-{tag}", "password": "first-pass-1"})
check("M12 the password sign-up is still gone", r.status_code == 404, r.text)
r = zoe_client.patch("/me", json={"name": " "})
check("M12 a name can't be emptied when names are required", r.status_code == 422
      and r.json()["code"] == "name_required", r.text)

# M13: with sign-up off nothing is sent to an unknown address, and an existing account still
# signs in by code
admin.patch("/admin/settings", json={"signup": "off"}).raise_for_status()
max_ = f"max-{tag}@example.test"
addresses.append(max_)
r = post("/auth/email-code", {"email": max_})
check("M13 an unknown address looks the same", r.status_code == 204, r.text)
time.sleep(1)
check("M13 but nothing is sent to it", mails(max_) == [])
post("/auth/email-code", {"email": zoe})
code, _ = code_mail(zoe, 4)
check("M13 an existing account still signs in", code_sign_in(zoe, code).json().get("status") == "active")

# M14: the audit log
actions = {e["action"] for e in admin.get("/admin/audit", params={"q": zoe}).json()["items"]}
check("M14 the audit log has the code sign-up, the first password, the rename and the updates choice",
      {"signup", "password set", "user renamed", "updates by email turned off",
       "updates by email turned on"} <= actions, actions)

# M15: the list of recipients (server command): only active accounts that opted in
out = subprocess.run(["docker", "compose", "exec", "-T", "api", "python", "-m", "sergo.users", "subscribers"],
                     cwd=ROOT, capture_output=True, text=True, check=False)
listed = [line.split("\t")[0] for line in out.stdout.splitlines()]
check("M15 the subscribers list has who said yes and not who didn't",
      out.returncode == 0 and zoe in listed and leo not in listed, (out.returncode, out.stderr[-200:], listed[-5:]))

print(f"\n{fails} failure(s)")
sys.exit(fails)
