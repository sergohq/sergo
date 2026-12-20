"""Actions on many items at once: one route per action.

Every request carries the selection (document_ids, folder_ids) plus the fields of its action.
A selected folder is read in one of two ways, depending on the action: move, trash and share
treat the folder as a folder (an empty one too), while process, cancel processing and remove
from search take it as every document under it. A preview is the same request with dry_run,
and the response has the same shape.
"""

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import RowMapping, select, text, update

from sergo_processor import queue

from .. import schemas
from ..access.enforcement import audit, counted
from ..access.people import person_by_username
from ..access.scope import (
    descendant_folder_ids,
    direct_document_managers,
    effective_managers,
    folder_path,
    is_document_manager,
    is_manager,
    root_owners,
)
from ..core.db import async_engine, documents, users
from ..core.errors import ApiError, not_found
from ..documents import folder_ops, names, state
from ..documents.lookup import load_manageable
from ..documents.sharing import (
    grant_document_manager,
    grant_folder_manager,
    prune_key_reads,
    revoke_document_manager,
    revoke_folder_manager,
)
from ..processing import ai_models, approvals, measure, presets
from ..search import indexes
from .deps import current_user

router = APIRouter(prefix="/v1")


class Selection(BaseModel):
    document_ids: list[str] = []
    folder_ids: list[str] = []


async def _select(conn, user: RowMapping, sel: Selection, *, whole_folders: bool,
                  taking_out: bool = False) -> tuple[list[RowMapping], set[str]]:
    """Locks and reads the selected documents. Returns (documents, the folders they are in).

    If the selection holds anything the user cannot see or manage, the answer is the same as
    for a missing item. Unless `whole_folders`, every document under the selected folders is
    added. With `taking_out` (move, trash), a person who was only given the file is refused:
    taking a document out of a folder is for the folder's managers, since a recipient moving
    it would make it vanish from the owner's folder.
    """
    if not sel.document_ids and not sel.folder_ids:
        raise ApiError(422, "empty_selection", "Nothing selected")
    for fid in sel.folder_ids:
        if not await is_manager(conn, user["id"], fid):
            raise not_found()
    named = set(sel.document_ids)
    inside: set[str] = set()
    if not whole_folders and sel.folder_ids:
        inside = set(await descendant_folder_ids(conn, sel.folder_ids))
        named |= {r[0] for r in (await conn.execute(
            select(documents.c.id).where(documents.c.folder_id.in_(inside), documents.c.deleted_at.is_(None)))).all()}
        if not named:
            raise ApiError(422, "empty_selection", "Those folders hold no documents")
    # Lock the rows, then read. If someone moves a document out while its folder is being
    # trashed, a list read without the lock would still hold it: it would go to the trash too
    # and vanish from the mover's documents. Filter again with the rows as they are after the
    # lock wait.
    docs = (await conn.execute(
        select(documents).where(documents.c.id.in_(named), documents.c.deleted_at.is_(None))
        .order_by(documents.c.id).with_for_update()
    )).mappings().all() if named else []
    if inside:
        explicit = set(sel.document_ids)
        docs = [d for d in docs if d["id"] in explicit or d["folder_id"] in inside]
        named = explicit | {d["id"] for d in docs}
    if len(docs) != len(named):
        raise not_found()
    for d in docs:
        if not await is_document_manager(conn, user["id"], d):
            raise not_found()
    sources = {d["folder_id"] for d in docs}
    if taking_out:
        for fid in sources:
            if not await is_manager(conn, user["id"], fid):
                raise ApiError(403, "file_only_share",
                               "This was shared with you as a file — only its folder's managers "
                               "can move it or put it in the trash")
    return docs, sources


async def _people(conn, usernames: set[str | None]) -> dict[str, dict]:
    wanted = sorted(u for u in usernames if u)
    if not wanted:
        return {}
    rows = await conn.execute(select(users.c.username, users.c.name).where(users.c.username.in_(wanted)))
    return {r.username: {"username": r.username, "name": r.name} for r in rows}


# ── Move, trash ─────────────────────────────────────────────


class MoveBody(Selection):
    target_folder_id: str
    dry_run: bool = False


