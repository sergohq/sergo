
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import RowMapping, insert, select, update

from .. import schemas
from ..access.enforcement import audit
from ..access.people import person_by_username, resolve_users
from ..access.scope import (
    effective_managers,
    is_manager,
    label_sources,
    personal_root_id,
    visible_folder_ids,
)
from ..core.db import async_engine, folder_managers, folders, users
from ..core.errors import ApiError, not_found
from ..core.ids import insert_new
from ..documents import folder_ops
from ..documents.names import assert_free
from ..documents.sharing import (
    agent_key_readers,
    grant_folder_manager,
    manager_out,
    revoke_folder_manager,
)
from .deps import current_user

router = APIRouter(prefix="/v1")


async def creators_of(conn, rows) -> dict[str, dict]:
    """Maps creator ids to {username, name} with one query instead of one per folder."""
    ids = {r["created_by"] for r in rows}
    if not ids:
        return {}
    found = await conn.execute(select(users.c.id, users.c.username, users.c.name).where(users.c.id.in_(ids)))
    return {r.id: {"username": r.username, "name": r.name} for r in found}


def folder_dict(
    row: RowMapping, managers: list[dict], viewer_id: str | None = None,
    creators: dict[str, dict] | None = None,
) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "parent_id": row["parent_id"],
        "personal": row["personal"],
        # Whether this is the viewer's own root: the only "My documents" in their tree. Another
        # person's personal root shows under its name.
        "own_root": bool(row["personal"] and viewer_id and row["created_by"] == viewer_id),
        "synced": row["synced"],
        "managers": [manager_out(m) for m in managers],
        "created_at": row["created_at"].astimezone().isoformat(),
        "created_by": (creators or {}).get(row["created_by"]),
    }


async def _labelled(conn, folder_ids: list[str], viewer_id: str) -> dict[str, list[dict]]:
    """Returns the effective managers, with source names as the viewer sees them.

    The names are relabelled in one batch instead of once per folder.
    """
    managers = await effective_managers(conn, folder_ids)
    flat = await label_sources(conn, [m for ms in managers.values() for m in ms], viewer_id)
    it = iter(flat)
    return {fid: [next(it) for _ in ms] for fid, ms in managers.items()}


async def _one(conn, folder_id: str, viewer_id: str) -> dict:
    row = (await conn.execute(select(folders).where(folders.c.id == folder_id))).mappings().first()
    managers = await _labelled(conn, [folder_id], viewer_id)
    return folder_dict(row, managers[folder_id], viewer_id, await creators_of(conn, [row]))


@router.get("/folders", response_model=schemas.FolderList)
async def list_folders(user: RowMapping = Depends(current_user)) -> dict:

    async with async_engine().connect() as conn:
        vis = await visible_folder_ids(conn, user["id"])
        if not vis:
            return {"items": []}
        rows = (await conn.execute(select(folders).where(folders.c.id.in_(vis)))).mappings().all()
        managers = await _labelled(conn, [r["id"] for r in rows], user["id"])
        creators = await creators_of(conn, rows)
        return {"items": [folder_dict(r, managers[r["id"]], user["id"], creators) for r in rows]}


class NewFolder(BaseModel):
    name: str
    parent_id: str | None = None
    managers: list[str] = []


@router.post("/folders", status_code=201, response_model=schemas.Folder)
async def create_folder(body: NewFolder, user: RowMapping = Depends(current_user)) -> dict:
    if not body.name.strip():
        raise ApiError(422, "invalid_name", "Folder name is required")

    async with async_engine().begin() as conn:
        parent = body.parent_id
        if parent is not None:
            if not await is_manager(conn, user["id"], parent):
                raise not_found()
        else:
            # Every folder starts under its creator's root.
            parent = await personal_root_id(conn, user["id"])

        extra, unknown = await resolve_users(conn, body.managers)
        if unknown:
            raise ApiError(
                422, "unknown_person",
                f"No one named {', '.join(unknown)} — a typo grants access to nobody rather than failing quietly",
            )

        await assert_free(conn, parent, body.name.strip(), is_file=False)
        fid = await insert_new(conn, folders, {
            "name": body.name.strip(), "parent_id": parent, "created_by": user["id"],
        })
        # The creator inherits from the folder above. A direct row would stay here after they
        # are removed above, and the rule that what is put in a folder follows that folder
        # would break for subfolders only.
        manager_ids = {u["id"] for u in extra} - {user["id"]}
        for uid in sorted(manager_ids):
            await conn.execute(
                insert(folder_managers).values(
                    folder_id=fid, kind="user", principal_id=uid, added_by=user["id"]
                )
            )
        await audit(conn, user, "folder created", body.name.strip())
        return await _one(conn, fid, user["id"])


@router.get("/folders/{folder_id}", response_model=schemas.Folder)
async def get_folder(folder_id: str, user: RowMapping = Depends(current_user)) -> dict:

    async with async_engine().connect() as conn:
        if not await is_manager(conn, user["id"], folder_id):
            raise not_found()
        if not (await conn.execute(select(folders.c.id).where(folders.c.id == folder_id))).first():
            raise not_found()
        return await _one(conn, folder_id, user["id"])


