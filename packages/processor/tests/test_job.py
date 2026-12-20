"""The contract (contract.Host, JobHandle) and the job.run helper: the steps of one job and how its
result is handled, checked on Postgres with fake processors. The loop belongs to an image, so the
tests claim and run jobs by hand."""

import asyncio
import json
from datetime import timedelta
from typing import ClassVar

import pytest
from sqlalchemy import text

from sergo_processor import job as jobs
from sergo_processor import queue, registry
from sergo_processor.contract import Host
from sergo_processor.processor import (
    Chunks,
    Context,
    File,
    Page,
    PartResult,
    Piece,
    Processor,
    RateLimited,
    Reject,
    Retry,
    SplitOptions,
    split_pages,
)
from sergo_processor.storage import FsStore


class TextOptions(SplitOptions):
    upper: bool = False


class Text(Processor):
    id = "read-text.test"
    version = "1"
    name = "Test text"
    input_formats = ("txt",)
    options = TextOptions

    async def run(self, ctx: Context) -> Chunks:
        body = ctx.source.read_text()
        if ctx.options.upper:
            body = body.upper()
        pages = [Page(1, body), Page(2, "second\x00page")]
        return Chunks(split_pages(pages, ctx.options), warnings=["w1"])


class Converter(Processor):
    """A stand-in for docx to pdf: copies the content under another extension."""

    id = "convert-office.test"
    version = "1"
    name = "Test converter"
    input_formats = ("docx",)
    output_format = "pdf"

    async def run(self, ctx: Context) -> File:
        out = ctx.workdir / f"out.{ctx.target}"
        out.write_text(ctx.source.read_text())
        return File(out, warnings=["fonts substituted"])


class Pdf(Processor):
    id = "read-pdf.test"
    version = "1"
    name = "Test pdf"
    input_formats = ("pdf",)
    options = SplitOptions

    async def run(self, ctx: Context) -> Chunks:
        return Chunks([Piece(ctx.source.read_text(), page=1, metadata={"kind": "pdf"})])


class Flaky(Processor):
    id = "flaky.test"
    version = "1"
    name = "Flaky"
    input_formats = ("bin",)
    mode = "retry"

    async def run(self, ctx: Context):
        if self.mode == "retry":
            raise Retry("upstream down")
        if self.mode == "reject":
            raise Reject("encrypted")
        if self.mode == "slow":
            await asyncio.sleep(30)
        raise RuntimeError("boom")


class Paged(Processor):
    """A stand-in for a processor that uses a model. Each line is a part. 'boom' raises Retry the
    first time, '429' raises RateLimited the first time, and 'wait' blocks before recording its
    part (for the cancellation test)."""

    id = "paged.test"
    version = "1"
    name = "Paged"
    input_formats = ("pg",)
    uses_model = True
    default_input_tokens_per_page = 10
    default_output_tokens_per_page = 5
    tripped: ClassVar[set[str]] = set()
    gate: asyncio.Event | None = None

    async def run(self, ctx: Context) -> Chunks:
        assert ctx.model is not None and ctx.model.name == "fake-1"
        pages = dict(ctx.done_parts)
        for n, line in enumerate(ctx.source.read_text().splitlines(), start=1):
            if n in pages:
                continue
            if line in ("boom", "429") and line not in self.tripped:
                self.tripped.add(line)
                raise RateLimited("slow down", after=0) if line == "429" else Retry("upstream 503")
            if line == "wait" and self.gate:
                await self.gate.wait()
            pages[n] = PartResult(line.upper(), input_tokens=10, output_tokens=5, page=n)
            await ctx.progress(n, pages[n])
        return Chunks([Piece(r.text, page=n) for n, r in sorted(pages.items())])




@pytest.fixture
def data_dir(tmp_path):
    (tmp_path / "store" / "originals").mkdir(parents=True)
    return tmp_path / "store"


