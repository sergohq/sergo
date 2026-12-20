"""Admin › All documents: browse every folder and file of the installation.

Metadata only; document text is never touched. The question an admin usually has is "what is
where, and who manages it", so the whole installation is browsed like a drive. The top level
is each person's documents (their personal root).
"""

from fastapi import APIRouter, Depends
from sqlalchemy import RowMapping, func, select, text

from ... import schemas
from ...access.scope import (
    ancestor_folder_ids,
    direct_document_managers,
    effective_managers,
    owner_labels,
    root_owners,
)
from ...core.db import async_engine, documents, folders, users
from ...core.errors import not_found
from ...documents import state
from ...documents.sharing import manager_out
from ..deps import require_admin

router = APIRouter(prefix="/v1")


async def _folder_rows(conn, rows: list[RowMapping]) -> list[dict]:
    ids = [r["id"] for r in rows]
    if not ids:
        return []
    managers = await effective_managers(conn, ids)
    subs = dict((await conn.execute(
        select(folders.c.parent_id, func.count()).where(folders.c.parent_id.in_(ids), folders.c.deleted_at.is_(None))
        .group_by(folders.c.parent_id))).all())
    files = dict((await conn.execute(
        select(documents.c.folder_id, func.count()).where(documents.c.folder_id.in_(ids), documents.c.deleted_at.is_(None))
        .group_by(documents.c.folder_id))).all())
    owners = await root_owners(conn, ids)
    labels = await owner_labels(conn)
    people = {r["id"]: r for r in (await conn.execute(
        select(users.c.id, users.c.username, users.c.name, users.c.status)
        .where(users.c.id.in_(set(owners.values()))))).mappings()}
    out = []
    for r in rows:
        o = people.get(owners.get(r["id"]))
        out.append({
            "id": r["id"],
            # A personal root is stored under the person's name; it shows as "<name>'s documents".
            "name": f"{labels.get(r['created_by'], r['name'])}'s documents" if r["personal"] else r["name"],
            "personal": r["personal"], "synced": r["synced"],
            "owner": {"username": o["username"], "name": o["name"], "status": o["status"]} if o else None,
            "managers": [manager_out(m) for m in managers[r["id"]]],
            "folder_count": subs.get(r["id"], 0),
            "document_count": files.get(r["id"], 0),
        })
    return out


@router.get("/admin/browse", response_model=schemas.AdminBrowse)
async def browse(folder_id: str | None = None, user: RowMapping = Depends(require_admin)) -> dict:
    """Returns what is in one folder: its subfolders and files.

    Without folder_id, the top level: each person's documents."""
    folder = folder_id
    alive = folders.c.deleted_at.is_(None)
    async with async_engine().connect() as conn:
        if folder is None:
            roots = (await conn.execute(
                select(folders).where(folders.c.personal, alive).order_by(folders.c.name))).mappings().all()
            return {"folder": None, "crumbs": [], "folders": await _folder_rows(conn, roots), "documents": []}
        here = (await conn.execute(select(folders).where(folders.c.id == folder, alive))).mappings().first()
        if not here:
            raise not_found()
        crumbs = (await conn.execute(text(
            """
            WITH RECURSIVE up (id, parent_id, depth) AS (
                SELECT id, parent_id, 0 FROM folders WHERE id = :f
                UNION ALL SELECT p.id, p.parent_id, up.depth + 1 FROM folders p JOIN up ON p.id = up.parent_id
            )
            SELECT f.* FROM up JOIN folders f ON f.id = up.id ORDER BY up.depth DESC
            """), {"f": folder})).mappings().all()
        crumb_rows = await _folder_rows(conn, crumbs)
        subs = (await conn.execute(
            select(folders).where(folders.c.parent_id == folder, alive).order_by(folders.c.name))).mappings().all()
        docs = (await conn.execute(
            select(documents, users.c.name.label("uploader_name"), users.c.username.label("uploader_username"))
            .join(users, users.c.id == documents.c.uploaded_by)
            .where(documents.c.folder_id == folder, documents.c.deleted_at.is_(None))
            .order_by(documents.c.name))).mappings().all()
        ctx = await state.context(conn, docs)
        return {
            "folder": crumb_rows[-1],
            "crumbs": [{"id": c["id"], "name": c["name"]} for c in crumb_rows],
            "folders": await _folder_rows(conn, subs),
            "documents": [_doc_row(d, ctx) for d in docs],
        }


def _doc_row(d: RowMapping, ctx: dict) -> dict:
    """Builds one file row. It carries no preview and no text."""
    return {
        "id": d["id"], "name": d["name"],
        "processing": state.processing(ctx["jobs"].get(d["id"])),
        "chunk_count": ctx["chunks"].get(d["id"], 0),
        "shared_with": [{"username": m["principal"], "name": m["name"]}
                        for m in ctx.get("direct", {}).get(d["id"], [])],
        "uploaded_by": {"username": d["uploader_username"], "name": d["uploader_name"]},
        "uploaded_at": d["uploaded_at"].astimezone().isoformat(),
    }


@router.get("/admin/documents/{document_id}", response_model=schemas.AdminDocument)
async def document_detail(document_id: str, user: RowMapping = Depends(require_admin)) -> dict:
    """Returns a file's metadata, without its text.

    That is its managers (owner, direct, inherited) and the agent keys that read the file."""
    async with async_engine().connect() as conn:
        d = (await conn.execute(
            select(documents, users.c.name.label("uploader_name"), users.c.username.label("uploader_username"))
            .join(users, users.c.id == documents.c.uploaded_by)
            .where(documents.c.id == document_id, documents.c.deleted_at.is_(None)))).mappings().first()
        if not d:
            raise not_found()
        ctx = await state.context(conn, [d])
        direct = (await direct_document_managers(conn, [document_id]))[document_id]
        eff = (await effective_managers(conn, [d["folder_id"]]))[d["folder_id"]]
        taken = {m["principal"] for m in direct}
        managers = sorted(direct + [m for m in eff if m["principal"] not in taken], key=lambda m: not m["owner"])
        anc = sorted(await ancestor_folder_ids(conn, d["folder_id"]))
        keys = (await conn.execute(text(
            """
            SELECT DISTINCT a.id, a.name, s.kind FROM agent_key_scope s JOIN agent_keys a ON a.id = s.agent_key_id
            WHERE (s.kind = 'folder' AND s.target_id = ANY(:anc)) OR (s.kind = 'document' AND s.target_id = :d)
            ORDER BY a.name
            """), {"anc": anc, "d": document_id})).mappings().all()
        return {
            **_doc_row(d, ctx), "folder_id": d["folder_id"], "managers": [manager_out(m) for m in managers],
            "read_by": [{"id": k["id"], "name": k["name"], "via": k["kind"]} for k in keys],
        }
