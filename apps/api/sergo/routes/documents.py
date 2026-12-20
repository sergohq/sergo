"""Documents: upload, list, single document, original, renditions, pages, processing history,
chunks, and moving one to the trash.

What is done with a document lives in `sergo.documents`. The handlers here take the request,
open the transaction and shape the response. Processing is started only through
`presets.submit()`, called in the same transaction as the write to documents; the preset's
rules decide what runs.
"""

import asyncio
import mimetypes
import re
from pathlib import PurePath

from fastapi import APIRouter, Depends, File, Form, Path, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import RowMapping, select, text, update

from sergo_processor import queue
from sergo_processor.storage import TooLarge, original_key

from .. import schemas
from ..access.enforcement import audit, resolve_scope
from ..access.people import person_by_username
from ..access.principal import Principal
from ..access.scope import (
    ancestor_folder_ids,
    direct_document_managers,
    effective_managers,
    is_document_manager,
    is_manager,
    label_sources,
    personal_root_id,
    shared_document_ids,
    visible_folder_ids,
)
from ..core import ratelimit, storage
from ..core.db import async_engine, documents, folders, users
from ..core.errors import ApiError, not_found
from ..core.ids import insert_new
from ..documents import names, page_view, reading, renditions, state, trash, uploads
from ..documents.lookup import WITH_UPLOADER, load_manageable, load_visible, scope_query
from ..documents.sharing import (
    agent_key_readers,
    grant_document_manager,
    manager_out,
    revoke_document_manager,
)
from ..processing import ai_models, approvals, credits, presets
from ..public_api import CONSOLE_FIELD, DOCUMENTS, UPLOAD, errors
from ..search import indexes
from .deps import current_principal, current_user

router = APIRouter(prefix="/v1")


@router.get("/documents", response_model=schemas.DocumentList, tags=[DOCUMENTS], summary="List documents",
            responses=errors(404, 422),
            description="The documents the key can read, newest first.")
async def list_documents(
    folder_id: str | None = Query(None, description="Only the documents directly in this folder"),
    # a person's Shared with me; a key gets 403
    shared_with_me: bool = Query(False, json_schema_extra={CONSOLE_FIELD: True}),
    p: Principal = Depends(current_principal),
) -> dict:
    """Lists the documents in scope.

    For a key that is its scope; for a login token, the folders I manage and the files shared
    with me. shared_with_me gives the files of Shared with me: documents I was given one by
    one that I cannot see through a folder. A document that is also visible through a folder
    shows inside that folder, so it is not listed a second time here.
    """
    if shared_with_me and folder_id is not None:
        raise ApiError(422, "invalid_request", "Give folder_id or shared_with_me, not both")
    if shared_with_me and p.kind != "user":
        raise ApiError(403, "people_only", "Shared with me is a person's list — a key reads its own scope")
    async with async_engine().begin() as conn:
        alive = documents.c.deleted_at.is_(None)
        if shared_with_me:
            ids = await shared_document_ids(conn, p.user["id"])
            if not ids:
                return {"items": []}
            vis = await visible_folder_ids(conn, p.user["id"])
            q = WITH_UPLOADER.where(documents.c.id.in_(ids), alive, documents.c.folder_id.not_in(vis))
        elif folder_id is not None:
            scope_folders, _ = await resolve_scope(conn, p)
            if folder_id not in scope_folders:
                raise not_found()
            q = WITH_UPLOADER.where(documents.c.folder_id == folder_id, alive)
        else:
            q = await scope_query(conn, p)
            if q is None:
                return {"items": []}
        rows = (await conn.execute(q.order_by(documents.c.uploaded_at.desc()))).mappings().all()
        if p.kind == "key":
            await audit(conn, p, "listing",
                        f"folder {folder_id} ({len(rows)} documents)" if folder_id
                        else f"whole scope ({len(rows)} documents)", p.end_user)
        return {"items": await state.listing_items(conn, rows, names_only=p.kind == "key")}


