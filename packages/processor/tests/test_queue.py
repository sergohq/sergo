from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import text

from sergo_processor import queue, registry
from sergo_processor.registry import Announcement

LEASE = timedelta(minutes=5)
PDF = Announcement("read-pdf.pypdfium2", "1", "read", "PDF text layer", ["pdf"])
OFFICE = Announcement("convert-office.libreoffice", "1", "convert", "LibreOffice", ["pptx"], "pdf")


# The rules used in tests, shaped like the API's Basic preset. txt is read by both.test in
# test_claim
WORK = {
    "pdf": queue.Work(PDF.id),
    "pptx": queue.Work(PDF.id, "pdf"),
    "txt": queue.Work("both.test"),
}


async def _claim(db, processor_id, n, who):
    """Claims up to n jobs one at a time, as an image's loop does for its free slots."""
    jobs = []
    while len(jobs) < n and (job := await queue.claim(db, [processor_id], who, LEASE)):
        jobs.append(job)
    return jobs


async def _doc(conn, doc_id, name):
    await conn.execute(
        text("INSERT INTO documents (id, name) VALUES (:id, :name)"), {"id": doc_id, "name": name}
    )


async def _resubmit(conn, doc_id, work=None, preset_id="basic"):
    """Submits with the test rule for the document's extension."""
    name = (
        await conn.execute(text("SELECT name FROM documents WHERE id = :id"), {"id": doc_id})
    ).scalar_one()
    return await queue.submit(
        conn, doc_id, work or WORK.get(name.rsplit(".", 1)[-1]), preset_id=preset_id
    )


async def _submit(db, *docs):
    """Inserts the (id, name) documents and submits them, committed."""
    async with db.begin() as conn:
        for doc_id, name in docs:
            await _doc(conn, doc_id, name)
            await _resubmit(conn, doc_id)


async def _rows(db, doc_id):
    async with db.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT id, kind, processor_id, preset_id, rendition_format, options, status, "
                "       attempts, "
                "       error, claimed_by, run_after "
                "FROM processor_jobs WHERE document_id = :d ORDER BY id"
            ),
            {"d": doc_id},
        )
        return result.all()


async def _renditions(db, doc_id):
    async with db.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT format, path, processor_id, processor_version FROM processor_renditions "
                    "WHERE document_id = :d ORDER BY format"
                ),
                {"d": doc_id},
            )
        ).all()


async def test_submit_copies_the_work(db):
    await registry.announce(db, [PDF])
    async with db.begin() as conn:
        await _doc(conn, "d1", "a.pdf")
        await _resubmit(conn, "d1", queue.Work(PDF.id, "pdf", {"chunk_size": 800}), "p1")
    (row,) = await _rows(db, "d1")
    # reading the original's own format means the original
    assert (row.kind, row.processor_id, row.preset_id, row.rendition_format, row.status) == (
        "process", PDF.id, "p1", None, "queued",
    )
    assert row.options == {"chunk_size": 800}


async def test_submit_without_work_is_a_failed_row(db):
    async with db.begin() as conn:
        await _doc(conn, "d1", "a.hwp")
        await _resubmit(conn, "d1")
        await _doc(conn, "d2", "b.hwp")
        await queue.submit(conn, "d2", None, reason="Basic is turned off")
    (row,) = await _rows(db, "d1")
    assert (row.kind, row.processor_id, row.preset_id, row.status) == (
        "process", None, "basic", "failed",
    )
    assert row.error == "No way to process .hwp"
    assert (await _rows(db, "d2"))[0].error == "Basic is turned off"


async def test_submit_queues_for_a_processor_that_is_down(db):
    # a processor that never announced is not a failure: it claims the job once it is up
    async with db.begin() as conn:
        await _doc(conn, "d1", "a.pdf")
        await _resubmit(conn, "d1", queue.Work("nobody/here"))
    (row,) = await _rows(db, "d1")
    assert (row.processor_id, row.status) == ("nobody/here", "queued")