@pytest.fixture
def procs():
    return {p.id: p for p in (Text(), Converter(), Pdf(), Flaky(), Paged())}


@pytest.fixture
async def host(db, data_dir, procs):
    host = Host(db, FsStore(data_dir), image="test", work_dir=data_dir.parent / "work",
                lease=timedelta(seconds=3),
                retry_backoff=(timedelta(0),))
    await host.join([p.announcement() for p in procs.values()], slots=2)
    yield host
    await host.leave()  # stops the heartbeat task


MODEL = queue.ModelChoice("m1", "fake", "openai", "http://fake/v1", "fake-1", 1, 0)


def _work(processor_id, options=None):
    """The rule used in tests: read-pdf.test reads only pdf, so other originals go through a pdf
    rendition."""
    return queue.Work(
        processor_id, "pdf" if processor_id == "read-pdf.test" else None,
        json.loads(options) if options else None,
        model=MODEL if processor_id == "paged.test" else None,
    )


async def _upload(db, data_dir, doc_id, name, body, processor_id, options=None):
    key = f"originals/{doc_id}/{name}"
    path = data_dir / key
    path.parent.mkdir(parents=True)
    path.write_text(body)
    async with db.begin() as conn:
        await conn.execute(
            text("INSERT INTO documents (id, name, original_path) VALUES (:id, :name, :path)"),
            {"id": doc_id, "name": name, "path": key},
        )
        await queue.submit(conn, doc_id, _work(processor_id, options))


async def _round(host, procs):
    """Stands in for one reclaim and one poll: claims for each processor until nothing is left and
    runs the jobs in turn."""
    await host.reclaim()
    for pid, proc in procs.items():
        while handle := await host.claim([pid]):
            await jobs.run(handle, proc)


async def _run_all(host, procs):
    for _ in range(5):
        await _round(host, procs)


async def _start(host, procs, pid):
    """Claims one job and only starts it, for tests that cancel while it runs."""
    handle = await host.claim([pid])
    assert handle is not None
    return asyncio.create_task(jobs.run(handle, procs[pid]))


async def _jobs(db, doc_id):
    async with db.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT kind, processor_id, processor_version, rendition_format, status, error, "
                    "       warnings, claimed_by "
                    "FROM processor_jobs WHERE document_id = :d ORDER BY id"
                ),
                {"d": doc_id},
            )
        ).all()


async def _chunks(db, doc_id):
    async with db.connect() as conn:
        return (
            await conn.execute(
                text("SELECT id, text, title, metadata FROM chunks WHERE document_id = :d ORDER BY id"),
                {"d": doc_id},
            )
        ).all()


async def test_announce_shape(db, host):
    async with db.connect() as conn:
        rows = {
            r.id: r for r in await conn.execute(text(
                "SELECT id, kind, name, input_formats, output_format, options_schema, uses_model, "
                "       default_input_tokens_per_page FROM processors"))
        }
    office = rows["convert-office.test"]
    assert (office.kind, office.input_formats, office.output_format) == ("convert", ["docx"], "pdf")
    text_ = rows["read-text.test"]
    assert (text_.kind, text_.name, text_.output_format, text_.uses_model) == (
        "read", "Test text", None, False,
    )
    props = text_.options_schema["properties"]
    assert set(props) == {"splitter", "chunk_tokens", "chunk_size", "overlap", "upper"}
    assert props["chunk_size"]["default"] == 1200
    assert (rows["paged.test"].uses_model, rows["paged.test"].default_input_tokens_per_page) == (True, 10)