async def _ownership_change(conn, user: RowMapping, folder_ids: set[str], target_id: str) -> tuple[list[str], str | None]:
    """Returns (previous owners, new owner) as usernames when a move changes ownership.

    Ownership follows location: what is taken out of one person's space belongs to the owner
    of the new space. Unlike the trash, the previous owner cannot undo this, so the result
    lets the confirm dialog give a separate warning.
    """
    dest = (await root_owners(conn, [target_id])).get(target_id)
    src = set((await root_owners(conn, sorted(folder_ids))).values()) - {dest}
    if not src:
        return [], None
    found = {r[0]: r[1] for r in await conn.execute(
        select(users.c.id, users.c.username).where(users.c.id.in_(src | {dest})))}
    return sorted(found[o] for o in src), found.get(dest)


@router.post("/batch/move", response_model=schemas.MoveResult)
async def batch_move(body: MoveBody, user: RowMapping = Depends(current_user)) -> dict:
    """Moves selected documents one by one and selected folders whole.

    Lost and gained access is reported for both together. People a document was shared with
    directly keep it through a move, so they count as neither. Only those who inherited access
    from the folder change.
    """
    async with async_engine().begin() as conn:
        docs, sources = await _select(conn, user, body, whole_folders=True, taking_out=True)
        target = body.target_folder_id
        if not await is_manager(conn, user["id"], target):
            raise not_found()
        src_eff = await effective_managers(conn, sorted(sources)) if docs else {}
        direct = await direct_document_managers(conn, [d["id"] for d in docs]) if docs else {}
        dst = {m["principal"] for ms in (await effective_managers(conn, [target])).values() for m in ms}
        lose_set: set[str] = set()
        gain_set: set[str] = set()
        for d in docs:
            keep = {m["principal"] for m in direct[d["id"]]}
            src = {m["principal"] for m in src_eff[d["folder_id"]]}
            lose_set |= src - dst - keep
            gain_set |= dst - src - keep
        if body.folder_ids:
            # Mistakes such as moving a folder into itself are caught here too.
            fl, fg, _ = await folder_ops.move_folders(conn, user, body.folder_ids, target, preview=True)
            lose_set |= fl
            gain_set |= fg
        owners_from, owner_to = await _ownership_change(conn, user, sources | set(body.folder_ids), target)
        people = await _people(conn, {*lose_set, *gain_set, *owners_from, owner_to})

        def result(count: int) -> dict:
            return {"count": count, "dry_run": body.dry_run,
                    "loses_access": [people[u] for u in sorted(lose_set) if u in people],
                    "gains_access": [people[u] for u in sorted(gain_set) if u in people],
                    "owners_from": [people[u] for u in owners_from if u in people],
                    "owner_to": people.get(owner_to)}

        if body.dry_run:
            return result(len(docs) + len(body.folder_ids))
        label = await folder_path(conn, target)
        doc_ids = [d["id"] for d in docs]
        if doc_ids:
            # A move changes who has access: the text stays as it is and only the chunks'
            # folder (the search scope filter) follows. A name already taken at the destination
            # gets a number; naming one at a time also separates documents moved together.
            for d in docs:
                new_name = await names.free_name(conn, target, d["name"], is_file=True, exclude=d["id"])
                await conn.execute(update(documents).where(documents.c.id == d["id"])
                                   .values(folder_id=target, name=new_name))
            await indexes.follow_folders(conn, doc_ids)
            await indexes.follow_names(conn, doc_ids)  # in case a number was appended
            await audit(conn, user, "moved", f"{counted(len(doc_ids), 'document')} → {label}")
        moved = 0
        if body.folder_ids:
            _, _, moved = await folder_ops.move_folders(conn, user, body.folder_ids, target, preview=False)
        if lose_set:  # the keys of people who lost access by the move must stop reading it too
            lost_ids = [r[0] for r in await conn.execute(select(users.c.id).where(users.c.username.in_(lose_set)))]
            await prune_key_reads(conn, lost_ids, user)
        if owners_from:
            await audit(conn, user, "ownership moved", f"{', '.join(owners_from)} → {owner_to} ({label})")
        return result(len(doc_ids) + moved)


@router.post("/batch/trash", response_model=schemas.BatchResult)
async def batch_trash(body: Selection, user: RowMapping = Depends(current_user)) -> dict:
    """Moves the selection to the trash, folders with everything inside.

    Processing that is running is cancelled."""
    async with async_engine().begin() as conn:
        docs, _ = await _select(conn, user, body, whole_folders=True, taking_out=True)
        ids = [d["id"] for d in docs]
        if ids:
            await conn.execute(update(documents).where(documents.c.id.in_(ids))
                               .values(deleted_at=text("now()"), deleted_by=user["id"]))
            for did in ids:
                await queue.cancel_document(conn, did)
            await audit(conn, user, "deleted (to trash)", " · ".join(d["name"] for d in docs))
        trashed = await folder_ops.trash_folders(conn, user, body.folder_ids) if body.folder_ids else 0
        return {"count": len(ids) + trashed}


