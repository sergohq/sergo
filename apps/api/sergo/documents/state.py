"""The state of a document, derived on read, and the shape a document goes out in.

Processing and index status is stored nowhere. It is derived from the latest row of
processor_jobs and from chunks, unsynced_chunks and held_chunks.
"""

from sqlalchemy import RowMapping, text

from sergo_processor import registry

from ..access.enforcement import audit
from ..access.principal import Principal
from ..access.scope import direct_document_managers
from ..core.db import documents
from ..processing import credits, measure, presets
from ..search import indexes
from .lookup import WITH_UPLOADER, load_visible


async def context(conn, rows: list[RowMapping]) -> dict:
    """Fetches what one page of a listing needs in one go: latest job, chunk count, index state.

    Asking per document would be N+1.
    """
    ids = [r["id"] for r in rows]
    if not ids:
        return {"jobs": {}, "chunks": {}, "unsynced": set(), "direct": {}, "deferred": {}, "pages": {},
                "view": {}, "estimated": set()}
    # Preset names are the defaults overlaid with edits (presets.labels): a default preset may
    # have no row in the table.
    names = await presets.labels(conn)
    jobs = {
        r["document_id"]: {**r, "preset": names.get(r["preset_id"])}
        for r in (await conn.execute(text(
            "SELECT DISTINCT ON (j.document_id) j.document_id, j.processor_id, pr.name AS processor, "
            "       j.preset_id, j.status, j.error, j.warnings, j.run_after, j.rendition_format, "
            "       coalesce(j.finished_at, j.started_at, j.created_at) AS at, "
            # Pages finished by a processor that reads page by page (a model), so that
            # "8 of 50 pages" can be shown while processing.
            "       (SELECT count(*) FROM processor_job_parts p WHERE p.job_id = j.id) AS parts_done "
            "FROM processor_jobs j "
            "     LEFT JOIN processors pr ON pr.id = j.processor_id "
            "WHERE j.document_id = ANY(:ids) AND j.kind = 'process' "
            "  AND j.status NOT IN ('cancelled', 'removed') "
            "ORDER BY j.document_id, j.id DESC"
        ), {"ids": ids})).mappings()
    }
    # Empty chunks of pages without text (they only carry the view flag) are not counted, so
    # that a scanned PDF does not show as "N chunks, indexed".
    counts = {
        r.document_id: r.n
        for r in await conn.execute(text(
            "SELECT document_id, count(*) FILTER (WHERE text <> '') AS n FROM chunks "
            "WHERE document_id = ANY(:ids) GROUP BY document_id"), {"ids": ids})
    }
    # Pages whose original should be looked at, and the page count the chunks imply. A page
    # without text leaves an empty chunk too, so the page count of a PDF that was never
    # measured (Basic) comes from here.
    view, chunk_pages, estimated = {}, {}, set()
    for r in await conn.execute(text(
            "SELECT document_id, max((metadata->>'page')::int) AS last, "
            "       array_agg(DISTINCT (metadata->>'page')::int) FILTER (WHERE (metadata->>'view')::bool) AS pages, "
            "       bool_or(metadata ? 'page_estimated') AS estimated "
            "FROM chunks WHERE document_id = ANY(:ids) AND metadata->>'page' IS NOT NULL "
            "GROUP BY document_id"), {"ids": ids}):
        view[r.document_id] = list(r.pages or [])
        chunk_pages[r.document_id] = r.last
        if r.estimated:
            estimated.add(r.document_id)
    # Chunks held for the index definition that search uses are not in the index yet either;
    # that happens while that definition is rebuilt in place. Chunks held for a new definition
    # being built alongside do not affect search now and are not counted. With no chosen
    # definition there is only one, so all count.
    unsynced = {
        r[0] for r in await conn.execute(text(
            "SELECT c.document_id FROM unsynced_chunks u JOIN chunks c ON c.id = u.chunk_id "
            "WHERE c.document_id = ANY(:ids) "
            "UNION SELECT c.document_id FROM held_chunks h JOIN chunks c ON c.id = h.chunk_id "
            "WHERE c.document_id = ANY(:ids) "
            "  AND (CAST(:in_use AS text) IS NULL OR h.index_id = :in_use)"),
            {"ids": ids, "in_use": await indexes.chosen_name(conn)})
    }
    deferred = {
        r["document_id"]: r
        for r in (await conn.execute(text(
            "SELECT document_id, status, reason, estimate FROM deferred_approvals "
            "WHERE document_id = ANY(:ids)"), {"ids": ids})).mappings()
    }
    # The page count is that of the PDF, recorded by measuring (for the estimate) or by the
    # conversion, so the console can turn pages before it has the original.
    pages = {
        **chunk_pages,
        **{r.document_id: r.page_count
           for r in await conn.execute(text(
               "SELECT document_id, page_count FROM processor_renditions "
               "WHERE document_id = ANY(:ids) AND format = 'pdf' AND page_count IS NOT NULL"), {"ids": ids})},
    }
    # For a waiting or running job: is a processor up that would take it? If not, the console
    # says processing is stalled.
    alive = None
    if any(j["status"] in ("waiting", "queued", "running") for j in jobs.values()):
        alive = (await registry.alive(conn), await measure.converter_alive(conn))
    return {"jobs": jobs, "chunks": counts, "unsynced": unsynced,
            "direct": await direct_document_managers(conn, ids), "deferred": deferred, "pages": pages,
            "view": view, "estimated": estimated, "alive": alive}


