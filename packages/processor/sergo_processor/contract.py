"""The contract every processor image keeps (docs/contract.md).

    Host       one running process: announce, heartbeat, reclaim, claim, leave
    JobHandle  one claimed job: the file to read, lease extension, parts, and every way to end it

JobHandle is the only way to change a job row, and each of its writes is guarded by
`id, running, claimed_by`. A write that matches no row means the job was cancelled or its lease
passed to another instance, so it raises Lost: the caller discards the result and calls release().
Following this shape, a job never stays `running` forever, a cancelled job never writes its result,
and chunks never disagree with the job status.

What runs where, how many at once, and when to claim or stop is up to the image: its main.py holds a
Host and writes its own loop. join() starts a task for the heartbeat and reclaim, so the loop only
claims and stops.
"""

import asyncio
import logging
import os
import shutil
import socket
import tempfile
from collections.abc import Awaitable, Iterable, Sequence
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from typing import Self, TypeVar

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from sergo_processor import output, page_numbers, queue, registry
from sergo_processor.processor import Document, PartResult
from sergo_processor.queue import Job
from sergo_processor.registry import Announcement
from sergo_processor.split import Piece
from sergo_processor.storage import Store, derived_key, open_store, put_file

log = logging.getLogger(__name__)

T = TypeVar("T")

# Wait before the n-th retry of a failure worth retrying. The last value repeats. A reclaimed job
# waits the first value. Part of the contract, not of an image: users see it as how failures behave.
RETRY_BACKOFF = (timedelta(seconds=30), timedelta(minutes=2), timedelta(minutes=10))
# Parent of the per-job workdirs: local disk, outside the store.
WORK_DIR = Path(tempfile.gettempdir()) / "sergo-jobs"
# Wait after a 429 that carries no retry-after, for a model with no wait of its own.
RATE_LIMIT_WAIT = timedelta(seconds=30)
# Three beats fit in registry.STALE_SECONDS. A longer interval means fewer writes, at the cost of
# showing a dead instance as online for longer.
HEARTBEAT = timedelta(seconds=60)
# Default cap on DB connections per process. Jobs hold a connection only briefly, so far fewer are
# in use than there are slots. Keeping the cap small lets the total stay under Postgres
# max_connections as replicas are added. A job that waits over 30 seconds for one is retried.
DB_POOL = 4


class Lost(Exception):
    """A guarded write matched no row: the job was cancelled or its lease passed to another
    instance. Discard the result and call release()."""


class Host:
    """One process that serves processors. Its id (hostname:pid) is the `claimed_by` of its job rows
    and the id of its instance row.

    Order: join() announces and starts the heartbeat, claim() on every wakeup, and on shutdown
    leave() once the running jobs have ended. Used with `async with`, it stops the heartbeat and
    disposes of the DB engine on exit, even after a failure.

    The heartbeat task also reclaims. It runs apart from the loop, so the instance still shows as
    alive while the loop sleeps or blocks, and reclaiming does not repeat on every wakeup.
    """

    def __init__(
        self, db: AsyncEngine, store: Store, *, image: str,
        work_dir: Path = WORK_DIR,
        lease: timedelta = queue.DEFAULT_LEASE,
        retry_backoff: tuple[timedelta, ...] = RETRY_BACKOFF,
    ) -> None:
        self.db = db
        self.store = store
        self.work_dir = work_dir
        self.image = image
        self.lease = lease
        self.retry_backoff = retry_backoff
        self.id = f"{socket.gethostname()}:{os.getpid()}"
        self._instance: registry.Instance | None = None
        self._beat: asyncio.Task | None = None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._stop_beat()
        await self.db.dispose()

    @classmethod
    def from_env(cls, image: str, db_pool: int = DB_POOL) -> "Host":
        """Reads SERGO_DATABASE_URL, the store settings (storage.open_store), SERGO_PROCESSOR_LEASE
        (seconds, default 300) and SERGO_PROCESSOR_DB_POOL (connection cap, default `db_pool`).
        An empty value means the default."""
        env = os.environ
        pool = int(env.get("SERGO_PROCESSOR_DB_POOL") or db_pool)
        lease = env.get("SERGO_PROCESSOR_LEASE")
        return cls(
            create_async_engine(env["SERGO_DATABASE_URL"], pool_size=pool, max_overflow=0),
            open_store(env),
            image=image,
            lease=timedelta(seconds=float(lease)) if lease else queue.DEFAULT_LEASE,
        )

    async def announce(self, items: Iterable[Announcement]) -> None:
        """Writes what this image can do to `processors`. Replicas share one row per processor."""
        await registry.announce(self.db, list(items), image=self.image)

    async def join(self, items: Iterable[Announcement], slots: int) -> None:
        """Announces, sends the first heartbeat and starts the heartbeat task. `slots` is the
        number of jobs this instance runs at once, shown on the admin screen."""
        items = list(items)
        await self.announce(items)
        # After a restart, return the jobs the previous run held instead of waiting for the lease.
        await queue.reclaim_own(self.db, self.id)
        self._instance = registry.Instance(self.id, self.image, [a.id for a in items], slots)
        await self.heartbeat()
        await self.reclaim()
        self._beat = asyncio.create_task(self._beating(), name="heartbeat")

    async def heartbeat(self) -> None:
        if self._instance is None:
            raise RuntimeError("join() before heartbeat()")
        await registry.heartbeat(self.db, self._instance)

    async def _beating(self) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT.total_seconds())
            # A failure here is usually a brief DB outage: try again next beat. One step failing
            # must not skip the other.
            try:
                await self.heartbeat()
            except Exception:
                log.exception("heartbeat failed")
            try:
                await self.reclaim()
            except Exception:
                log.exception("reclaim failed")

    async def reclaim(self) -> None:
        """Returns jobs whose holder is gone, including other instances' jobs. Every instance does
        this, so when one image dies completely another image returns its jobs."""
        await queue.reclaim_gone(self.db, self.retry_backoff[0])

    async def claim(self, processor_ids: Sequence[str]) -> "JobHandle | None":
        """Claims one queued job of these processors, in the order queue.claim describes. The
        job's processor is `handle.job.processor_id`."""
        job = await queue.claim(self.db, processor_ids, self.id, self.lease)
        return JobHandle(self, job) if job else None

    async def leave(self) -> None:
        """Stops the heartbeat and deletes the instance row. Call it after the running jobs have
        ended: rows left `running` wait for their lease to expire before they are reclaimed."""
        await self._stop_beat()
        await registry.leave(self.db, self.id)

    async def _stop_beat(self) -> None:
        if self._beat is not None:
            self._beat.cancel()
            await asyncio.gather(self._beat, return_exceptions=True)
            self._beat = None


