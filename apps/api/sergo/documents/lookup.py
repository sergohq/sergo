"""Finding documents: the gates every read and change of a document goes through.

A document that is missing, deleted or out of the caller's reach answers not found in each case,
so the three cannot be told apart.
"""

from sqlalchemy import RowMapping, select

from ..access import enforcement
from ..access.enforcement import resolve_scope
from ..access.principal import Principal
from ..access.scope import is_document_manager
from ..core.db import documents, users
from ..core.errors import not_found

# A document row with its uploader's name and username, which the response shape needs.
WITH_UPLOADER = (
    select(documents, users.c.name.label("uploader_name"), users.c.username.label("uploader_username"))
    .join(users, users.c.id == documents.c.uploaded_by)
)


async def load_manageable(conn, user: RowMapping, document_id: str) -> RowMapping:
    """Common gate for actions that change a document.

    The caller manages its folder or was given the document. Anything else looks the same as
    not found.
    """
    row = (await conn.execute(WITH_UPLOADER.where(documents.c.id == document_id))).mappings().first()
    if not row or row["deleted_at"] is not None or not await is_document_manager(conn, user["id"], row):
        raise not_found()
    return row


async def load_visible(conn, p: Principal, document_id: str) -> RowMapping:
    """Common gate for reading one document: deleted and out of scope look the same as not found."""
    row = (await conn.execute(WITH_UPLOADER.where(documents.c.id == document_id))).mappings().first()
    if not row or row["deleted_at"] is not None:
        raise not_found()
    await enforcement.assert_document_visible(conn, p, row)
    return row


async def scope_query(conn, p: Principal, folder_ids: set[str] | None = None):
    """Builds the select of the documents in scope. The MCP listing scopes with it too.

    `folder_ids` is a set of folders already expanded to their descendants; those out of scope
    are filtered out. Narrowing by folder leaves out documents that are in the scope one by
    one, because folders were what was picked (the same rule as narrowing a personal key).
    None means the whole scope. Returns None when nothing would be visible.
    """
    scope_folders, scope_docs = await resolve_scope(conn, p)
    alive = documents.c.deleted_at.is_(None)
    if folder_ids is not None:
        inside = folder_ids & scope_folders
        return WITH_UPLOADER.where(documents.c.folder_id.in_(inside), alive) if inside else None
    if not scope_folders and not scope_docs:
        return None
    cond = documents.c.folder_id.in_(scope_folders)
    if scope_docs:
        cond = cond | documents.c.id.in_(scope_docs)
    return WITH_UPLOADER.where(cond, alive)