# ── Processing ─────────────────────────────────────────────


class ProcessOverride(BaseModel):
    """A per-row exception in the confirm dialog.

    Either a different preset or, for admins only, options for that one file (chunk size and
    so on). The options override the values of the rule.
    """

    preset_id: str | None = None  # empty: the preset of the request
    options: dict[str, Any] = {}


class ProcessBody(Selection):
    preset_id: str | None = None  # required unless dry_run
    model_id: str | None = None  # needed when a row uses a model: one for the whole dialog
    overrides: dict[str, ProcessOverride] = {}
    dry_run: bool = False


@router.post("/batch/process", response_model=schemas.ProcessResult)
async def batch_process(body: ProcessBody, user: RowMapping = Depends(current_user)) -> dict:
    """Queues the selection for processing: the Process button of the confirm dialog.

    Each document is processed with the request's preset, or with its row's own preset where
    one is set. If any document is already processing, the whole request is refused (Already
    processing). The dialog leaves such rows out before it sends, so this only happens when
    someone else started processing in the meantime. Old chunks are replaced per document once
    the new ones are ready. A model is needed only when some row uses one, and only those rows
    go through the estimate and the reservation. With dry_run, returns the rows (folders
    expanded) with their current status.
    """
    async with async_engine().begin() as conn:
        docs, _ = await _select(conn, user, body, whole_folders=False)

        async def targets() -> list[dict]:
            ctx = await state.context(conn, docs)
            return [{"id": d["id"], "name": d["name"], "format": measure.format_of(d), "size_bytes": d["size_bytes"],
                     "status": state.processing(ctx["jobs"].get(d["id"]))["status"]}
                    for d in sorted(docs, key=lambda d: d["name"].lower())]

        if body.dry_run:
            return {"count": len(docs), "documents": await targets()}
        if not body.preset_id or not await presets.preset_on(conn, body.preset_id, user["role"]):
            raise ApiError(422, "unknown_preset", f"No processing preset {body.preset_id!r} to process with")
        if set(body.overrides) - {d["id"] for d in docs}:
            raise ApiError(422, "invalid_overrides", "Per-file choices name documents that aren't selected")
        for c in {c.preset_id for c in body.overrides.values() if c.preset_id}:
            if not await presets.preset_on(conn, c, user["role"]):
                raise ApiError(422, "invalid_overrides", f"A per-file choice uses a preset you can't use: {c}")
        if user["role"] != "admin" and any(c.options for c in body.overrides.values()):
            raise ApiError(403, "admin_only", "Only an admin can set options for a single file")
        model = None
        if body.model_id:
            model = await ai_models.model_choice(conn, body.model_id)
            if model is None:
                raise ApiError(422, "unknown_model", "Pick a model that is turned on and reads images")

        def preset_of(d) -> str:
            c = body.overrides.get(d["id"])
            return c.preset_id if c and c.preset_id else body.preset_id

        known = await presets.effective(conn)  # computed once, not per document
        plans = {d["id"]: await presets.plan(conn, d["id"], preset_of(d), model, known=known) for d in docs}
        for d in docs:
            c = body.overrides.get(d["id"])
            if c and c.options:
                try:
                    plans[d["id"]] = await presets.with_options(conn, plans[d["id"]], c.options)
                except ValueError as exc:
                    raise ApiError(422, "invalid_overrides", f"Options for “{d['name']}”: {exc}") from None
        if model is None and any(p.uses_model for p in plans.values()):
            raise ApiError(422, "unknown_model", "Some files are read by a model — pick a model")
        bills = await approvals.reserve(conn, user, docs, plans, model)
        try:
            for d in docs:
                await presets.submit(conn, d["id"], plans[d["id"]], bills.get(d["id"]))
        except queue.AlreadyProcessing as exc:
            name = next((d["name"] for d in docs if d["id"] == str(exc)), str(exc))
            raise ApiError(409, "already_processing",
                           f"“{name}” is already processing — wait for it, or cancel processing first") from None
        prefs = dict(user["preferences"] or {})
        before = prefs.get("processing") or {}
        prefs["processing"] = {"preset": body.preset_id, "model": model.id if model else before.get("model")}
        await conn.execute(update(users).where(users.c.id == user["id"]).values(preferences=prefs))
        n_opts = sum(1 for c in body.overrides.values() if c.options)
        await audit(conn, user, "process",
                    f"{counted(len(docs), 'document')} — {body.preset_id}"
                    + (f", {len(body.overrides)} set differently" if body.overrides else "")
                    + (f", options set for {counted(n_opts, 'file')}" if n_opts else ""))
        return {"count": len(docs), "documents": await targets()}


