"""OAuth scenarios — signing in with GitHub and Google against the fake providers (sergo.fake_oauth). The
api must point at them: SERGO_OAUTH_FAKE_URL plus a client id and secret for both providers.
This script plays the provider's sign-in page itself: it
takes the state from /start and sends a code that names the person to the callback.

Changes sign-up settings for the run and puts them back on exit. The people it makes are deleted on exit;
pass --keep to leave them. Exit code = number of failures.

    uv run --package sergo-api python -I apps/api/scripts/oauth_scenarios.py [--keep]
"""

import atexit
import base64
import json
import random
import sys
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

sys.path.insert(0, str(Path(__file__).parent))
from scenario_kit import API, People
from scenario_kit import admin as admin_client

tag = uuid.uuid4().hex[:5]
fails = 0


def check(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


def somewhere():
    return {"X-Forwarded-For": f"198.20.{random.randrange(256)}.{random.randrange(1, 255)}"}


def code_for(**who):
    """Encodes a person the way fake_oauth decodes it: the code is the person."""
    return base64.urlsafe_b64encode(json.dumps(who).encode()).decode().rstrip("=")


def start(provider, **params):
    """Calls /start as a browser does when the button is clicked.

    Returns the response, the state, the cookie and the address at the provider.
    """
    r = httpx.get(f"{API}/auth/oauth/{provider}/start", params=params, headers=somewhere())
    to = r.headers.get("location", "")
    state = parse_qs(urlparse(to).query).get("state", [""])[0]
    return r, state, r.cookies.get("sergo_oauth"), to


def back(provider, state, cookie, **query):
    """Calls the callback as if the provider had sent the browser back.

    Also parses what follows the # in the redirect to the console.
    """
    r = httpx.get(f"{API}/auth/oauth/{provider}/callback", params={"state": state, **query},
                  headers={**somewhere(), **({"Cookie": f"sergo_oauth={cookie}"} if cookie else {})})
    to = r.headers.get("location", "")
    return r, {k: v[0] for k, v in parse_qs(urlparse(to).fragment).items()}, to


def sign_in(provider, who, **params):
    _, state, cookie, _ = start(provider, **params)
    return back(provider, state, cookie, code=code_for(**who))[1]


def me(token):
    return httpx.get(f"{API}/me", headers={"Authorization": f"Bearer {token}"}).json().get("user") or {}


admin = admin_client()
people = People(admin, tag)
before = admin.get("/admin/settings").json()
made: list[str] = []


def remember():
    """Remembers the ids of the people that were made, so that they are deleted at the end."""
    for u in admin.get("/admin/users").json()["items"]:
        if u["username"] in made and u["id"] not in people.ids:
            people.ids.append(u["id"])


@atexit.register
def cleanup():
    r = admin.patch("/admin/settings", json={k: before["values"][k] if k in before["changed"] else None
                                             for k in ("signup", "verify_email", "sign_in")})
    print("settings restored" if r.status_code == 200 else f"settings restore failed: {r.text}")
    if "--keep" not in sys.argv:
        remember()
        people.cleanup()


s = httpx.get(f"{API}/settings").json()
if sorted(s.get("oauth", [])) != ["github", "google"]:
    raise SystemExit("this api has no fake GitHub and Google — set SERGO_OAUTH_FAKE_URL and a "
                     "client id and secret for both")
print(f"run {tag}")
# So that the password sign-up (O6) becomes an account at once, without a confirmation email
admin.patch("/admin/settings", json={"signup": "open", "verify_email": False, "sign_in": "password"}
            ).raise_for_status()

# O1: start: sends the browser to the provider and sets the state cookie in it
r, state, cookie, to = start("github", next="/documents?folder=x", subscribed="true")
q = parse_qs(urlparse(to).query)
check("O1 start sends the browser to the provider", r.status_code == 302 and "/login/oauth/authorize" in to, to)
check("O1 with the client id, a state and the callback on the public address",
      q.get("client_id") and state and q.get("redirect_uri", [""])[0].endswith("v1/auth/oauth/github/callback"), q)
check("O1 the state rides in an HttpOnly cookie", cookie == state
      and "httponly" in r.headers.get("set-cookie", "").lower(), r.headers.get("set-cookie"))
check("O1 an unknown provider is no route", httpx.get(f"{API}/auth/oauth/gitlab/start").status_code == 404)

# O2: state: refused when the cookie is missing or different, and on a second use
ava = f"ava-{tag}@example.test"
who = {"id": f"gh-{tag}", "email": ava, "name": "Ava Kim", "login": f"ava{tag}"}
_, frag, _ = back("github", state, None, code=code_for(**who))
check("O2 no cookie — another browser can't finish it", frag.get("error") == "bad_state", frag)
_, frag, _ = back("github", state, "x" * 43, code=code_for(**who))
check("O2 a different cookie is refused too", frag.get("error") == "bad_state", frag)
r, frag, to = back("github", state, cookie, code=code_for(**who))
made.append(ava)
check("O2 the right state signs in, back to the console with the session after #",
      r.status_code == 303 and "/login/oauth#" in to and frag.get("token"), to[:120])
check("O2 and where the person was going", frag.get("next") == "/documents?folder=x", frag)
frag = sign_in("github", who, next="/\\evil.example/x")
check("O2 a next with a backslash is dropped — browsers read /\\ as another host", frag.get("token")
      and not frag.get("next"), frag)
_, frag, _ = back("github", state, cookie, code=code_for(**who))
check("O2 a state works once", frag.get("error") == "bad_state", frag)

# O3: an account made through GitHub: the name is GitHub's, there is no password, and updates
# by email follow the checkbox of the sign-up screen
first = me(sign_in("github", who).get("token"))
check("O3 the account is the verified email, named as on GitHub, with no password",
      first.get("username") == ava and first.get("name") == "Ava Kim" and first.get("has_password") is False, first)
check("O3 the box ticked on the sign-up page carried through", first.get("subscribed") is True, first)
check("O3 the same GitHub id signs in to the same account even if its email changed",
      me(sign_in("github", {**who, "email": f"new-{tag}@example.test"}).get("token")).get("id") == first.get("id"))

# O4: failures on the provider's side
_, state, cookie, _ = start("github")
_, frag, _ = back("github", state, cookie, error="access_denied")
check("O4 cancelling on GitHub says so", frag.get("error") == "oauth_denied" and frag.get("provider") == "github", frag)
_, state, cookie, _ = start("github")
_, frag, _ = back("github", state, cookie, code="bad")
check("O4 a code GitHub won't take is a failure, not a crash", frag.get("error") == "oauth_failed", frag)
frag = sign_in("github", {"id": f"gh-noemail-{tag}", "email": None, "name": "No Mail"})
check("O4 a GitHub account with no verified email can't sign in", frag.get("error") == "oauth_no_email", frag)
frag = sign_in("google", {"id": f"go-unverified-{tag}", "email": f"unverified-{tag}@example.test",
                          "verified": False, "name": "Unverified"})
check("O4 nor a Google address Google hasn't verified", frag.get("error") == "oauth_no_email", frag)

# O5: the same verified email links: Google with the same address signs in to the account
# made through GitHub
google = me(sign_in("google", {"id": f"go-{tag}", "email": ava.upper(), "name": "Ava G"}).get("token"))
check("O5 Google with the same verified email signs in to that account", google.get("id") == first.get("id"), google)
check("O5 without renaming it", google.get("name") == "Ava Kim", google)

# O6: linking to an existing account that has a password: the password keeps working
noah = f"noah-{tag}@example.test"
r = httpx.post(f"{API}/auth/signup", json={"username": noah, "password": "noah-pass-1", "name": "Noah"},
               headers=somewhere())
made.append(noah)
remember()
noah_id = next(u["id"] for u in admin.get("/admin/users").json()["items"] if u["username"] == noah)
linked = me(sign_in("github", {"id": f"gh-noah-{tag}", "email": noah, "name": "Noah on GitHub"}).get("token"))
check("O6 GitHub links to the password account with that email", linked.get("id") == noah_id, linked)
check("O6 the password still signs in",
      httpx.post(f"{API}/auth/login", json={"username": noah, "password": "noah-pass-1"}).status_code == 200)
actions = {e["action"] for e in admin.get("/admin/audit", params={"q": noah}).json()["items"]}
check("O6 the link is in the audit log", "GitHub sign-in linked" in actions, actions)

# O7: an installation that needs approval: a new account waits
admin.patch("/admin/settings", json={"signup": "approval"}).raise_for_status()
mia = f"mia-{tag}@example.test"
frag = sign_in("google", {"id": f"go-mia-{tag}", "email": mia, "name": "Mia"})
made.append(mia)
check("O7 a new account waits for approval", frag.get("pending") == "1" and not frag.get("token"), frag)
users = {u["username"]: u for u in admin.get("/admin/users").json()["items"]}
check("O7 and waits in Users", users.get(mia, {}).get("status") == "pending", users.get(mia))
check("O7 signing in again still waits", sign_in("google", {"id": f"go-mia-{tag}", "email": mia}).get("pending") == "1")
check("O7 the box left unticked means no updates",
      admin.get(f"/admin/users/{users[mia]['id']}").json().get("subscribed_at") is None if mia in users else False)

# O8: with sign-up off an unknown address gets no account; a linked account still signs in
admin.patch("/admin/settings", json={"signup": "off"}).raise_for_status()
frag = sign_in("github", {"id": f"gh-zed-{tag}", "email": f"zed-{tag}@example.test", "name": "Zed"})
check("O8 an unknown address gets no account when sign-up is off", frag.get("error") == "no_account", frag)
check("O8 a linked account still signs in", bool(sign_in("github", who).get("token")))

# O9: a deactivated person cannot sign in
admin.post(f"/admin/users/{noah_id}/deactivate").raise_for_status()
frag = sign_in("github", {"id": f"gh-noah-{tag}", "email": noah})
check("O9 a deactivated account can't sign in with GitHub either", frag.get("error") == "inactive", frag)

print(f"\n{fails} failure(s)")
sys.exit(fails)