async def test_pages_to_chunks_with_options_and_nul_warning(db, host, procs, data_dir):
    await _upload(db, data_dir, "d1", "a.txt", "hello world", "read-text.test", '{"upper": true}')
    await _run_all(host, procs)
    (job,) = await _jobs(db, "d1")
    assert (job.status, job.error, job.processor_version) == ("done", None, "1")
    assert job.warnings == ["w1", "Removed NUL characters from 1 chunks"]
    rows = await _chunks(db, "d1")
    assert [(r.id, r.text) for r in rows] == [("d1:00000", "HELLO WORLD"), ("d1:00001", "secondpage")]
    assert rows[0].title == "a.txt"
    assert rows[0].metadata == {"page": 1, "processor_id": "read-text.test"}
    assert not list(host.work_dir.iterdir())  # the workdir is cleaned up


async def test_rendition_then_chosen_processor(db, host, procs, data_dir):
    await _upload(db, data_dir, "d1", "deck.docx", "slide text", "read-pdf.test", '{"chunk_size": 500}')
    await _run_all(host, procs)
    render, process = await _jobs(db, "d1")
    assert (render.kind, render.processor_id, render.rendition_format, render.status) == (
        "render", "convert-office.test", "pdf", "done",
    )
    assert render.warnings == ["fonts substituted"]
    assert (process.kind, process.processor_id, process.rendition_format, process.status) == (
        "process", "read-pdf.test", "pdf", "done",
    )
    # the rendition key is fixed and independent of the original's name
    assert (data_dir / "derived/d1/document.pdf").read_text() == "slide text"
    async with db.connect() as conn:
        rendition = (
            await conn.execute(text("SELECT path, processor_id, processor_version FROM processor_renditions"))
        ).one()
    assert tuple(rendition) == ("derived/d1/document.pdf", "convert-office.test", "1")
    (row,) = await _chunks(db, "d1")
    assert row.metadata == {"kind": "pdf", "page": 1, "processor_id": "read-pdf.test"}

    # reprocessing reads the existing rendition: the conversion runs once
    async with db.begin() as conn:
        await queue.submit(conn, "d1", _work("read-pdf.test"))
    await _run_all(host, procs)
    assert [(j.kind, j.status) for j in await _jobs(db, "d1")] == [
        ("render", "done"), ("process", "done"), ("process", "done"),
    ]


async def test_cancelled_render_does_not_publish(db, host, procs, data_dir):
    await _upload(db, data_dir, "d1", "deck.docx", "slide text", "read-pdf.test")
    handle = await host.claim(["convert-office.test"])
    async with db.begin() as conn:
        await queue.cancel_document(conn, "d1")
    await jobs.run(handle, procs["convert-office.test"])
    assert not (data_dir / "derived/d1/document.pdf").exists()
    assert [(j.kind, j.status, j.claimed_by) for j in await _jobs(db, "d1")] == [
        ("render", "cancelled", None), ("process", "cancelled", None),
    ]


async def test_reprocess_replaces_chunks(db, host, procs, data_dir):
    await _upload(db, data_dir, "d1", "a.txt", "one two", "read-text.test")
    await _run_all(host, procs)
    async with db.begin() as conn:
        await queue.submit(conn, "d1", _work("read-text.test", '{"upper": true}'))
    await _run_all(host, procs)
    rows = await _chunks(db, "d1")
    assert [r.text for r in rows] == ["ONE TWO", "secondpage"]
    assert [j.status for j in await _jobs(db, "d1")] == ["done", "done"]


async def test_chunks_carry_the_folder_at_write_time(db, host, procs, data_dir):
    # the search filter: the folder at the time, and the new folder after a move and a reprocess
    await _upload(db, data_dir, "d1", "a.txt", "one", "read-text.test")
    async with db.begin() as conn:
        await conn.execute(text("UPDATE documents SET folder_id = 'f1' WHERE id = 'd1'"))
    await _run_all(host, procs)
    async with db.connect() as conn:
        seen = (await conn.execute(text("SELECT DISTINCT folder_id FROM chunks"))).scalars().all()
    assert seen == ["f1"]
    async with db.begin() as conn:
        await conn.execute(text("UPDATE documents SET folder_id = 'f2' WHERE id = 'd1'"))
        await queue.submit(conn, "d1", _work("read-text.test"))
    await _run_all(host, procs)
    async with db.connect() as conn:
        seen = (await conn.execute(text("SELECT DISTINCT folder_id FROM chunks"))).scalars().all()
    assert seen == ["f2"]


