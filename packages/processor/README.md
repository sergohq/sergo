# sergo-processor

The contract and helpers for turning document files into `chunks`. No code here reads a file format.
The `apps/processor-*` images use this package to keep the contract and to run their processors.
Once chunks are written, embedding and indexing are the job of `sergo_search`.

| Document | Contents |
|---|---|
| This README | Where to start: modules, table ownership, writing an image and a processor, what the API calls |
| [docs/contract.md](docs/contract.md) | What every processor must keep, in any language |
| [docs/internals.md](docs/internals.md) | Why it is built this way: the life of a job, renditions, the loop and wakeups, scaling |
| [apps/processor-baseline](../../apps/processor-baseline/README.md) | `read-pdf.pypdfium2`, `read-docx.python-docx`, `read-pptx.python-pptx`, `read-text.plain`, `transcribe-page.llm` |
| [apps/processor-libreoffice](../../apps/processor-libreoffice/README.md) | The `convert-office.libreoffice` converter |

How processing looks to users and admins (presets, estimates, credits) is in the
[product docs](https://sergohq.com/docs/processing/).

## Requirements

- Postgres. The API's alembic migrations create the tables, which are defined in
  `sergo_processor.tables`.
- The file store for originals and renditions, shared with the API: a volume at `SERGO_DATA_DIR`
  (default `/data`) or an S3-compatible bucket (`SERGO_S3_*`). Files are stored and fetched only
  through the Store in `sergo_processor.storage`.
- Environment variables read by `Host.from_env`: `SERGO_DATABASE_URL`, `SERGO_DATA_DIR`,
  `SERGO_S3_*`, `SERGO_PROCESSOR_LEASE` (seconds, default 300) and `SERGO_PROCESSOR_DB_POOL` (cap
  on DB connections per process, default set by the image). `serving` reads the polling interval
  from `SERGO_PROCESSOR_POLL` (seconds, default 60).

Every function is async. A function that takes `db` (an engine) opens its own transaction. A
function that takes `conn` runs inside the caller's transaction.

## Modules

| Layer | Module | What it does |
|---|---|---|
| Contract | `contract` | `Host` (announce, heartbeat, reclaim, claim, leave) and `JobHandle` (the file to read, lease extension, parts, ending a job) |
| Contract | `queue/` | The SQL behind jobs, one module per caller: `submit`, `renditions`, `worker`, `reclaim`, `documents`, `billing`, `overview`. Import the package and call `queue.submit(...)` |
| Contract | `registry`, `output`, `storage`, `tables` | Announcements and instances, the shape of chunks, the file store, table definitions |
| Helper | `serving` | The loop of an image: fills each pool's free slots with claimed jobs and runs them with `job.run` |
| Helper | `job` | `job.run(handle, processor)`: the steps of one job, and which exception ends it how |
| Helper | `processor` | The `Processor` base class, `Context`, `Chunks`, `File`, `Reject`, `Retry`, `RateLimited` |
| Helper | `split`, `page_numbers` | `split_pages` turns page texts into pieces. `page_numbers` estimates pages for formats without them and matches them to the PDF rendition later |
| Helper | `pdf`, `page_view` | The one place that opens PDFs (PDFium, behind a lock), and the rule for which pages have to be viewed |
| Helper | `wakeups` | Wakes the loop on a notification (LISTEN) |
| Helper | `logs`, `sealed` | The log prefix `[job 123 doc abc]`, sealing and opening provider keys |

The contract layer has to be the same in every image, so a change there affects all of them. The
helpers are there to use or to replace.

## Table ownership

| Table | Owner | Holds | What the other side does |
|---|---|---|---|
| `processors` | processor | What each processor announces: kind (read or convert), accepted formats and produced format, name, options schema, whether it uses a model, default tokens per page, the image that announced last. Code fills every column | The API reads it and deletes rows with `queue.remove_processor()` |
| `processor_instances` | processor | Running processes, one row each, with a heartbeat every 60 seconds | The API reads it with `registry.instances()` |
| `processor_jobs` | processor | Render jobs (make a rendition) and process jobs (make chunks). Finished rows are the document's processing history | The API inserts and changes rows only through `queue` |
| `processor_renditions` | processor | Renditions: one per document and format (path, page count, the processor and version that made it) | The API reads it, and records the page count of a PDF original with `queue.note_pages()` |
| `processor_job_parts` | processor | The result and usage of each part (a page, for example). A retry resumes from them. Only the parts of a document's last two successful jobs are kept | The API reads them for measured estimates (`queue.recent_part_tokens`) and its housekeeping prunes them with `queue.prune_parts()` |
| `documents` | API | | Processors only read it (`name`, `original_path`, `content_type`, `deleted_at`, `folder_id`) |
| `processing_presets`, `processing_preset_rules`, `processing_estimates` | API | Presets, the rule for each (preset, format), and tokens per page entered by an admin for each (model, processor) | Processors do not read them. The API resolves them and passes the result to `submit` |
| `chunks` | sergo_search | | Processors write it with `upsert_chunks()`. `folder_id`, the search scope, is the document's folder at that moment |

- The tables this package owns start with `processor` (`processors` and `processor_*`). The API's
  processing settings are `processing_*`. The search package's tables have no prefix.
- Each table has one owner, so each part can change its schema and be tested on its own while
  everything still commits in one database transaction.
- The three parts have separate MetaData, so there are no foreign keys between their tables.
  Permanent deletion is therefore done by the API's housekeeping, in order:
  `queue.purge_document()` (job and rendition rows), `chunks`, the original and
  `derived/{document_id}`, then `documents`.
- `documents` has no column for processing or indexing status. The API computes it when it reads.

### Document status is computed, not stored

Neither this package nor sergo_search writes to `documents`. Status is derived from the job rows
and chunks at read time, so it can never disagree with them.

| What the screen asks | How it is computed |
|---|---|
| Queued | The latest job is `waiting` (for a rendition) or `queued` (a retry if `run_after` is set) |
| Processing | The latest job is `running` |
| Processed, and its warnings | The latest job is `done`. The warnings are that row's `warnings` |
| Failed, and why | The latest job is `failed`. The reason is its `error` |
| Not processed | There is no job to count: never submitted, cancelled before finishing, or removed with Remove from search |
| Indexed | Chunks exist and none of their ids is in `unsynced_chunks` |
| Preview | The `text` of the first chunk. Ids are `{doc}:00000`, so they sort in document order |

- "The latest job" is the newest one with `kind = 'process'` that is neither `cancelled` nor
  `removed`: one lateral join per document on the index `(document_id, id DESC)`. Render jobs do
  not count toward document status. A process job waiting for a rendition shows it as `waiting`.
- Finished rows stay after a reprocess, which gives the history "failed, reprocessed, succeeded".

## Write an image

An image's `main.py` defines its pools and its cap on DB connections, and leaves the loop to
`serving`.

```python
from sergo_processor import serving
from sergo_processor.serving import Pool

def pools() -> list[Pool]:
    return [Pool("cpu", (ReadPdf(), ReadText()), slots=2),   # these two share two slots
            Pool("io", (TranscribePage(),), slots=16)]

# DB connections each pool needs. The cap of the process is their sum plus one for polling.
serving.main("myimage", pools(), {"cpu": 2, "io": 3})  # CMD: python -m myimage.main serve
```

- `main` is the command line of the image: `serve`, with `--pool NAME` to serve only some of the
  pools, and `announce`. `serving.serve(image, pools, db_pool)` remains available for an image
  that parses its own arguments.
- `serve` announces, then on every wakeup fills each pool's free slots with claimed jobs. On
  SIGTERM it stops claiming, waits for the running jobs and leaves. A free slot takes the next job
  of any processor in the pool: render jobs first, then lower `priority`, then older jobs.
- An image that needs a different shape (GPU batching, streaming) can write its own loop on `Host`
  and `JobHandle`. The contract holds as long as every job goes through them and ends with
  `finish_chunks`, `finish_file`, `reject`, `retry` or `defer`, or with `release` after `Lost`.
- The same image can run as several replicas. `SKIP LOCKED` keeps them from claiming the same job.

## Write a processor

`job.run` calls one subclass of `sergo_processor.processor.Processor`.

```python
import asyncio
from pydantic import Field
from sergo_processor.processor import Chunks, Context, Page, Processor, SplitOptions, split_pages

class PdfOptions(SplitOptions):            # brings splitter, chunk_tokens, chunk_size, overlap
    layout: bool = Field(False, description="Keep the reading order of columns")

class ReadPdf(Processor):
    id = "read-pdf.pypdfium2"              # task.method, never the image name
    version = "1.0+pypdfium2-5.14.0"
    name = "PDF text layer"               # shown on the admin screen and in the history
    input_formats = ("pdf",)
    options = PdfOptions                   # its defaults are the processor's defaults

    async def run(self, ctx: Context) -> Chunks:
        pages = await asyncio.to_thread(read_pages, ctx.source, ctx.options.layout)
        if not pages:  # not a failure: zero chunks ("No text" on screen), explained by a warning
            return Chunks([], ["No text layer"])
        return Chunks(split_pages([Page(i, t) for i, t in pages], ctx.options))
```

- `ctx` has `document` (id, name, content_type), `source` (the file to read), `ext` (its format),
  `options` (the validated model), `workdir` (a temporary directory deleted afterwards) and
  `target` (the format a render job makes).
- A processor does one of two things.
  - read: reads its `input_formats` and returns `Chunks([Piece(text, page)], warnings)`, for a
    process job.
  - convert: sets `output_format = "pdf"` and returns `File(path in the workdir)` in that format,
    for a render job. `JobHandle.finish_file` stores the file at `derived/{doc}/document.{format}`
    and queues the jobs waiting for it. For a format with pages, return
    `File(path, page_count=n)`: estimates for model jobs are based on it.
- A chunk never crosses a `Page`. `split_pages()` is only a helper that cuts page text to size, so
  a processor may cut by itself. For a format without pages, pass sections as Pages:
  `Page(None, text, {"heading": title})`. The `metadata` goes onto every chunk of the Page, and
  search results show `heading` where the page number would be.
- Three exceptions end a job.
  - `Reject`: permanent failure (a damaged file, a password, a refused key). The job fails at
    once. The message is one line shown on screen. Put the library's own text in `detail`, which
    only reaches the log.
  - `Retry`: failure worth retrying (an external service, a timeout). The job is retried after a
    backoff. Any other exception is treated the same way.
  - `RateLimited(after)`: the provider said to wait (429). The job runs again after `after`
    seconds and no attempt is used.
- A processor that works part by part (model calls) awaits
  `ctx.progress(n, PartResult(text, input_tokens, output_tokens, page=n))` after each part. That
  stores the result and usage in `processor_job_parts`, extends the lease, and stops the run if
  the job was cancelled meanwhile. On a retry, `ctx.done_parts` holds the finished parts to skip.
- A processor that uses a model sets `uses_model = True` and the defaults
  `default_input_tokens_per_page` and `default_output_tokens_per_page`. Model choice, estimates
  and credits apply only to such processors. Their jobs get `ctx.model` (provider, API style,
  endpoint, model name and the sealed key).
- `run()` must not block the event loop: use `asyncio.to_thread(fn, *args)` for sync functions and
  `asyncio.create_subprocess_exec` for external programs. The lease extension and heartbeat run on
  the same loop.
- Log with `logging.getLogger(__name__)`, in English. `job.run` adds the `[job 123 doc abc]`
  prefix.
- Optional attributes: `description`, `output_format`, `options` (`NoOptions` by default),
  `uses_model` and the two `default_*_per_page`.
- To append a library version to `version`, use `version_with("1.0", "pypdfium2")`, which gives
  `1.0+pypdfium2-5.14.0`. A library upgrade can change the output, so the history records it.
- To run a processor without `job.run`, in tests and scripts, build the context with
  `Context.for_file(path, options, model=…, progress=…)`.

## What the API calls

| Function | When |
|---|---|
| `queue.submit(conn, document_id, work, preset_id=…, billing=…)` | On approval (the confirm dialog, or an upload that carries a preset), in the same transaction as the writes to `documents`. Raises `AlreadyProcessing` if a job is unfinished |
| `queue.request_rendition(conn, document_id, ext, fmt)` | To make sure a rendition in that format exists. Repeated calls run one render job |
| `queue.rendition(conn, document_id, fmt)`, `rendition_path`, `note_pages` | To read a rendition's state and key, and to record the page count of a PDF original |
| `queue.cancel_document(conn, document_id)` | Cancel processing, and moving to the trash. Running and waiting jobs become `cancelled` |
| `queue.remove_results(conn, document_id)` | Remove from search. Cancels as above and marks finished process jobs `removed`. The API deletes the chunks |
| `queue.purge_document(conn, document_id)` | Permanent deletion: the history and rendition rows go too |
| `queue.due_for_settling(conn, limit)`, `mark_settled(conn, job_id)` | The billing loop reads the jobs to settle and marks each in the same transaction as its ledger entry |
| `queue.recent_part_tokens(conn, model_id, processor_id, window)` | Measured estimates: the mean tokens of recent parts |
| `queue.prune_parts(conn)` | Housekeeping. Keeps the parts of each document's last two successful jobs |
| `queue.overview(conn)`, `registry.instances(conn)`, `registry.alive(conn)` | The queue and instances on the admin screen, and whether a processor is up |
| `queue.remove_processor(conn, processor_id)` | Deletes the row of a processor taken out of service and fails the jobs waiting for it |
| `registry.read_as_for(conn, processor_id, ext, read_as)` | What the processor has to read for an `ext` original. Checked when a rule is saved |
| `registry.format_of(name, content_type)` | The format (extension) of a file |

The API decides what runs a job and what it costs. It resolves a preset rule into a `queue.Work`
(processor, format to read, the options to use, model), and the job row copies it, so a job does
not depend on the preset afterwards. When the format to read differs from the original, a rendition
in that format is made first, and the system picks the converter. A job that costs money also gets
a `queue.Billing` (who is charged, the reservation, price snapshots). Amounts and the ledger exist
only in the API.

## License

Apache License 2.0, in [LICENSE](LICENSE). The rest of Sergo is under the Business Source License
1.1 ([LICENSE.md](../../LICENSE.md)); this package does not depend on it.
