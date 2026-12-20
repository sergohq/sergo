"""The job queue: the `processor_jobs` table and everything that changes it.

The table is the source of truth for job status. There are two kinds of job. A render job converts
the original into another format and produces a rendition (`processor_renditions`). A process job
reads the original or a rendition and produces chunks. A document's processing status comes from
its process jobs only.

    submit      the API puts a document in the queue on approval
    renditions  requesting a rendition, and reading what exists
    worker      a processor claims a job, keeps it alive, records parts and ends it
    reclaim     taking back running jobs whose holder is gone
    documents   the API cancels, removes from search or purges a document's jobs
    billing     what the API's billing and estimates read
    overview    the queue as the admin screen shows it

How the pieces fit:

- claim selects a `queued` row of the caller's processors with `FOR UPDATE SKIP LOCKED` and, in
  the same statement, sets it `running` with `claimed_by` and `lease_until`. That statement is the
  whole transaction, so no lock is held while a job runs.
- Every later write by the holder is conditional on id, status and `claimed_by`. Zero rows means
  the row changed underneath: the job was cancelled, or its lease expired and another instance
  claimed it. The holder then stops and discards its result.
- Cancelling sets `cancelled` and keeps the row, because the work done so far, and its cost, must
  stay on record. The holder notices on its next write and calls release().
- A process job whose rendition does not exist yet starts as `waiting`. The render job that makes
  the rendition moves it to `queued` in the same transaction (finish_render).

Functions that take `db` (an engine) open and commit their own short transaction. Functions that
take `conn` must join the caller's transaction: submit, request_rendition, cancel_document and
purge_document run with the API's writes to `documents`, finish with the chunk writes, and
remove_processor with the API's audit record.
"""

from sergo_processor.queue._common import DEFAULT_LEASE, FINISHED, UNFINISHED, Job
from sergo_processor.queue.billing import (
    due_for_settling,
    mark_settled,
    prune_parts,
    recent_part_tokens,
)
from sergo_processor.queue.documents import (
    cancel_document,
    purge_document,
    remove_processor,
    remove_results,
)
from sergo_processor.queue.overview import overview
from sergo_processor.queue.reclaim import reclaim_gone, reclaim_own
from sergo_processor.queue.renditions import (
    converter_changed,
    note_pages,
    rendition,
    rendition_path,
    request_rendition,
)
from sergo_processor.queue.submit import AlreadyProcessing, Billing, ModelChoice, Work, submit
from sergo_processor.queue.worker import (
    cancel_claimed,
    claim,
    defer,
    extend,
    fail,
    finish,
    finish_render,
    job_parts,
    next_due,
    record_part,
    release,
)

__all__ = [
    "DEFAULT_LEASE",
    "FINISHED",
    "UNFINISHED",
    "AlreadyProcessing",
    "Billing",
    "Job",
    "ModelChoice",
    "Work",
    "cancel_claimed",
    "cancel_document",
    "claim",
    "converter_changed",
    "defer",
    "due_for_settling",
    "extend",
    "fail",
    "finish",
    "finish_render",
    "job_parts",
    "mark_settled",
    "next_due",
    "note_pages",
    "overview",
    "prune_parts",
    "purge_document",
    "recent_part_tokens",
    "reclaim_gone",
    "reclaim_own",
    "record_part",
    "release",
    "remove_processor",
    "remove_results",
    "rendition",
    "rendition_path",
    "request_rendition",
    "submit",
]
