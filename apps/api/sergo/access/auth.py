"""Sign-in sessions, tokens for mail links, and password hashes. Keys (sgk_) are in keys.py."""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError, VerifyMismatchError
from sqlalchemy import RowMapping, delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from ..core import settings
from ..core.db import password_resets, sessions, users

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """Checks a password. Always False for someone without one (they sign in by email code only)."""
    if not password_hash:
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError, Argon2Error):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> tuple[str, str]:
    """Returns a new token (for a session or a mail link) and the hash to store in the DB."""
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


async def issue_session(conn: AsyncConnection, user_id: str) -> str:
    token, digest = new_token()
    hours = (await settings.current(conn))["session_hours"]
    await conn.execute(
        insert(sessions).values(
            token_hash=digest,
            user_id=user_id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=hours),
        )
    )
    await conn.execute(update(users).where(users.c.id == user_id).values(last_signed_in_at=func.now()))
    return token


async def end_session(conn: AsyncConnection, token: str) -> None:
    """Signs out the session of this token only.

    Clearing the token in the browser is not enough: a session left on the server stays usable
    until it expires.
    """
    await conn.execute(delete(sessions).where(sessions.c.token_hash == token_hash(token)))


async def end_sessions(conn: AsyncConnection, user_id: str, keep_token: str | None = None) -> None:
    """Ends the sessions of someone whose password changed, except the tab that changed it.

    Reset links already sent are revoked too, so a link received before the change cannot change
    the password again.
    """
    ended = delete(sessions).where(sessions.c.user_id == user_id)
    if keep_token:
        ended = ended.where(sessions.c.token_hash != token_hash(keep_token))
    await conn.execute(ended)
    await conn.execute(delete(password_resets).where(password_resets.c.user_id == user_id))


async def user_for_token(conn: AsyncConnection, token: str) -> RowMapping | None:
    return (
        (await conn.execute(
            select(users)
            .join(sessions, sessions.c.user_id == users.c.id)
            .where(
                sessions.c.token_hash == token_hash(token),
                sessions.c.expires_at > func.now(),
                users.c.status == "active",  # deactivating a user ends their sessions too
            )
        ))
        .mappings()
        .first()
    )