async def test_submit_waits_for_rendition(db):
    await registry.announce(db, [PDF, OFFICE])
    await _submit(db, ("d1", "deck.pptx"))
    render, process = await _rows(db, "d1")
    # a render job that makes the rendition and a process job waiting for it
    assert (render.kind, render.processor_id, render.rendition_format, render.status) == (
        "render", OFFICE.id, "pdf", "queued",
    )
    assert (process.status, process.processor_id, process.rendition_format) == (
        "waiting", PDF.id, "pdf",
    )
    assert await _claim(db, PDF.id, 1, "h:1") == []

    (job,) = await _claim(db, OFFICE.id, 1, "h:1")
    async with db.begin() as conn:
        assert await queue.finish_render(
            conn, job, [], path="derived/d1/document.pdf",
            version="1",
        )
    render, process = await _rows(db, "d1")
    assert (render.status, process.status) == ("done", "queued")
    assert [tuple(r) for r in await _renditions(db, "d1")] == [
        ("pdf", "derived/d1/document.pdf", OFFICE.id, "1"),
    ]

    # reprocessing afterwards reuses the rendition: no new render job, queued at once
    async with db.begin() as conn:
        await conn.execute(text("UPDATE processor_jobs SET status = 'done' WHERE kind = 'process'"))
        await _resubmit(conn, "d1")
    rows = await _rows(db, "d1")
    assert [(r.kind, r.status) for r in rows] == [
        ("render", "done"), ("process", "done"), ("process", "queued"),
    ]


async def test_request_rendition_runs_once(db):
    await registry.announce(db, [PDF, OFFICE])
    async with db.begin() as conn:
        await _doc(conn, "d1", "deck.pptx")
        assert await queue.request_rendition(conn, "d1", "pptx", "pdf") == ("pending", None)
        assert await queue.request_rendition(conn, "d1", "pptx", "pdf") == ("pending", None)
        assert await queue.request_rendition(conn, "d1", "pptx", "docx") == (
            "failed", "No conversion from .pptx to .docx",
        )
    assert [(r.kind, r.rendition_format) for r in await _rows(db, "d1")] == [("render", "pdf")]


async def test_renew_replaces_a_rendition_only_when_the_new_one_is_made(db):
    # remaking an existing rendition: the old one is ready meanwhile, the row changes when the job
    # ends, and the old one stays if it fails
    await registry.announce(db, [PDF, OFFICE])
    async with db.begin() as conn:
        await _doc(conn, "d1", "deck.pptx")
        await queue.request_rendition(conn, "d1", "pptx", "pdf")
    (job,) = await _claim(db, OFFICE.id, 1, "h:1")
    async with db.begin() as conn:
        await queue.finish_render(conn, job, [], path="derived/d1/document.pdf", page_count=4,
                                  version="1.0+lo")
        assert await queue.request_rendition(conn, "d1", "pptx", "pdf") == ("ready", None)
        assert await queue.request_rendition(conn, "d1", "pptx", "pdf", speculative=True,
                                             renew=True) == ("ready", None)
    (job,) = await _claim(db, OFFICE.id, 1, "h:1")
    assert await queue.fail(db, job, "crashed", retry=False)
    assert [tuple(r) for r in await _renditions(db, "d1")] == [
        ("pdf", "derived/d1/document.pdf", OFFICE.id, "1.0+lo")]
    async with db.begin() as conn:
        await queue.request_rendition(conn, "d1", "pptx", "pdf", renew=True)
    (job,) = await _claim(db, OFFICE.id, 1, "h:1")
    async with db.begin() as conn:
        await queue.finish_render(conn, job, [], path="derived/d1/document.pdf", page_count=5,
                                  version="1.1+lo")
    assert [tuple(r) for r in await _renditions(db, "d1")] == [
        ("pdf", "derived/d1/document.pdf", OFFICE.id, "1.1+lo")]


async def test_render_failure_fails_the_waiting_job(db):
    await registry.announce(db, [PDF, OFFICE])
    await _submit(db, ("d1", "deck.pptx"))
    (job,) = await _claim(db, OFFICE.id, 1, "h:1")
    assert await queue.fail(db, job, "encrypted", retry=False)
    render, process = await _rows(db, "d1")
    assert (render.status, process.status) == ("failed", "failed")
    assert process.error == "Conversion to .pdf failed: encrypted"
    # reprocessing tries the conversion again
    async with db.begin() as conn:
        await _resubmit(conn, "d1")
    assert [(r.kind, r.status) for r in await _rows(db, "d1")][2:] == [
        ("render", "queued"), ("process", "waiting"),
    ]


