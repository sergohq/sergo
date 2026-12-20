"""Admin › Keys: an admin sees all metadata and the list of keys.

Document text and search stay out of reach. An admin does two things here: hand the agent key
of a person who left to someone who will look after it (change owner), and revoke a key that
leaked or was abandoned. Editing an agent key (name, scope, roll) is its owner's job.
"""

from fastapi import APIRouter, Depends
from sqlalchemy import Connection, RowMapping, and_, delete, func, insert, or_, select, update

from ... import schemas
from ...access.enforcement import audit
from ...access.key_records import iso, previous, scope_items
from ...access.people import person_by_username
from ...access.scope import key_folder_path
from ...core.db import (
    agent_key_managers,
    agent_key_scope,
    agent_keys,
    async_engine,
    documents,
    folders,
    personal_keys,
    users,
)
from ...core.errors import not_found
from ..deps import require_admin

# Orders managers so that people who are still around come first. A person who left shows as
# "(left)" in the console.
ACTIVE = (users.c.status == "active").label("active")

router = APIRouter(prefix="/v1")


async def _agent_rows(conn: Connection, agent_key_id: str | None = None) -> list[dict]:
    """Builds the agent key rows.

    Each table is read once and joined in Python instead of querying per key: the screen draws
    the whole installation at once.
    """
    def only(col):
        return [col == agent_key_id] if agent_key_id else []

    rows = (await conn.execute(
        select(agent_keys).where(*only(agent_keys.c.id)).order_by(agent_keys.c.created_at.desc())
    )).mappings().all()
    owners: dict[str, list[dict]] = {}
    for r in (await conn.execute(
        select(agent_key_managers.c.agent_key_id, users.c.username, users.c.name, users.c.status)
        .join(users, users.c.id == agent_key_managers.c.user_id)
        .where(*only(agent_key_managers.c.agent_key_id))
        # People still around come first, and among them whoever took the key latest: the
        # person in charge now is read first.
        .order_by(ACTIVE.desc(), agent_key_managers.c.added_at.desc())
    )).mappings():
        owners.setdefault(r["agent_key_id"], []).append(
            {"username": r["username"], "name": r["name"], "status": r["status"]})
    # Deleted targets are not counted: only what the key really reads.
    s = agent_key_scope.c
    live = agent_key_scope.outerjoin(
        folders, and_(s.kind == "folder", folders.c.id == s.target_id)
    ).outerjoin(
        documents,
        and_(s.kind == "document", documents.c.id == s.target_id, documents.c.deleted_at.is_(None)),
    )
    reads = dict((await conn.execute(
        select(s.agent_key_id, func.count()).select_from(live)
        .where(or_(folders.c.id.is_not(None), documents.c.id.is_not(None)), *only(s.agent_key_id))
        .group_by(s.agent_key_id)
    )).all())
    out = []
    for a in rows:
        os_ = owners.get(a["id"], [])
        out.append({
            "id": a["id"], "name": a["name"], "description": a["description"],
            "managers": os_,
            "manager_left": not os_ or any(o["status"] != "active" for o in os_),
            "read_count": reads.get(a["id"], 0),
            "masked": a["masked"],
            "last_used_at": iso(max(filter(None, [a["last_used_at"], a["previous_last_used_at"]]), default=None)),
            "created_at": iso(a["created_at"]),
            "_row": a,
        })
    return out


async def _detail(conn: Connection, agent_key_id: str) -> dict:
    rows = await _agent_rows(conn, agent_key_id)
    if not rows:
        raise not_found()
    out = rows[0]
    a = out.pop("_row")
    can_read, deleted = await scope_items(conn, agent_key_id, lambda fid: key_folder_path(conn, fid))
    issuer = (await conn.execute(select(users.c.username, users.c.name)
                                 .where(users.c.id == a["issued_by"]))).mappings().first()
    return {**out, "can_read": [i for i in can_read if not i.get("deleted")], "deleted_read_count": deleted,
            "issued_by": dict(issuer) if issuer else None, "issued_at": iso(a["issued_at"]),
            "previous": previous(a)}


@router.get("/admin/agent-keys", response_model=schemas.AdminAgentKeyList)
async def all_agent_keys(user: RowMapping = Depends(require_admin)) -> dict:
    """Lists every agent key of the installation, newest first."""
    async with async_engine().connect() as conn:
        rows = await _agent_rows(conn)
    for r in rows:
        r.pop("_row")
    return {"items": rows}


