"""What the queue modules share: column aliases, the claimed Job and the guard on its writes."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor.processor import Model
from sergo_processor.tables import processor_job_parts, processor_jobs, processor_renditions

J = processor_jobs.c
R = processor_renditions.c
P = processor_job_parts.c

# The holder extends every third of the lease, so this must be long enough to survive a run() that
# blocks for a while. contract.Host overrides it from SERGO_PROCESSOR_LEASE.
DEFAULT_LEASE = timedelta(minutes=5)

UNFINISHED = ("waiting", "queued", "running")
# `removed` is a finished job whose result was taken out of search.
FINISHED = ("done", "failed", "cancelled", "removed")

# A finished job keeps no provider key. The holder goes on with the copy it read at claim.
FORGET_KEY: dict[str, Any] = {"model_api_key": None}


@dataclass(frozen=True)
class Job:
    """A claimed job row. JobHandle carries it and passes it to the guarded writes."""

    id: int
    document_id: str
    kind: str
    processor_id: str
    rendition_format: str | None
    options: dict[str, Any] | None
    attempts: int
    max_attempts: int
    claimed_by: str
    model: Model | None = None
    model_retry_seconds: int | None = None


def guard(job: Job):
    """The condition on every write to a claimed job: still running, still held by this job's
    claimer."""
    return (J.id == job.id, J.status == "running", J.claimed_by == job.claimed_by)


async def fail_waiting(conn: AsyncConnection, document_id: str, fmt: str, error: str) -> None:
    """Fails the process jobs waiting for a rendition that will not be made."""
    await conn.execute(
        update(processor_jobs)
        .where(
            J.document_id == document_id,
            J.kind == "process",
            J.status == "waiting",
            J.rendition_format == fmt,
        )
        .values(
            status="failed",
            error=f"Conversion to .{fmt} failed: {error}",
            finished_at=func.now(),
            **FORGET_KEY,
            updated_at=func.now(),
        )
    )