async def test_converter_changed_only_after_a_failure_with_another_version(db):
    await registry.announce(db, [PDF, OFFICE])
    await _submit(db, ("d1", "deck.pptx"))

    async def changed():
        async with db.connect() as conn:
            return await queue.converter_changed(conn, "d1", "pdf")

    assert not await changed()  # never failed
    (job,) = await _claim(db, OFFICE.id, 1, "h:1")
    assert await queue.fail(db, job, "encrypted", retry=False, version="1")
    assert not await changed()  # same version: another try would fail the same way
    await registry.announce(db, [replace(OFFICE, version="2")])
    assert await changed()  # a fixed version is up: worth one more try
    async with db.begin() as conn:
        await queue.request_rendition(conn, "d1", "pptx", "pdf")
    assert not await changed()  # the new job has not failed yet


async def test_resubmit_refuses_while_unfinished(db):
    await registry.announce(db, [PDF])
    await _submit(db, ("d1", "a.pdf"))
    (first,) = await _rows(db, "d1")
    # approving again while it runs is refused: the old job is not cancelled silently
    async with db.begin() as conn:
        with pytest.raises(queue.AlreadyProcessing):
            await _resubmit(conn, "d1")
    async with db.begin() as conn:
        await conn.execute(text("UPDATE processor_jobs SET status = 'done'"))
        second = await _resubmit(conn, "d1")
    # done stays as history
    assert [(r.id, r.status) for r in await _rows(db, "d1")] == [
        (first.id, "done"), (second, "queued"),
    ]


async def test_remove_results(db):
    await registry.announce(db, [PDF, OFFICE])
    await _submit(db, ("d1", "a.pdf"), ("d2", "deck.pptx"))
    async with db.begin() as conn:
        await conn.execute(text("UPDATE processor_jobs SET status = 'done' WHERE document_id = 'd1'"))
        await _resubmit(conn, "d1")  # a reprocess is running on top of a finished job
        assert await queue.remove_results(conn, "d1") == 2
        # a document waiting for a conversion: the render job and the waiting process job are
        # cancelled together
        assert await queue.remove_results(conn, "d2") == 2
    assert [r.status for r in await _rows(db, "d1")] == ["removed", "cancelled"]
    assert [(r.kind, r.status) for r in await _rows(db, "d2")] == [
        ("render", "cancelled"), ("process", "cancelled"),
    ]


async def test_claim_keeps_each_model_under_its_cap(db):
    await registry.announce(db, [PDF])
    capped = queue.ModelChoice("m1", "fake", "openai", None, "fake-1", 1, 30)
    ai = queue.Work(PDF.id, model=capped)
    async with db.begin() as conn:
        for d in ("d1", "d2", "d3"):
            await _doc(conn, d, f"{d}.pdf")
            await _resubmit(conn, d, ai if d != "d3" else None)
    # d1 and d2 share a model (limit 1) and d3 has none: asking for three in one round claims only
    # one of the model jobs
    jobs = await _claim(db, PDF.id, 3, "h:1")
    assert sorted(j.document_id for j in jobs) == ["d1", "d3"]
    assert jobs[0].model is not None or jobs[1].model is not None
    assert await _claim(db, PDF.id, 3, "h:1") == []
    async with db.begin() as conn:
        await queue.finish(conn, next(j for j in jobs if j.document_id == "d1"), [])
    (nxt,) = await _claim(db, PDF.id, 3, "h:1")
    assert (nxt.document_id, nxt.model.name, nxt.model_retry_seconds) == ("d2", "fake-1", 30)


async def test_sealed_key_rides_the_job_until_it_ends(db):
    await registry.announce(db, [PDF])
    keyed = queue.ModelChoice("m1", "fake", "openai", None, "fake-1", 2, 30, key="sealed-1")
    ai = queue.Work(PDF.id, model=keyed)
    async with db.begin() as conn:
        for d in ("d1", "d2"):
            await _doc(conn, d, f"{d}.pdf")
            await _resubmit(conn, d, ai)
    jobs = await _claim(db, PDF.id, 2, "h:1")
    assert [j.model.key for j in jobs] == ["sealed-1", "sealed-1"]
    async with db.begin() as conn:
        await queue.finish(conn, next(j for j in jobs if j.document_id == "d1"), [])
        await queue.cancel_document(conn, "d2")
        left = (await conn.execute(text("SELECT count(*) FROM processor_jobs WHERE model_api_key IS NOT NULL")))
        assert left.scalar_one() == 0


