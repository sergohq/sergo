"""Credits: my balance and history (for a person), and each person's balance with grant, revoke
and adjust (for admins).

The ledger keeps amounts as integer micro-units; here they go out as decimals in the display
unit. A grant, revoke or adjust can carry a note and is also written to audit_log.
"""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping, select

from .. import schemas
from ..access.enforcement import audit
from ..core import settings
from ..core.db import async_engine, credit_entries, documents, users
from ..core.errors import ApiError, not_found
from ..processing import credits
from .deps import current_user, require_admin

router = APIRouter(prefix="/v1")

M = credits.MICRO


async def _account_view(conn, user_id: str, *, entries: int = 50) -> dict:
    acct = await credits.account(conn, user_id)
    rows = (await conn.execute(
        select(credit_entries, documents.c.name.label("document_name"))
        .select_from(credit_entries.outerjoin(documents, documents.c.id == credit_entries.c.document_id))
        .where(credit_entries.c.user_id == user_id)
        .order_by(credit_entries.c.id.desc()).limit(entries))).mappings().all()
    return {
        "unit": (await settings.current(conn))["credit_unit"],
        "balance": acct["balance"] / M, "reserved": acct["reserved"] / M,
        "available": (acct["balance"] - acct["reserved"]) / M,
        "entries": [{
            "id": r["id"], "kind": r["kind"], "delta_balance": r["delta_balance"] / M, "delta_reserved": r["delta_reserved"] / M,
            "document": {"id": r["document_id"], "name": r["document_name"]} if r["document_id"] else None,
            "job_id": r["job_id"], "actor": r["actor"], "note": r["note"],
            "created_at": r["created_at"].astimezone().isoformat(),
        } for r in rows],
    }


@router.get("/me/credits", response_model=schemas.CreditAccount)
async def my_credits(user: RowMapping = Depends(current_user)) -> dict:
    async with async_engine().begin() as conn:
        return await _account_view(conn, user["id"])


@router.get("/admin/users/{user_id}/credits", response_model=schemas.CreditAccount)
async def person_credits(user_id: str, user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().begin() as conn:
        if not (await conn.execute(select(users.c.id).where(users.c.id == user_id))).first():
            raise not_found()
        return await _account_view(conn, user_id, entries=200)


class CreditChange(BaseModel):
    kind: Literal["grant", "revoke", "adjust"]
    amount: float = Field(description="In the display unit. grant · revoke take a positive amount; adjust takes ±")
    note: str = ""


@router.post("/admin/users/{user_id}/credits", status_code=201, response_model=schemas.CreditEntry)
async def change_credits(user_id: str, body: CreditChange, user: RowMapping = Depends(require_admin)) -> dict:
    """Grants, revokes or adjusts a person's credits.

    Locks the account row and adds one ledger entry, which is returned. A revoke can take the
    balance below zero (no AI processing until it is positive again). The note is optional:
    who did it, when and how much is always in the ledger and the audit log.
    """
    note = body.note.strip() or None
    micro = round(body.amount * M)
    if body.kind in ("grant", "revoke") and micro <= 0:
        raise ApiError(422, "invalid_amount", "Grant and revoke take a positive amount")
    if micro == 0:
        raise ApiError(422, "invalid_amount", "The amount is zero")
    delta = -micro if body.kind == "revoke" else micro
    async with async_engine().begin() as conn:
        who = (await conn.execute(select(users.c.name).where(users.c.id == user_id))).first()
        if not who:
            raise not_found()
        await credits.account(conn, user_id, lock=True)
        await credits.post(conn, user_id, body.kind, balance=delta, actor=user, note=note)
        unit = (await settings.current(conn))["credit_unit"]
        await audit(conn, user, f"credits {body.kind}",
                    f"{who.name}: {credits.money(delta, unit)}" + (f" — {note}" if note else ""))
        return (await _account_view(conn, user_id, entries=1))["entries"][0]