def processing(job: RowMapping | None, alive: tuple[set[str], bool] | None = None) -> dict:
    if job is None:
        return {"status": "none", "waiting_for": None, "retry_at": None, "preset": None,
                "processor": None, "error": None, "warnings": [], "changed_at": None,
                "rendition_format": None, "done_page_count": None, "stalled": False}
    status = job["status"]
    # run_after is set only for a retry or a 429 wait and is cleared by claim: when present,
    # the job is waiting to try again.
    retry = status == "queued" and job["run_after"] is not None
    waiting_for = {"waiting": "conversion", "queued": "retry" if retry else "turn"}.get(status)
    return {
        "status": "queued" if status == "waiting" else status,
        "waiting_for": waiting_for,
        "retry_at": job["run_after"].astimezone().isoformat() if retry else None,
        "preset": ref(job["preset_id"], job["preset"]),
        "processor": ref(job["processor_id"], job["processor"]),
        "error": job["error"],
        "warnings": list(job["warnings"] or []),
        "changed_at": job["at"].astimezone().isoformat() if job["at"] else None,
        "rendition_format": job["rendition_format"],
        # Only while running. A processor that records no pages (Basic) has 0, sent as empty.
        "done_page_count": (job["parts_done"] or None) if status == "running" else None,
        # No processor that would take the job is up (the converter, when the job waits for a
        # rendition). It continues once one is.
        "stalled": alive is not None and (
            (status == "waiting" and not alive[1])
            or (status in ("queued", "running") and job["processor_id"] not in alive[0])),
    }


def ref(id_: str | None, name: str | None) -> dict | None:
    return {"id": id_, "name": name} if id_ is not None else None


def _deferred(r: RowMapping | None) -> dict | None:
    """Returns the pending approval of a file that an API key uploaded for a model to read.

    That is an upload with a preset whose rule for the file uses a model. Once approved, the
    processing status tells the rest, so it is left out.
    """
    if r is None or r["status"] == "approved":
        return None
    return {"status": r["status"], "reason": r["reason"],
            "estimate": r["estimate"] / credits.MICRO if r["estimate"] is not None else None}


def document_dict(row: RowMapping, ctx: dict, names_only: bool = False) -> dict:
    """Builds the response shape of one document.

    `names_only` is for key callers: people's usernames (usually email addresses) are left
    empty and only their names go out.
    """
    n = ctx["chunks"].get(row["id"], 0)
    return {
        "id": row["id"],
        "name": row["name"],
        "folder_id": row["folder_id"],
        "format": measure.format_of(row),
        "size_bytes": row["size_bytes"],
        "page_count": ctx.get("pages", {}).get(row["id"]),
        "pages_estimated": row["id"] in ctx.get("estimated", set()),
        "chunk_count": n,
        "indexed": n > 0 and row["id"] not in ctx["unsynced"],
        "pages_to_view": sorted(ctx.get("view", {}).get(row["id"], [])),
        "processing": processing(ctx["jobs"].get(row["id"]), ctx.get("alive")),
        "deferred_approval": _deferred(ctx.get("deferred", {}).get(row["id"])),
        "shared_with": [{"username": None if names_only else m["principal"], "name": m["name"]}
                        for m in ctx.get("direct", {}).get(row["id"], [])],
        "uploaded_by": {"username": None if names_only else row["uploader_username"],
                        "name": row["uploader_name"]},
        "uploaded_at": row["uploaded_at"].astimezone().isoformat(),
    }


async def one(conn, document_id: str, names_only: bool = False) -> dict:
    row = (await conn.execute(WITH_UPLOADER.where(documents.c.id == document_id))).mappings().first()
    return document_dict(row, await context(conn, [row]), names_only)


async def listing_items(conn, rows: list[RowMapping], names_only: bool = False) -> list[dict]:
    """Turns listing rows into the response shape, derived status included."""
    ctx = await context(conn, rows)
    return [document_dict(r, ctx, names_only) for r in rows]


async def details(conn, p: Principal, document_id: str) -> dict:
    """Returns one document for a caller who may read it.

    Only the details were read: reads of the original and of the text are audited separately.
    MCP read_document is audited as one text read, so it is left out here.
    """
    row = await load_visible(conn, p, document_id)
    if p.kind == "key" and p.via == "api":
        await audit(conn, p, "details read", row["name"], p.end_user)
    return document_dict(row, await context(conn, [row]), names_only=p.kind == "key")
