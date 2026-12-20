# The processor contract

A processor has no HTTP endpoint. It claims jobs from the database, runs them, and writes the
results to tables. This document is the whole agreement between a processor and the rest of Sergo.
An image that keeps it is free to choose its own language, loop and execution model.

In Python, `Host` and `JobHandle` in `sergo_processor.contract` keep the contract for you. In any
other language, this document is the reference. Table ownership and the functions the API calls are
in the [README](../README.md). The reasons behind the design are in [internals](internals.md).

## Layers

| Layer | What | A change affects |
|---|---|---|
| Contract | Sections 1 to 9 below. Code: `contract` (`Host`, `JobHandle`) on top of `queue`, `registry`, `output` and `storage` | Every image. The package tests (`tests/test_job.py`) guard it |
| Helpers | `serving` (the loop), `job.run` (the steps of one job), `processor` (`Processor`, `Context`, exceptions), `wakeups`, `logs`, `split`, `sealed` | Only the images that use them. An image may write its own instead |
| Image | `main.py`: which processors run, and how many at once (pools and slots) | That image |

## 1. Announce: `processors`

- On startup, upsert one row for each processor the image serves. Replicas share the row.
- Columns: `id` (`task.method`, never the image name), `version`, `kind` (`read` or `convert`),
  `name`, `description`, `input_formats`, `output_format` (`convert` only), `options_schema` (a JSON
  Schema that carries the defaults), `uses_model`, `default_input_tokens_per_page`,
  `default_output_tokens_per_page`, and `image`, the image that announced.
- Update only these columns (`registry.CODE_COLUMNS` and `image`), so a restart never clears a
  column an admin owns. `image` keeps the last announcer: when two images serve the same processor,
  the later one wins.

## 2. Heartbeat: `processor_instances`

- The instance id is `hostname:pid`, the same value as `claimed_by` on a job row.
- Upsert the row on startup and every 60 seconds (`image`, processor ids, total slots,
  `last_seen_at`). An instance with no heartbeat for 180 seconds counts as down. Delete the row on a
  clean stop (leave).
- The heartbeat runs apart from the polling loop. In Python, `Host.join()` starts the task.

## 3. Reclaim: on startup and every 60 seconds

- Take back `running` rows whose holder is gone, including rows claimed by other instances. A holder
  is gone when the lease has expired or the instance in `claimed_by` has stopped its heartbeat. If
  attempts remain, the row goes back to `queued` with `run_after` = now + 30 seconds. Otherwise it
  becomes `failed`. When a render job fails, the process jobs waiting for its rendition fail with
  the same error.
- A `cancelled` row that still has a holder after its lease expired only has the holder cleared.
- Every instance reclaims, so when one image dies completely another image returns its jobs.
- Reclaiming depends on time alone, so every 60 seconds is enough. Running it on every wakeup would
  only add UPDATEs when notifications arrive in bursts. In Python, the heartbeat task does it.
- An instance that restarts under the same id takes back its own `running` rows at once: their
  holder is its dead predecessor.

## 4. Claim

- Pick one row that is `queued`, belongs to one of your processor ids, has a `run_after` in the past
  or none, and is within the model's concurrency limit (`model_max_concurrency`, counted as the
  `running` rows for that model). Order: render jobs first, then lower `priority`, then older rows.
  When you claim for several processors at once, this order applies across all of them.
- `priority` is 0 when someone is waiting for the job and 1 for a render job queued ahead of need by
  an estimate. When a waiting request arrives, `request_rendition` raises the queued job to 0.
- Select with `FOR UPDATE SKIP LOCKED` and, in the same statement, set `running`, `claimed_by` =
  you, `lease_until` = now + lease, `attempts + 1` and `started_at`. Claim one row at a time, so the
  concurrency count sees the rows you claimed a moment ago.
- A job whose processor is down does not fail. It waits as `queued`.

## 5. While a job runs

- Extend the lease (5 minutes by default) every third of its length.
- Every UPDATE of a claimed job row is conditional on `id`, `status = 'running'` and `claimed_by` =
  you. Zero rows means the job was cancelled or its lease passed to another instance: discard the
  result and release (see Lost in section 6).