async def _one(host, procs, pid):
    handle = await host.claim([pid])
    await jobs.run(handle, procs[pid])


async def test_failures(db, host, procs, data_dir):
    flaky = procs["flaky.test"]

    # one run puts it back to queued; repeated runs use up the attempts and fail it
    await _upload(db, data_dir, "retry", "x.bin", "", "flaky.test")
    await _one(host, procs, "flaky.test")
    (job,) = await _jobs(db, "retry")
    assert (job.status, job.error) == ("queued", "upstream down")
    await _run_all(host, procs)
    (job,) = await _jobs(db, "retry")
    assert (job.status, job.error) == ("failed", "upstream down")

    flaky.mode = "reject"
    await _upload(db, data_dir, "reject", "x.bin", "", "flaky.test")
    await _run_all(host, procs)
    assert [(j.status, j.error) for j in await _jobs(db, "reject")] == [("failed", "encrypted")]

    flaky.mode = "boom"
    await _upload(db, data_dir, "boom", "x.bin", "", "flaky.test")
    await _one(host, procs, "flaky.test")
    (job,) = await _jobs(db, "boom")
    assert (job.status, job.error) == ("queued", "RuntimeError: boom")

    # options that do not fit the model fail at once, with no retry
    await _upload(db, data_dir, "opts", "a.txt", "t", "read-text.test", '{"chunk_size": 5}')
    await _run_all(host, procs)
    (job,) = await _jobs(db, "opts")
    assert job.status == "failed" and job.error.startswith("Invalid options")

    # a missing original is rejected
    async with db.begin() as conn:
        await conn.execute(
            text("INSERT INTO documents (id, name, original_path) VALUES ('gone', 'g.txt', 'originals/nope')")
        )
        await queue.submit(conn, "gone", _work("read-text.test"))
    await _run_all(host, procs)
    assert [(j.status, j.error) for j in await _jobs(db, "gone")] == [("failed", "Source file missing")]


async def test_trash_cancels_job_and_cancel_discards_result(db, host, procs, data_dir):
    await _upload(db, data_dir, "gone", "a.txt", "t", "read-text.test")
    # even if the API failed to cancel the job on trashing, document() cancels it as a safety net
    async with db.begin() as conn:
        await conn.execute(text("UPDATE documents SET deleted_at = now() WHERE id = 'gone'"))
        await conn.execute(
            text("UPDATE processor_jobs SET model_api_key = 'sealed' WHERE document_id = 'gone'")
        )
    await _run_all(host, procs)
    assert [(j.status, j.claimed_by) for j in await _jobs(db, "gone")] == [("cancelled", None)]
    async with db.connect() as conn:
        key = await conn.execute(
            text("SELECT model_api_key FROM processor_jobs WHERE document_id = 'gone'")
        )
        assert key.scalar_one() is None
    assert await _chunks(db, "gone") == []

    # cancelled while running: extend matches no row and the result is discarded
    procs["flaky.test"].mode = "slow"
    await _upload(db, data_dir, "slow", "x.bin", "", "flaky.test")
    task = await _start(host, procs, "flaky.test")
    async with db.begin() as conn:
        assert await queue.cancel_document(conn, "slow") == 1
    await asyncio.wait_for(task, timeout=5)
    # the lease extension matches no row: stop and release
    assert [(j.status, j.claimed_by) for j in await _jobs(db, "slow")] == [("cancelled", None)]


