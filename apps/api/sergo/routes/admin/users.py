"""Users: approving and rejecting sign-ups, deactivating and reactivating people who leave, and
the preview of a deactivation.

`/admin/orphans` lives here because orphans are what a deactivation leaves behind. It shows at
any time the same thing `deactivate` answers with, so the two are read together.
"""

import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import RowMapping, delete, func, select, text

from ... import schemas
from ...access import bootstrap
from ...access.auth import end_sessions, hash_password
from ...access.enforcement import audit, counted
from ...access.people import person_by_username
from ...access.scope import (
    _CHAIN,
    descendant_folder_ids,
    folder_path_for,
    owner_labels,
    personal_root_id,
)
from ...core.db import (
    agent_key_managers,
    async_engine,
    credit_accounts,
    documents,
    folders,
    personal_keys,
    users,
)
from ...core.errors import ApiError, not_found
from ...core.ids import insert_new
from ...documents.names import free_name
from ...processing import credits
from ...processing.credits import MICRO
from ...search import indexes
from ..deps import require_admin

router = APIRouter(prefix="/v1")


_SOLE_MANAGER_FOLDERS = _CHAIN + """
SELECT DISTINCT c.folder_id
FROM chain c
JOIN folder_managers m ON m.folder_id = c.anc_id
WHERE m.kind = 'user' AND m.principal_id = :uid
  AND NOT EXISTS (
    SELECT 1 FROM chain c2
    JOIN folder_managers m2 ON m2.folder_id = c2.anc_id
    JOIN users u2 ON u2.id = m2.principal_id AND u2.status = 'active'
    WHERE c2.folder_id = c.folder_id AND m2.kind = 'user' AND m2.principal_id <> :uid
  )
"""

_SOLE_MANAGER_AGENT_KEYS = """
SELECT a.id, a.name FROM agent_keys a
JOIN agent_key_managers am ON am.agent_key_id = a.id AND am.user_id = :uid
WHERE NOT EXISTS (
    SELECT 1 FROM agent_key_managers am2
    JOIN users u2 ON u2.id = am2.user_id AND u2.status = 'active'
    WHERE am2.agent_key_id = a.id AND am2.user_id <> :uid
)
"""


async def _offboard_preview(conn, uid: str, viewer_id: str) -> dict:
    folder_ids = [r[0] for r in await conn.execute(text(_SOLE_MANAGER_FOLDERS), {"uid": uid})]
    key_rows = (await conn.execute(text(_SOLE_MANAGER_AGENT_KEYS), {"uid": uid})).all()
    personal = await conn.scalar(select(func.count()).select_from(personal_keys)
                                 .where(personal_keys.c.user_id == uid))
    return {
        "sole_manager_folders": await _folder_refs(conn, folder_ids, viewer_id),
        "sole_manager_agent_keys": sorted(({"id": r[0], "name": r[1]} for r in key_rows), key=lambda k: k["name"]),
        "personal_key_count": personal,
    }


async def _folder_refs(conn, folder_ids: list[str], viewer_id: str) -> list[dict]:
    """Returns the folders as references with the path the viewer sees, in path order."""
    names = dict((await conn.execute(select(folders.c.id, folders.c.name).where(folders.c.id.in_(folder_ids)))).all())
    refs = [{"id": f, "name": names[f], "path": await folder_path_for(conn, f, viewer_id)} for f in folder_ids]
    return sorted(refs, key=lambda r: r["path"])


