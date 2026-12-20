"""Agent keys: a key with a name, a description, a scope to read and managers.

An AI app searches and reads with it, over the API or MCP. Its managers decide what it reads,
and each of them can add only what they manage themselves.
"""

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import RowMapping, delete, func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import schemas
from ..access.enforcement import audit
from ..access.key_records import (
    end_previous,
    is_agent_key_manager,
    iso,
    new_value,
    previous,
    rolled,
    scope_items,
)
from ..access.people import person_by_username
from ..access.scope import folder_path_for, is_document_manager, is_manager
from ..core.db import (
    agent_key_managers,
    agent_key_scope,
    agent_keys,
    async_engine,
    documents,
    users,
)
from ..core.errors import ApiError, not_found
from ..core.ids import insert_new
from .deps import current_user

router = APIRouter(prefix="/v1")


# The agent key name becomes the server name in MCP, and clients put it in front of tool names
# when they hand the tools to the model (`mcp__hr-handbook__search`). It has to fit the
# characters and length that model APIs allow in a tool name, and uses only dashes so that it
# stays apart from the `_` in tool names.
AGENT_NAME = re.compile(r"[a-z][a-z0-9]*(-[a-z0-9]+)*")


def _agent_name(raw: str) -> str:
    name = raw.strip()
    if not (2 <= len(name) <= 32 and AGENT_NAME.fullmatch(name)):
        raise ApiError(422, "invalid_agent_name",
                       "Use 2–32 lowercase letters, numbers and dashes, starting with a letter — e.g. hr-handbook")
    return name


async def _managers(conn: AsyncConnection, agent_key_id: str) -> list[RowMapping]:
    return (await conn.execute(
        select(users.c.id, users.c.username, users.c.name)
        .join(agent_key_managers, agent_key_managers.c.user_id == users.c.id)
        .where(agent_key_managers.c.agent_key_id == agent_key_id)
        .order_by(users.c.username)
    )).mappings().all()


async def _people(conn: AsyncConnection, ids: set[str]) -> dict[str, dict]:
    if not ids:
        return {}
    rows = await conn.execute(select(users.c.id, users.c.username, users.c.name).where(users.c.id.in_(ids)))
    return {r.id: {"username": r.username, "name": r.name} for r in rows}


async def _agent_dict(conn: AsyncConnection, ak: RowMapping, viewer_id: str) -> dict:
    managers = await _managers(conn, ak["id"])
    scope, _ = await scope_items(conn, ak["id"], lambda fid: folder_path_for(conn, fid, viewer_id))
    issuer = (await _people(conn, {ak["issued_by"]} if ak["issued_by"] else set())).get(ak["issued_by"])
    return {
        "id": ak["id"],
        "name": ak["name"],
        "description": ak["description"],
        "scope": scope,
        "managers": [{"username": m["username"], "name": m["name"]} for m in managers],
        "masked": ak["masked"],
        "issued_by": issuer,
        "issued_at": iso(ak["issued_at"]),
        # Nothing is cut off automatically: this only gives the managers the fact to judge by.
        "issuer_lost_manager": bool(ak["issued_by"]) and ak["issued_by"] not in {m["id"] for m in managers},
        "last_used_at": iso(ak["last_used_at"]),
        "previous": previous(ak),
        "created_at": iso(ak["created_at"]),
    }


async def _load_managed(conn: AsyncConnection, user: RowMapping, agent_key_id: str) -> RowMapping:
    """Loads an agent key I manage. Someone else's key looks the same as not found."""
    if not await is_agent_key_manager(conn, user["id"], agent_key_id):
        raise not_found()
    return (await conn.execute(select(agent_keys).where(agent_keys.c.id == agent_key_id))).mappings().first()


