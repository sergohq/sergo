"""People search, so that nobody has to type a username from memory when adding a manager.

For login tokens only. Assigning managers to folders and key scopes calls it, so every member
can use it, and for that reason it never pours out the whole directory: an empty q gives an
empty list, and at most 20 people come back. With the people_search setting at exact, only a
person whose whole username matches is returned. On a public server with open sign-up that
keeps anyone from collecting every member's email and name by calling with varying q.
"""

from fastapi import APIRouter, Depends
from sqlalchemy import RowMapping, select

from .. import schemas
from ..core import ratelimit, settings
from ..core.db import async_engine, users
from .deps import current_user

router = APIRouter(prefix="/v1")

_LIMIT = 20


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@router.get("/people", response_model=schemas.PersonList)
async def search_people(q: str = "", user: RowMapping = Depends(current_user)) -> dict:
    term = q.strip()
    admin = user["role"] == "admin"
    # An empty q is not counted: the console calls before any typing to ask whether it is exact.
    if term and not admin:
        ratelimit.PEOPLE.take(user["id"])
    async with async_engine().connect() as conn:
        # An admin sees everyone in Users anyway, so they keep search by name, for hand-over
        # and for changing who manages a key.
        exact = not admin and (await settings.current(conn))["people_search"] == "exact"
        if not term:
            return {"items": [], "exact": exact}
        if exact:
            match = users.c.username == term.lower()  # stored in lowercase: compared as login does
        else:
            match = (users.c.username.ilike(_like(term), escape="\\")
                     | users.c.name.ilike(_like(term), escape="\\"))
        rows = (await conn.execute(
            select(users.c.username, users.c.name, users.c.title)
            # Users waiting for approval are not principals yet, deactivated ones no longer.
            .where(users.c.status == "active", match)
            .order_by(users.c.username)
            .limit(_LIMIT)
        )).mappings().all()
    return {"items": [dict(r) for r in rows], "exact": exact}
