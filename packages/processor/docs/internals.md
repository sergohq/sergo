# Internals: why it is built this way

The details (SQL, conditions, exception handling) are in the docstrings. This document gives the
reasons and a few measurements. What must be kept is in [contract](contract.md). Modules and the
functions the API calls are in the [README](../README.md).

## The life of a job: `queue/`

A render job converts the original into another format and produces a rendition. A process job
reads the original or a rendition and produces chunks. Only process jobs count toward a document's
processing status.

```mermaid
stateDiagram-v2
  [*] --> queued: submit · request_rendition
  [*] --> waiting: submit — reads a rendition not made yet (process)
  [*] --> failed: submit — no rule · no way to make the rendition (process)
  waiting --> queued: the render job of that rendition finishes
  waiting --> failed: render job failed · converter removed
  queued --> failed: its processor removed
  queued --> running: claim (SKIP LOCKED, render first, run_after passed)
  running --> done: finish · finish_render
  running --> queued: Retry · reclaim (attempts left, run_after = now + backoff)
  running --> queued: RateLimited — defer (attempts given back)
  running --> failed: Reject · bad options · attempts used up
  waiting --> cancelled: Cancel processing · Remove from search · trash
  queued --> cancelled: Cancel processing · Remove from search · trash
  running --> cancelled: Cancel processing · Remove from search · trash
  done --> removed: Remove from search
  failed --> removed: Remove from search
  done --> [*]: purge
  failed --> [*]: purge
  cancelled --> [*]: purge
  removed --> [*]: purge
```

