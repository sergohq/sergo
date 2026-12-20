"""Admin › Notices: write, edit and delete notices. All three are audited."""

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import RowMapping, delete, update

from ... import notices as notice_rules
from ... import schemas
from ...access.enforcement import audit
from ...core.db import async_engine, notices
from ...core.errors import not_found
from ...core.ids import insert_new
from ..deps import require_admin

router = APIRouter(prefix="/v1")

Kind = Literal["info", "warning"]
Placement = Literal["popup", "banner", "both"]
Audience = Literal["all", "admins"]


def _utc(t: datetime | None) -> datetime | None:
    """Reads a datetime that comes without a time zone as UTC. The console always sends a Z."""
    return t.replace(tzinfo=timezone.utc) if t and t.tzinfo is None else t


async def _one(conn, notice_id: str) -> dict:
    row = (await conn.execute(notice_rules.with_author().where(notices.c.id == notice_id))).mappings().first()
    if not row:
        raise not_found()
    return notice_rules.admin_view(row)


@router.get("/admin/notices", response_model=schemas.AdminNoticeList)
async def list_notices(user: RowMapping = Depends(require_admin)) -> dict:
    """Lists all notices, ended and not yet started ones included, latest start first."""
    async with async_engine().connect() as conn:
        rows = (await conn.execute(notice_rules.with_author()
                                   .order_by(notices.c.starts_at.desc(), notices.c.created_at.desc()))).mappings()
        return {"items": [notice_rules.admin_view(r) for r in rows]}


class NewNotice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    body: str = ""
    kind: Kind = "info"
    placement: Placement = "both"
    audience: Audience = "all"
    link_url: str | None = None
    link_label: str | None = None
    starts_at: datetime | None = None  # empty: now
    ends_at: datetime | None = None  # empty: until it is deleted


@router.post("/admin/notices", status_code=201, response_model=schemas.AdminNotice)
async def create_notice(body: NewNotice, user: RowMapping = Depends(require_admin)) -> dict:
    values = body.model_dump()
    values["starts_at"] = _utc(values["starts_at"]) or datetime.now(timezone.utc)
    values["ends_at"] = _utc(values["ends_at"])
    values = notice_rules.check(values)
    async with async_engine().begin() as conn:
        nid = await insert_new(conn, notices, {**values, "created_by": user["id"]})
        await audit(conn, user, "notice created", f"{values['title']} ({nid})")
        return await _one(conn, nid)


class NoticePatch(schemas.Patch):
    """A null ends_at removes the end; the current time as ends_at takes the notice down at once."""

    title: str = schemas.NOT_SENT
    body: str = schemas.NOT_SENT
    kind: Kind = schemas.NOT_SENT
    placement: Placement = schemas.NOT_SENT
    audience: Audience = schemas.NOT_SENT
    link_url: str | None = None
    link_label: str | None = None
    starts_at: datetime = schemas.NOT_SENT
    ends_at: datetime | None = None


@router.patch("/admin/notices/{notice_id}", response_model=schemas.AdminNotice)
async def change_notice(notice_id: str, patch: NoticePatch, user: RowMapping = Depends(require_admin)) -> dict:
    """Edits a notice.

    An edit does not show the notice again to people who already read it: to announce
    something again, write a new notice."""
    sent = patch.sent()
    for k in ("starts_at", "ends_at"):
        if k in sent:
            sent[k] = _utc(sent[k])
    async with async_engine().begin() as conn:
        row = (await conn.execute(notices.select().where(notices.c.id == notice_id).with_for_update())
               ).mappings().first()
        if not row:
            raise not_found()
        merged = notice_rules.check({**row, **sent})
        changed = {k: merged[k] for k in merged if k in notices.c and merged[k] != row[k]}
        if changed:
            await conn.execute(update(notices).where(notices.c.id == notice_id).values(**changed))
            await audit(conn, user, "notice changed", f"{merged['title']} ({notice_id}): {', '.join(sorted(changed))}")
        return await _one(conn, notice_id)


@router.delete("/admin/notices/{notice_id}", status_code=204)
async def delete_notice(notice_id: str, user: RowMapping = Depends(require_admin)) -> None:
    async with async_engine().begin() as conn:
        title = (await conn.execute(delete(notices).where(notices.c.id == notice_id).returning(notices.c.title))
                 ).scalar()
        if title is None:
            raise not_found()
        await audit(conn, user, "notice deleted", f"{title} ({notice_id})")