async def _assert_can_add(conn: AsyncConnection, user: RowMapping, folder_ids: list[str], doc_ids: list[str]) -> None:
    """Checks that the person adding to a scope manages every target they add.

    Adding takes two rights: managing the key (the caller's check) and managing the target.
    For a file, managing that file is enough: a person who was only given the file manages it.
    """
    bad: list[str] = []
    for fid in folder_ids:
        if not await is_manager(conn, user["id"], fid):
            bad.append(await folder_path_for(conn, fid, user["id"]))
    for did in doc_ids:
        doc = (await conn.execute(select(documents).where(documents.c.id == did))).mappings().first()
        if not doc or not await is_document_manager(conn, user["id"], doc):
            bad.append(doc["name"] if doc else did)
    if bad:
        raise ApiError(422, "not_manager", f"You can only add what you manage, and you don't manage: {', '.join(bad)}")


async def _add_scope(conn: AsyncConnection, user: RowMapping, ak: RowMapping,
                     folder_ids: list[str], doc_ids: list[str]) -> None:
    await _assert_can_add(conn, user, folder_ids, doc_ids)
    for kind, targets in (("folder", folder_ids), ("document", doc_ids)):
        for t in dict.fromkeys(targets):
            await conn.execute(text(
                "INSERT INTO agent_key_scope (agent_key_id, kind, target_id, added_by) "
                "VALUES (:a, :k, :t, :u) ON CONFLICT DO NOTHING"),
                {"a": ak["id"], "k": kind, "t": t, "u": user["id"]})
            what = await folder_path_for(conn, t, user["id"]) if kind == "folder" else f"document {t}"
            await audit(conn, user, "agent key reads added", f"{ak['name']} ← {what}")


class NewAgentKey(BaseModel):
    name: str
    description: str | None = None
    folder_ids: list[str] = []
    document_ids: list[str] = []


@router.get("/agent-keys", response_model=schemas.AgentKeyList)
async def list_agent_keys(user: RowMapping = Depends(current_user)) -> dict:
    """Lists the agent keys I manage."""
    async with async_engine().connect() as conn:
        rows = (await conn.execute(
            select(agent_keys)
            .join(agent_key_managers, agent_key_managers.c.agent_key_id == agent_keys.c.id)
            .where(agent_key_managers.c.user_id == user["id"])
            .order_by(agent_keys.c.created_at)
        )).mappings().all()
        return {"items": [await _agent_dict(conn, a, user["id"]) for a in rows]}


@router.post("/agent-keys", status_code=201, response_model=schemas.AgentKeyWithValue)
async def create_agent_key(body: NewAgentKey, user: RowMapping = Depends(current_user)) -> dict:
    """Creates an agent key with its scope; the first value comes back with it.

    A key is not made with an empty scope: a key that reads nothing would look like one that
    finds no results."""
    name = _agent_name(body.name)
    if not body.folder_ids and not body.document_ids:
        raise ApiError(422, "empty_scope",
                       "A key with no scope reads nothing, so it isn't made — include at least one folder or document")
    async with async_engine().begin() as conn:
        await _assert_can_add(conn, user, body.folder_ids, body.document_ids)
        value, fresh = new_value("sgk_s_")
        ak_id = await insert_new(conn, agent_keys, {
            "name": name, "description": (body.description or "").strip() or None, "created_by": user["id"],
            **fresh, "issued_by": user["id"], "issued_at": func.now(),
        })
        await conn.execute(insert(agent_key_managers).values(agent_key_id=ak_id, user_id=user["id"],
                                                             added_by=user["id"]))
        await audit(conn, user, "agent key created", f"{name} ({fresh['masked']})")
        ak = (await conn.execute(select(agent_keys).where(agent_keys.c.id == ak_id))).mappings().first()
        await _add_scope(conn, user, ak, body.folder_ids, body.document_ids)
        return {**await _agent_dict(conn, ak, user["id"]), "value": value}


@router.get("/agent-keys/{agent_key_id}", response_model=schemas.AgentKey)
async def get_agent_key(agent_key_id: str, user: RowMapping = Depends(current_user)) -> dict:
    async with async_engine().connect() as conn:
        return await _agent_dict(conn, await _load_managed(conn, user, agent_key_id), user["id"])