@router.get("/documents/{document_id}/managers", response_model=schemas.ManagerList, tags=[DOCUMENTS],
            responses=errors(404),
            summary="List managers",
            description="Who can manage the document: its owner first, then people it was shared with, then "
                        "people who manage a folder above it.")
async def document_managers_list(document_id: str, p: Principal = Depends(current_principal)) -> dict:
    """Lists who can manage this document.

    The owner comes first, then people the file was shared with directly, then people who
    inherit from the folder. A manager set directly on the folder also counts as "inherited
    from that folder" here: they cannot be removed on the document, only on the folder.
    """
    async with async_engine().connect() as conn:
        row = await load_visible(conn, p, document_id)
        direct = (await direct_document_managers(conn, [document_id]))[document_id]
        folder = (await conn.execute(select(folders.c.id, folders.c.name)
                                     .where(folders.c.id == row["folder_id"]))).first()
        eff = (await effective_managers(conn, [row["folder_id"]]))[row["folder_id"]]
        taken = {m["principal"] for m in direct}
        via_folder = [
            {**m, "via_folder_id": m["via_folder_id"] or folder.id,
             "via_folder_name": m["via_folder_name"] or folder.name}
            for m in eff if m["principal"] not in taken
        ]
        out = sorted(direct + via_folder, key=lambda m: not m["owner"])
        if p.kind == "user":
            out = await label_sources(conn, out, p.user["id"])
        return {"items": [manager_out(m, names_only=p.kind == "key") for m in out]}


@router.post("/documents/{document_id}/managers", status_code=201, response_model=schemas.Manager)
async def add_document_manager(document_id: str, body: schemas.ManagerBody,
                               user: RowMapping = Depends(current_user)) -> dict:
    """Shares the document as a file: only that document becomes visible.

    Nothing changes for a person who already manages its folder."""
    async with async_engine().begin() as conn:
        row = await load_manageable(conn, user, document_id)
        target = await person_by_username(conn, body.username)
        await grant_document_manager(conn, row, target, user)
    return manager_out({"principal": target["username"], "name": target["name"]})


@router.delete("/documents/{document_id}/managers/{username}", status_code=204)
async def remove_document_manager(document_id: str, username: str,
                                  user: RowMapping = Depends(current_user)) -> None:
    """Stops sharing the document as a file.

    A person whose access comes from the folder is removed on that folder."""
    async with async_engine().begin() as conn:
        row = await load_manageable(conn, user, document_id)
        target = (await conn.execute(select(users).where(users.c.username == username))).mappings().first()
        if not target or not await revoke_document_manager(conn, row, target, user):
            raise ApiError(422, "not_direct", "Nothing to remove here — their access comes from a folder above")


# Descriptions for the public HTTP API reference, too long to sit in the decorators.
UPLOAD_DESCRIPTION = (
    "Upload one file as form data. Needs a personal key that can write (`sgk_uw_…`); other keys get 422 "
    "`read_only_key`.\n\n"
    "Without `preset_id` the file waits as Not processed until someone picks a preset in the console. With "
    "`preset_id` it is processed as it arrives. If a language model reads it, also send `model_id` and "
    "`max_credits`: the file waits for its page count and is processed only if the estimate fits — "
    "`deferred_approval` says what happened.\n\n"
    "If the name is taken in the folder, it gets a number, such as `Budget (1).pdf`."
)
PAGE_DESCRIPTION = (
    "One page as a PNG picture, or as a one-page PDF. Works for PDFs and for Office files with a PDF copy. "
    "The `X-Page-Count` header gives the number of pages.\n\n"
    "404 `page_view_pending` while the PDF copy is being made, 404 `no_page_view` when the file has none, "
    "422 `page_out_of_range` past the last page."
)


@router.post("/documents", status_code=201, response_model=schemas.Document, tags=[UPLOAD],
             responses=errors(404, 413, 422),
             summary="Upload a document", description=UPLOAD_DESCRIPTION)
