"""Looking people up by username.

A person is addressed by username only, because display names can collide.
"""

from sqlalchemy import RowMapping, select

from ..core.db import users
from ..core.errors import ApiError


def _person(username: str):
    """Selects an active user by username.

    A person is addressed by username only, because display names can collide. Users waiting
    for approval or deactivated are not principals.
    """
    return select(users).where(users.c.username == username.strip().lower(), users.c.status == "active")


async def resolve_users(conn, names: list[str]) -> tuple[list[RowMapping], list[str]]:
    """Looks users up by username.

    Unknown names are returned too, so the caller can answer 422 instead of silently ignoring
    a typo.
    """
    found, unknown = [], []
    for n in names:
        if not n.strip():
            continue
        row = (await conn.execute(_person(n))).mappings().first()
        (found if row else unknown).append(row or n.strip())
    return found, unknown


async def person_by_username(conn, username: str) -> RowMapping:
    row = (await conn.execute(_person(username))).mappings().first()
    if not row:
        raise ApiError(422, "unknown_person", f"No one named {username.strip()} — give their username")
    return row