async def test_heartbeat_and_leave(db, host, procs):
    async with db.begin() as conn:
        row = (await conn.execute(text("SELECT id, image, slots FROM processor_instances"))).one()
        assert (row.id, row.image, row.slots) == (host.id, "test", 2)
        assert await registry.alive(conn) == set(procs)
        await conn.execute(text("DELETE FROM processor_instances"))
    # a pruned row (another instance removed it as old) comes back with the next heartbeat
    await host.heartbeat()
    async with db.connect() as conn:
        assert await registry.alive(conn) == set(procs)
    await host.leave()
    async with db.connect() as conn:
        assert await registry.alive(conn) == set()


async def test_reclaim_takes_back_expired_leases_of_others(db, host, procs, data_dir):
    await _upload(db, data_dir, "d1", "a.txt", "t", "read-text.test")
    # claimed by another instance that died: the lease has expired
    await queue.claim(db, ["read-text.test"], "dead:1", timedelta(seconds=-1))
    await host.reclaim()
    assert [(j.status, j.claimed_by) for j in await _jobs(db, "d1")] == [("queued", None)]
    await _run_all(host, procs)
    assert [j.status for j in await _jobs(db, "d1")] == ["done"]


async def _usage(db, doc_id):
    async with db.connect() as conn:
        job = (await conn.execute(text(
            "SELECT id, status, attempts, input_tokens, output_tokens, run_after, error "
            "FROM processor_jobs WHERE document_id = :d ORDER BY id DESC LIMIT 1"), {"d": doc_id})).one()
        pages = (await conn.execute(text(
            "SELECT page FROM processor_job_parts WHERE job_id = :j ORDER BY part"), {"j": job.id}
        )).scalars().all()
    return job, pages


async def test_parts_are_kept_and_a_retry_resumes(db, host, procs, data_dir):
    Paged.tripped.clear()
    await _upload(db, data_dir, "p1", "doc.pg", "one\nboom\nthree", "paged.test")
    # Retry on page 2 (the backoff is 0, so it is claimed again in the same round). The result of
    # page 1 is kept and not requested again: usage is for three pages (30), not four (40)
    await _run_all(host, procs)
    job, pages = await _usage(db, "p1")
    assert (job.status, job.attempts, job.input_tokens, job.output_tokens, pages) == ("done", 2, 30, 15, [1, 2, 3])
    assert [r.text for r in await _chunks(db, "p1")] == ["ONE", "BOOM", "THREE"]


async def test_rate_limit_waits_without_spending_attempts(db, host, procs, data_dir):
    Paged.tripped.clear()
    await _upload(db, data_dir, "p2", "doc.pg", "one\n429\nthree", "paged.test")
    await _one(host, procs, "paged.test")
    job, pages = await _usage(db, "p2")
    # a 429 is not a failure: the attempt is given back and the job waits
    assert (job.status, job.attempts, pages) == ("queued", 0, [1])
    assert job.error.startswith("Rate limited") and job.run_after is not None
    await _run_all(host, procs)
    job, _ = await _usage(db, "p2")
    assert (job.status, job.attempts, job.input_tokens) == ("done", 1, 30)


async def test_cancel_is_noticed_at_the_next_page(db, host, procs, data_dir):
    paged = procs["paged.test"]
    paged.gate = asyncio.Event()
    await _upload(db, data_dir, "p3", "doc.pg", "one\nwait\nthree", "paged.test")
    task = await _start(host, procs, "paged.test")
    await asyncio.sleep(0.2)  # page 1 is recorded and it is blocked on page 2
    async with db.begin() as conn:
        await queue.cancel_document(conn, "p3")
    paged.gate.set()
    await asyncio.wait_for(task, timeout=5)
    job, pages = await _usage(db, "p3")
    # page 2 cost money before the cancellation was noticed, so its usage stays; page 3 is never
    # requested, and the holder is cleared
    assert (job.status, job.input_tokens, pages) == ("cancelled", 20, [1, 2])
    assert [(j.status, j.claimed_by) for j in await _jobs(db, "p3")] == [("cancelled", None)]
    assert await _chunks(db, "p3") == []
