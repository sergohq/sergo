"""Approvals: reserving credits, and the waiting requests of uploads made with a key.

Process in the processing dialog and an upload with a key take the same path: count the pages
(measure.measure_one), reserve the estimate of the rows that use a model while holding a lock on
the account row (reserve), and submit the process job. `estimates` finds the tokens per page of an
estimate by (model, processor). An office file uploaded with a key has no estimate until it
is measured, so `deferred_approvals` records "approve on these terms once measured" and `loop`
picks it up through decide_pending.
"""

import logging

from sqlalchemy import RowMapping, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor import queue

from ..access.enforcement import counted
from ..core import settings
from ..core.db import async_engine, deferred_approvals, documents, users
from ..core.errors import ApiError
from . import ai_models, credits, estimates, measure, presets

log = logging.getLogger(__name__)

EVERY_SECONDS = 5  # between two rounds of deciding (the timer is in app.py)


class OverLimit(ApiError):
    """The estimate is over the max_credits the upload set.

    The rejected request keeps the estimate, to show how far the limit would have to be raised.
    """

    def __init__(self, message: str, estimate: int) -> None:
        super().__init__(422, "over_max_credits", message)
        self.estimate = estimate


async def reserve(conn: AsyncConnection, user: RowMapping, docs, plans: dict, model,
                  *, limit: int | None = None) -> dict[str, queue.Billing]:
    """Reserves the estimate of the rows that use a model.

    Locks the account row and rejects the whole request when the balance is negative, the
    available balance is short, or the total is over `limit`. Estimate = pages × tokens per page
    of (model, processor) × billed price (cost + margin). The jobs are submitted in the same
    transaction, so a rejection leaves nothing behind. Free rows do not come through here.
    """
    ai = [d for d in docs if plans[d["id"]].work and plans[d["id"]].work.model]
    if not ai:
        return {}
    prices = await credits.prices(conn, model.id)
    each: dict[str, int] = {}
    per: dict[str, estimates.PerPage] = {}
    for d in ai:
        m = await measure.measure_one(conn, d)
        if m["status"] != "done":
            raise ApiError(422, "not_measured",
                           f"“{d['name']}” isn't measured yet — " + (m["reason"] or "wait for its page count"))
        pid = plans[d["id"]].processor_id
        if pid not in per:
            per[pid] = await estimates.per_page(conn, model.id, pid)
        each[d["id"]] = credits.estimate(m["page_count"], per[pid].input, per[pid].output,
                                         prices.input_price, prices.output_price)
    total = sum(each.values())
    acct = await credits.account(conn, user["id"], lock=True)
    unit = (await settings.current(conn))["credit_unit"]
    if limit is not None and total > limit:
        raise OverLimit(f"The estimate {credits.money(total, unit, precise=True)} is over max_credits "
                        f"{credits.money(limit, unit, precise=True)}", total)
    if acct["balance"] < 0:
        raise ApiError(422, "negative_balance",
                       f"Your balance is {credits.money(acct['balance'], unit)} — AI processing waits until it's topped up")
    available = acct["balance"] - acct["reserved"]
    if available < total:
        raise ApiError(422, "insufficient_credits",
                       f"This needs about {credits.money(total, unit)} and you have {credits.money(available, unit)} "
                       "available — set some files to Basic, or ask an admin for credits")
    await credits.post(conn, user["id"], "reserve", reserved=total, actor=user,
                       note=f"{counted(len(ai), 'file')} with {model.id}")
    return {did: queue.Billing(user["id"], amount, prices.input_price, prices.output_price,
                               prices.input_cost, prices.output_cost)
            for did, amount in each.items()}


# ── Waiting requests of uploads made with a key ────────────────────

async def request(conn: AsyncConnection, user: RowMapping, document_id: str, preset: str, model_id: str,
                  max_credits: int) -> str:
    """Records a waiting request for a file uploaded to a row that uses a model.

    Once the file is measured, it is approved if the estimate is within `max_credits` and the
    balance covers it. A PDF is decided right away. An office file stays `measuring` until `loop`
    picks it up. Returns the status after the first decision.
    """
    await conn.execute(deferred_approvals.insert().values(
        document_id=document_id, billed_to=user["id"], preset_id=preset, model_id=model_id,
        max_credits=max_credits, status="measuring"))
    return await decide(conn, document_id)


async def decide(conn: AsyncConnection, document_id: str) -> str:
    """Decides one waiting request and returns its status afterwards.

    A request still being measured is left alone. Otherwise it becomes approved or rejected.
    """
    req = (await conn.execute(select(deferred_approvals)
                              .where(deferred_approvals.c.document_id == document_id)
                              .with_for_update())).mappings().first()
    if req is None or req["status"] != "measuring":
        return req["status"] if req else "none"
    d = (await conn.execute(select(documents).where(documents.c.id == document_id))).mappings().first()
    user = (await conn.execute(select(users).where(users.c.id == req["billed_to"]))).mappings().first()

    async def finish(status: str, reason: str | None = None, estimate: int | None = None) -> str:
        await conn.execute(update(deferred_approvals).where(deferred_approvals.c.document_id == document_id)
                           .values(status=status, reason=reason, estimate=estimate, decided_at=func.now()))
        return status

    if d is None or d["deleted_at"] is not None or user is None:
        return await finish("rejected", "The document or its owner is gone")
    m = await measure.measure_one(conn, d)
    if m["status"] in ("queued", "running"):
        return "measuring"
    if m["status"] == "failed":
        return await finish("rejected", m["reason"])
    model = await ai_models.model_choice(conn, req["model_id"])
    if model is None:
        return await finish("rejected", f"Model {req['model_id']} is turned off or gone")
    plan = await presets.plan(conn, document_id, req["preset_id"], model)
    if plan.work is None:
        return await finish("rejected", plan.reason)
    try:
        async with conn.begin_nested():
            bills = await reserve(conn, user, [d], {document_id: plan}, model, limit=req["max_credits"])
            await presets.submit(conn, document_id, plan, bills.get(document_id))
    except OverLimit as exc:
        return await finish("rejected", exc.message, exc.estimate)
    except ApiError as exc:
        return await finish("rejected", exc.message)
    except queue.AlreadyProcessing:
        return await finish("rejected", "Already processing")
    return await finish("approved", estimate=bills[document_id].reserved if bills else 0)


async def decide_pending(limit: int = 50) -> int:
    """Looks again at requests that were waiting for measurement. Returns how many were decided."""
    eng = async_engine()
    async with eng.connect() as conn:
        ids = (await conn.execute(select(deferred_approvals.c.document_id)
                                  .where(deferred_approvals.c.status == "measuring")
                                  .order_by(deferred_approvals.c.created_at).limit(limit))).scalars().all()
    decided = 0
    for doc_id in ids:
        async with eng.begin() as conn:
            if await decide(conn, doc_id) != "measuring":
                decided += 1
    if decided:
        log.info("decided %d waiting request(s)", decided)
    return decided
