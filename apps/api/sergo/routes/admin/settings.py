"""Admin › Settings: the installation settings (settings.py).

Each field comes with its current value, the environment variable's value and whether it was
changed.
"""

from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy import RowMapping

from ... import schemas
from ...access.enforcement import audit
from ...core import mail, settings
from ...core.db import async_engine
from ...core.errors import ApiError
from ..deps import require_admin

router = APIRouter(prefix="/v1")


async def _view(conn) -> dict:
    kept = await settings.stored(conn)
    return {"values": await settings.current(conn), "defaults": settings.defaults(),
            "changed": sorted(kept), "mail": mail.enabled()}


@router.get("/admin/settings", response_model=schemas.InstallSettings)
async def get_settings(user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        return await _view(conn)


class SettingsPatch(schemas.Patch):
    """Every field can be null: that goes back to the environment variable's value."""

    signup: Literal["off", "approval", "open"] | None = None
    verify_email: bool | None = None
    sign_in: Literal["password", "email"] | None = None
    require_name: bool | None = None
    people_search: Literal["directory", "exact"] | None = None
    session_hours: int | None = None
    max_file_mb: int | None = None
    user_storage_mb: int | None = None
    original_on_demand: bool | None = None
    trash_days: int | None = None
    audit_days: int | None = None
    credit_unit: Literal["$", "₩", "€", "cr"] | None = None
    margin_percent: int | None = None
    signup_credit: float | None = None


@router.patch("/admin/settings", response_model=schemas.InstallSettings)
async def patch_settings(patch: SettingsPatch, user: RowMapping = Depends(require_admin)) -> dict:
    """Changes only the fields sent; null goes back to the environment variable's value.

    Other fields are left alone."""
    body = patch.sent()
    bad = [why for k, v in body.items() if v is not None and (why := settings.check(k, v))]
    if bad:
        raise ApiError(422, "invalid_setting", "; ".join(dict.fromkeys(bad)))
    async with async_engine().begin() as conn:
        for k, (old, new) in (await settings.save(conn, body)).items():
            await audit(conn, user, "setting changed", f"{k}: {old} → {new}")
        return await _view(conn)