class JobHandle:
    """One claimed job. When you are finished, the row must be `done`, `failed`, `queued` or
    `cancelled`, with no holder.

    End it with exactly one of finish_chunks, finish_file, reject, retry or defer, or with release
    after Lost. A handle dropped without any of these leaves the row `running` until its lease
    expires and it is reclaimed.
    """

    def __init__(self, host: Host, job: Job) -> None:
        self.host = host
        self.job = job
        self._workdir: Path | None = None
        self._local = ExitStack()  # local copies of files fetched from the store

    @property
    def workdir(self) -> Path:
        """Temporary directory of this job. The processor writes its result file here."""
        if self._workdir is None:
            self._workdir = self.host.work_dir / f"job-{self.job.id}"
            self._workdir.mkdir(parents=True, exist_ok=True)
        return self._workdir

    def close(self) -> None:
        """Deletes the fetched files and the workdir. Call it last, however the job ended."""
        self._local.close()
        if self._workdir is not None:
            shutil.rmtree(self._workdir, ignore_errors=True)

    # ---- read

    async def document(self) -> Document | None:
        """The `documents` row. If it is missing or in the trash, cancels the job and returns None.
        The API cancels jobs when it trashes a document, so this is a safety net."""
        async with self.host.db.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT id, name, content_type, original_path, deleted_at "
                        "FROM documents WHERE id = :id"
                    ),
                    {"id": self.job.document_id},
                )
            ).first()
        if row is None or row.deleted_at is not None:
            log.info("document is gone or in trash; cancelling the job")
            await queue.cancel_claimed(self.host.db, self.job)
            return None
        return Document(row.id, row.name, row.content_type, row.original_path)

    async def source(self, doc: Document) -> tuple[Path, str]:
        """The file to read and its format: the original for a render job, the original or the
        `rendition_format` rendition for a process job.

        Raises FileNotFoundError with a reason when the file is missing. Retrying will not help,
        so reject the job.
        """
        ext = registry.format_of(doc.name, doc.content_type)
        if self.job.kind == "render" or self.job.rendition_format is None:
            key = doc.original_path
        else:
            ext = self.job.rendition_format
            async with self.host.db.connect() as conn:
                key = await queue.rendition_path(conn, doc.id, ext)
            if key is None:
                raise FileNotFoundError(f"No .{ext} rendition to read")
        try:
            local = self.host.store.local(key)
            path = await asyncio.to_thread(self._local.enter_context, local)
        except FileNotFoundError:
            raise FileNotFoundError("Source file missing") from None
        return path, ext

    async def done_parts(self) -> dict[int, PartResult]:
        """Parts finished by an earlier attempt. Skip them so they are not billed twice."""
        async with self.host.db.connect() as conn:
            return await queue.job_parts(conn, self.job.id)

    # ---- while running

    async def extend(self) -> None:
        """Extends the lease. Call it more often than every third of the lease, or let
        keep_alive() do it."""
        if not await queue.extend(self.host.db, self.job, self.host.lease):
            raise Lost

    async def keep_alive(self, work: Awaitable[T]) -> T:
        """Runs `work`, extending the lease every third of its length. If the extension matches
        no row, cancels `work` and raises Lost."""
        task = asyncio.ensure_future(work)
        interval = self.host.lease.total_seconds() / 3
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=interval)
                if done:
                    return task.result()
                await self.extend()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def part(self, n: int, result: PartResult) -> None:
        """Records one finished part with its usage and extends the lease. Raises Lost if the job
        was cancelled meanwhile. The part and its usage are kept even then: it cost money, so it
        is billed."""
        if not await queue.record_part(self.host.db, self.job, n, result, self.host.lease):
            raise Lost

    # ---- finish

    async def finish_chunks(
        self, doc: Document, pieces: list[Piece], warnings: list[str], version: str
    ) -> int:
        """Ends a process job as `done` and replaces the document's chunks, in one transaction.
        Returns the number of chunks written.

        Postgres text cannot hold NUL, so NULs are removed and reported as a warning. The chunk id,
        title and metadata come from output.to_chunks. Search and previews rely on their shape.
        """
        pieces, touched = output.strip_nul(pieces)
        warnings = list(warnings)
        if touched:
            warnings.append(f"Removed NUL characters from {touched} chunks")
        rows = output.to_chunks(doc.id, doc.name, self.job.processor_id, pieces)
        async with self.host.db.begin() as conn:
            if not await queue.finish(conn, self.job, warnings, version):
                raise Lost
            await output.write_chunks(conn, doc.id, rows)
        if any(p.metadata.get(page_numbers.ESTIMATED) for p in pieces):
            await self._align_pages()  # the PDF rendition may already exist
        return len(rows)

    async def finish_file(
        self, path: Path, warnings: list[str], version: str, page_count: int | None = None
    ) -> str:
        """Ends a render job as `done`: writes the rendition row, queues the process jobs waiting
        for it and stores the file. Returns the key.

        `path` is a file in the workdir. It is stored inside the transaction, after the guard has
        passed, so a cancelled older render job cannot overwrite a newer rendition at the same
        key. If the commit fails after the upload no harm is done: the file is the same format
        made from the same original. `page_count` is for formats that have pages.
        """
        key = derived_key(self.job.document_id, self.job.rendition_format)
        async with self.host.db.begin() as conn:
            if not await queue.finish_render(
                conn, self.job, warnings, path=key, page_count=page_count, version=version,
            ):
                raise Lost
            await asyncio.to_thread(put_file, self.host.store, path, key)
        if self.job.rendition_format == "pdf":
            await self._align_pages()  # chunks with estimated pages may already exist
        return key

    async def _align_pages(self) -> None:
        """Replaces estimated chunk pages with the pages of the PDF rendition
        (page_numbers.align_document). The job has already ended, so a failure only logs a warning and
        the pages stay estimated."""
        try:
            await page_numbers.align_document(self.host.db, self.host.store, self.job.document_id)
        except Exception:
            log.warning("couldn't match chunk pages to the PDF copy", exc_info=True)

    async def reject(self, error: str, version: str | None = None) -> None:
        """Permanent failure: `failed` at once. For a render job, the process jobs waiting for
        its rendition fail too."""
        await queue.fail(self.host.db, self.job, error, retry=False, version=version)

    async def retry(self, error: str, version: str | None = None) -> None:
        """Failure worth retrying: queued again after the RETRY_BACKOFF step while attempts
        remain, `failed` otherwise."""
        steps = self.host.retry_backoff
        delay = steps[min(self.job.attempts, len(steps)) - 1]
        await queue.fail(self.host.db, self.job, error, retry=True, delay=delay, version=version)

    async def defer(self, reason: str, after: float | None = None) -> None:
        """Told to wait (429): queued again after `after` seconds without using an attempt.
        Without `after`, waits the model's retry seconds."""
        if after is None:
            after = self.job.model_retry_seconds or RATE_LIMIT_WAIT.total_seconds()
        await queue.defer(self.host.db, self.job, timedelta(seconds=after), reason)

    async def release(self) -> None:
        """After Lost: clears the holder if the row still carries this instance's name."""
        await queue.release(self.host.db, self.job)