async def test_purge_forgets_everything(db):
    await registry.announce(db, [PDF, OFFICE])
    await _submit(db, ("d1", "deck.pptx"))
    (job,) = await _claim(db, OFFICE.id, 1, "h:1")
    async with db.begin() as conn:
        await queue.finish_render(conn, job, [], path="derived/d1/document.pdf")
        assert await queue.purge_document(conn, "d1") == 2
    assert await _rows(db, "d1") == []
    assert await _renditions(db, "d1") == []


async def test_claim_only_mine_and_queued_render_first(db):
    # both kinds of job arrive under one processor id: it announced as a converter, and submit
    # inserts the process job as given
    await registry.announce(db, [PDF, Announcement("both.test", "1", "convert", "x", ["pptx"], "pdf")])
    await _submit(db, ("d1", "a.txt"), ("d2", "b.txt"))
    async with db.begin() as conn:
        await _doc(conn, "d3", "c.pptx")
        await queue.request_rendition(conn, "d3", "pptx", "pdf")

    jobs = await _claim(db, "both.test", 2, "host:1")
    # the render job goes first, even though it arrived later
    assert [(j.document_id, j.kind) for j in jobs] == [("d3", "render"), ("d1", "process")]
    assert all(j.attempts == 1 and j.claimed_by == "host:1" for j in jobs)
    assert await _claim(db, PDF.id, 5, "host:2") == []

    (other,) = await _claim(db, "both.test", 1, "host:2")
    assert other.document_id == "d2"


async def test_speculative_render_waits_behind_needed_ones(db):
    # a speculative conversion runs after the ones a process job or the screen waits for, even
    # when those arrived later
    await registry.announce(db, [PDF, OFFICE])
    async with db.begin() as conn:
        await _doc(conn, "d1", "a.pptx")
        await _doc(conn, "d2", "b.pptx")
        await _doc(conn, "d3", "c.pptx")
        await queue.request_rendition(conn, "d1", "pptx", "pdf", speculative=True)
        await queue.request_rendition(conn, "d2", "pptx", "pdf")
        await queue.request_rendition(conn, "d3", "pptx", "pdf", speculative=True)
        # someone starts waiting for d3: the queued job is raised (no new job is made)
        await _resubmit(conn, "d3", queue.Work(PDF.id, "pdf"))

    jobs = await _claim(db, OFFICE.id, 3, "host:1")
    assert [j.document_id for j in jobs] == ["d2", "d3", "d1"]
    assert [(r.kind, r.status) for r in await _rows(db, "d3")] == [
        ("render", "running"), ("process", "waiting"),
    ]


async def test_claim_over_processors_oldest_first(db):
    # claiming for all processors of a pool goes in arrival order across them, render jobs still
    # first
    await registry.announce(db, [PDF, Announcement("both.test", "1", "convert", "x", ["pptx"], "pdf")])
    await _submit(db, ("d1", "a.pdf"), ("d2", "b.txt"), ("d3", "c.pdf"))
    async with db.begin() as conn:
        await _doc(conn, "d4", "d.pptx")
        await queue.request_rendition(conn, "d4", "pptx", "pdf")

    jobs = []
    while job := await queue.claim(db, [PDF.id, "both.test"], "host:1", LEASE):
        jobs.append(job)
    assert [(j.document_id, j.processor_id) for j in jobs] == [
        ("d4", "both.test"), ("d1", PDF.id), ("d2", "both.test"), ("d3", PDF.id)
    ]


async def test_cancel_makes_runner_updates_miss(db):
    await registry.announce(db, [PDF])
    await _submit(db, ("d1", "a.pdf"))
    (job,) = await _claim(db, PDF.id, 1, "h:1")
    async with db.begin() as conn:
        assert await queue.cancel_document(conn, "d1") == 1
    assert not await queue.extend(db, job, LEASE)
    assert not await queue.fail(db, job, "x", retry=True)
    async with db.begin() as conn:
        assert not await queue.finish(conn, job, [])
    (row,) = await _rows(db, "d1")
    # a cancellation keeps the row, and the holder stays on it until it releases
    assert (row.status, row.claimed_by) == ("cancelled", "h:1")
    await queue.release(db, job)
    (row,) = await _rows(db, "d1")
    assert (row.status, row.claimed_by) == ("cancelled", None)