def _user_dict(r: RowMapping) -> dict:
    return {"id": r["id"], "username": r["username"], "name": r["name"],
            "title": r["title"], "role": r["role"], "status": r["status"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "balance": (r.get("balance") or 0) / MICRO, "reserved": (r.get("reserved") or 0) / MICRO}


@router.get("/admin/users", response_model=schemas.AdminUserList)
async def list_users(user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        rows = (await conn.execute(
            select(users, credit_accounts.c.balance, credit_accounts.c.reserved)
            .select_from(users.outerjoin(credit_accounts, credit_accounts.c.user_id == users.c.id))
            .order_by(users.c.created_at))).mappings().all()
        return {"items": [_user_dict(r) for r in rows]}


@router.get("/admin/users/{user_id}", response_model=schemas.AdminUserDetail)
async def user_detail(user_id: str, user: RowMapping = Depends(require_admin)) -> dict:
    """Details panel of a user: documents and keys as counts only, and the last sign-in.

    The names are listed by the deactivation confirm dialog (dry_run). The hand-over dialog
    uses this too, to say what will move."""
    async with async_engine().connect() as conn:
        row = (await conn.execute(
            select(users, credit_accounts.c.balance, credit_accounts.c.reserved)
            .select_from(users.outerjoin(credit_accounts, credit_accounts.c.user_id == users.c.id))
            .where(users.c.id == user_id))).mappings().first()
        if not row:
            raise not_found()
        docs = await _documents_of(conn, user_id)
        sole_folders = len((await conn.execute(text(_SOLE_MANAGER_FOLDERS), {"uid": user_id})).all())
        sole_accounts = len((await conn.execute(text(_SOLE_MANAGER_AGENT_KEYS), {"uid": user_id})).all())
        agent_keys = await conn.scalar(select(func.count()).select_from(agent_key_managers)
                                       .where(agent_key_managers.c.user_id == user_id))
        personal = await conn.scalar(select(func.count()).select_from(personal_keys)
                                     .where(personal_keys.c.user_id == user_id))
        signed_in = row["last_signed_in_at"]
        return {**_user_dict(row), **docs, "sole_folder_count": sole_folders, "agent_key_count": agent_keys,
                "sole_agent_key_count": sole_accounts, "personal_key_count": personal,
                "last_signed_in_at": signed_in.isoformat() if signed_in else None,
                "subscribed_at": row["subscribed_at"].isoformat() if row["subscribed_at"] else None}


@router.post("/admin/users/{user_id}/approve", response_model=schemas.AdminUser)
async def approve_user(user_id: str, user: RowMapping = Depends(require_admin)) -> dict:
    """Approves a sign-up: pending becomes active. The personal root folder and the sign-up
    credit are given here."""
    async with async_engine().begin() as conn:
        target = (await conn.execute(select(users).where(users.c.id == user_id))).mappings().first()
        if not target or target["status"] != "pending":
            # A person already approved is not for this route: bringing someone back is a
            # different act.
            raise not_found()
        await conn.execute(
            users.update().where(users.c.id == user_id).values(status="active")
        )
        await bootstrap.ensure_personal_root(conn, user_id, target["name"])
        await credits.grant_signup(conn, user_id)
        await audit(conn, user, "signup approved", target["name"])
        row = (await conn.execute(select(users).where(users.c.id == user_id))).mappings().first()
        return _user_dict(row)


@router.post("/admin/users/{user_id}/reject", status_code=204)
async def reject_user(user_id: str, user: RowMapping = Depends(require_admin)) -> None:
    """Rejects a sign-up: the row is deleted.

    A pending user has neither a personal root folder nor documents, so nothing is left
    behind. There is no extra status for it; the record is in the audit log.
    """
    async with async_engine().begin() as conn:
        target = (await conn.execute(select(users).where(users.c.id == user_id))).mappings().first()
        if not target or target["status"] != "pending":
            raise not_found()
        await conn.execute(delete(users).where(users.c.id == user_id))
        await audit(conn, user, "signup rejected", target["name"])


class Deactivate(BaseModel):
    # Only report what depends on the person: folders and agent keys they alone manage, and
    # the personal keys that would be deleted.
    dry_run: bool = False


@router.post("/admin/users/{user_id}/deactivate", response_model=schemas.DeactivateResult)
async def deactivate_user(user_id: str, body: Deactivate | None = None,
                          user: RowMapping = Depends(require_admin)) -> dict:
    dry_run = bool(body and body.dry_run)
    async with async_engine().begin() as conn:
        target = (await conn.execute(select(users).where(users.c.id == user_id))).mappings().first()
        if not target or target["status"] != "active":
            raise not_found()
        if target["role"] == "admin":
            raise ApiError(422, "cannot_deactivate_admin", "Admin accounts can't be deactivated — an install must keep a way back in")

        pv = await _offboard_preview(conn, user_id, user["id"])
        result = {"dry_run": dry_run, **pv}
        if dry_run:
            return result
        await conn.execute(users.update().where(users.c.id == user_id).values(status="deactivated"))
        await end_sessions(conn, user_id)
        # A personal key is bound to its person and goes when they are deactivated.
        await conn.execute(delete(personal_keys).where(personal_keys.c.user_id == user_id))
        # An agent key whose only manager this was passes to the admin automatically, so that
        # whatever uses the key keeps working.
        for key in pv["sole_manager_agent_keys"]:
            await conn.execute(
                text("INSERT INTO agent_key_managers (agent_key_id, user_id, added_by) VALUES (:a, :u, :b) "
                     "ON CONFLICT DO NOTHING"),
                {"a": key["id"], "u": user["id"], "b": user["id"]},
            )
        for key in pv["sole_manager_agent_keys"]:
            await audit(conn, user, "agent key inherited",
                        f"{key['name']} → {user['name']} (automatic — its only manager was deactivated)")
        await audit(conn, user, "user deactivated", target["name"])
        # Folders are left as they are: an admin assigning themselves has to be a separate,
        # audited act.
        return result


@router.post("/admin/users/{user_id}/reactivate", response_model=schemas.AdminUser)
async def reactivate_user(user_id: str, user: RowMapping = Depends(require_admin)) -> dict:
    """Reactivates a user: deactivated becomes active. What the deactivation deleted stays gone.

    Deactivation does not touch folder_managers and agent_key_managers rows, so what the
    person managed comes back as it was. Sessions and personal keys were removed then and are
    not restored here: dead credentials are replaced by issuing new ones, not by reactivation.

    Agent keys that an admin took over meanwhile also stay as they are: taking over was a
    recorded act, so undoing it has to be a separate act.
    """
    async with async_engine().begin() as conn:
        target = (await conn.execute(select(users).where(users.c.id == user_id))).mappings().first()
        # A pending sign-up is for approve, and an account that is already active is not for
        # this route.
        if not target or target["status"] != "deactivated":
            raise not_found()
        await conn.execute(users.update().where(users.c.id == user_id).values(status="active"))
        await audit(conn, user, "user reactivated", target["name"])
        row = (await conn.execute(select(users).where(users.c.id == user_id))).mappings().first()
        return _user_dict(row)


@router.get("/admin/orphans", response_model=schemas.Orphans)
async def orphans(user: RowMapping = Depends(require_admin)) -> dict:

    async with async_engine().connect() as conn:
        folder_rows = (await conn.execute(
            text(
                _CHAIN
                + """
                SELECT f.id FROM folders f
                WHERE NOT EXISTS (
                    SELECT 1 FROM chain c
                    JOIN folder_managers m ON m.folder_id = c.anc_id
                    JOIN users u ON u.id = m.principal_id AND u.status = 'active'
                    WHERE c.folder_id = f.id AND m.kind = 'user'
                )
                """
            )
        )).all()
        stale = (await conn.execute(
            text(
                """
                SELECT a.id, a.name, a.last_used_at AS last_used
                FROM agent_keys a
                WHERE NOT EXISTS (
                    SELECT 1 FROM agent_key_managers am JOIN users u ON u.id = am.user_id AND u.status = 'active'
                    WHERE am.agent_key_id = a.id
                )
                """
            )
        )).mappings().all()
        return {
            "folders": await _folder_refs(conn, [r[0] for r in folder_rows], user["id"]),
            # The console writes the sentence: composed here, the format of "last used" would
            # be the server's.
            "stale_agent_keys": [
                {"id": r["id"], "name": r["name"],
                 "last_used_at": r["last_used"].astimezone().isoformat() if r["last_used"] else None}
                for r in stale
            ],
        }


# ── Edit, password, hand-over ──────────────────────────────


class UserPatch(schemas.Patch):
    name: str = schemas.NOT_SENT  # empty: becomes the username, since a display name cannot be missing
    title: str | None = None  # null or "" clears it


@router.patch("/admin/users/{user_id}", response_model=schemas.AdminUser)
async def patch_user(user_id: str, body: UserPatch, user: RowMapping = Depends(require_admin)) -> dict:
    """Changes the display name and title.

    The username does not change: it is the sign-in name and what manager lists refer to. The
    personal root is stored under the person's name, so it is renamed along with it and the
    path ("<name>'s documents") and the audit log stay in step.
    """
    async with async_engine().begin() as conn:
        target = (await conn.execute(select(users).where(users.c.id == user_id))).mappings().first()
        if not target:
            raise not_found()
        if body.name is not None:
            name = body.name.strip() or target["username"]
            if name != target["name"]:
                await conn.execute(users.update().where(users.c.id == user_id).values(name=name))
                await conn.execute(folders.update().where(
                    folders.c.personal, folders.c.created_by == user_id).values(name=name))
                await audit(conn, user, "user renamed", f"{target['name']} → {name}")
        if "title" in body.model_fields_set:
            title = (body.title or "").strip() or None
            if title != target["title"]:
                await conn.execute(users.update().where(users.c.id == user_id).values(title=title))
                await audit(conn, user, "user title changed", f"{target['username']}: {title or '(none)'}")
        row = (await conn.execute(select(users).where(users.c.id == user_id))).mappings().first()
        return _user_dict(row)


class SetPassword(BaseModel):
    new_password: str


@router.post("/admin/users/{user_id}/password", status_code=204)
async def set_password(user_id: str, body: SetPassword, user: RowMapping = Depends(require_admin)) -> None:
    """Sets a new password for a person, to hand a temporary one to someone who forgot theirs.

    All of the person's sessions end, so that a session somebody was using does not live on
    alongside the new password."""
    if len(body.new_password) < 8:
        raise ApiError(422, "weak_password", "Password must be at least 8 characters")
    password_hash = await asyncio.to_thread(hash_password, body.new_password)
    async with async_engine().begin() as conn:
        target = (await conn.execute(select(users).where(users.c.id == user_id))).mappings().first()
        if not target:
            raise not_found()
        await conn.execute(users.update().where(users.c.id == user_id).values(password_hash=password_hash))
        await end_sessions(conn, user_id)
        await audit(conn, user, "password reset", target["username"])


class HandOver(BaseModel):
    to: str  # username


async def _documents_of(conn, user_id: str) -> dict:
    """Returns how many folders and documents the person's documents hold."""
    root = await personal_root_id(conn, user_id)
    if not root:
        return {"root_id": None, "folder_count": 0, "document_count": 0}
    below = await descendant_folder_ids(conn, [root])
    n_docs = await conn.scalar(select(func.count()).select_from(documents).where(
        documents.c.folder_id.in_(below), documents.c.deleted_at.is_(None)))
    return {"root_id": root, "folder_count": len(below) - 1, "document_count": n_docs}


@router.post("/admin/users/{user_id}/hand-over", response_model=schemas.HandOverResult)
async def hand_over(user_id: str, body: HandOver, user: RowMapping = Depends(require_admin)) -> dict:
    """Hands the documents of a person who left over to someone else.

    What is in their root moves into a folder "<name>'s documents" under the recipient's root.
    Ownership follows location, so the recipient becomes the owner. Direct shares on folders
    and files, and what agent keys read (by id), stay as they are.

    Only for a deactivated person: moving all documents of someone who still uses them is
    something to ask that person about.
    """
    async with async_engine().begin() as conn:
        src = (await conn.execute(select(users).where(users.c.id == user_id))).mappings().first()
        if not src:
            raise not_found()
        if src["status"] != "deactivated":
            raise ApiError(422, "still_active", "Only a deactivated person's documents can be handed over")
        dst = await person_by_username(conn, body.to)
        src_root = await personal_root_id(conn, src["id"])
        dst_root = await personal_root_id(conn, dst["id"])
        if not src_root or not dst_root:
            raise not_found()
        child_folders = [r[0] for r in await conn.execute(
            select(folders.c.id).where(folders.c.parent_id == src_root))]
        child_docs = [r[0] for r in await conn.execute(
            select(documents.c.id).where(documents.c.folder_id == src_root))]
        if not child_folders and not child_docs:
            raise ApiError(422, "nothing_to_hand_over", "Their documents are empty")
        label = (await owner_labels(conn))[src["id"]]
        name = await free_name(conn, dst_root, f"{label}'s documents", is_file=False)
        new_id = await insert_new(conn, folders, {"name": name, "parent_id": dst_root, "created_by": user["id"]})
        await conn.execute(folders.update().where(folders.c.parent_id == src_root).values(parent_id=new_id))
        root_docs = [r[0] for r in await conn.execute(
            documents.update().where(documents.c.folder_id == src_root).values(folder_id=new_id)
            .returning(documents.c.id))]
        await indexes.follow_folders(conn, root_docs)
        # What is in the trash moves along, so that a restore lands with the new owner.
        moved = await descendant_folder_ids(conn, [new_id])
        doc_ids = [r[0] for r in await conn.execute(
            select(documents.c.id).where(documents.c.folder_id.in_(moved), documents.c.deleted_at.is_(None)))]
        await audit(conn, user, "documents handed over",
                    f"{src['name']} → {dst['name']} ({counted(len(moved) - 1, 'folder')}, {counted(len(doc_ids), 'document')})")
        return {"folder": {"id": new_id, "name": name}, "folder_count": len(moved) - 1,
                "document_count": len(doc_ids)}
