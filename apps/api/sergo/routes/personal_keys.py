"""Personal keys: a key bound to a person, which reads what that person sees.

It can be narrowed to folders (the intersection with what the person sees), and only an
sgk_uw_ key can write.
"""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import RowMapping, delete, select
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import schemas
from ..access.enforcement import audit
from ..access.key_records import end_previous, iso, new_value, previous, rolled
from ..core.db import async_engine, personal_keys
from ..core.errors import not_found
from ..core.ids import insert_new
from .deps import current_user

router = APIRouter(prefix="/v1")


def _personal_dict(k: RowMapping) -> dict:
    return {"id": k["id"], "access": k["access"], "folder_ids": list(k["folder_ids"] or []), "masked": k["masked"],
            "created_at": iso(k["created_at"]), "last_used_at": iso(k["last_used_at"]), "previous": previous(k)}


async def _own_personal(conn: AsyncConnection, user: RowMapping, key_id: str) -> RowMapping:
    k = (await conn.execute(select(personal_keys).where(personal_keys.c.id == key_id))).mappings().first()
    if not k or k["user_id"] != user["id"]:
        raise not_found()
    return k


class NewPersonalKey(BaseModel):
    access: Literal["read", "read_write"] = "read"  # write access has to be chosen explicitly
    folder_ids: list[str] = []  # optional narrowing: only ever an intersection


@router.get("/personal-keys", response_model=schemas.PersonalKeyList)
async def list_personal_keys(user: RowMapping = Depends(current_user)) -> dict:
    async with async_engine().connect() as conn:
        rows = (await conn.execute(select(personal_keys).where(personal_keys.c.user_id == user["id"])
                                   .order_by(personal_keys.c.created_at))).mappings().all()
    return {"items": [_personal_dict(k) for k in rows]}


@router.post("/personal-keys", status_code=201, response_model=schemas.PersonalKeyWithValue)
async def create_personal_key(body: NewPersonalKey, user: RowMapping = Depends(current_user)) -> dict:
    """Issues a personal key to oneself, without approval.

    It only automates what the person can already do in the console."""
    value, fresh = new_value("sgk_uw_" if body.access == "read_write" else "sgk_u_")
    async with async_engine().begin() as conn:
        kid = await insert_new(conn, personal_keys, {
            "user_id": user["id"], "access": body.access, "folder_ids": list(dict.fromkeys(body.folder_ids)), **fresh})
        await audit(conn, user, "key issued",
                    fresh["masked"] + (" (read and write)" if body.access == "read_write" else ""))
        k = (await conn.execute(select(personal_keys).where(personal_keys.c.id == kid))).mappings().first()
    return {**_personal_dict(k), "value": value}


@router.delete("/personal-keys/{key_id}", status_code=204)
async def delete_personal_key(key_id: str, user: RowMapping = Depends(current_user)) -> None:
    async with async_engine().begin() as conn:
        k = await _own_personal(conn, user, key_id)
        await conn.execute(delete(personal_keys).where(personal_keys.c.id == key_id))
        await audit(conn, user, "key revoked", k["masked"])


@router.post("/personal-keys/{key_id}/roll", response_model=schemas.PersonalKeyWithValue)
async def roll_personal_key(key_id: str, body: schemas.Roll, user: RowMapping = Depends(current_user)) -> dict:
    async with async_engine().begin() as conn:
        k = await _own_personal(conn, user, key_id)
        prefix = "sgk_uw_" if k["access"] == "read_write" else "sgk_u_"
        value, fresh = await rolled(conn, personal_keys, k, prefix, body.expire_old, {"last_used_at": None})
        await audit(conn, user, "key rolled",
                    f"{k['masked']} → {fresh['masked']}, old one ends "
                    + ("now" if body.expire_old == "now" else f"in {body.expire_old}"))
        k = (await conn.execute(select(personal_keys).where(personal_keys.c.id == key_id))).mappings().first()
    return {**_personal_dict(k), "value": value}


@router.delete("/personal-keys/{key_id}/previous", status_code=204)
async def end_personal_key_previous(key_id: str, user: RowMapping = Depends(current_user)) -> None:
    async with async_engine().begin() as conn:
        k = await _own_personal(conn, user, key_id)
        await end_previous(conn, personal_keys, k, user, k["masked"])
