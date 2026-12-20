"""The tables this package owns. SQLAlchemy Core, with its own MetaData, as in sergo_search.tables.

There are no foreign keys to `documents` or `chunks`: create_all cannot resolve a key across
MetaData objects. Permanent deletion of a document is done by the API's housekeeping, table by
table (README.md, "Table ownership").
"""

from sqlalchemy import (
    ARRAY,
    DDL,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Identity,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    event,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

JOB_KINDS = ("render", "process")
JOB_STATUSES = ("waiting", "queued", "running", "done", "failed", "cancelled", "removed")

# What each processor can do. A container upserts its rows on startup and code fills every column.
# Which processor handles a file is decided by the API's preset rules. Whether a processor is alive
# comes from processor_instances.
processors = Table(
    "processors",
    metadata,
    # task.method (read-pdf.pypdfium2). Never the image name: that is processor_instances.image.
    Column("id", Text, primary_key=True),
    # Processor code version plus the version of its main library (1.1+python-docx1.2.0).
    Column("version", Text, nullable=False),
    # The image that announced last, so an admin can see what to start when nothing is running.
    Column("image", Text, nullable=True),
    # read: reads the original or a rendition into chunks (process job).
    # convert: makes a rendition file (render job).
    Column("kind", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=False, server_default=""),
    # Accepted formats: extensions without the dot.
    Column("input_formats", ARRAY(Text), nullable=False),
    # The format a converter makes. NULL for read.
    Column("output_format", Text, nullable=True),
    # JSON Schema of the options, defaults included. Rule options are validated against it on save.
    Column("options_schema", JSONB, nullable=False, server_default="{}"),
    # Whether it calls a model. Model choice, estimates and credits apply only when it does.
    Column("uses_model", Boolean, nullable=False, server_default=text("false")),
    # Default tokens per page when it uses a model: the last fallback for an estimate, after
    # measured usage and the admin's processing_estimates.
    Column("default_input_tokens_per_page", Integer, nullable=True),
    Column("default_output_tokens_per_page", Integer, nullable=True),
    CheckConstraint("id ~ '^[a-z0-9_-]+[.][a-z0-9_-]+$'", name="ck_processors_id"),
    CheckConstraint("kind IN ('read', 'convert')", name="ck_processors_kind"),
    CheckConstraint(
        "(kind = 'convert') = (output_format IS NOT NULL)", name="ck_processors_output_format"),
)

# Running processes, one row each. Upserted every 60 seconds. A row silent for over a day is
# deleted by another instance's heartbeat. The number of running jobs comes from
# processor_jobs.claimed_by.
processor_instances = Table(
    "processor_instances",
    metadata,
    # hostname:pid, the same value as processor_jobs.claimed_by.
    Column("id", Text, primary_key=True),
    # Image name (baseline).
    Column("image", Text, nullable=False),
    Column("processor_ids", ARRAY(Text), nullable=False),
    # Jobs it runs at once: the sum of its pools' slots.
    Column("slots", Integer, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("last_seen_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

# The job queue and the source of truth for job status. A processor claims only the jobs of its
# own ids, with SKIP LOCKED. A render job makes a rendition and a process job makes chunks.
# Document status comes from process jobs only. `removed` is a finished process job whose result
# was taken out of search (Remove from search). Document status ignores it, like `cancelled`.
processor_jobs = Table(
    "processor_jobs",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("document_id", Text, nullable=False),
    Column("kind", Text, nullable=False, server_default="process"),
    Column("status", Text, nullable=False, server_default="queued"),
    # ── what runs it
    # The key jobs are claimed by. NULL only on a row inserted as failed because no rule matched.
    Column("processor_id", Text, nullable=True),
    # Version of the processor that ran, written when the job ends, successfully or not.
    Column("processor_version", Text, nullable=True),
    # Process job: the preset at approval (the API's processing_presets.id). It only names the
    # preset in the history. The job carries its own copy of everything below. No foreign key, so
    # the history survives the preset. NULL for a job submitted without a preset.
    Column("preset_id", Text, nullable=True),
    # The rendition format this job is about: the one a render job makes, the one a process job
    # reads. NULL means the process job reads the original.
    Column("rendition_format", Text, nullable=True),
    # The complete options to use: processor defaults overridden by the rule. The processor
    # validates them after claiming.
    Column("options", JSONB, nullable=True),
    # Claim order, lower first. 0: someone is waiting (a process job, a PDF requested on screen).
    # 1: a render job queued ahead of need by an estimate. request_rendition raises it to 0 when
    # someone starts waiting.
    Column("priority", Integer, nullable=False, server_default="0"),
    # ── progress
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("max_attempts", Integer, nullable=False, server_default="3"),
    # The instance that claimed it (hostname:pid).
    Column("claimed_by", Text, nullable=True),
    Column("lease_until", DateTime(timezone=True), nullable=True),
    # Retry backoff and 429 waits: not claimable before this time.
    Column("run_after", DateTime(timezone=True), nullable=True),
    Column("error", Text, nullable=True),
    # List of warning strings, written when the job ends. The document's warnings come from here.
    Column("warnings", JSONB, nullable=False, server_default="[]"),
    # ── model: only for processors that use one. A snapshot taken at approval, so the job runs
    # with what was approved even if an admin changes the model later.
    Column("model_id", Text, nullable=True),
    Column("model_provider_id", Text, nullable=True),
    # Adapter: openai | anthropic | gemini. An openai-compatible provider uses openai.
    Column("model_api", Text, nullable=True),
    Column("model_endpoint", Text, nullable=True),
    # The provider's name for the model (models.provider_model).
    Column("provider_model", Text, nullable=True),
    # Provider key, copied sealed at approval and cleared when the job ends.
    Column("model_api_key", Text, nullable=True),
    # The concurrency limit claim enforces and the 429 wait, copied so that nothing here reads the
    # API's models table.
    Column("model_max_concurrency", Integer, nullable=True),
    Column("model_retry_seconds", Integer, nullable=True),
    # ── billing: written by the API at approval (the `billing` of queue.submit). Only price
    # snapshots are stored. The API computes amounts, so the credit rules live in one place. A
    # NULL billed_to means the job is not billed (it uses no model).
    Column("billed_to", Text, nullable=True),
    Column("reserved", BigInteger, nullable=False, server_default="0"),
    # Micro-units per 1M tokens: what is charged (price, margin included) and what the provider
    # charges (cost).
    Column("input_price", BigInteger, nullable=True),
    Column("output_price", BigInteger, nullable=True),
    Column("input_cost", BigInteger, nullable=True),
    Column("output_cost", BigInteger, nullable=True),
    # Set by the API's billing loop through queue.mark_settled.
    Column("settled_at", DateTime(timezone=True), nullable=True),
    # Usage, added part by part with no status guard, so a part that ran after a cancellation
    # still counts.
    Column("input_tokens", Integer, nullable=False, server_default="0"),
    Column("output_tokens", Integer, nullable=False, server_default="0"),
    # ── times
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("started_at", DateTime(timezone=True), nullable=True),
    Column("finished_at", DateTime(timezone=True), nullable=True),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint(
        "status IN ('waiting', 'queued', 'running', 'done', 'failed', 'cancelled', 'removed')",
        name="ck_processor_jobs_status",
    ),
    CheckConstraint("kind IN ('render', 'process')", name="ck_processor_jobs_kind"),
    # For claim. Partial on queued, so finished rows piling up do not slow it down.
    Index(
        "ix_processor_jobs_claim",
        "processor_id",
        "id",
        postgresql_where=text("status = 'queued'"),
    ),
    # For the document screen (lateral join on the latest job), cancel and purge.
    Index("ix_processor_jobs_document", "document_id", text("id DESC")),
    # For the API's billing loop, which looks for jobs to settle every few seconds. Holds only
    # unsettled billed jobs, so it stays small as history grows.
    Index(
        "ix_processor_jobs_unsettled",
        "id",
        postgresql_where=text("billed_to IS NOT NULL AND settled_at IS NULL"),
    ),
    # For reclaiming expired leases.
    Index(
        "ix_processor_jobs_lease",
        "lease_until",
        postgresql_where=text("status = 'running'"),
    ),
    # One unfinished render job per (document, format), however many requests overlap.
    Index(
        "ux_processor_jobs_render",
        "document_id",
        "rendition_format",
        unique=True,
        postgresql_where=text("kind = 'render' AND status IN ('queued', 'running')"),
    ),
)

# Renditions: the original converted into another format. A rendition depends only on the
# original, so there is one per document and format. The table holds results only. A conversion
# in progress or failed is told by its render job.
processor_renditions = Table(
    "processor_renditions",
    metadata,
    Column("document_id", Text, primary_key=True),
    Column("format", Text, primary_key=True),
    # Storage key. On a row that points at the original, the document's original_path.
    Column("path", Text, nullable=False),
    # Only for formats with pages (pdf). Estimates for model jobs are based on it.
    Column("page_count", Integer, nullable=True),
    # The converter that made it and its version. NULL when the row points at the original.
    Column("processor_id", Text, nullable=True),
    Column("processor_version", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

# Parts: the intermediate results of a read processor (pages, slides, sheets, sections). A
# processor that uses a model records each part through ctx.progress, and a retry skips the parts
# already there. Measured estimates are computed from them. Only the parts of each document's last
# two successful jobs are kept: the API's housekeeping deletes the rest (queue.prune_parts).
processor_job_parts = Table(
    "processor_job_parts",
    metadata,
    Column("job_id", BigInteger, primary_key=True),
    # A sequence number chosen by the processor: the page number for a PDF.
    Column("part", Integer, primary_key=True),
    # The page number as the original shows it, or NULL.
    Column("page", Integer, nullable=True),
    Column("text", Text, nullable=False),
    Column("input_tokens", Integer, nullable=False, server_default="0"),
    Column("output_tokens", Integer, nullable=False, server_default="0"),
    Column("warnings", JSONB, nullable=False, server_default="[]"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)


# Notifies on channel processor_jobs, with the processor_id as payload, when a job becomes
# claimable: a row turns queued (submitted, rendition ready, retry, reclaim) or leaves running
# (the model's concurrency limit frees up). It is only a hint to wake the loop, and polling picks
# up whatever is missed. Postgres merges identical payloads within a transaction.
#
# This is the original. Production databases get the same statements from an alembic revision of
# the API, so a change here needs a new revision there. The statements are separate because the
# driver's extended protocol runs one statement per execution.
NOTIFY_CHANNEL = "processor_jobs"
NOTIFY_DDL = (
    """
CREATE OR REPLACE FUNCTION notify_processor_jobs() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status = 'queued'
       OR (TG_OP = 'UPDATE' AND OLD.status = 'running' AND NEW.status <> 'running') THEN
        PERFORM pg_notify('processor_jobs', NEW.processor_id);
    END IF;
    RETURN NULL;
END $$
""",
    """
CREATE OR REPLACE TRIGGER processor_jobs_notify AFTER INSERT OR UPDATE OF status ON processor_jobs
    FOR EACH ROW EXECUTE FUNCTION notify_processor_jobs()
""",
)

for _stmt in NOTIFY_DDL:
    event.listen(processor_jobs, "after_create", DDL(_stmt))