async def test_fail_retries_after_delay_until_attempts_run_out(db):
    await registry.announce(db, [PDF])
    await _submit(db, ("d1", "a.pdf"))
    async with db.begin() as conn:
        await conn.execute(text("UPDATE processor_jobs SET max_attempts = 2"))
    (job,) = await _claim(db, PDF.id, 1, "h:1")
    assert await queue.fail(db, job, "timeout", retry=True, delay=timedelta(minutes=1))
    (row,) = await _rows(db, "d1")
    assert (row.status, row.error, row.attempts) == ("queued", "timeout", 1)
    assert row.run_after is not None
    # not claimable before the backoff has passed
    assert await _claim(db, PDF.id, 1, "h:1") == []
    async with db.begin() as conn:
        await conn.execute(text("UPDATE processor_jobs SET run_after = now()"))
    (job,) = await _claim(db, PDF.id, 1, "h:1")
    assert await queue.fail(db, job, "timeout again", retry=True)
    (row,) = await _rows(db, "d1")
    assert (row.status, row.attempts, row.run_after) == ("failed", 2, None)

    async with db.begin() as conn:
        await _resubmit(conn, "d1")
    (job,) = await _claim(db, PDF.id, 1, "h:1")
    assert await queue.fail(db, job, "broken file", retry=False)
    # the earlier failed row stays as history and the new job is the latest row
    old, row = await _rows(db, "d1")
    assert (old.status, old.attempts) == ("failed", 2)
    assert (row.status, row.attempts) == ("failed", 1)


async def test_reclaim_gone(db):
    await registry.announce(db, [PDF, OFFICE])
    await _submit(db, ("d1", "d1.pdf"), ("d2", "d2.pdf"), ("d3", "d3.pdf"), ("d4", "d4.pptx"))
    jobs = await _claim(db, PDF.id, 3, "h:1")
    jobs += await _claim(db, OFFICE.id, 1, "h:1")
    assert len(jobs) == 4
    # d1, d2 and d4 have expired leases, d2 and d4 are out of attempts, d3 is still alive
    async with db.begin() as conn:
        await conn.execute(
            text(
                "UPDATE processor_jobs SET lease_until = now() - interval '1 second' "
                "WHERE document_id IN ('d1', 'd2', 'd4')"
            )
        )
        await conn.execute(
            text(
                "UPDATE processor_jobs SET attempts = max_attempts "
                "WHERE document_id IN ('d2', 'd4')"
            )
        )
    assert await queue.reclaim_gone(db, timedelta(seconds=30)) == (1, 2)
    async with db.connect() as conn:
        status = {
            (r.document_id, r.kind): (r.status, r.claimed_by, r.run_after is not None)
            for r in await conn.execute(
                text("SELECT document_id, kind, status, claimed_by, run_after FROM processor_jobs")
            )
        }
    assert status == {
        ("d1", "process"): ("queued", None, True),
        ("d2", "process"): ("failed", None, False),
        ("d3", "process"): ("running", "h:1", False),
        ("d4", "render"): ("failed", None, False),
        # the conversion failed for good, so the waiting job fails too
        ("d4", "process"): ("failed", None, False),
    }
    # a reclaimed job takes no UPDATE from its old holder: claimed_by is empty, so the guard fails
    old = next(j for j in jobs if j.document_id == "d1")
    assert not await queue.extend(db, old, LEASE)


async def test_reclaim_gone_clears_locks_left_on_cancelled(db):
    await registry.announce(db, [PDF])
    await _submit(db, ("d1", "a.pdf"))
    await _claim(db, PDF.id, 1, "h:1")
    async with db.begin() as conn:
        await queue.cancel_document(conn, "d1")
        await conn.execute(text("UPDATE processor_jobs SET lease_until = now() - interval '1s'"))
    # the holder died before releasing: once the lease expires, reclaim clears it
    assert await queue.reclaim_gone(db) == (0, 0)
    (row,) = await _rows(db, "d1")
    assert (row.status, row.claimed_by) == ("cancelled", None)