class FolderPatch(schemas.Patch):
    name: str = schemas.NOT_SENT  # rename: by a manager, audited


@router.patch("/folders/{folder_id}", response_model=schemas.Folder)
async def patch_folder(folder_id: str, body: FolderPatch, user: RowMapping = Depends(current_user)) -> dict:
    async with async_engine().begin() as conn:
        if not await is_manager(conn, user["id"], folder_id):
            raise not_found()
        if body.name is not None:
            new_name = body.name.strip()
            if not new_name:
                raise ApiError(422, "invalid_name", "Folder name is required")
            old = (await conn.execute(select(folders.c.name, folders.c.personal, folders.c.synced, folders.c.parent_id)
                               .where(folders.c.id == folder_id))).first()
            if old[1]:
                raise ApiError(422, "personal_root", "A personal root is named after its owner and isn't renamed")
            if old[2]:
                raise ApiError(422, "synced_folder", "This folder is synced — its structure belongs to the source, not to this API")
            if old[0] != new_name:
                await assert_free(conn, old[3], new_name, is_file=False, exclude=folder_id)
                await conn.execute(update(folders).where(folders.c.id == folder_id).values(name=new_name))
                await audit(conn, user, "folder renamed", f"{old[0]} → {new_name}")
        return await _one(conn, folder_id, user["id"])


@router.get("/folders/{folder_id}/managers", response_model=schemas.ManagerList)
async def folder_managers_list(folder_id: str, user: RowMapping = Depends(current_user)) -> dict:
    async with async_engine().connect() as conn:
        if not await is_manager(conn, user["id"], folder_id):
            raise not_found()
        return {"items": [manager_out(m) for m in (await _labelled(conn, [folder_id], user["id"]))[folder_id]]}


@router.post("/folders/{folder_id}/managers", status_code=201, response_model=schemas.Manager)
async def add_folder_manager(folder_id: str, body: schemas.ManagerBody,
                             user: RowMapping = Depends(current_user)) -> dict:
    """Shares the folder with a person. Done by a manager of the folder.

    An admin may also assign themselves to a folder that has no manager left; that act is
    audited."""
    from ..access.scope import has_active_manager

    async with async_engine().begin() as conn:
        target = await person_by_username(conn, body.username)
        if not await is_manager(conn, user["id"], folder_id):
            claiming = (
                user["role"] == "admin" and target["id"] == user["id"]
                and (await conn.execute(select(folders.c.id).where(folders.c.id == folder_id))).first() is not None
                and not await has_active_manager(conn, folder_id)
            )
            if not claiming:
                raise not_found()
            await audit(conn, user, "manager self-assigned", f"orphan folder {folder_id}")
        await grant_folder_manager(conn, folder_id, target, user)
        managers = (await _labelled(conn, [folder_id], user["id"]))[folder_id]
        return manager_out(next(m for m in managers if m["principal"] == target["username"]))


@router.delete("/folders/{folder_id}/managers/{username}", status_code=204)
async def remove_folder_manager(folder_id: str, username: str, user: RowMapping = Depends(current_user)) -> None:
    """Stops sharing the folder with a person.

    Only a person set directly on this folder can be removed. One who inherits from a folder
    above is removed on that folder."""
    async with async_engine().begin() as conn:
        if not await is_manager(conn, user["id"], folder_id):
            raise not_found()
        target = (await conn.execute(select(users).where(users.c.username == username))).mappings().first()
        if not target or not await revoke_folder_manager(conn, folder_id, target, user):
            raise ApiError(422, "not_direct", "Nothing to remove here — their access comes from a folder above")


@router.delete("/folders/{folder_id}", status_code=204)
async def delete_folder(folder_id: str, user: RowMapping = Depends(current_user)) -> None:
    """Moves the folder to the trash with everything inside, as deleting one document does.

    A restore brings it all back; after the retention period it is deleted for good. An agent
    key whose scope held the folder then shows the entry as deleted."""
    async with async_engine().begin() as conn:
        if not await is_manager(conn, user["id"], folder_id):
            raise not_found()
        await folder_ops.trash_folders(conn, user, [folder_id])


@router.get("/folders/{folder_id}/agent-keys", response_model=schemas.AgentKeyReaderList)
async def folder_agent_keys(folder_id: str, user: RowMapping = Depends(current_user)) -> dict:
    """Lists the agent keys that read this folder, directly or through a folder above.

    A key that holds only one document inside is listed under that document's /agent-keys."""
    from ..access.scope import ancestor_folder_ids

    async with async_engine().connect() as conn:
        if not await is_manager(conn, user["id"], folder_id):
            raise not_found()
        anc = sorted(await ancestor_folder_ids(conn, folder_id))  # a folder above covers this one
        # Only keys that hold a folder. Listing keys that hold a single file inside as well
        # would make the list at a root endless; those show in that file's details panel.
        return {"items": await agent_key_readers(conn, user["id"], anc)}