async def upload_document(
    file: UploadFile = File(description="The file"),
    folder_id: str | None = Form(None, description="The folder to put it in, which the key's owner must manage. "
                                                   "Without it, the file goes to their My documents"),
    # With a preset the file is queued for processing as it arrives (for API keys and callers
    # who know what they want). Without one it stays Not processed: the console picks the
    # preset in its confirm dialog.
    preset_id: str | None = Form(None, description="Process it with this preset as it arrives — see List presets"),
    # Sent along when the rule for this file uses a model: the model and the most to spend on
    # this file (display unit). If the estimate made after measuring is higher, the file stays
    # Not processed with a reason. Not needed when the same preset reads the file for free
    # (txt, for example).
    model_id: str | None = Form(None, description="When the preset reads this file with a language model: which "
                                                  "model — see List models"),
    max_credits: float | None = Form(None, description="With `model_id`: the most this file may cost, in "
                                                       "credits"),
    p: Principal = Depends(current_principal),
) -> dict:
    if not p.can_write:
        raise ApiError(422, "read_only_key", "This key is read-only — writing needs an sgk_uw_ key")
    actor = p.user
    if p.kind == "user" and actor["role"] != "admin":
        ratelimit.UPLOAD.take(actor["id"])
    filename = re.sub(r"[/\\\x00]", "_", file.filename or "unnamed")

    # The file is written inside the transaction: a failure has to take the row with it.
    async with async_engine().begin() as conn:
        target = folder_id or await personal_root_id(conn, actor["id"])
        if not target or not await is_manager(conn, actor["id"], target):
            raise not_found()
        # Checked before the file is written: a refusal must not leave an original in storage.
        if preset_id and not await presets.preset_on(conn, preset_id, actor["role"]):
            on = [r["id"] for r in await presets.preset_list(conn, enabled_only=True, role=actor["role"])]
            raise ApiError(422, "unknown_preset",
                           f"No processing preset {preset_id!r} to process with — use one of: {', '.join(on)}")
        paid = False
        if preset_id:
            fmt = presets.format_of(filename, file.content_type)
            # An unknown format is uploaded anyway; the failed job then shows the reason.
            paid = fmt is not None and (await presets.plan_format(conn, preset_id, fmt)).uses_model
        if paid:
            if not model_id or max_credits is None or max_credits <= 0:
                raise ApiError(422, "needs_max_credits",
                               "This file is read by a model — send model_id and max_credits with it")
            if await ai_models.model_choice(conn, model_id) is None:
                on = [m["id"] for m in await ai_models.model_list(conn, enabled_only=True)]
                raise ApiError(422, "unknown_model",
                               f"Pick a model that is turned on and reads images — one of: {', '.join(on)}")
        # Starlette counts the size as it receives the file: over the limit is a 413 (per file,
        # and per person in total). The write is also cut off at the room that is left.
        max_file, room = await uploads.room_for(conn, actor, file.size)
        # A taken name becomes "name (1).pdf". The uploader did not type the name in, so it is
        # not refused.
        filename = await names.free_name(conn, target, filename, is_file=True)
        doc_id = await insert_new(conn, documents, lambda rid: {
            "id": rid,
            "folder_id": target,
            "name": filename,
            "original_path": original_key(rid, filename),
            "content_type": file.content_type,
            "uploaded_by": actor["id"],
        })
        cap = max_file if room is None else min(max_file, room)
        key = original_key(doc_id, filename)
        try:
            size = await asyncio.to_thread(storage.save, key, file.file, cap)
        except TooLarge:
            if cap == max_file:
                raise uploads.file_too_large(max_file) from None
            used = await uploads.used_bytes(conn, actor["id"])
            raise uploads.storage_full(used, used + room) from None
        await conn.execute(update(documents).where(documents.c.id == doc_id).values(size_bytes=size))
        if paid:
            await approvals.request(conn, actor, doc_id, preset_id, model_id, round(max_credits * credits.MICRO))
        elif preset_id:
            await presets.submit(conn, doc_id, await presets.plan(conn, doc_id, preset_id))
        await audit(conn, p, "upload", filename, p.end_user)
        return await state.one(conn, doc_id, names_only=p.kind == "key")


