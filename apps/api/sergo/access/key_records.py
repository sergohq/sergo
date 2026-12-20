"""What is stored about a key: its value and the one from before a roll, who manages an agent
key, and what the key reads.

A key has one value, and a roll replaces it. The value itself is not stored: it goes out once,
in the response to create or roll. After a roll the old value keeps working until the chosen
time, and meanwhile its last use is shown, which tells whether every caller has moved over.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import RowMapping, Table, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from ..core.db import agent_key_managers, agent_key_scope, documents, folders
from ..core.errors import ApiError, not_found
from . import keys
from .enforcement import audit

# How long the old value keeps working. No default: the person who rolls decides when it ends.
EXPIRE_OLD = {"now": timedelta(0), "1h": timedelta(hours=1), "24h": timedelta(hours=24), "7d": timedelta(days=7)}


def iso(t) -> str | None:
    return t.astimezone().isoformat() if t else None


def previous(row: RowMapping) -> dict | None:
    """Returns the value from before the roll, while it is before its cutoff.

    Past the cutoff it counts as gone, even if housekeeping has not cleared it yet.
    """
    if not row["previous_secret_hash"] or row["previous_expires_at"] <= datetime.now(timezone.utc):
        return None
    return {"masked": row["previous_masked"], "expires_at": iso(row["previous_expires_at"]),
            "last_used_at": iso(row["previous_last_used_at"])}


def new_value(prefix: str) -> tuple[str, dict]:
    value = keys.generate(prefix)
    return value, {"secret_hash": keys.sha256(value), "masked": keys.mask(value)}


async def rolled(conn: AsyncConnection, table: Table, row: RowMapping, prefix: str,
                  expire_old: str, extra: dict | None = None) -> tuple[str, dict]:
    """Issues a new value and makes the current one the old value.

    Refused while an old value still works: a key has at most two values.
    """
    if previous(row) is not None:
        raise ApiError(409, "roll_in_progress",
                       f"The old value still works until {iso(row['previous_expires_at'])} — end it first, "
                       "or wait until then")
    value, fresh = new_value(prefix)
    values = {**fresh, **(extra or {}), "previous_secret_hash": None, "previous_masked": None,
              "previous_expires_at": None, "previous_last_used_at": None}
    if row["secret_hash"] and expire_old != "now":
        values |= {"previous_secret_hash": row["secret_hash"], "previous_masked": row["masked"],
                   "previous_expires_at": func.now() + EXPIRE_OLD[expire_old],
                   "previous_last_used_at": row["last_used_at"]}
    await conn.execute(update(table).where(table.c.id == row["id"]).values(**values))
    return value, fresh


async def end_previous(conn: AsyncConnection, table: Table, row: RowMapping, actor: RowMapping, label: str) -> None:
    if previous(row) is None:
        raise not_found()
    await conn.execute(update(table).where(table.c.id == row["id"]).values(
        previous_secret_hash=None, previous_masked=None, previous_expires_at=None, previous_last_used_at=None))
    await audit(conn, actor, "old key value ended", f"{label}: {row['previous_masked']}")


async def is_agent_key_manager(conn: AsyncConnection, user_id: str, agent_key_id: str) -> bool:
    return (await conn.execute(select(agent_key_managers.c.user_id).where(
        agent_key_managers.c.agent_key_id == agent_key_id, agent_key_managers.c.user_id == user_id,
    ))).first() is not None


async def scope_items(conn: AsyncConnection, agent_key_id: str, path_of) -> tuple[list[dict], int]:
    """Returns what the key reads, folders first, and how many entries are deleted.

    A deleted target is not dropped silently: its entry is marked `deleted`.
    `path_of(folder_id)` gives a folder's path.
    """
    rows = (await conn.execute(
        select(agent_key_scope.c.kind, agent_key_scope.c.target_id)
        .where(agent_key_scope.c.agent_key_id == agent_key_id)
        .order_by(agent_key_scope.c.kind.desc(), agent_key_scope.c.added_at)
    )).all()
    out, deleted = [], 0
    for kind, tid in rows:
        if kind == "folder":
            f = (await conn.execute(select(folders.c.name).where(folders.c.id == tid))).first()
            if f:
                out.append({"type": "folder", "id": tid, "name": f[0], "path": await path_of(tid)})
                continue
        else:
            d = (await conn.execute(select(documents.c.name, documents.c.folder_id).where(
                documents.c.id == tid, documents.c.deleted_at.is_(None)))).first()
            if d:
                out.append({"type": "document", "id": tid, "name": d[0], "path": await path_of(d[1])})
                continue
        deleted += 1
        out.append({"type": kind, "id": tid, "name": "", "path": "", "deleted": True})
    return out, deleted