async def test_requeue_when_the_runner_stopped_signalling(db):
    """A job is returned when its holder's heartbeat has stopped, even with lease left, so the
    documents of a dead processor do not look stuck for five minutes."""
    await registry.announce(db, [PDF])
    await registry.heartbeat(db, registry.Instance("dead:1", "img", [PDF.id], 1))
    await registry.heartbeat(db, registry.Instance("alive:1", "img", [PDF.id], 1))
    await _submit(db, ("d1", "a.pdf"), ("d2", "b.pdf"))
    await _claim(db, PDF.id, 1, "dead:1")
    await _claim(db, PDF.id, 1, "alive:1")
    async with db.begin() as conn:
        await conn.execute(text(
            "UPDATE processor_instances SET last_seen_at = now() - interval '1 hour' WHERE id = 'dead:1'"))
    assert await queue.reclaim_gone(db) == (1, 0)
    rows = [*await _rows(db, "d1"), *await _rows(db, "d2")]
    states = sorted((r.status, r.claimed_by or "", r.error or "") for r in rows)
    assert states == [("queued", "", "the processor stopped"), ("running", "alive:1", "")]


async def test_reclaim_own_after_a_restart(db):
    """An instance restarted under the same id returns the jobs its previous run held at once,
    even with lease left."""
    await registry.announce(db, [PDF])
    await _submit(db, ("d1", "a.pdf"), ("d2", "b.pdf"))
    await _claim(db, PDF.id, 1, "host:1")
    await _claim(db, PDF.id, 1, "other:1")
    assert await queue.reclaim_own(db, "host:1") == (1, 0)
    rows = [*await _rows(db, "d1"), *await _rows(db, "d2")]
    states = sorted((r.status, r.claimed_by or "", r.error or "") for r in rows)
    assert states == [("queued", "", "the processor restarted"), ("running", "other:1", "")]


async def test_prune_parts_keeps_the_last_two_successes(db):
    # d1: three done, one failed (settled), one running. d2: one failed, not settled yet
    async with db.begin() as conn:
        await conn.execute(text(
            "INSERT INTO processor_jobs (id, document_id, kind, status, billed_to, settled_at) "
            "OVERRIDING SYSTEM VALUE VALUES "
            "(1, 'd1', 'process', 'done', NULL, NULL), (2, 'd1', 'process', 'done', NULL, NULL), "
            "(3, 'd1', 'process', 'failed', 'u1', now()), "
            "(4, 'd1', 'process', 'done', 'u1', now()), "
            "(5, 'd1', 'process', 'running', 'u1', NULL), "
            "(6, 'd2', 'process', 'failed', 'u1', NULL)"
        ))
        await conn.execute(text(
            "INSERT INTO processor_job_parts (job_id, part, text) "
            "SELECT j, 1, 'x' FROM generate_series(1, 6) AS j"
        ))
        assert await queue.prune_parts(conn) == 2
        left = (await conn.execute(text(
            "SELECT job_id FROM processor_job_parts ORDER BY job_id"))).scalars().all()
    # only the oldest done (1) and the settled failure (3) are deleted
    assert left == [2, 4, 5, 6]


async def test_overview_counts_running_and_failures(db):
    # the admin screen (/admin/processors) calls this every 5 seconds: it must work on an empty queue
    async with db.connect() as conn:
        assert await queue.overview(conn) == {"counts": {}, "running": [], "failures": []}

    await registry.announce(db, [PDF, OFFICE])
    await _submit(db, ("d1", "a.pdf"), ("d2", "deck.pptx"))
    (job,) = await _claim(db, OFFICE.id, 1, "h:1")
    async with db.connect() as conn:
        view = await queue.overview(conn)
    assert view["counts"] == {PDF.id: {"queued": 1, "waiting": 1}, OFFICE.id: {"running": 1}}
    assert [(r["document_name"], r["claimed_by"]) for r in view["running"]] == [("deck.pptx", "h:1")]

    # a failed conversion fails the waiting process job too: both are in the recent failures, by
    # document name
    assert await queue.fail(db, job, "encrypted", retry=False)
    async with db.connect() as conn:
        view = await queue.overview(conn)
    assert view["running"] == []
    assert [(r["processor_id"], r["document_name"]) for r in view["failures"]] == [
        (PDF.id, "deck.pptx"), (OFFICE.id, "deck.pptx"),
    ]

    # requesting the conversion again drops that render failure; the process failure stays until
    # the document is reprocessed
    async with db.begin() as conn:
        await queue.request_rendition(conn, "d2", "pptx", "pdf")
        view = await queue.overview(conn)
    assert [(r["kind"], r["document_id"]) for r in view["failures"]] == [("process", "d2")]