class AgentKeyPatch(schemas.Patch):
    name: str = schemas.NOT_SENT
    description: str | None = None  # null or "" clears it


@router.patch("/agent-keys/{agent_key_id}", response_model=schemas.AgentKey)
async def patch_agent_key(agent_key_id: str, body: AgentKeyPatch, user: RowMapping = Depends(current_user)) -> dict:
    """Changes the name and description.

    The value stays as it is; MCP sends the new name and description from the next connection
    on."""
    async with async_engine().begin() as conn:
        ak = await _load_managed(conn, user, agent_key_id)
        if body.name is not None:
            new_name = _agent_name(body.name)
            if new_name != ak["name"]:
                await conn.execute(update(agent_keys).where(agent_keys.c.id == ak["id"]).values(name=new_name))
                await audit(conn, user, "agent key renamed", f"{ak['name']} → {new_name}")
        if "description" in body.model_fields_set:
            await conn.execute(update(agent_keys).where(agent_keys.c.id == ak["id"])
                               .values(description=(body.description or "").strip() or None))
            await audit(conn, user, "agent key described", body.name or ak["name"])
        ak = (await conn.execute(select(agent_keys).where(agent_keys.c.id == ak["id"]))).mappings().first()
        return await _agent_dict(conn, ak, user["id"])


@router.delete("/agent-keys/{agent_key_id}", status_code=204)
async def delete_agent_key(agent_key_id: str, user: RowMapping = Depends(current_user)) -> None:
    """Deletes the key. Its value, scope and managers go with it; nothing is left to clean up."""
    async with async_engine().begin() as conn:
        ak = await _load_managed(conn, user, agent_key_id)
        await conn.execute(delete(agent_keys).where(agent_keys.c.id == ak["id"]))
        await audit(conn, user, "agent key deleted", ak["name"])


class ScopeAdd(BaseModel):
    folder_ids: list[str] = []
    document_ids: list[str] = []


@router.post("/agent-keys/{agent_key_id}/scope", response_model=schemas.AgentKey)
async def add_scope(agent_key_id: str, body: ScopeAdd, user: RowMapping = Depends(current_user)) -> dict:
    """Adds to what the key reads. The caller has to manage each thing they add."""
    async with async_engine().begin() as conn:
        ak = await _load_managed(conn, user, agent_key_id)
        await _add_scope(conn, user, ak, body.folder_ids, body.document_ids)
        return await _agent_dict(conn, ak, user["id"])


@router.delete("/agent-keys/{agent_key_id}/scope/{item_id}", status_code=204)
async def remove_scope(agent_key_id: str, item_id: str, user: RowMapping = Depends(current_user)) -> None:
    """Removes one thing from what the key reads.

    A manager of the key may remove anything; anyone else only a folder or file they manage.
    The last entry can be removed too: searches with the key then fail with an empty-scope
    error."""
    async with async_engine().begin() as conn:
        ak = (await conn.execute(select(agent_keys).where(agent_keys.c.id == agent_key_id))).mappings().first()
        row = (await conn.execute(select(agent_key_scope).where(
            agent_key_scope.c.agent_key_id == agent_key_id, agent_key_scope.c.target_id == item_id,
        ))).mappings().first()
        if not ak or not row:
            raise not_found()
        if not await is_agent_key_manager(conn, user["id"], agent_key_id):
            if row["kind"] == "folder":
                mine = await is_manager(conn, user["id"], item_id)
            else:
                d = (await conn.execute(select(documents).where(documents.c.id == item_id))).mappings().first()
                mine = bool(d) and await is_document_manager(conn, user["id"], d)
            if not mine:
                raise not_found()
        await conn.execute(delete(agent_key_scope).where(
            agent_key_scope.c.agent_key_id == agent_key_id, agent_key_scope.c.target_id == item_id))
        await audit(conn, user, "agent key reads removed", f"{ak['name']} → {row['kind']} {item_id}")


