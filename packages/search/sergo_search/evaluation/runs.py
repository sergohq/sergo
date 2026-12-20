"""Runs BEIR queries with one index definition and writes the results in the runs format.

The runs format is what the external scorer reads.

    <out>/
      RUN.json        run metadata: run_meta()
      results.jsonl   one line per query: result_line()

One run is one index definition on one dataset, because the scorer and the viewer compare run
by run. Nothing is written when results already exist: a run is never edited once written, and
a new run goes to a new folder. The format (keys, their order, keys present only when set) is a
contract with the scorer, so tests/test_runs_format.py pins it.

Every query is run. Filtering out queries without judgments and scoring missing queries as 0 are
the scorer's job.
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from sergo_search import chunks, embedders, indexes, rerankers, retrieval
from sergo_search.config import dump
from sergo_search.errors import ConfigError
from sergo_search.evaluation import beir
from sergo_search.models import Embedder, Hit, IndexDef, Query, Reranker
from sergo_search.runtime import Runtime
from sergo_search.tables import chunks as chunks_table

log = logging.getLogger(__name__)

RUN_FILE = "RUN.json"
RESULTS_FILE = "results.jsonl"
SYSTEM = "sergo-search"

# One search result is one chunks row. In BEIR one document is one chunk, so one result equals
# one corpus `_id`
UNIT = "chunk"

# A few hundred queries take tens of seconds. With no output until the end, a run in progress
# cannot be told from a hung one
_PROGRESS = 50


@dataclass(frozen=True)
class RunSummary:
    """What run wrote: the directory, the number of queries and how many of them failed."""

    out: Path
    queries: int
    errors: int


def _embedder_meta(e: Embedder | None) -> dict | None:
    return {"id": e.id, **e.settings()} if e else None


def _reranker_meta(r: Reranker) -> dict:
    return {"id": r.id, **r.settings()}


def run_meta(
    d: IndexDef,
    *,
    dataset: str,
    built_at: str | None,
    system: str,
    description: str | None,
    dataset_id: str,
    load_options: dict[str, Any],
    limit: int | None,
    top_k: int,
    created_at: str,
    producer: str,
    overrides: dict | None = None,
) -> dict[str, Any]:
    """Builds the content of RUN.json.

    The comparison view shows how two runs differ through config. An equal settings_fp means
    equal settings. What the fingerprint is computed from is included as well, so the difference
    shows at a glance. d is the definition with overrides merged in
    (retrieval.apply_overrides). reranker and overrides are included only when set, so a run
    without rerank keeps the format it had before those keys existed.
    """
    meta: dict[str, Any] = {"dataset": dataset}
    if built_at:
        meta["dataset_built_at"] = built_at
    meta["system"] = system
    if description:
        meta["description"] = description
    config: dict[str, Any] = {
        "index": d.id,
        "backend": d.backend,
        "settings_fp": d.settings_fp,
        "applied_index_fp": d.applied_index_fp,
        "dense_embedder": _embedder_meta(d.dense_embedder),
        "sparse_embedder": _embedder_meta(d.sparse_embedder),
    }
    if d.reranker:
        config["reranker"] = _reranker_meta(d.reranker)
    config["index_config"] = dump(d.index_config)
    config["query_defaults"] = dump(d.query_defaults)
    if overrides:
        config["overrides"] = overrides
    config["chunks_dataset"] = dataset_id
    config.update(load_options)
    if limit is not None:
        config["limit"] = limit
    meta["config"] = config
    meta["retrieval"] = {"unit": UNIT, "top_k": top_k}
    meta["created_at"] = created_at
    meta["producer"] = producer
    return meta


def result_line(
    qid: str, hits: list[Hit], rows: dict[str, Any], *, dataset_id: str, latency_ms: int
) -> dict[str, Any]:
    """Builds one line of results.jsonl.

    Each chunk id is mapped back to its corpus `_id`, or kept as is when that is not possible. An
    id kept as is does not exist in the dataset, so the scorer counts it as a miss and records it
    under unknown_ids. Such results are not filtered out, because retrieving them is itself a
    wrong answer of the search system.
    """
    retrieved: list[dict[str, Any]] = []
    for h in hits:
        row = rows.get(h.chunk_id)
        if row is None:
            # The id is in the index but not in chunks: sync is behind
            retrieved.append({"id": h.chunk_id, "score": h.score})
        elif (row.metadata or {}).get(beir.DATASET_KEY) != dataset_id:
            # A chunk of another dataset. Original ids can overlap, as in MIRACL ko and en, so
            # writing document_id could get it counted as a correct answer by accident
            retrieved.append({"id": h.chunk_id, "score": h.score, "text": row.text})
        else:
            retrieved.append({"id": row.document_id, "score": h.score, "text": row.text})
    line: dict[str, Any] = {"query_id": qid, "retrieved": retrieved, "latency_ms": latency_ms}
    # The explanation the adapter attached (per-signal ranks and the like). The viewer shows it
    # as is
    details = [h.detail for h in hits]
    if any(details):
        line["extra"] = {"detail": details}
    return line


def error_line(qid: str, error: Exception) -> dict[str, Any]:
    """Builds the line of a failed query. With retrieved left empty, the scorer scores it 0."""
    return {"query_id": qid, "retrieved": [], "error": f"{type(error).__name__}: {error}"}


def _warn_shallow_pool(d: IndexDef) -> None:
    """Warns when there are fewer candidates than top_k, since the last ranks are scored empty.

    Candidates are gathered by the per-signal fetch, and rerank cuts them down again to
    candidates.
    """
    p = d.query_defaults
    pool = max((getattr(p, s).fetch for s in p.SIGNALS if getattr(p, s).active), default=0)
    if pool and pool < p.top_k:
        log.warning(
            "index %s: fetch is %d but top_k is %d; ranks past it stay empty", d.id, pool, p.top_k
        )
    if p.rerank.active and p.rerank.candidates < p.top_k:
        log.warning(
            "index %s: rerank.candidates is %d but top_k is %d; ranks past it stay empty",
            d.id,
            p.rerank.candidates,
            p.top_k,
        )


async def _load_options(rt: Runtime, dataset_id: str) -> dict[str, Any]:
    """Reads the options that the load kept in chunks.metadata.

    They are read from the chunks loaded with this prefix (dataset_id). More than one value
    means chunks loaded with different options are mixed in, so the values are kept as a list.
    metadata has no index and the whole of chunks is scanned, so all options are read in one
    query.
    """
    stmt = (
        select(*(chunks_table.c.metadata[key] for key in beir.LOAD_OPTIONS))
        .distinct()
        .where(chunks_table.c.metadata[beir.DATASET_KEY].astext == dataset_id)
    )
    async with rt.db.connect() as conn:
        rows = (await conn.execute(stmt)).all()
    if not rows:
        log.warning("no chunks loaded as dataset %s; every result id will be unknown", dataset_id)
    options: dict[str, Any] = {}
    for i, key in enumerate(beir.LOAD_OPTIONS):
        # JSON values may be unhashable, so duplicates are removed with a list, not a set
        values: list[Any] = []
        for row in rows:
            if row[i] not in values:
                values.append(row[i])
        options[key] = values[0] if len(values) == 1 else sorted(values, key=str) or None
    return options


async def _git(*args: str) -> str | None:
    """Returns the output of a git command run in this package, or None when it fails."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=Path(__file__).parent,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return None
    out, _ = await proc.communicate()
    return out.decode().strip() if proc.returncode == 0 else None