- The `processor_jobs` table is the source of truth. Processors claim straight from the database,
  as many jobs as they have free slots. A notification (LISTEN/NOTIFY) tells them when to claim,
  and polling every 60 seconds picks up what a notification missed (see
  [The loop and wakeups](#the-loop-and-wakeups)).
- `claim` takes one job in a single CTE statement, and that statement is the whole transaction.
  No lock is held for the minutes a parse can take. Claiming one job at a time lets the per-model
  concurrency count include the jobs claimed a moment ago.
- Render jobs are claimed before process jobs, because a user is usually waiting for the
  rendition. It only matters when one pool serves both kinds.
- `SKIP LOCKED` protects a row only inside the claiming transaction, so a process that dies after
  setting `running` (an OOM kill, say) leaves the job behind. Hence the lease (5 minutes), which
  the holder extends every third of its length, and the reclaim that every instance runs for all
  jobs, not only its own.
  - A holder counts as gone in two cases: the lease expired, or the instance in `claimed_by`
    stopped its heartbeat (`registry.STALE_SECONDS`, 3 minutes). The error column says "lease
    expired" or "the processor stopped". Waiting for the lease alone would leave the documents of
    a dead processor showing as Processing for the full five minutes.
  - An instance that restarts under the same id returns its own running jobs in `join()`
    (`queue.reclaim_own`, "the processor restarted"). A restarted container keeps its hostname and
    pid, so the holder of those jobs is its dead predecessor.
  - Instance ids (hostname:pid) must therefore be unique among running instances. In Docker, the
    hostname is the container id and the main process is pid 1, so replicas differ and a restarted
    container keeps its id. Pinning `hostname:` for replicas in compose would make them collide.
    In Kubernetes the pod name is the hostname, and the same rule holds.
- The holder's UPDATEs (`extend`, `finish`, `fail`) are conditional on `id, running, claimed_by`.
  Zero rows means the job was cancelled or its lease moved on, and the result is discarded.
  Reclaiming clears `claimed_by` and a new claim writes its own name, which is what tells the two
  holders apart.
- Cancelling is a status, `cancelled`. The row stays because the work done up to then, and what it
  cost, has to stay on record. The holder clears itself from the row with release when it stops.
  If it died first, reclaim clears it once the lease has expired.
- A retry does not run at once: `claim` skips the job until `run_after`. The backoff steps are
  part of the contract (30 seconds, 2 minutes, 10 minutes).
- `submit` refuses with `AlreadyProcessing` when the document has an unfinished process job. It
  never cancels the old job silently: if two people approve the same file only one job runs, and
  the later approval does not replace work, and cost, the earlier one started.
- A job row carries no file content and no document attributes. `processor_id`,
  `rendition_format` and `options` are a copy of the `queue.Work` the API passed, so the row still
  says what the job ran with after an admin changes the rule. Options are validated twice: by the
  API against the JSON Schema when a rule is saved, and by the processor against its pydantic
  model after claiming. `preset_id` only names the preset in the history.
- `rendition_format` means the same thing on both kinds of job: the format a render job makes and
  the format a process job reads. That is how a finished render job finds the `waiting` jobs of
  the same document and format.

## Announcements and render routing: `registry`

- A processor id is `task.method` (`read-pdf.pypdfium2`, `transcribe-page.llm`). The task is
  verb-object and the method is the library, tool or technique. The task comes first because it is
  what an admin chooses by in a rule: sorted by id, alternatives for the same task sit together
  (a `read-pdf.pdfplumber` would land next to `read-pdf.pypdfium2`). The separator is a dot, not a
  slash, so the id can go into a URL path as is (`DELETE /admin/processors/{id}`).
- The id does not contain the image name, so it survives changes in packaging. Ids are stored in
  preset rules, jobs, estimates and chunk metadata, while images get merged, renamed and split.
  Two images may also serve the same processor and share its queue.
- Which image a processor runs in is recorded twice. Where it runs now is
  `processor_instances.image`, per instance. What to start when it is down is `processors.image`,
  the image that announced last.
- Whether a processor is alive comes from `processor_instances`. The heartbeat is an upsert, so an
  instance whose row was deleted while a laptop slept comes back with the next beat. A row silent
  for over a day is deleted by another instance's heartbeat.
- There is no switch to turn a single processor off. Turn the preset off or delete the rule. With
  two switches, "why is it not running" would have two places to look.
- `uses_model` says whether the processor calls a model. Model choice, estimates and credits hinge
  on it, not on the preset.
- An admin removes the row of a processor taken out of service with `queue.remove_processor()`.
  Otherwise jobs for that id would wait forever. Waiting jobs fail with "Processor removed", and
  for a converter so do the process jobs waiting for its renditions. Left in `waiting`, they would
  make every reprocess raise `AlreadyProcessing`.
- Process jobs are not routed here. The API finds the rule for (preset, format), passes it as a
  `queue.Work`, and `submit` only records it. When there is no rule, the API passes the reason and
  `submit` stores a `failed` row, so the document shows the failure and its cause.
- `route_render(ext, target)` picks the converter for a render job. Several candidates are
  narrowed to those that are alive, and if more than one remains the routing fails as ambiguous.
  There is no implicit rule such as alphabetical order. A rule names only the format to read and
  never a converter: choosing one per rule would produce several renditions of the same original.
- Jobs are inserted whether or not the processor is alive. If it is down, the job waits as
  `queued`. Container restarts are common, and failing each time would mean pressing Reprocess
  again and again. The screen shows "Not running" meanwhile.

## Renditions: office files are read through a PDF

```mermaid
sequenceDiagram
  participant A as api
  participant J as processor_jobs
  participant R as processor_renditions
  participant O as convert-office.libreoffice
  participant B as read-pdf.pypdfium2
  Note over A: Basic pptx rule = read-pdf.pypdfium2, read_as=pdf
  A->>J: submit(work) — original is pptx, reads pdf, no pdf rendition yet
  A->>J: render job (convert-office, rendition_format=pdf) + process job waiting
  O->>J: claim (render first)
  O->>O: soffice → workdir/deck.pdf → File
  O->>J: finish_render — render done + waiting process job queued
  O->>R: (doc, pdf, derived/{doc}/document.pdf, convert-office.libreoffice@version), then store the file
  B->>J: claim · read rendition · chunks · finish — one transaction with chunks
```

- A rule points at the processor that makes the chunks, and holds its options. The conversion
  needs no options. Cutting the PDF into chunks does.
- A rendition depends only on the original, so there is one per document and format
  (`derived/{doc}/document.{format}`). The key does not contain the original's name, so a rename
  cannot break it. A reprocess reads the existing rendition.
- One unfinished render job exists per (document, format), enforced by a partial unique index.
  When a render job fails, the process jobs waiting for it fail with the same reason, and a
  reprocess tries the conversion again.
- `finish_file` stores the file only after the condition in `finish_render` has passed, so a
  cancelled older render job cannot overwrite a newer rendition.
- A rendition is always made from the original, never from another rendition, so there are no
  cycles.
- A chunk's `metadata.page` is the page of the PDF. It can differ from the slide number of the
  original.
- `processor_renditions.page_count` is the page count of the PDF, on which estimates for model
  jobs are based. A converter returns it as `File(path, page_count=n)`. For a PDF original, the
  API counts the pages and records a row that points at the original with `queue.note_pages`.

The converter itself (the soffice profile, exit codes, the timeout) is described in
[apps/processor-libreoffice/README.md](../../../apps/processor-libreoffice/README.md).

## The loop and wakeups

`serving` and `wakeups`.

- The loop is a helper, `serving.serve`, and an image's `main.py` only defines pools. `Host` and
  `JobHandle` keep the contract, so an image that needs another shape can write its own loop.
- The contract is deliberately narrow. When the loop, slots and shutdown all lived in one runner
  class that images only configured, the code did not show which parts every image had to keep.
  Now the contract is `Host` and `JobHandle`, and the loop is a helper on top of them.
- `serving` takes no per-image switches or options. An image that has to run differently (GPU
  batching, a converter that admits jobs by free memory) copies `serving.py` into its own
  `main.py` and changes it. Switches would pile up until images were back to configuring a runner.
  Shared code moves into a helper only when two images really use it the same way.
- A pool is a set of processors that share slots. On each wakeup, free slots are filled by
  claiming for all processors of the pool at once: render jobs first, then lower `priority`, then
  older jobs, one claim per slot. The slots on the instance row are the sum over the pools.
  Claiming across the pool, not processor by processor in turn, keeps the order predictable (a
  docx that arrives later does not overtake a pdf) and avoids asking for processors that have no
  jobs. If fairness between users is ever needed, it belongs in the ORDER BY of `claim`.
- Why pools are separate.
  - Parsers share one pool. In a single Python process, a slot per parser would have them share
    one core, each slower, with more files held open in memory. Two slots are enough to fill the
    gaps while a job waits for a file or the database.
  - Model calls get their own pool. They spend most of their time waiting for a response, so
    throughput grows with the number of slots. In the same pool as parsers, each would take slots
    from the other.
  - A processor that starts child processes, like soffice, really uses CPU and memory per slot.
    It runs in its own container, with a memory limit set alongside its slots (2 for libreoffice).
- The only thing the contract asks of the loop is to call `leave()` after the running jobs have
  ended. The heartbeat and reclaim run every 60 seconds in a task started by `join()`. The
  instance keeps showing as alive while the loop sleeps or blocks, and the reclaim UPDATEs do not
  repeat on every wakeup.
- On SIGTERM the loop stops claiming and waits for the running jobs. If the container's stop grace
  period ends first and the process is killed, the rows stay `running` and are reclaimed. There is
  no way to give jobs back on shutdown, and the price is one lost attempt.

### Wakeups: LISTEN/NOTIFY and polling

```mermaid
flowchart LR
  T["processor_jobs trigger<br/>pg_notify(processor_id)"] --> W["Wakeups<br/>LISTEN connection"]
  W -->|event| L["serving loop"]
  D["earliest run_after"] -->|timeout| L
  P["poll 60s"] --> L
  L --> C["claim"]
```

- The trigger (`tables.NOTIFY_DDL`) sends the `processor_id` on channel `processor_jobs` when a
  job becomes claimable: a row turns `queued` (submitted, rendition ready, retry, reclaim) or
  leaves `running` (the model's concurrency limit frees up). Postgres merges identical payloads
  within a transaction.
- The loop opens one LISTEN connection through `Wakeups` and repeats claim, then `wake.sleep()`.
  It wakes on whichever comes first: a notification, one of its own jobs ending, the earliest
  `run_after` (`queue.next_due`), the polling interval or the shutdown signal. `sleep` clears the
  notification flag right after waking, so a notification that arrives while the loop is claiming
  wakes the next `sleep` at once and is not lost.
- A notification is a hint. Polling is what guarantees progress. NOTIFY is fire-and-forget, so
  whatever is sent while the connection is down is gone. The listener therefore reconnects with a
  delay that doubles from 1 second up to 30, and wakes the loop once after connecting to pick up
  what was missed. TCP keepalives reveal a connection that died silently, and the 60-second poll
  covers the rest.
- With notifications, a submitted txt file is claimed in about 0.02 seconds. With polling alone
  the wait is anywhere up to the polling interval. This is what allowed the interval to grow from
  2 to 60 seconds, cutting the idle queries of each instance to a thirtieth while latency went
  down. The cost is one connection outside the pool per instance, and one trigger. Behind
  pgbouncer in transaction mode, point only the LISTEN connection straight at Postgres.
- Reclaim runs every 60 seconds, so a dead job returns after the heartbeat is judged stale
  (3 minutes) or the lease expires (5 minutes), plus up to 60 seconds. The jobs of a restarted
  instance return as soon as it starts.

## Sync work and CPU: threads, and replicas to scale

- Processors run sync functions off the loop with `asyncio.to_thread`. In one Python process, CPU
  work uses one core however many slots there are. A cancelled job's function runs to its end and
  only its result is discarded, holding a slot meanwhile. A subprocess is different: cancelling
  the coroutine kills the child.
- To use more cores, run more replicas. Two replicas with two thread slots each were faster than
  one process with a process pool of two on the same two cores (14.8 against 17.9 seconds for
  eight 800-page text PDFs) and used less memory (327 against 397 MiB). Nothing is pickled between
  processes, and the chunk writes are split across the replicas too. A process-pool executor
  existed once and was removed for this reason.
- The PDF work of baseline (extraction, single-page PDFs, page images) releases the GIL while it
  is inside PDFium. PDFium is not thread-safe, though, so all of it queues behind one lock in
  `sergo_processor/pdf.py`. The API counts and renders pages through the same module. A page that
  is slow to render therefore delays only the other PDF work in that container, and never the
  loop with its lease extensions and heartbeat.
- In Kubernetes, scale with replicas: one or two thread slots per pod in the cpu pool, resource
  requests that match real use, and an OOM kill that takes down a single pod. In compose, set
  `SERGO_BASELINE_CPU_REPLICAS`.

## Deployment with docker compose

- The baseline image runs as one service per pool: `baseline-cpu` (`serve --pool cpu`, 2 slots)
  and `baseline-io` (`--pool io`, 16 slots). Only `baseline-io` mounts the master key volume, so
  the service that parses untrusted files cannot open provider keys.
- When CPU is short, add replicas of `baseline-cpu` with `SERGO_BASELINE_CPU_REPLICAS` in `.env`
  (compose's `deploy.replicas`, default 1). `docker compose up -d --scale baseline-cpu=N` works
  for a moment, but the next `up` goes back to the configured value. Scale `baseline-io` with
  slots, not replicas: its real limit is the concurrency per model, and more instances make it
  easier to exceed that limit at the same instant.
- libreoffice is separate and scales with `SERGO_LIBREOFFICE_REPLICAS`. Its `mem_limit`
  (`SERGO_LIBREOFFICE_MEM`) applies to each replica.
- Every process has a cap on DB connections, with no overflow. The image sets it to fit its pools
  (3 for baseline-cpu, 4 for baseline-io, 3 for libreoffice) and operators can override it with
  `SERGO_BASELINE_CPU_DB_POOL`, `SERGO_BASELINE_IO_DB_POOL` and `SERGO_LIBREOFFICE_DB_POOL`. Jobs
  hold a connection only briefly, so even 16 slots use a few at a time. The long holds are the
  chunk writes of large documents, one per cpu slot. Model jobs touch the database for a moment at
  the end of each page. A small cap keeps the total (30 for the API plus replicas times cap) under
  Postgres `max_connections` (100) as replicas are added. A job that finds no free connection
  waits, and after 30 seconds it is retried.
- There is no healthcheck. Compose restarts a dead container, and
  `processor_instances.last_seen_at` says whether an instance is alive.

## One job: `job.run` and `JobHandle`

- `job.run(handle, processor)` is the whole sequence of one job run with a `Processor`. An image
  whose work does not fit "one job is one `run()`" (GPU batching, streaming) uses `JobHandle`
  directly. The handle keeps the conditions and transactions.
- The sequence: after the claim, `handle.document()` (if the document is missing or trashed, the
  job is cancelled and that is the end), then `handle.source()` (the file to read; a missing one
  is rejected), then by kind.
  - Render job: `run()` under `keep_alive`, which extends the lease, then `finish_file` (the
    condition, the rendition row and the stored file in one transaction).
  - Process job: validate the options (invalid ones fail the job), `run()`, then `finish_chunks`
    (`done`, and the DELETE and upsert of chunks, in one transaction).
  - Finally the workdir is deleted (`close`).
- When a conditional write matches no row, `JobHandle` raises `Lost`. The handle is the only way
  to change a job row, so however a loop is written, a cancelled job never writes its result.
- For a processor that works part by part, each `ctx.progress` calls `handle.part`. It writes the
  result and usage with no status condition, so a part that cost money after a cancellation is
  kept. It also extends the lease and learns whether the job is still its own. That shortens the
  delay in noticing a cancellation from a third of the lease to one part.
- A retry is the same job row, so the finished parts in `processor_job_parts` come back as
  `ctx.done_parts` and are skipped.
- Parts are kept only for a document's last successful job and the one before it (`prune_parts`,
  run by the API's housekeeping). They are material for comparison and the sample for measured
  estimates. Parts of unfinished or unsettled jobs are never deleted.
- `RateLimited` goes to `handle.defer`: the attempt is given back and `run_after` is set to now
  plus the retry-after, or else the `model_retry_seconds` copied onto the job at approval, or else
  30 seconds. A long rate limit never ends a job as failed.
- The concurrency limit per model: `claim` takes one job at a time and skips a job whose model
  already has `model_max_concurrency` jobs running. The limit and the wait are copied onto the job
  row at approval, so nothing here reads the API's `models` table. Two instances claiming at the
  same instant can exceed the limit briefly, and the 429 wait absorbs the excess.
- The log prefix `[job 123 doc abc]` comes from a context variable (`logs.job_context`). It is
  added even when processor code and format libraries use a plain logger, and it carries over into
  functions run through `asyncio.to_thread`.