@router.get("/admin/agent-keys/{agent_key_id}", response_model=schemas.AdminAgentKeyDetail)
async def agent_key_detail(agent_key_id: str, user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        return await _detail(conn, agent_key_id)


@router.post("/admin/agent-keys/{agent_key_id}/change-owner", response_model=schemas.AdminAgentKeyDetail)
async def change_owner(agent_key_id: str, body: schemas.ManagerBody,
                       user: RowMapping = Depends(require_admin)) -> dict:
    """Changes the owner to one person.

    The key keeps working, and the new owner takes over its name, scope and value. The
    managers are replaced, not added to: the console shows no co-managers, so a person who
    left, or the admin who took over in their place, staying on would blur who is in charge.
    """
    async with async_engine().begin() as conn:
        ak = (await conn.execute(select(agent_keys).where(agent_keys.c.id == agent_key_id))).mappings().first()
        if not ak:
            raise not_found()
        target = await person_by_username(conn, body.username)
        before = (await conn.execute(
            select(users.c.id, users.c.name)
            .join(agent_key_managers, agent_key_managers.c.user_id == users.c.id)
            .where(agent_key_managers.c.agent_key_id == agent_key_id)
            .order_by(users.c.name)
        )).all()
        if [r[0] for r in before] != [target["id"]]:
            await conn.execute(delete(agent_key_managers).where(agent_key_managers.c.agent_key_id == agent_key_id))
            await conn.execute(insert(agent_key_managers).values(
                agent_key_id=agent_key_id, user_id=target["id"], added_by=user["id"]))
            was = ", ".join(r[1] for r in before) or "nobody"
            await audit(conn, user, "agent key owner changed", f"{ak['name']}: {was} → {target['name']}")
        return await _detail(conn, agent_key_id)


@router.post("/admin/agent-keys/{agent_key_id}/revoke", response_model=schemas.AdminAgentKeyDetail)
async def revoke_agent_key(agent_key_id: str, user: RowMapping = Depends(require_admin)) -> dict:
    """Cuts the key's value off at once, the old value included.

    This stops a leaked key without waiting for its owner. The name, scope and managers stay,
    and a manager gets a new value with a roll."""
    async with async_engine().begin() as conn:
        ak = (await conn.execute(select(agent_keys).where(agent_keys.c.id == agent_key_id))).mappings().first()
        if not ak:
            raise not_found()
        await conn.execute(update(agent_keys).where(agent_keys.c.id == agent_key_id).values(
            secret_hash=None, masked=None, previous_secret_hash=None, previous_masked=None, previous_expires_at=None,
            previous_last_used_at=None))
        await audit(conn, user, "key revoked", f"{ak['masked'] or '(no value)'} ({ak['name']})")
        return await _detail(conn, agent_key_id)


@router.get("/admin/personal-keys", response_model=schemas.AdminPersonalKeyList)
async def all_personal_keys(user: RowMapping = Depends(require_admin)) -> dict:
    """Lists every personal key, newest first.

    A personal key lives and dies with its owner: deactivating the user deletes it."""
    async with async_engine().connect() as conn:
        rows = (await conn.execute(
            select(personal_keys, users.c.username, users.c.name.label("owner_name"), users.c.status)
            .join(users, users.c.id == personal_keys.c.user_id)
            .order_by(personal_keys.c.created_at.desc())
        )).mappings().all()
    return {"items": [{
        "id": r["id"], "access": r["access"], "masked": r["masked"],
        "owner": {"username": r["username"], "name": r["owner_name"], "status": r["status"]},
        "created_at": iso(r["created_at"]), "last_used_at": iso(r["last_used_at"]),
    } for r in rows]}


@router.delete("/admin/personal-keys/{key_id}", status_code=204)
async def delete_personal_key(key_id: str, user: RowMapping = Depends(require_admin)) -> None:
    async with async_engine().begin() as conn:
        k = (await conn.execute(select(personal_keys).where(personal_keys.c.id == key_id))).mappings().first()
        if not k:
            raise not_found()
        whose = await conn.scalar(select(users.c.name).where(users.c.id == k["user_id"]))
        await conn.execute(delete(personal_keys).where(personal_keys.c.id == key_id))
        await audit(conn, user, "key revoked", f"{k['masked']} ({whose})")
