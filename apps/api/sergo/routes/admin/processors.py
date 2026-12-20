"""Processors: what each container registered about itself, the running instances and the
processing queue. Which processor handles a document is up to the preset rules (presets.py)."""

from fastapi import APIRouter, Depends
from sqlalchemy import RowMapping, select, text

from sergo_processor import queue, registry

from ... import schemas
from ...access.enforcement import audit
from ...core.db import async_engine, documents, processors, users
from ...core.errors import not_found
from ...documents import renditions
from ..deps import require_admin

router = APIRouter(prefix="/v1")


def _iso(at) -> str | None:
    return at.astimezone().isoformat() if at else None


async def _instances(conn) -> list[dict]:
    return [{**r, "processor_ids": list(r["processor_ids"]), "started_at": _iso(r["started_at"]),
             "last_seen_at": _iso(r["last_seen_at"])} for r in await registry.instances(conn)]


async def _processors(conn, instances: list[dict]) -> list[dict]:
    """Lists the processors, each with whether it is alive.

    A processor is alive when a live instance serves it. last_seen_at is its latest heartbeat.
    """
    rows = (await conn.execute(text(
        "SELECT id, version, kind, name, description, input_formats, output_format, options_schema, uses_model, "
        "       default_input_tokens_per_page, default_output_tokens_per_page, image FROM processors ORDER BY id"
    ))).mappings().all()

    def mine(pid: str) -> list[dict]:
        return [i for i in instances if pid in i["processor_ids"]]

    return [{
        **r, "input_formats": list(r["input_formats"]), "options_schema": r["options_schema"] or {},
        "alive": any(i["alive"] for i in mine(r["id"])),
        "last_seen_at": max((i["last_seen_at"] for i in mine(r["id"])), default=None),
    } for r in rows]


async def _queue(conn) -> dict:
    q = await queue.overview(conn)
    # Folder and uploader of each failed document, to link to Admin › All documents and to
    # show whom to ask. No document text.
    ids = list({r["document_id"] for r in q["failures"]})
    docs = {d["id"]: d for d in (await conn.execute(
        select(documents.c.id, documents.c.folder_id, documents.c.deleted_at, users.c.username, users.c.name)
        .join(users, users.c.id == documents.c.uploaded_by)
        .where(documents.c.id.in_(ids)))).mappings()} if ids else {}

    def job(r) -> dict:
        own = {k: v for k, v in r.items() if k not in ("document_id", "document_name", "at")}
        return {**own, "document": {"id": r["document_id"], "name": r["document_name"]}}

    def failure(r) -> dict:
        d = docs.get(r["document_id"])
        return {
            **job(r), "failed_at": _iso(r["at"]),
            "folder_id": d["folder_id"] if d and d["deleted_at"] is None else None,
            "uploaded_by": {"username": d["username"], "name": d["name"]} if d else None,
        }

    return {
        "counts": q["counts"],
        "running": [{**job(r), "started_at": _iso(r["started_at"])} for r in q["running"]],
        "failures": [failure(r) for r in q["failures"]],
    }


@router.get("/admin/processors", response_model=schemas.ProcessorList)
async def list_processors(user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        instances = await _instances(conn)
        return {"processors": await _processors(conn, instances), "instances": instances,
                "queue": await _queue(conn)}


@router.delete("/admin/processors/{processor_id}", status_code=204)
async def remove_processor(processor_id: str, user: RowMapping = Depends(require_admin)) -> None:
    """Deletes the row of a processor that was taken out of service.

    Left in place it stays a routing candidate, and jobs for that id would wait forever."""
    async with async_engine().begin() as conn:
        exists = (await conn.execute(
            select(processors.c.id).where(processors.c.id == processor_id))).first()
        if not exists:
            raise not_found()
        await queue.remove_processor(conn, processor_id)
        await audit(conn, user, "processor removed", processor_id)


@router.post("/admin/documents/{document_id}/renditions/{format}", status_code=202,
             response_model=schemas.Rendition)
async def convert_again(document_id: str, format: str, user: RowMapping = Depends(require_admin)) -> dict:
    """Queues a failed conversion again: Convert again in Processors.

    Meant for after a converter was fixed, for example. The file is not opened; only a render
    job is queued. Processing the document again is its owner's call, since they choose the
    preset and the cost."""
    fmt = renditions.checked(format)
    async with async_engine().begin() as conn:
        d = (await conn.execute(select(documents).where(
            documents.c.id == document_id, documents.c.deleted_at.is_(None)))).mappings().first()
        if not d:
            raise not_found()
        status = await renditions.ask(conn, d, fmt)
        await audit(conn, user, "conversion requested", d["name"])
        return status
