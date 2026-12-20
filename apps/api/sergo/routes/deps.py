"""Shared route dependencies: the current principal.

Login tokens and keys arrive in the same header; the sgk_ prefix tells them apart. A key's
format and checksum are checked first, and only then is the database touched
(`principal.key_principal`).
"""

from fastapi import Request
from sqlalchemy import RowMapping

from ..access import auth
from ..access.principal import Principal, bearer, key_principal
from ..core.db import async_engine
from ..core.errors import ApiError

# Callable before a new password is set: who am I, and change password. Logout does not ask
# for a principal, so it needs no entry.
BEFORE_NEW_PASSWORD = {"/v1/me", "/v1/me/password"}


async def current_principal(request: Request) -> Principal:
    token = bearer(request)
    if token.startswith("sgk_"):
        return await key_principal(request, token)
    async with async_engine().connect() as conn:
        row = await auth.user_for_token(conn, token)
    if not row:
        raise ApiError(401, "no_auth", "Session missing or expired — sign in again")
    # A password someone else set (set-password --random) is good for nothing else. Blocking
    # this only in the console would leave the API usable.
    if row["password_change_required"] and request.url.path not in BEFORE_NEW_PASSWORD:
        raise ApiError(403, "password_change_required",
                       "Set a new password first — POST /v1/me/password with the one you signed in with")
    return Principal(kind="user", user=row, end_user=None)


async def current_user(request: Request) -> RowMapping:
    """Returns the signed-in user, for routes that are for people only.

    Managing folders and accounts is the console's job (login token), not a key's.
    """
    p = await current_principal(request)
    if p.kind == "key":
        # Keys have no management surface: answer as for a missing or forbidden resource.
        raise ApiError(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable")
    return p.user


async def require_admin(request: Request) -> RowMapping:
    user = await current_user(request)
    if user["role"] != "admin":
        # Missing and forbidden look the same on purpose.
        raise ApiError(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable")
    return user
