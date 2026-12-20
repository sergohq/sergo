"""Accounts: the rules for a username and a password, creating an account, and the shape a
user goes out in.

Sign-up, email codes and GitHub or Google sign-in all create accounts through here.
"""

import re

from sqlalchemy import RowMapping, func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from ..core.db import users
from ..core.errors import ApiError
from ..core.ids import insert_new
from ..processing import credits
from . import auth, bootstrap, enforcement


def public_user(row: RowMapping) -> dict:
    # username goes along because the id is an opaque string: the console cannot answer
    # "which account is mine" from the id. The name used to sign in is the answer.
    return {"id": row["id"], "username": row["username"], "name": row["name"],
            "role": row["role"], "title": row["title"],
            "password_change_required": row["password_change_required"],
            "has_password": row["password_hash"] is not None,
            "subscribed": row["subscribed_at"] is not None}


# An account name is a short handle or an email address, normalized to lowercase. Full
# RFC 5322 is not enforced (not a rule a form can explain): this checks just enough for a
# person to spot a typo. Real verification is the IdP's job once one is attached.
_HANDLE = r"[a-z0-9]([a-z0-9._+-]*[a-z0-9])?"
_DOMAIN = r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+"
USERNAME_RE = re.compile(rf"^{_HANDLE}(@{_DOMAIN})?$")
EMAIL_RE = re.compile(rf"^{_HANDLE}@{_DOMAIN}$")
USERNAME_LEN = (3, 254)


def strong_password(password: str | None) -> str:
    if len(password or "") < 8:
        raise ApiError(422, "weak_password", "Password must be at least 8 characters")
    return password


async def check_free(conn: AsyncConnection, username: str) -> None:
    taken = (await conn.execute(select(users.c.id).where(users.c.username == username))).first()
    if taken:
        raise ApiError(409, "username_taken", "That username is taken")


async def create_account(conn: AsyncConnection, username: str, name: str | None,
                          password_hash: str | None, mode: str, subscribed: bool = False) -> dict:
    """Creates the users row and continues as the sign-up mode says.

    With open, the user gets a personal root and a session; otherwise the account waits for
    approval. An account without a password (signed up by email code) signs in by code only.
    """
    approved = mode == "open"
    # The id is an opaque string: when the username is an email address, this keeps it out of
    # path parameters and principal_id.
    # Only an id collision is retried; a duplicate username propagates and becomes a 422.
    user_id = await insert_new(conn, users, {
        "username": username,
        "name": name or username,
        "title": None,
        "role": "user",
        "status": "active" if approved else "pending",
        "password_hash": password_hash,
        "subscribed_at": func.now() if subscribed else None,
    })
    await enforcement.audit(conn, {"id": user_id, "name": username}, "signup", username)
    if not approved:
        return {"status": "pending"}
    await bootstrap.ensure_personal_root(conn, user_id, name or username)
    await credits.grant_signup(conn, user_id)
    row = (await conn.execute(select(users).where(users.c.id == user_id))).mappings().first()
    token = await auth.issue_session(conn, user_id)
    return {"status": "active", "token": token, "user": public_user(row)}
