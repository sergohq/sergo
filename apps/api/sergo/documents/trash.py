"""The trash: deleting a document, listing the trash, deleting for good, restoring.

A folder is trashed and restored as a folder (folder_ops): its one row in the trash stands for
everything that was deleted along with it.
"""

from datetime import timedelta

from sqlalchemy import RowMapping, select, text, update

from sergo_processor import queue

from .. import housekeeping
from ..access.enforcement import audit
from ..access.scope import (
    folder_path_for,
    in_trash,
    is_manager,
    personal_root_id,
    visible_folder_ids,
)
from ..core import settings
from ..core.db import async_engine, documents, folders, users
from ..core.errors import not_found
from ..search import indexes
from . import folder_ops, names


async def trash_document(conn, user: RowMapping, document_id: str) -> None:
    """Moves a document to the trash: it can be restored, and it leaves search at once.

    Processing that is running is cancelled.
    """
    row = (await conn.execute(select(documents).where(documents.c.id == document_id))).mappings().first()
    if not row or row["deleted_at"] is not None or not await is_manager(conn, user["id"], row["folder_id"]):
        raise not_found()
    await conn.execute(update(documents).where(documents.c.id == document_id)
                       .values(deleted_at=text("now()"), deleted_by=user["id"]))
    await queue.cancel_document(conn, document_id)
    await audit(conn, user, "deleted (to trash)", row["name"])


async def listing(conn, user: RowMapping) -> list[dict]:
    """Returns the rows of the trash, newest first: only items from folders the person manages.

    A folder deleted whole is one row: the documents deleted along with it
    (deleted_with_folder_id) get no rows of their own. A document that was deleted on its own
    before its folder went to the trash keeps its row, and restoring it puts it in the
    person's root.
    """
    vis = await visible_folder_ids(conn, user["id"], include_trashed=True)
    if not vis:
        return []
    doc_rows = (await conn.execute(
        select(documents, users.c.name.label("deleter"), users.c.username.label("deleter_username"))
        .join(users, users.c.id == documents.c.deleted_by)
        .where(documents.c.deleted_at.isnot(None), documents.c.deleted_with_folder_id.is_(None),
               documents.c.folder_id.in_(vis))
    )).mappings().all()
    folder_rows = (await conn.execute(
        select(folders, users.c.name.label("deleter"), users.c.username.label("deleter_username"))
        .join(users, users.c.id == folders.c.deleted_by)
        .where(folders.c.deleted_at.isnot(None), folders.c.id.in_(vis))
    )).mappings().all()

    days = (await settings.current(conn))["trash_days"]

    def item(r, kind: str, where: str | None) -> dict:
        return {
            "id": r["id"], "name": r["name"], "kind": kind, "folder_path": where or "—",
            "deleted_by": {"username": r["deleter_username"], "name": r["deleter"]},
            "deleted_at": r["deleted_at"].astimezone().isoformat(),
            "purge_at": (r["deleted_at"] + timedelta(days=days)).astimezone().isoformat(),
        }
    out = [item(r, "document", await folder_path_for(conn, r["folder_id"], user["id"])) for r in doc_rows]
    out += [item(r, "folder", r["parent_id"] and await folder_path_for(conn, r["parent_id"], user["id"]))
            for r in folder_rows]
    return sorted(out, key=lambda i: i["deleted_at"], reverse=True)


async def delete_forever(user: RowMapping, item_id: str) -> None:
    """Deletes one trash row for good right away, without waiting for the retention period.

    Allowed to the same people as restore (the folder's managers). A folder goes with everything
    under it. The purge runs in its own transactions, so this takes no connection.
    """
    async with async_engine().connect() as conn:
        doc = (await conn.execute(select(documents).where(documents.c.id == item_id))).mappings().first()
        if doc:
            # A document deleted with its folder exists only as the folder's row: deleted on
            # its own, it would be missing when the folder is restored.
            ok = (doc["deleted_at"] is not None and not doc["deleted_with_folder_id"]
                  and await is_manager(conn, user["id"], doc["folder_id"], include_trashed=True))
        else:
            f = (await conn.execute(select(folders).where(folders.c.id == item_id))).mappings().first()
            ok = (f is not None and f["deleted_at"] is not None
                  and await is_manager(conn, user["id"], item_id, include_trashed=True))
    if not ok:
        raise not_found()
    name = doc["name"] if doc else f["name"]
    await housekeeping.purge_now([item_id] if doc else [], [] if doc else [item_id],
                                 why=f"deleted forever by {user['name']}")
    async with async_engine().begin() as conn:
        await audit(conn, user, "deleted forever", name)


async def restore(conn, user: RowMapping, item_id: str) -> None:
    """Restores one trash row, a document or a folder.

    A folder comes back with what was deleted along with it.
    """
    row = (await conn.execute(select(documents).where(documents.c.id == item_id))).mappings().first()
    if not row:
        await folder_ops.restore_folder(conn, user, item_id)
        return
    if (row["deleted_at"] is None or row["deleted_with_folder_id"]
            or not await is_manager(conn, user["id"], row["folder_id"], include_trashed=True)):
        raise not_found()
    values: dict = {"deleted_at": None, "deleted_by": None}
    # No place to return to if its folder went to the trash: use my own root.
    if await in_trash(conn, row["folder_id"]):
        values["folder_id"] = await personal_root_id(conn, user["id"])
    # If the name was taken while it was deleted, it comes back with a number.
    values["name"] = await names.free_name(conn, values.get("folder_id", row["folder_id"]), row["name"],
                                           is_file=True, exclude=item_id)
    await conn.execute(update(documents).where(documents.c.id == item_id).values(**values))
    if "folder_id" in values:
        await indexes.follow_folders(conn, [item_id])
    await indexes.follow_names(conn, [item_id])
    # Processing is not started again: chunks of finished processing return to search as
    # they are, and without any the document is Not processed. Processing that the trash
    # cancelled has to be started again by a person (it may cost credits, so it is not
    # rerun automatically).
    await audit(conn, user, "restored", row["name"])