@router.get("/documents/{document_id}", response_model=schemas.Document, tags=[DOCUMENTS],
            responses=errors(404),
            summary="Get a document",
            description="Its name, folder, size, pages and processing status. Search finds it when `indexed` is "
                        "true.")
async def get_document(document_id: str, p: Principal = Depends(current_principal)) -> dict:
    async with async_engine().begin() as conn:
        return await state.details(conn, p, document_id)


def _media_type(row: RowMapping) -> str:
    stored = (row["content_type"] or "").strip()
    if stored and stored != "application/octet-stream":
        return stored
    return mimetypes.guess_type(row["name"])[0] or "application/octet-stream"


class DocumentPatch(schemas.Patch):
    name: str


@router.patch("/documents/{document_id}", response_model=schemas.Document)
async def rename_document(document_id: str, body: DocumentPatch,
                          user: RowMapping = Depends(current_user)) -> dict:
    """Renames a document. Only managers of its folder may.

    The extension is kept, because the processing format comes from the name. A person who was
    only given the file cannot rename it, as with move and trash: a "name taken" refusal would
    reveal the names of other files in a folder they cannot see. The chunk titles get the new
    name too, since the index also finds documents by file name.
    """
    async with async_engine().begin() as conn:
        row = await load_manageable(conn, user, document_id)
        if not await is_manager(conn, user["id"], row["folder_id"]):
            raise ApiError(403, "file_only_share",
                           "Shared with you as a file — only its folder's managers can rename it")
        if (await conn.execute(select(folders.c.synced).where(folders.c.id == row["folder_id"]))).scalar():
            raise ApiError(422, "synced_folder", "This folder is synced — its documents belong to the source")
        new_name = _keep_extension(row["name"], body.name.strip())
        if new_name != row["name"]:
            await names.assert_free(conn, row["folder_id"], new_name, is_file=True, exclude=document_id)
            await conn.execute(update(documents).where(documents.c.id == document_id).values(name=new_name))
            await indexes.follow_names(conn, [document_id])
            await audit(conn, user, "document renamed", f"{row['name']} → {new_name}")
        return await state.one(conn, document_id)


def _keep_extension(old: str, new: str) -> str:
    """Appends the original extension unless the new name ends with it.

    The format comes from the name. Whether the new name has a different extension is not
    checked, so that a dot as in "Report v1.2" is not mistaken for one.
    """
    ext = PurePath(old).suffix
    if not new or new.lower() == ext.lower():
        raise ApiError(422, "invalid_name", "The name can't be empty")
    if "/" in new or "\\" in new:
        raise ApiError(422, "invalid_name", "A name can't contain / or \\")
    return new if not ext or new.lower().endswith(ext.lower()) else new + ext


@router.get("/documents/{document_id}/original", tags=[DOCUMENTS], summary="Download the original",
            description="The file as it was uploaded. A PDF, a picture (PNG, JPEG, GIF, WebP) or a plain text "
                        "file comes with its type, to show in place. Anything else, HTML and SVG included, comes as "
                        "`application/octet-stream` with `Content-Disposition: attachment`, to save.",
            response_class=Response,
            responses={200: {"description": "The file", "content": {"application/octet-stream": {}}}} | errors(404))
async def get_original(document_id: str, p: Principal = Depends(current_principal)):
    """Returns the original as it was uploaded. Every read is audited, whoever reads."""
    async with async_engine().begin() as conn:
        row = await load_visible(conn, p, document_id)
        await audit(conn, p, "original read", row["name"], p.end_user)
    return await storage.file_response(row["original_path"], _media_type(row), row["name"])


@router.get("/documents/{document_id}/renditions/{format}", response_model=schemas.Rendition, tags=[DOCUMENTS],
            responses=errors(404),
            summary="Check the PDF copy",
            description="Whether an Office file has a PDF copy yet. Page pictures use it, and its pages are the "
                        "page numbers of the chunks. `format` is `pdf`.")