@router.get("/agent-keys/{agent_key_id}/managers", response_model=schemas.PersonRefList)
async def agent_key_managers_list(agent_key_id: str, user: RowMapping = Depends(current_user)) -> dict:
    async with async_engine().connect() as conn:
        await _load_managed(conn, user, agent_key_id)
        rows = (await conn.execute(
            select(users.c.username, users.c.name)
            .join(agent_key_managers, agent_key_managers.c.user_id == users.c.id)
            .where(agent_key_managers.c.agent_key_id == agent_key_id).order_by(users.c.username)
        )).mappings().all()
        return {"items": [dict(r) for r in rows]}


@router.post("/agent-keys/{agent_key_id}/managers", status_code=201, response_model=schemas.PersonRef)
async def add_agent_key_manager(agent_key_id: str, body: schemas.ManagerBody,
                                user: RowMapping = Depends(current_user)) -> dict:
    async with async_engine().begin() as conn:
        ak = await _load_managed(conn, user, agent_key_id)
        target = await person_by_username(conn, body.username)
        await conn.execute(text(
            "INSERT INTO agent_key_managers (agent_key_id, user_id, added_by) VALUES (:a, :u, :b) "
            "ON CONFLICT DO NOTHING"), {"a": ak["id"], "u": target["id"], "b": user["id"]})
        await audit(conn, user, "agent key manager added", f"{ak['name']} ← {target['name']}")
        return {"username": target["username"], "name": target["name"]}


@router.delete("/agent-keys/{agent_key_id}/managers/{username}", status_code=204)
async def remove_agent_key_manager(agent_key_id: str, username: str,
                                   user: RowMapping = Depends(current_user)) -> None:
    async with async_engine().begin() as conn:
        ak = await _load_managed(conn, user, agent_key_id)
        target = (await conn.execute(select(users).where(users.c.username == username))).mappings().first()
        if not target or not await is_agent_key_manager(conn, target["id"], ak["id"]):
            raise not_found()
        n = await conn.scalar(select(func.count()).select_from(agent_key_managers)
                              .where(agent_key_managers.c.agent_key_id == ak["id"]))
        if n <= 1:
            # A key cannot be left with no manager: to hand it over, add first, then remove.
            raise ApiError(422, "last_manager",
                           "A key can't be left without a manager — add the replacement first, then remove this one")
        await conn.execute(delete(agent_key_managers).where(
            agent_key_managers.c.agent_key_id == ak["id"], agent_key_managers.c.user_id == target["id"]))
        await audit(conn, user, "agent key manager removed", f"{ak['name']} → {target['name']}")


@router.post("/agent-keys/{agent_key_id}/roll", response_model=schemas.AgentKeyWithValue)
async def roll_agent_key(agent_key_id: str, body: schemas.Roll, user: RowMapping = Depends(current_user)) -> dict:
    """Issues a new value. The old one stops working after expire_old (at once with `now`).

    A revoked key gets a new value here too."""
    async with async_engine().begin() as conn:
        ak = await _load_managed(conn, user, agent_key_id)
        value, fresh = await rolled(conn, agent_keys, ak, "sgk_s_", body.expire_old,
                                     {"issued_by": user["id"], "issued_at": func.now(), "last_used_at": None})
        await audit(conn, user, "key rolled",
                    f"{ak['name']}: {ak['masked'] or '(none)'} → {fresh['masked']}, old one ends "
                    + ("now" if body.expire_old == "now" or not ak["masked"] else f"in {body.expire_old}"))
        ak = (await conn.execute(select(agent_keys).where(agent_keys.c.id == ak["id"]))).mappings().first()
        return {**await _agent_dict(conn, ak, user["id"]), "value": value}


@router.delete("/agent-keys/{agent_key_id}/previous", status_code=204)
async def end_agent_key_previous(agent_key_id: str, user: RowMapping = Depends(current_user)) -> None:
    """Ends the old value now, for when its last_used_at shows that every caller has moved over."""
    async with async_engine().begin() as conn:
        ak = await _load_managed(conn, user, agent_key_id)
        await end_previous(conn, agent_keys, ak, user, ak["name"])
