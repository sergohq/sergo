"""Runs one job with a Processor: a helper for images whose processors follow the run(ctx) shape.

    run  checks the document, branches on the job kind (render or process), validates the format
         and options, calls processor.run(ctx) and ends the job. Reject, Retry, RateLimited and
         any other exception are mapped to the matching way to end a JobHandle.

contract.JobHandle keeps the contract (guards, transactions, ways to end). This is one arrangement
on top of it. An image that runs several jobs at once, such as GPU batching, uses JobHandle
directly instead.
"""

import asyncio
import logging
import time

from pydantic import ValidationError

from sergo_processor.contract import JobHandle, Lost
from sergo_processor.logs import job_context
from sergo_processor.processor import (
    Chunks,
    Context,
    Document,
    File,
    NoOptions,
    PartResult,
    Processor,
    RateLimited,
    Reject,
    Retry,
)
from sergo_processor.registry import NoProcessor

log = logging.getLogger(__name__)


async def run(handle: JobHandle, processor: Processor) -> None:
    """Runs one job to its end. Afterwards the row is `done`, `failed`, `queued` (retry or 429) or
    `cancelled`, and has no holder."""
    job = handle.job
    token = job_context.set((job.id, job.document_id))
    try:
        started = time.monotonic()
        log.info("claimed %s job, attempt %d/%d", job.kind, job.attempts, job.max_attempts)
        doc = await handle.document()  # None: the job has just been cancelled
        if doc is not None:
            if job.kind == "render":
                await _render(handle, processor, doc)
            else:
                await _chunk(handle, processor, doc)
            log.info("Done in %.1fs", time.monotonic() - started)
    except Lost:
        log.info("job was cancelled or reclaimed; result discarded")
        await handle.release()
    except (Reject, NoProcessor, FileNotFoundError) as exc:
        detail = getattr(exc, "detail", None)
        log.warning("rejected: %s%s", exc, f" ({detail})" if detail else "")
        await handle.reject(str(exc), processor.version)
    except RateLimited as exc:
        log.warning("rate limited: %s", exc)
        await handle.defer(f"Rate limited: {exc}", exc.after)
    except Retry as exc:
        log.warning("failed, will retry: %s", exc)
        await handle.retry(str(exc), processor.version)
    except asyncio.CancelledError:
        log.info("cancelled while running; leaving the row to lease expiry")
        raise
    except Exception as exc:
        log.exception("unexpected error")
        await handle.retry(f"{type(exc).__name__}: {exc}", processor.version)
    finally:
        handle.close()
        job_context.reset(token)


async def _render(handle: JobHandle, processor: Processor, doc: Document) -> None:
    """Converts the original into `job.rendition_format`."""
    job = handle.job
    source, ext = await handle.source(doc)
    target = job.rendition_format
    if processor.output_format != target or ext not in processor.input_formats:
        raise Reject(f"{processor.id} does not convert .{ext} to .{target}")
    ctx = Context(doc, source, ext, NoOptions(), handle.workdir, target=target)
    log.info("rendering %s to .%s with %s", doc.original_path, target, processor.id)
    result = await handle.keep_alive(processor.run(ctx))
    if not isinstance(result, File) or not result.path.is_file():
        raise Reject("Converter produced no file")
    key = await handle.finish_file(result.path, result.warnings, processor.version, result.page_count)
    log.info("rendered to %s", key)


async def _chunk(handle: JobHandle, processor: Processor, doc: Document) -> None:
    """Reads the original, or the `job.rendition_format` rendition, into chunks."""
    job = handle.job
    source, ext = await handle.source(doc)
    if processor.kind != "read" or ext not in processor.input_formats:
        raise Reject(f"{processor.id} does not read .{ext}")
    try:
        options = processor.options.model_validate(job.options or {})
    except ValidationError as exc:
        raise Reject(f"Invalid options: {exc.errors()[0]['msg']}") from None

    done_parts = await handle.done_parts()
    if done_parts:
        log.info("resuming after %d finished parts", len(done_parts))

    async def progress(part: int, result: PartResult) -> None:
        await handle.part(part, result)

    ctx = Context(
        doc, source, ext, options, handle.workdir,
        model=job.model, done_parts=done_parts, progress=progress,
    )
    log.info("running %s on %s with %s", processor.id, source.name, options.model_dump())
    result = await handle.keep_alive(processor.run(ctx))
    if not isinstance(result, Chunks):
        raise Reject(f"{processor.id} returned a file where chunks were expected")
    n = await handle.finish_chunks(doc, result.chunks, result.warnings, processor.version)
    log.info("wrote %d chunks", n)
