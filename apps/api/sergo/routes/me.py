"""The caller: who am I, my name and updates by mail, my storage, my password."""

import asyncio

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping, func, select

from .. import schemas
from ..access import auth, enforcement
from ..access.accounts import public_user
from ..access.principal import Principal, bearer
from ..core import settings
from ..core.db import async_engine, folders, users
from ..core.errors import ApiError
from ..documents import uploads
from ..public_api import ACCOUNT, errors
from .deps import current_principal, current_user

router = APIRouter(prefix="/v1")


@router.get("/me", response_model=schemas.Me, tags=[ACCOUNT], summary="Who is calling",
            responses=errors(),
            description="The key you called with: its type, its access and, for an agent key, its name. A quick "
                        "way to check that a key works.")
async def me(p: Principal = Depends(current_principal)) -> dict:
    """Returns the current principal: a person (login token) or a key. A key sees itself masked."""
    if p.kind == "user":
        return {"user": public_user(p.user), "key": None}
    k = p.key
    return {"user": None, "key": {
        "type": k["type"], "access": k["access"], "masked": k["masked"],
        "agent_key": {"id": k["agent_key_id"], "name": k["agent_key_name"]} if k["agent_key_id"] else None,
    }}


class MePatch(schemas.Patch):
    name: str = Field(schemas.NOT_SENT, max_length=80)
    subscribed: bool = schemas.NOT_SENT


@router.patch("/me", response_model=schemas.Me)
async def patch_me(body: MePatch, user: RowMapping = Depends(current_user)) -> dict:
    """Updates my display name and updates by email. The title is for an admin to set.

    Name: lets a person who signed up by email code without a name stop showing up as their
    address. The personal root is renamed with it, for the same reason as in an admin's edit:
    the path "<name>'s documents" and the audit log stay in step. An installation that requires
    a name (require_name) refuses an empty one; elsewhere an empty name becomes the username.

    Updates by email: turning them on records the time as consent, turning them off clears it.
    Both are audited, as the record of when consent was given and withdrawn."""
    # BEFORE_NEW_PASSWORD matches by path only, so this PATCH is open along with the GET.
    # Edits have to wait for the new password.
    if user["password_change_required"]:
        raise ApiError(403, "password_change_required", "Set a new password first")
    async with async_engine().begin() as conn:
        if body.name is not None:
            name = body.name.strip()
            if not name and (await settings.current(conn))["require_name"]:
                raise ApiError(422, "name_required", "Enter your name")
            name = name or user["username"]
            if name != user["name"]:
                await conn.execute(users.update().where(users.c.id == user["id"]).values(name=name))
                await conn.execute(folders.update().where(
                    folders.c.personal, folders.c.created_by == user["id"]).values(name=name))
                await enforcement.audit(conn, user, "user renamed", f"{user['name']} → {name}")
        if body.subscribed is not None and body.subscribed != (user["subscribed_at"] is not None):
            await conn.execute(users.update().where(users.c.id == user["id"])
                               .values(subscribed_at=func.now() if body.subscribed else None))
            turned = "on" if body.subscribed else "off"
            await enforcement.audit(conn, user, f"updates by email turned {turned}", user["username"])
        row = (await conn.execute(select(users).where(users.c.id == user["id"]))).mappings().first()
    return {"user": public_user(row), "key": None}


@router.get("/me/storage", response_model=schemas.StorageUse, tags=[ACCOUNT], summary="Storage use",
            responses=errors(404),
            description="How much the key's owner has uploaded, and the limits that apply. Personal keys only — "
                        "an agent key gets 404.")
async def my_storage(p: Principal = Depends(current_principal)) -> dict:
    """Returns the total size of the originals I uploaded and the limits.

    Open to personal keys too: an uploader checks how much room is left."""
    if p.user is None:
        raise ApiError(404, "not_found", "Not found, or not yours to see — the two are deliberately indistinguishable")
    async with async_engine().connect() as conn:
        max_file, total = await uploads.limits_for(conn, p.user)
        used = await uploads.used_bytes(conn, p.user["id"])
    return {"used_bytes": used, "limit_bytes": total, "max_file_bytes": max_file}


class ChangePassword(BaseModel):
    current_password: str = ""  # empty for a person with no password (signs in by email code)
    new_password: str


@router.post("/me/password", status_code=204)
async def change_password(body: ChangePassword, request: Request,
                          user: RowMapping = Depends(current_user)) -> None:
    """Changes my own password; the current password is required.

    Sessions elsewhere end and only this one stays. This also clears password_change_required
    for a person who signed in with a password someone else set.

    A person with no password (signs in by email code only) sets a first password without a
    current one: the session that proved the address by code is taken to be that person.

    A wrong current password is 422, not 401: the console reads 401 as "session ended" and
    sends the person to sign in."""
    if len(body.new_password) < 8:
        raise ApiError(422, "weak_password", "Password must be at least 8 characters")
    first = user["password_hash"] is None
    if not first:
        if not await asyncio.to_thread(auth.verify_password, user["password_hash"],
                                       body.current_password):
            raise ApiError(422, "wrong_password", "The current password is wrong")
        # Re-entering the assigned password must not count as changing it.
        if body.new_password == body.current_password:
            raise ApiError(422, "same_password", "Pick a new password, not the current one")
    password_hash = await asyncio.to_thread(auth.hash_password, body.new_password)
    async with async_engine().begin() as conn:
        await conn.execute(users.update().where(users.c.id == user["id"])
                           .values(password_hash=password_hash, password_change_required=False))
        await auth.end_sessions(conn, user["id"], bearer(request))
        await enforcement.audit(conn, user, "password set" if first else "password changed",
                                user["username"])
