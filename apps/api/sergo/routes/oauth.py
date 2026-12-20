"""GitHub and Google sign-in flow: start (send to the provider) and callback (link an account
and issue a session). What differs per provider is in sergo/access/oauth.py.

The browser itself travels this path, so the answers are 302/303 and not JSON. The result
goes to the console's /login/oauth after the #, which keeps the session token out of the
access logs of web servers and proxies (the same reason as for mail links).
"""

import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import RowMapping, delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from ..access import auth, enforcement, oauth
from ..access.accounts import create_account
from ..core import config, ratelimit, settings
from ..core.db import async_engine, oauth_states, user_identities, users
from ..core.errors import ApiError

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1")

COOKIE = "sergo_oauth"
STATE_MINUTES = 10  # plenty of time to sign in and consent at the provider


def _known(provider: str) -> None:
    if provider not in config.OAUTH_PROVIDERS:
        raise ApiError(404, "not_found", "No such route, or it isn't implemented yet")


def _redirect_uri(provider: str) -> str:
    # Has to match the address registered with the provider to the letter, so it is not built
    # from the request's Host (the same reason as for mail links).
    return f"{config.PUBLIC_URL}v1/auth/oauth/{provider}/callback"


def _cookie_path() -> str:
    """Returns the path as the browser sees it.

    That is under the sub-path when the console is served from one (/sergo-app/).
    """
    return f"{urlparse(config.PUBLIC_URL).path}v1/auth/oauth"


def _back(provider: str, **result: str) -> RedirectResponse:
    """Redirects to the console's /login/oauth. The state cookie has done its job and is deleted."""
    fragment = urlencode({"provider": provider, **result})
    resp = RedirectResponse(f"{config.PUBLIC_URL}login/oauth#{fragment}", status_code=303)
    resp.delete_cookie(COOKIE, path=_cookie_path())
    return resp


@router.get("/auth/oauth/{provider}/start", status_code=302, include_in_schema=False)
async def start(provider: str, request: Request, next: str | None = None,
                subscribed: bool = False) -> RedirectResponse:
    """Sends the browser to the provider.

    The state is kept in a cookie of the same browser and in the DB, and compared on the way
    back. That stops a login someone else started from being finished in this browser (login
    CSRF). `next` takes only a path inside the console; `subscribed` is the updates-by-email
    checkbox of the sign-up screen."""
    _known(provider)
    # Every start adds a DB row: the limit keeps callers from piling them up.
    ratelimit.OAUTH.take(ratelimit.client_ip(request))
    # A browser reads "//" and a backslash ("/\evil") as another host: blocked here, whatever
    # the console's router does.
    if not (next and next.startswith("/") and not next.startswith("//") and "\\" not in next):
        next = None
    state = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(minutes=STATE_MINUTES)
    async with async_engine().begin() as conn:
        await conn.execute(insert(oauth_states).values(
            state_hash=auth.token_hash(state), provider=provider, next_path=next,
            subscribed=subscribed, expires_at=expires))
    to = oauth.authorize_url(provider, state, _redirect_uri(provider))
    resp = RedirectResponse(to, status_code=302)
    # Lax: the return from the provider is a top-level GET, so the cookie comes along.
    resp.set_cookie(COOKIE, state, max_age=STATE_MINUTES * 60, path=_cookie_path(), httponly=True,
                    secure=config.PUBLIC_URL.startswith("https://"), samesite="lax")
    return resp


@router.get("/auth/oauth/{provider}/callback", status_code=303, include_in_schema=False)
async def callback(provider: str, request: Request, code: str | None = None,
                   state: str | None = None, error: str | None = None) -> RedirectResponse:
    """Handles the return from the provider.

    Compares the state, fetches the person's identity, links or creates the account, and sends
    the session to the console after the #."""
    _known(provider)
    cookie = request.cookies.get(COOKIE, "")
    if not (state and cookie and hmac.compare_digest(state, cookie)):
        return _back(provider, error="bad_state")
    async with async_engine().begin() as conn:
        used = delete(oauth_states).where(
            oauth_states.c.state_hash == auth.token_hash(state),
            oauth_states.c.provider == provider, oauth_states.c.expires_at > func.now())
        row = (await conn.execute(used.returning(oauth_states))).mappings().first()
    if row is None:
        return _back(provider, error="bad_state")
    if error or not code:
        # access_denied: the person cancelled on the provider's screen
        return _back(provider, error="oauth_denied" if error == "access_denied" else "oauth_failed")
    try:
        who = await oauth.identity(provider, code, _redirect_uri(provider))
    except oauth.OAuthFailed as e:
        log.warning("%s sign-in failed: %s", provider, e)
        return _back(provider, error="oauth_failed")
    if not who.email:
        return _back(provider, error="oauth_no_email")
    async with async_engine().begin() as conn:
        result = await _sign_in(conn, provider, who, row)
    return _back(provider, **result)


async def _user(conn: AsyncConnection, where) -> RowMapping | None:
    return (await conn.execute(select(users).where(where))).mappings().first()


async def _sign_in(conn: AsyncConnection, provider: str, who: oauth.Identity, state: dict) -> dict:
    """Signs in with the linked account, or links one, or creates one.

    A linked account is used if there is one. Otherwise the account with the same verified
    email is linked. Failing that, a new account is created by the sign-up rules. Pending and
    inactive follow the rules of password login.
    """
    email = who.email.strip().lower()
    values = await settings.current(conn)
    made: dict = {}
    found = (await conn.execute(select(user_identities.c.user_id).where(
        user_identities.c.provider == provider, user_identities.c.subject == who.subject))).first()
    if found:
        user = await _user(conn, users.c.id == found.user_id)
    else:
        user = await _user(conn, users.c.username == email)
        if user is None:
            if values["signup"] == "off":
                return {"error": "no_account", "email": email}
            # The name is the provider's (for GitHub the login when there is no name). It is
            # not asked for, even on an installation that requires a name.
            made = await create_account(conn, email, (who.name or "").strip()[:80] or None, None,
                                        values["signup"], state["subscribed"])
            user = await _user(conn, users.c.username == email)
        elif user["status"] == "deactivated":
            return {"error": "inactive"}
        else:
            # The same provider-verified email means the same person. It is compared this
            # first time only; from then on the account is found by subject.
            await enforcement.audit(conn, user, f"{oauth.LABELS[provider]} sign-in linked", email)
        await conn.execute(insert(user_identities).values(
            provider=provider, subject=who.subject, user_id=user["id"], email=email))
    await conn.execute(user_identities.update().where(
        user_identities.c.provider == provider, user_identities.c.subject == who.subject
    ).values(last_signed_in_at=func.now()))
    if user["status"] == "pending":
        return {"pending": "1"}
    if user["status"] != "active":
        return {"error": "inactive"}
    # With open sign-up create_account already issued a session for a new account: no second.
    token = made.get("token") or await auth.issue_session(conn, user["id"])
    return {"token": token, "next": state["next_path"] or ""}