async def _producer() -> str:
    """Returns the code version.

    With uncommitted changes the code differs even at the same sha, so -dirty is appended.
    """
    sha = await _git("rev-parse", "--short", "HEAD")
    if sha is None:
        return SYSTEM
    dirty = await _git("status", "--porcelain", "--untracked-files=no")
    return f"{SYSTEM} @ {sha}{'-dirty' if dirty else ''}"


def _refuse_existing(*paths: Path) -> None:
    for path in paths:
        if path.exists():
            raise FileExistsError(f"{path} already exists; write a new run directory instead")


async def _load_definition(rt: Runtime, index_name: str, overrides: dict | None) -> IndexDef:
    """Returns the definition a run uses, with overrides merged in.

    Raises when the run could not be trusted: the index is not built, or it was built from
    other settings than the current ones.
    """
    async with rt.db.connect() as conn:
        d = await indexes.load(conn, index_name)
        retrieval.require_built(d)
        if d.status != "ready":
            # RUN.json would record the current config while the index that answers was built
            # from the old one. The config really used cannot be known, so this is refused
            # and not just warned about
            raise ConfigError(f"index {index_name} needs a rebuild (applied {d.applied_index_fp})")
        # Reports config errors in overrides, or in a definition edited through SQL, up front
        # and not as a failure of every query
        return await retrieval.apply_overrides(conn, d, overrides)


async def _check_servers(rt: Runtime, d: IndexDef) -> None:
    """Checks the embedder and reranker servers that the queries will call.

    Done before the first query, so the check does not count toward its latency.
    """
    if d.query_defaults.dense.active and d.dense_embedder:
        await embedders.checked(rt, d.dense_embedder)
    if d.reranker:
        await rerankers.checked(rt, d.reranker)


