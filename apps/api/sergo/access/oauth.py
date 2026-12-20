"""Sign-in with GitHub and Google: only what differs per provider (URLs, scopes, reading the
user info). The flow (state, linking accounts, the session) is in routes/oauth.py.

Both use the authorization code flow, and only the server holds the client secret. The user info
is asked for once with the access token, which is then discarded. No token is stored, because
nothing else of the provider is used.
"""

import logging
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from ..core import config

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10
LABELS = {"github": "GitHub", "google": "Google"}


class OAuthFailed(Exception):
    """The provider rejected the code or answered oddly. The person only ever sees "try again"."""


@dataclass(frozen=True)
class Identity:
    subject: str  # the id that never changes within the provider
    email: str | None  # only an address the provider has verified, else None
    name: str | None


def _urls(provider: str) -> dict[str, str]:
    fake = config.OAUTH_FAKE_URL
    if provider == "github":
        web, api = (f"{fake}/github", f"{fake}/github/api") if fake else (
            "https://github.com", "https://api.github.com")
        return {"authorize": f"{web}/login/oauth/authorize",
                "token": f"{web}/login/oauth/access_token",
                "user": f"{api}/user", "emails": f"{api}/user/emails"}
    if fake:
        return {"authorize": f"{fake}/google/auth", "token": f"{fake}/google/token",
                "userinfo": f"{fake}/google/userinfo"}
    return {"authorize": "https://accounts.google.com/o/oauth2/v2/auth",
            "token": "https://oauth2.googleapis.com/token",
            "userinfo": "https://openidconnect.googleapis.com/v1/userinfo"}


def authorize_url(provider: str, state: str, redirect_uri: str) -> str:
    client_id = config.OAUTH_CLIENTS[provider][0]
    params = {"client_id": client_id, "redirect_uri": redirect_uri, "state": state}
    if provider == "github":
        # Some people hide their email, so user:email lets us read the verified primary address
        params["scope"] = "read:user user:email"
    else:
        # Lets someone with several accounts choose, instead of silently using the account the
        # browser is signed in to
        params |= {"response_type": "code", "scope": "openid email profile",
                   "prompt": "select_account"}
    return f"{_urls(provider)['authorize']}?{urlencode(params)}"


async def identity(provider: str, code: str, redirect_uri: str) -> Identity:
    client_id, secret = config.OAUTH_CLIENTS[provider]
    urls = _urls(provider)
    form = {"client_id": client_id, "client_secret": secret, "code": code,
            "redirect_uri": redirect_uri}
    if provider == "google":
        form["grant_type"] = "authorization_code"
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as http:
            r = await http.post(urls["token"], data=form, headers={"Accept": "application/json"})
            token = r.json().get("access_token") if r.status_code == 200 else None
            if not token:
                # GitHub answers a bad code with a 200 and {"error": …} too
                raise OAuthFailed(f"token exchange: {r.status_code} {r.text[:200]}")
            auth = {"Authorization": f"Bearer {token}"}
            if provider == "github":
                return await _github(http, urls, auth)
            return await _google(http, urls, auth)
    except (httpx.HTTPError, KeyError, ValueError) as e:
        # Unreachable, a 4xx/5xx, not JSON, or a required field is missing
        raise OAuthFailed(f"{type(e).__name__}: {e}") from e


async def _github(http: httpx.AsyncClient, urls: dict, auth: dict) -> Identity:
    headers = {**auth, "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    user = (await http.get(urls["user"], headers=headers)).raise_for_status().json()
    emails = (await http.get(urls["emails"], headers=headers)).raise_for_status().json()
    # Only the primary, verified address. The email in /user is the public one, which may be
    # empty or unverified
    email = next((e["email"] for e in emails if e.get("primary") and e.get("verified")), None)
    return Identity(subject=str(user["id"]), email=email,
                    name=user.get("name") or user.get("login"))


async def _google(http: httpx.AsyncClient, urls: dict, auth: dict) -> Identity:
    info = (await http.get(urls["userinfo"], headers=auth)).raise_for_status().json()
    email = info.get("email") if info.get("email_verified") else None
    return Identity(subject=str(info["sub"]), email=email, name=info.get("name"))
