"""Submitting a document for processing. The API calls this when a user approves."""

import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor import registry
from sergo_processor.queue._common import UNFINISHED, J
from sergo_processor.queue.renditions import request_rendition
from sergo_processor.registry import NoProcessor
from sergo_processor.tables import processor_jobs

log = logging.getLogger(__name__)


class AlreadyProcessing(Exception):
    """The document has an unfinished process job, so a new one is refused. To stop the running
    one, use cancel_document."""


@dataclass(frozen=True)
class ModelChoice:
    """The model a job runs with, looked up by the API in its `models` table. The concurrency
    limit and 429 wait are copied along, so neither claim nor the processor reads the API's
    tables."""

    id: str
    provider: str
    api: str
    endpoint: str | None
    name: str
    max_concurrency: int
    retry_seconds: int
    key: str | None = field(default=None, repr=False)  # sealed provider key


@dataclass(frozen=True)
class Work:
    """What a process job runs with. The API decides it from the preset rule and the processor
    defaults. The job row copies it and does not depend on the preset afterwards.

    `read_as` is the format to read. None, or the original's own format, means the original.
    Anything else means the rendition in that format. `options` is the complete set of values to
    use (processor defaults overridden by the rule). The processor validates it after claiming.
    `model` is set only for processors that use a model.
    """

    processor_id: str
    read_as: str | None = None
    options: dict[str, Any] | None = None
    model: ModelChoice | None = None


@dataclass(frozen=True)
class Billing:
    """What the API decided to charge at approval, copied onto the job row. Amounts and the ledger
    are the API's concern. This package only stores the numbers.

    Prices are micro-units of the display currency per 1M tokens. `price` is what is charged
    (margin included) and `cost` is what the provider charges.
    """

    billed_to: str
    reserved: int
    input_price: int
    output_price: int
    input_cost: int
    output_cost: int


async def submit(
    conn: AsyncConnection, document_id: str, work: Work | None, *, preset_id: str | None = None,
    reason: str | None = None, billing: Billing | None = None,
) -> int:
    """Inserts one process job for the document and returns its id.

    The API calls this on approval, in the same transaction as its writes to `documents`. `work`
    says what to run. `preset_id` only names the preset in the history.

    1. An unfinished process job raises AlreadyProcessing. The old job is never cancelled
       silently: when two people approve the same file only one job runs, and the later approval
       does not replace work the earlier one is paying for. Finished jobs stay as history.
    2. Reading a format other than the original's requests that rendition. A rendition depends
       only on the original, so an existing one is reused.
    3. The row is `queued` when the rendition exists and `waiting` while it is being made.

    When `work` is None (no rule for the format, for example) the job is inserted as `failed` with
    `reason` instead of raising, so the document shows the failure and its cause. A processor that
    is down is not a failure: the job waits as `queued`.
    """
    doc = (
        await conn.execute(
            # Locks the row so concurrent approvals of one document pass the check below in turn.
            text("SELECT name, content_type FROM documents WHERE id = :id FOR UPDATE"),
            {"id": document_id},
        )
    ).first()
    if doc is None:
        raise LookupError(f"document {document_id} does not exist")

    busy = (
        await conn.execute(
            select(J.id).where(
                J.document_id == document_id, J.kind == "process", J.status.in_(UNFINISHED)
            )
        )
    ).first()
    if busy is not None:
        raise AlreadyProcessing(document_id)

    try:
        ext = registry.format_of(doc.name, doc.content_type)
    except NoProcessor as exc:
        return await _insert_failed(conn, document_id, work, preset_id, str(exc))
    if work is None:
        return await _insert_failed(
            conn, document_id, None, preset_id, reason or f"No way to process .{ext}")

    fmt = work.read_as if work.read_as not in (None, ext) else None
    status, error = "queued", None
    if fmt is not None:
        state, error = await request_rendition(conn, document_id, ext, fmt)
        status = {"ready": "queued", "pending": "waiting"}.get(state, "failed")
    job_id = await _insert(
        conn, document_id, "process", work.processor_id, preset_id=preset_id,
        rendition_format=fmt, options=work.options, status=status, error=error, model=work.model,
        billing=billing,
    )
    log.info(
        "document %s: %s job %d for %s (%s)",
        document_id, status, job_id, work.processor_id, preset_id or "no preset",
    )
    return job_id


async def _insert_failed(
    conn: AsyncConnection, document_id: str, work: Work | None, preset_id: str | None, error: str
) -> int:
    """Records a job that cannot run as a `failed` row, so the document shows the cause."""
    log.warning("document %s: %s", document_id, error)
    return await _insert(
        conn, document_id, "process", work.processor_id if work else None,
        preset_id=preset_id, status="failed", error=error,
    )


async def _insert(
    conn: AsyncConnection,
    document_id: str,
    kind: str,
    processor_id: str | None,
    *,
    preset_id: str | None = None,
    rendition_format: str | None = None,
    options: dict[str, Any] | None = None,
    status: str = "queued",
    error: str | None = None,
    model: ModelChoice | None = None,
    billing: Billing | None = None,
) -> int:
    values: dict[str, Any] = {
        "document_id": document_id,
        "kind": kind,
        "processor_id": processor_id,
        "preset_id": preset_id,
        "rendition_format": rendition_format,
        "options": options,
        "status": status,
        "error": error,
    }
    if billing is not None:
        values.update(
            billed_to=billing.billed_to, reserved=billing.reserved,
            input_price=billing.input_price, output_price=billing.output_price,
            input_cost=billing.input_cost, output_cost=billing.output_cost,
        )
    if model is not None:
        values.update(
            model_id=model.id, model_provider_id=model.provider, model_api=model.api,
            model_endpoint=model.endpoint, provider_model=model.name, model_api_key=model.key,
            model_max_concurrency=model.max_concurrency, model_retry_seconds=model.retry_seconds,
        )
    if status == "failed":
        values["finished_at"] = func.now()
    result = await conn.execute(processor_jobs.insert().values(**values).returning(J.id))
    return result.scalar_one()
