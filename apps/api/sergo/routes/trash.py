"""The trash: what is in it, deleting for good, restoring.

A document gets there through DELETE /documents/{id}, a folder through the batch trash.
"""

from fastapi import APIRouter, Depends
from sqlalchemy import RowMapping

from .. import schemas
from ..core.db import async_engine
from ..documents import trash
from .deps import current_user

router = APIRouter(prefix="/v1")


@router.get("/trash", response_model=schemas.TrashList)
async def list_trash(user: RowMapping = Depends(current_user)) -> dict:
    """Lists the trash, with who deleted each item. Only items from folders I manage.

    A folder deleted whole is one row: the documents deleted along with it
    (deleted_with_folder_id) get no rows of their own. A document that was deleted on its own
    before its folder went to the trash keeps its row, and restoring it puts it in my root.
    """
    async with async_engine().connect() as conn:
        return {"items": await trash.listing(conn, user)}


@router.delete("/trash/{item_id}", status_code=204)
async def delete_forever(item_id: str, user: RowMapping = Depends(current_user)) -> None:
    """Deletes one trash row for good right away, without waiting for the retention period.

    Allowed to the same people as restore (the folder's managers). Items in the trash still
    count toward the storage total, so this is the way to free room. A folder goes with
    everything under it.
    """
    await trash.delete_forever(user, item_id)


@router.post("/trash/{item_id}/restore", status_code=204)
async def restore_document(item_id: str, user: RowMapping = Depends(current_user)) -> None:
    """Restores one trash row, a document or a folder.

    A folder comes back with what was deleted along with it."""
    async with async_engine().begin() as conn:
        await trash.restore(conn, user, item_id)