@router.post("/batch/cancel-processing", response_model=schemas.BatchResult)
async def batch_cancel(body: Selection, user: RowMapping = Depends(current_user)) -> dict:
    """Cancels processing that is running, and nothing else.

    Chunks from processing that finished earlier stay and remain searchable."""
    async with async_engine().begin() as conn:
        docs, _ = await _select(conn, user, body, whole_folders=False)
        stopped = [d for d in docs if await queue.cancel_document(conn, d["id"])]
        if stopped:
            await audit(conn, user, "processing cancelled", " · ".join(d["name"] for d in stopped))
        return {"count": len(stopped)}


@router.post("/batch/remove-from-search", response_model=schemas.BatchResult)
async def batch_remove_from_search(body: Selection, user: RowMapping = Depends(current_user)) -> dict:
    """Removes the selection from search: deletes the processing results as well.

    The documents become Not processed. To make them searchable again, process them again."""
    async with async_engine().begin() as conn:
        docs, _ = await _select(conn, user, body, whole_folders=False)
        for d in docs:
            await queue.remove_results(conn, d["id"])
            await conn.execute(text("DELETE FROM chunks WHERE document_id = :id"), {"id": d["id"]})
        await audit(conn, user, "removed from search", " · ".join(d["name"] for d in docs))
        return {"count": len(docs)}


class MeasureBody(BaseModel):
    document_ids: list[str]


@router.post("/batch/measure", response_model=schemas.MeasurementList)
async def batch_measure(body: MeasureBody, user: RowMapping = Depends(current_user)) -> dict:
    """Returns what the AI estimate is computed from: the PDF page count of each document.

    The confirm dialog calls this for the rows a model reads, and asks again while a count is
    still being made. A PDF original is counted here with PDFium. For any other format a PDF
    rendition is requested (a render job) and the count the converter made is read. A
    rendition depends only on the original, so once made it is reused.
    """
    out = []
    async with async_engine().begin() as conn:
        for doc_id in dict.fromkeys(body.document_ids):
            d = await load_manageable(conn, user, doc_id)
            out.append({"id": doc_id, **await measure.measure_one(conn, d)})
    return {"items": out}


# ── Sharing ─────────────────────────────────────────────────


class ShareBody(Selection):
    username: str


@router.post("/batch/share", response_model=schemas.BatchResult)
async def batch_share(body: ShareBody, user: RowMapping = Depends(current_user)) -> dict:
    """Shares the selection with a person.

    A selected folder is shared as a folder (everything under it becomes visible), a selected
    document as that document only. Grants that already exist are not counted."""
    async with async_engine().begin() as conn:
        docs, _ = await _select(conn, user, body, whole_folders=True)
        target = await person_by_username(conn, body.username)
        granted = 0
        for fid in sorted(set(body.folder_ids)):
            granted += await grant_folder_manager(conn, fid, target, user)
        for d in docs:
            granted += await grant_document_manager(conn, d, target, user)
        return {"count": granted}


@router.post("/batch/unshare", response_model=schemas.BatchResult)
async def batch_unshare(body: ShareBody, user: RowMapping = Depends(current_user)) -> dict:
    """Stops sharing the selection with a person.

    Only direct grants are removed. Access inherited from a folder above has to be removed on
    that folder."""
    async with async_engine().begin() as conn:
        docs, _ = await _select(conn, user, body, whole_folders=True)
        target = (await conn.execute(select(users).where(users.c.username == body.username.strip()))).mappings().first()
        if not target:
            raise ApiError(422, "unknown_person", f"No one named {body.username.strip()}")
        removed = 0
        for fid in sorted(set(body.folder_ids)):
            removed += await revoke_folder_manager(conn, fid, target, user)
        for d in docs:
            removed += await revoke_document_manager(conn, d, target, user)
        if not removed:
            raise ApiError(422, "not_direct", "Nothing to remove here — their access comes from a folder above")
        return {"count": removed}