- If the `documents` row is missing or has `deleted_at` set, mark the job `cancelled` and stop. The
  API cancels jobs when it trashes a document, so this is a safety net.
- The file to read: a render job reads the original. A process job reads the rendition named by
  `rendition_format` (`processor_renditions.path`) when it is set, and the original otherwise. A
  missing file is a permanent failure.
- Validate the `options` on the job row against your own schema. Invalid options are a permanent
  failure.
- A processor that works part by part (pages, for example) does this for each part, in one
  transaction:
  - upsert (job, part) into `processor_job_parts` with the result, token counts and warnings
  - add the tokens to `input_tokens` and `output_tokens` on the job row
  - write both without the condition above, because a part that cost money after a cancellation
    still has to be billed. Only the lease extension is conditional. Stop when it updates zero rows.
- On a retry, skip the parts that already exist, so they are not billed twice.

## 6. Finish

| Outcome | Job row | In the same transaction |
|---|---|---|
| Process job succeeded | `done`, `warnings`, `processor_version` | Delete the document's `chunks` and write the new ones (shape below) |
| Render job succeeded | `done`, `warnings`, `processor_version` | Upsert `processor_renditions` (path, `page_count`, `processor_id`, `processor_version`), move the process jobs waiting for this rendition to `queued`, and, once the condition has passed, put the file from the workdir at the rendition key |
| Permanent failure | `failed`, `error` | For a render job, fail the waiting process jobs too ("Conversion to .pdf failed: …") |
| Failure worth retrying | `queued` with `run_after` = now + 30 seconds, then 2 minutes, then 10 minutes (the last value repeats) while attempts remain. Otherwise `failed` | Same as above |
| Told to wait (429) | `queued`, `attempts - 1`, `run_after` = retry-after, else the job's `model_retry_seconds`, else 30 seconds | Finished parts stay |
| Cancelled or reclaimed (Lost) | Unchanged. If `status != 'running'` and the row still has your name, clear `claimed_by` (release) | |

- Clear `claimed_by` and `lease_until` on failed and retried rows as well. A finished row (`done`,
  `failed`, `cancelled`) keeps no `model_api_key`.
- The shape of a chunk. Search and previews rely on it.
  - id `{document_id}:{5-digit sequence}`. Sorted ids give document order, and the first chunk is
    the preview.
  - `title` is the document name. `metadata` is what the processor returned plus `page` and
    `processor_id`.
  - `folder_id` is the document's folder at the moment of writing (read `documents` with
    `FOR SHARE`).
  - Remove NUL characters and add the warning "Removed NUL characters from N chunks".
  - Writing `chunks` is the last step. The `sergo_search` trigger hands the rows on to embedding and
    indexing.

## 7. Files

- Keys are relative and independent of the storage backend: originals under `originals/…`,
  renditions at `derived/{document_id}/document.{format}`. Go through the Store in
  `sergo_processor.storage` only: fetch the file to read with `local`, and write the result with
  `put_file`, which replaces the key atomically.
- Temporary files live on local disk outside the store, in `/tmp/sergo-jobs/job-{id}` (the Host's
  `work_dir`). Delete them when the job ends.

## 8. Stop: leave

- On a termination signal, stop claiming, finish the running jobs, then delete the instance row.
- If the process is killed, its rows stay `running` and the reclaim in section 3 returns them. Each
  loses one attempt.

## 9. Wakeups: optional

- A trigger on `processor_jobs` sends the `processor_id` on channel `processor_jobs` whenever a job
  becomes claimable: a row turns `queued`, or a row leaves `running`. You may LISTEN and claim
  sooner, or ignore it.
- A notification is a hint and can be lost. Keep reclaiming and claiming on a 60-second cycle
  regardless. Retries and 429 waits become claimable when `run_after` passes, with no notification,
  so watch for that time as well.

## Why

- The backoff steps and the default 429 wait are part of the contract, not of each image. Users see
  them as how failures behave, so they must be the same everywhere.
- Finishing a job and its side effects share one transaction, so the status can never disagree with
  the chunks or the rendition.
- Why the contract is this narrow, and why the loop is a helper (`serving`), is in
  [internals](internals.md#the-loop-and-wakeups).
