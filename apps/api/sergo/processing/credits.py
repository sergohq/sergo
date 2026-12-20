"""Credits: accounts, the ledger, reserving on approval, and settling finished jobs.

An amount is one integer in micro units (millionths of the display unit). Model prices use the
same unit, per 1M tokens, and the billed price is the cost plus the margin. A process job row
holds only tokens and a snapshot of the prices. The amount is computed here, so the credit rules
live only in the api.

An account row (`credit_accounts`) is a cache of the sum of the ledger (`credit_entries`). Every
change locks that row FOR UPDATE and adds one ledger line in the same transaction, so one
person's approvals, settlements and grants run one after another. Only jobs that have ended and
that their processor has let go of are settled, one short transaction each: a failed job costs
nothing, a cancelled job costs what was used before it stopped, a finished job costs all it used.
"""

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor import queue

from ..core import settings
from ..core.db import async_engine, credit_accounts, credit_entries, models

log = logging.getLogger(__name__)

MICRO = 1_000_000
# Interval of the settling loop
EVERY_SECONDS = 5


def charge(cost: int, margin_percent: int) -> int:
    """Returns the billed price: the cost plus the margin, rounded once to an integer."""
    return (cost * (100 + margin_percent) + 50) // 100


def cost_of(input_tokens: int, output_tokens: int, input_price: int, output_price: int) -> int:
    """Returns tokens × price per 1M tokens, in micro units.

    Rounded once per job: rounding each page would add up the errors.
    """
    return (input_tokens * input_price + output_tokens * output_price + MICRO // 2) // MICRO


def estimate(pages: int, input_tokens_per_page: int, output_tokens_per_page: int, input_price: int,
             output_price: int) -> int:
    return cost_of(pages * input_tokens_per_page, pages * output_tokens_per_page, input_price, output_price)


@dataclass(frozen=True)
class Prices:
    """One model's prices per 1M tokens, in micro units. Price is what is billed: cost + margin."""

    input_price: int
    output_price: int
    input_cost: int
    output_cost: int


async def prices(conn: AsyncConnection, model_id: str) -> Prices:
    row = (await conn.execute(
        select(models.c.input_cost, models.c.output_cost, models.c.margin_percent)
        .where(models.c.id == model_id))).one()
    margin = row.margin_percent if row.margin_percent is not None else \
        (await settings.current(conn))["margin_percent"]
    return Prices(charge(row.input_cost, margin), charge(row.output_cost, margin),
                  row.input_cost, row.output_cost)


async def account(conn: AsyncConnection, user_id: str, *, lock: bool = False):
    """Returns the person's account row, creating it with a zero balance if missing.

    A person added after the accounts were set up has no row yet. `lock` adds FOR UPDATE.
    """
    await conn.execute(insert(credit_accounts).values(user_id=user_id)
                       .on_conflict_do_nothing(index_elements=[credit_accounts.c.user_id]))
    q = select(credit_accounts).where(credit_accounts.c.user_id == user_id)
    return (await conn.execute(q.with_for_update() if lock else q)).mappings().one()


async def post(conn: AsyncConnection, user_id: str, kind: str, *, balance: int = 0, reserved: int = 0,
               job_id: int | None = None, document_id: str | None = None,
               actor: Mapping[str, Any] | None = None, note: str | None = None) -> None:
    """Changes the account row and adds one ledger line.

    The caller must already hold the lock from account(lock=True). `actor` is the `users` row of
    whoever granted, adjusted or approved, or None when the system does it, as in settling.
    """
    await conn.execute(
        update(credit_accounts).where(credit_accounts.c.user_id == user_id).values(
            balance=credit_accounts.c.balance + balance,
            reserved=credit_accounts.c.reserved + reserved,
            updated_at=func.now()))
    await conn.execute(insert(credit_entries).values(
        user_id=user_id, kind=kind, delta_balance=balance, delta_reserved=reserved,
        job_id=job_id, document_id=document_id, actor_id=actor["id"] if actor else None,
        actor=actor["name"] if actor else None, note=note))


async def grant_signup(conn: AsyncConnection, user_id: str) -> None:
    """Gives a new account the install's sign-up credit (`signup_credit`), if there is one.

    Called once, where an account becomes active. Bringing a deactivated account back is not a
    sign-up and gets nothing.
    """
    micro = round((await settings.current(conn))["signup_credit"] * MICRO)
    if micro <= 0:
        return
    await account(conn, user_id, lock=True)
    await post(conn, user_id, "grant", balance=micro, note="Sign-up credit")


def money(micro: int, unit: str, *, precise: bool = False) -> str:
    """Formats a ledger amount for people, in error messages and the audit log.

    The console formats amounts on screen by the same rules. `precise` is for messages that
    compare two amounts: a value too small for the usual decimals is shown to two significant
    digits, so the message never reads "$0.00 is over $0.00".
    """
    # The sign goes before the unit: "-$0.50", not "$-0.50"
    sign, value = ("-" if micro < 0 else ""), abs(micro) / MICRO
    digits = 0 if unit == "₩" else 2
    num = f"{value:,.{digits}f}"
    if precise and 0 < value < 10 ** -digits:
        num = f"{value:,.{1 - math.floor(math.log10(value))}f}".rstrip("0")
    if unit == "₩":
        return f"{sign}₩{num}"
    return f"{sign}{num} cr" if unit == "cr" else f"{sign}{unit}{num}"


async def settle_due(limit: int = 100) -> int:
    """Settles the jobs that are due, one at a time. Returns how many were settled.

    The jobs come from queue.due_for_settling: billed jobs that have ended and that their
    processor has let go of. A `removed` job is a finished job taken out of search, so the usage
    from before the removal (usually a `done` job) is charged. mark_settled runs first, in the
    same transaction as the ledger line, so two api processes never settle a job twice.
    """
    eng = async_engine()
    async with eng.connect() as conn:
        due = await queue.due_for_settling(conn, limit)
    done = 0
    for j in due:
        async with eng.begin() as conn:
            if not await queue.mark_settled(conn, j["id"]):
                continue
            actual = 0 if j["status"] == "failed" else cost_of(
                j["input_tokens"], j["output_tokens"], j["input_price"] or 0, j["output_price"] or 0)
            await account(conn, j["billed_to"], lock=True)
            await post(conn, j["billed_to"], "settle", balance=-actual, reserved=-j["reserved"],
                       job_id=j["id"], document_id=j["document_id"],
                       note=f"{j['status']} — {j['input_tokens']} in / {j['output_tokens']} out tokens")
        done += 1
    if done:
        log.info("settled %d job(s)", done)
    return done