async def get_rendition(document_id: str, format: str, p: Principal = Depends(current_principal)) -> dict:
    """Says whether the rendition exists, is being made, or why there is none.

    A document whose processing does not read a rendition (a docx under Basic) may have none."""
    fmt = renditions.checked(format)
    async with async_engine().connect() as conn:
        await load_visible(conn, p, document_id)
        return await renditions.status(conn, document_id, fmt)


@router.post("/documents/{document_id}/renditions/{format}", status_code=202,
             response_model=schemas.Rendition)
async def request_rendition(document_id: str, format: str, p: Principal = Depends(current_principal)) -> dict:
    """Asks for the rendition to be made when there is none.

    Only for a person viewing in the console. Only one render job runs per (document, format).
    If a job that measuring queued earlier (priority 1) is still queued, no new job is added
    and that one moves to the front: a person is waiting.
    """
    fmt = renditions.checked(format)
    if p.kind != "user":
        raise ApiError(403, "people_only", "Only people can ask for a PDF copy from the console.")
    async with async_engine().begin() as conn:
        row = await load_visible(conn, p, document_id)
        return await renditions.ask(conn, row, fmt)


@router.get("/documents/{document_id}/renditions/{format}/file", tags=[DOCUMENTS], summary="Download the PDF copy",
            description="The PDF copy of an Office file. 404 while there is none. `format` is `pdf`.",
            response_class=Response,
            responses={200: {"description": "The PDF copy", "content": {"application/pdf": {}}}} | errors(404))
async def get_rendition_file(document_id: str, format: str, p: Principal = Depends(current_principal)):
    """Returns the rendition file. Its content is the original's, so reads are audited likewise."""
    fmt = renditions.checked(format)
    async with async_engine().begin() as conn:
        row = await load_visible(conn, p, document_id)
        path = await queue.rendition_path(conn, document_id, fmt)
        if path is None:
            raise not_found()
        await audit(conn, p, "rendition read", f"{row['name']} ({fmt})", p.end_user)
    stem = row["name"].rsplit(".", 1)[0]
    media_type = mimetypes.guess_type(f"x.{fmt}")[0] or "application/octet-stream"
    return await storage.file_response(path, media_type, f"{stem}.{fmt}")


@router.get("/documents/{document_id}/pages/{page}", tags=[DOCUMENTS], summary="Get a page",
            description=PAGE_DESCRIPTION, response_class=Response,
            responses={200: {
                "description": "The page",
                "content": {"image/png": {}, "application/pdf": {}},
                "headers": {"X-Page-Count": {"description": "Pages in the document", "schema": {"type": "integer"}}},
            }} | errors(404, 422))
async def get_page(document_id: str, page: int = Path(description="Page number, from 1"),
                   format: str = Query("png", description="`png` for a picture, `pdf` for a one-page PDF"),
                   p: Principal = Depends(current_principal)):
    """Returns one page as png (the default) or as a one-page PDF.

    The X-Page-Count response header carries the page count."""
    async with async_engine().begin() as conn:
        row = await load_visible(conn, p, document_id)
        data, count = await page_view.render(conn, p, row, page, format)
    stem = row["name"].rsplit(".", 1)[0]
    return storage.bytes_response(data, page_view.FORMATS[format], f"{stem}-p{page}.{format}",
                                 headers={"X-Page-Count": str(count)})


def _iso(t) -> str | None:
    return t.astimezone().isoformat() if t else None


