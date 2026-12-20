"""Operations on a folder itself: trash, restore, move.

Some batch actions (batch.py) expand a selected folder into "every document under it". Done
that way, an empty folder could be neither moved nor deleted, and the folder structure would
not travel with the documents. The functions here treat a folder as a folder:

- Trash: sets `deleted_at` on the top folder and trashes the live documents inside along with
  it, tied to the folder by `deleted_with_folder_id`. Restoring does not start processing again:
  each document keeps the processing state it had (its chunks if processing had finished,
  otherwise Not processed).
- Move: changes only the parent. The inherited managers change with it, so the caller can
  first show who loses and who gains access.
"""

from sqlalchemy import RowMapping, select, text, update

from sergo_processor import queue

from ..access.enforcement import audit
from ..access.scope import (
    descendant_folder_ids,
    effective_managers,
    in_trash,
    is_manager,
    personal_root_id,
)
from ..core.db import documents, folders
from ..core.errors import ApiError, not_found
from . import names


async def _folder_rows(conn, fids: list[str]) -> list[RowMapping]:
    rows = (await conn.execute(select(folders).where(folders.c.id.in_(fids)))).mappings().all()
    if len(rows) != len(set(fids)):
        raise not_found()
    return list(rows)


def _check_structural(f: RowMapping, what: str) -> None:
    if f["personal"]:
        raise ApiError(422, "personal_root", f"“My documents” is a personal root — it can't be {what}")
    if f["synced"]:
        raise ApiError(422, "synced_folder", "This folder is synced — its structure belongs to the source")


async def _check_can_take_out(conn, user: RowMapping, f: RowMapping) -> None:
    """Lets only a manager of the parent folder take a folder out of its place (move, trash).

    If a person a folder was shared with moved it into their own space, it would vanish from
    the owner's documents. A person who was given only a file cannot move that file for the
    same reason. Reorganizing inside a shared folder is allowed.
    """
    if f["parent_id"] and not await is_manager(conn, user["id"], f["parent_id"]):
        raise ApiError(422, "shared_folder_top",
                       f"“{f['name']}” was shared with you — only managers of the folder it's in "
                       "can move it or put it in the trash")


async def _tops(conn, fids: list[str]) -> list[str]:
    """Drops selected folders that sit inside another selected one: they go with the outer one."""
    picked = list(dict.fromkeys(fids))
    under: set[str] = set()
    for o in picked:
        under |= await descendant_folder_ids(conn, [o]) - {o}
    return [fid for fid in picked if fid not in under]


# ── Trash ──────────────────────────────────────────────────

async def trash_folders(conn, user: RowMapping, fids: list[str]) -> int:
    rows = {f["id"]: f for f in await _folder_rows(conn, fids)}
    for f in rows.values():
        _check_structural(f, "deleted")
        await _check_can_take_out(conn, user, f)
    tops = await _tops(conn, list(rows))
    for fid in tops:
        await conn.execute(update(folders).where(folders.c.id == fid)
                           .values(deleted_at=text("now()"), deleted_by=user["id"]))
        # Select and update in one statement. If someone moves a document out meanwhile, the
        # UPDATE waits for the row lock and rechecks the condition, so that document stays out.
        # Selecting the ids first and updating by id would trash the moved document too.
        inside = await descendant_folder_ids(conn, [fid])
        doc_ids = [r[0] for r in (await conn.execute(
            update(documents)
            .where(documents.c.folder_id.in_(inside), documents.c.deleted_at.is_(None))
            .values(deleted_at=text("now()"), deleted_by=user["id"], deleted_with_folder_id=fid)
            .returning(documents.c.id))).all()] if inside else []
        for did in doc_ids:
            await queue.cancel_document(conn, did)
        await audit(conn, user, "folder deleted (to trash)", rows[fid]["name"])
    return len(tops)


async def restore_folder(conn, user: RowMapping, fid: str) -> None:
    f = (await conn.execute(select(folders).where(folders.c.id == fid))).mappings().first()
    if not f or f["deleted_at"] is None or not await is_manager(conn, user["id"], fid, include_trashed=True):
        raise not_found()
    values: dict = {"deleted_at": None, "deleted_by": None}
    # No place to return to if the original parent is gone or in the trash: use my own root.
    if not f["parent_id"] or await in_trash(conn, f["parent_id"]):
        values["parent_id"] = await personal_root_id(conn, user["id"])
    values["name"] = await names.free_name(conn, values.get("parent_id", f["parent_id"]), f["name"],
                                           is_file=False, exclude=fid)
    await conn.execute(update(folders).where(folders.c.id == fid).values(**values))
    back = [r[0] for r in (await conn.execute(
        select(documents.c.id).where(documents.c.deleted_with_folder_id == fid))).all()]
    if back:
        await conn.execute(update(documents).where(documents.c.id.in_(back))
                           .values(deleted_at=None, deleted_by=None, deleted_with_folder_id=None))
    await audit(conn, user, "folder restored", f["name"])


# ── Move ───────────────────────────────────────────────────

async def access_change(conn, fids: list[str], above: set[str]) -> tuple[set[str], set[str]]:
    """Returns (who loses access, who gains it) if the folders go under managers `above`."""
    rows = {f["id"]: f for f in await _folder_rows(conn, fids)}
    eff = await effective_managers(conn, sorted(rows))
    loses: set[str] = set()
    gains: set[str] = set()
    for fid in rows:
        before = {m["principal"] for m in eff[fid]}
        direct = {m["principal"] for m in eff[fid] if not m["via_folder_id"]}
        after = direct | above
        loses |= before - after
        gains |= after - before
    return loses, gains


async def move_folders(
    conn, user: RowMapping, fids: list[str], target: str, preview: bool,
) -> tuple[set[str], set[str], int]:
    """Moves whole folders under `target`.

    Returns (who loses access, who gains it, number moved), people as usernames. Losses and
    gains are computed from the managers of the moved folders themselves: direct managers
    travel with the folder, inherited ones change with the parent. Direct managers on folders
    further down do not change in a move, so they are not counted.
    """
    rows = {f["id"]: f for f in await _folder_rows(conn, fids)}
    for f in rows.values():
        _check_structural(f, "moved")
        await _check_can_take_out(conn, user, f)
    tgt = (await conn.execute(select(folders).where(folders.c.id == target))).mappings().first()
    if not tgt:
        raise not_found()
    if tgt["synced"]:
        raise ApiError(422, "synced_folder", "That folder is synced — its structure belongs to the source")
    tops = await _tops(conn, list(rows))
    for fid in tops:
        if fid == target or target in await descendant_folder_ids(conn, [fid]):
            raise ApiError(422, "invalid_target", f"“{rows[fid]['name']}” can't move into itself")
    eff = await effective_managers(conn, [target])
    loses, gains = await access_change(conn, tops, {m["principal"] for m in eff[target]})
    moving = [fid for fid in tops if rows[fid]["parent_id"] != target]
    if preview or not moving:
        return loses, gains, len(moving)
    for fid in moving:  # a folder with the same name at the destination gets a number appended
        new_name = await names.free_name(conn, target, rows[fid]["name"], is_file=False, exclude=fid)
        await conn.execute(update(folders).where(folders.c.id == fid).values(parent_id=target, name=new_name))
    await audit(conn, user, "folder moved",
                f"{' · '.join(rows[f]['name'] for f in moving)} → {tgt['name']}")
    return loses, gains, len(moving)