async def _run_query(
    rt: Runtime, d: IndexDef, qid: str, text: str, *, dataset_id: str
) -> dict[str, Any]:
    """Runs one query and returns its line of results.jsonl: result_line, or error_line."""
    started = time.perf_counter()
    try:
        vector = await retrieval.query_vector(rt, d, text)
        q = Query(text=text, vector=vector, params=d.query_defaults)
        hits = await retrieval.search_prepared(rt, d, q)
    except Exception as e:  # noqa: BLE001 - any failure is recorded as that query's error
        log.warning("query %s failed: %s", qid, e)
        return error_line(qid, e)
    # Measures from the query embedding through the backend response and rerank. The lookup that
    # reads the text is only for the result file, so it is left out
    latency_ms = round((time.perf_counter() - started) * 1000)
    async with rt.db.connect() as conn:
        rows = await chunks.fetch(conn, [h.chunk_id for h in hits])
    return result_line(qid, hits, rows, dataset_id=dataset_id, latency_ms=latency_ms)


async def _write_results(
    rt: Runtime,
    d: IndexDef,
    queries: list[tuple[str, str]],
    results_path: Path,
    *,
    dataset_id: str,
) -> int:
    """Runs the queries and writes one line each to results_path. Returns how many failed.

    The lines go to a .partial file that is renamed at the end. Only a run that finished shows
    up as results.jsonl, so a file cut off midway is never scored as a complete one.
    """
    partial = results_path.with_name(f"{results_path.name}.partial")
    errors = 0
    try:
        with partial.open("w", encoding="utf-8") as f:
            for done, (qid, text) in enumerate(queries, 1):
                line = await _run_query(rt, d, qid, text, dataset_id=dataset_id)
                if "error" in line:
                    errors += 1
                    # A failure on the very first query means the embedder or the backend is
                    # unreachable, and all the other queries would fail too
                    if done == 1:
                        raise RuntimeError(f"first query failed: {line['error']}")
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
                if done % _PROGRESS == 0:
                    log.info("searched %d/%d queries", done, len(queries))
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    partial.replace(results_path)
    return errors


async def run(
    rt: Runtime,
    dataset: Path,
    index_name: str,
    out: Path,
    *,
    dataset_id: str,
    dataset_name: str | None = None,
    top_k: int | None = None,
    overrides: dict | None = None,
    system: str = SYSTEM,
    description: str | None = None,
    limit: int | None = None,
) -> RunSummary:
    """Runs the queries of dataset with the definition index_name and writes the run to out.

    The run is RUN.json and results.jsonl. dataset_id is the chunk id prefix given at load time.
    dataset_name is the dataset value in RUN.json, which the scorer checks against the folder
    location. By default it is built from the kind in DATASET.json and the directory name. top_k
    defaults to the definition's top_k. overrides are query_defaults for this run only, used to
    turn rerank off or pick another reranker without creating one more definition. limit is for
    checking the connection: queries that were not run are scored as 0, so the run cannot be
    compared with a full one.
    """
    run_path, results_path = out / RUN_FILE, out / RESULTS_FILE
    _refuse_existing(run_path, results_path)

    # top_k is merged in as a query setting too, so that query_defaults.top_k and retrieval.top_k
    # in RUN.json agree
    if top_k is not None:
        overrides = {**(overrides or {}), "top_k": top_k}
    d = await _load_definition(rt, index_name, overrides)
    _warn_shallow_pool(d)
    await _check_servers(rt, d)

    manifest = beir.manifest(dataset)
    queries = beir.read_queries(dataset)
    if limit is not None:
        queries = queries[:limit]
        log.warning("--limit is set: queries not run are scored as 0")
    log.info("running %d queries from %s with %s", len(queries), dataset, d.id)
    # Read before searching, to record the state of chunks at the time the results were produced
    load_options = await _load_options(rt, dataset_id)

    created_at = datetime.now().astimezone().isoformat(timespec="seconds")
    out.mkdir(parents=True, exist_ok=True)
    errors = await _write_results(rt, d, queries, results_path, dataset_id=dataset_id)

    meta = run_meta(
        d,
        dataset=dataset_name or f"{manifest.get('kind', 'retriever')}/{dataset.resolve().name}",
        built_at=manifest.get("source", {}).get("built_at"),
        system=system,
        description=description,
        dataset_id=dataset_id,
        load_options=load_options,
        limit=limit,
        top_k=d.query_defaults.top_k,
        overrides=overrides,
        created_at=created_at,
        producer=await _producer(),
    )
    run_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return RunSummary(out=out, queries=len(queries), errors=errors)