@router.get("/documents/{document_id}/jobs", response_model=schemas.JobList)
async def document_jobs(document_id: str, user: RowMapping = Depends(current_user)) -> dict:
    """Processing history, newest first.

    Render jobs (which made a rendition) and process jobs (which produced chunks) are listed
    together."""
    async with async_engine().connect() as conn:
        await load_manageable(conn, user, document_id)
        rows = (await conn.execute(text(
            "SELECT j.id, j.kind, j.processor_id, pr.name AS processor, j.processor_version, "
            "       j.preset_id, j.rendition_format, j.options, j.status, "
            "       j.attempts, j.error, j.warnings, "
            "       j.created_at, j.started_at, j.finished_at, j.billed_to, j.reserved, j.settled_at, "
            "       j.input_tokens, j.output_tokens, j.input_price, j.output_price, "
            "       j.model_id, coalesce(m.name, j.provider_model) AS model, "
            "       pr.version AS processor_now, pr.options_schema "
            "FROM processor_jobs j "
            "     LEFT JOIN processors pr ON pr.id = j.processor_id "
            "     LEFT JOIN models m ON m.id = j.model_id "
            "WHERE j.document_id = :d ORDER BY j.id DESC"), {"d": document_id}
        )).mappings().all()
        names = await presets.labels(conn)
    keys = ("id", "kind", "processor_version", "rendition_format", "options", "status", "attempts", "error")
    return {"items": [{
        **{k: r[k] for k in keys},
        "processor": state.ref(r["processor_id"], r["processor"]),
        "preset": state.ref(r["preset_id"], names.get(r["preset_id"])),
        "model": state.ref(r["model_id"], r["model"]),
        "warnings": list(r["warnings"] or []),
        "created_at": _iso(r["created_at"]),
        "started_at": _iso(r["started_at"]),
        "finished_at": _iso(r["finished_at"]),
        "changed_options": _changed(r),
        **_job_money(r),
    } for r in rows]}


def _changed(r: RowMapping) -> list[str] | None:
    """Returns the options that differ from the processor's defaults.

    Those are what a preset rule or an admin's per-file options changed (the instructions, for
    example). The defaults come from the schema of the processor that is running now, so they
    are compared only when its version is the one that ran the job. Otherwise (the default
    instructions may have changed) returns None.
    """
    if not r["options"] or not r["options_schema"] or r["processor_version"] != r["processor_now"]:
        return None
    defaults = presets.defaults_of(r["options_schema"])
    return sorted(k for k, v in r["options"].items() if k in defaults and defaults[k] != v)


def _job_money(r: RowMapping) -> dict:
    """Returns the reserved estimate and the cost (usage × billed price) of a job paid with credits.

    A failed job is not charged, so its cost is 0.
    """
    if r["billed_to"] is None:
        return {}
    cost = 0 if r["status"] == "failed" else credits.cost_of(
        r["input_tokens"], r["output_tokens"], r["input_price"] or 0, r["output_price"] or 0)
    return {"estimate": r["reserved"] / credits.MICRO, "cost": cost / credits.MICRO,
            "settled": r["settled_at"] is not None}


@router.get("/documents/{document_id}/chunks", response_model=schemas.Chunks, tags=[DOCUMENTS],
            responses=errors(404, 422),
            summary="Read the text",
            description="The chunks that start on one page, in order — the text search looks in. To read the "
                        "whole document, go page by page up to `page_count`.")
async def document_chunks(document_id: str,
                          page: int = Query(1, description="Page number, from 1. Files without pages of their "
                                                           "own have estimated pages"),
                          p: Principal = Depends(current_principal)) -> dict:
    """Returns the chunks of one document page.

    To sit side by side with the original they have to be on the same page. A format without
    pages has everything on page 1."""
    async with async_engine().begin() as conn:
        return await reading.page_chunks(conn, p, document_id, page)


@router.get("/documents/{document_id}/agent-keys", response_model=schemas.AgentKeyReaderList)
async def document_agent_keys(document_id: str, user: RowMapping = Depends(current_user)) -> dict:
    """Lists the agent keys that read this document.

    A key reads it through its folder (or a folder above) or as this one file."""
    async with async_engine().connect() as conn:
        row = (await conn.execute(select(documents).where(documents.c.id == document_id))).mappings().first()
        if not row or row["deleted_at"] is not None or not await is_document_manager(conn, user["id"], row):
            raise not_found()
        anc = sorted(await ancestor_folder_ids(conn, row["folder_id"]))
        return {"items": await agent_key_readers(conn, user["id"], anc, row)}


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(document_id: str, user: RowMapping = Depends(current_user)) -> None:
    """Deletes a document: it goes to the trash (it can be restored) and leaves search at once.

    Processing that is running is cancelled."""
    async with async_engine().begin() as conn:
        await trash.trash_document(conn, user, document_id)
