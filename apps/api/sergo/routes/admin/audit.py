"""Audit log: kept forever by default; shortening it is an explicit choice.

Filtering and paging happen on the server. If the console filtered one window (the latest N
entries), nothing outside that window could be found.
"""

from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import RowMapping, func, literal, or_, select, union_all

from ... import schemas
from ...core.db import agent_keys, async_engine, audit_log, personal_keys, users
from ..deps import require_admin

router = APIRouter(prefix="/v1")


@router.get("/admin/audit", response_model=schemas.AuditPage)
async def audit_entries(
    q: str = "",
    who: Literal["all", "people", "keys"] = "all",
    cursor: str | None = None,  # next_cursor of the previous response: continue with older ones
    limit: int = Query(50, ge=1, le=200),
    user: RowMapping = Depends(require_admin),
) -> dict:
    a = audit_log.c
    # A key is recorded with its masked value (actor) and its id (actor_id). While the key
    # exists, whose key it is (the agent key's name, or the owner of a personal key) is
    # attached and can be filtered on. A deleted key leaves only the masked value.
    personal = users.c.name + literal("'s personal key")
    names = union_all(
        select(agent_keys.c.id.label("id"), agent_keys.c.name.label("name")),
        select(personal_keys.c.id, personal)
        .select_from(personal_keys.join(users, users.c.id == personal_keys.c.user_id)),
    ).subquery()
    is_key = a.actor.like("sgk\\_%", escape="\\")
    conds = []
    if q.strip():
        like = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        conds.append(or_(*(c.ilike(like, escape="\\") for c in (a.actor, a.action, a.target, a.end_user)),
                         is_key & a.actor_id.in_(select(names.c.id).where(names.c.name.ilike(like, escape="\\")))))
    # For a key the actor is its masked value (sgk_…); a person's name cannot start with sgk_.
    if who == "keys":
        conds.append(is_key)
    elif who == "people":
        conds.append(~is_key)
    async with async_engine().connect() as conn:
        total = await conn.scalar(select(func.count()).select_from(audit_log).where(*conds))
        # The table keeps growing, so an offset would drift: continue below the last id of
        # the previous page.
        before = [a.id < int(cursor)] if cursor and cursor.isdigit() else []
        rows = (await conn.execute(
            select(audit_log, names.c.name.label("key_name"))
            .select_from(audit_log.outerjoin(names, is_key & (names.c.id == a.actor_id)))
            .where(*conds, *before).order_by(a.id.desc()).limit(limit + 1)
        )).mappings().all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "total": total,
        "next_cursor": str(rows[-1]["id"]) if more else None,
        "items": [{
            "id": r["id"],
            # ISO 8601 with offset: how to format it and in which time zone is up to the reader.
            "created_at": r["created_at"].astimezone().isoformat(),
            "actor": r["actor"],
            "key_name": r["key_name"],
            "action": r["action"],
            "target": r["target"],
            # X-Sergo-End-User exactly as the agent sent it; not verified.
            "end_user": r["end_user"],
            "detail": r["detail"],
        } for r in rows],
    }
