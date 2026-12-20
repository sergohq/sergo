"""Sharing: adding and removing the managers of a folder or a document, and what follows.

When a person loses access, the agent keys they manage lose what none of the key's managers can
see any more (`prune_key_reads`). The routes for one folder, one document and a batch all share
through here, so the rules and the audit entries are the same whichever way it was done.
"""

from sqlalchemy import RowMapping, delete, insert, select, text

from ..access.enforcement import audit
from ..access.scope import has_active_manager, is_manager, root_owners, visible_folder_ids
from ..core.db import agent_key_scope, document_managers, folder_managers, folders
from ..core.errors import ApiError


async def grant_folder_manager(conn, folder_id: str, target: RowMapping, actor: RowMapping) -> bool:
    """Adds one manager to a folder; a no-op if already there. Only an actual grant is audited.

    The folder managers route and batch share do the same thing, so it lives in one place.
    """
    exists = (await conn.execute(
        select(folder_managers).where(
            folder_managers.c.folder_id == folder_id,
            folder_managers.c.kind == "user",
            folder_managers.c.principal_id == target["id"],
        )
    )).first()
    if exists:
        return False
    await conn.execute(
        insert(folder_managers).values(
            folder_id=folder_id, kind="user", principal_id=target["id"], added_by=actor["id"]
        )
    )
    await audit(conn, actor, "manager added", f"folder {folder_id} ← {target['name']}")
    return True


async def grant_document_manager(conn, doc: RowMapping, target: RowMapping, actor: RowMapping) -> bool:
    """Shares one document. A no-op if the person already manages its folder: nothing to add."""
    if await is_manager(conn, target["id"], doc["folder_id"]):
        return False
    exists = (await conn.execute(select(document_managers).where(
        document_managers.c.document_id == doc["id"], document_managers.c.kind == "user",
        document_managers.c.principal_id == target["id"],
    ))).first()
    if exists:
        return False
    await conn.execute(insert(document_managers).values(
        document_id=doc["id"], kind="user", principal_id=target["id"], added_by=actor["id"]))
    await audit(conn, actor, "manager added", f"document {doc['name']} ← {target['name']}")
    return True


async def _refuse_owner(conn, folder_id: str, target: RowMapping) -> None:
    """Refuses to remove the owner anywhere in their own space.

    Removed at the root, they would lose their own documents. Removed further down, the owner
    at the top of the manager list would disappear and it would be unclear whose folder it is.
    """
    if (await root_owners(conn, [folder_id])).get(folder_id) == target["id"]:
        raise ApiError(422, "cannot_remove_owner", "They own this — the owner can't be removed")


async def revoke_document_manager(conn, doc: RowMapping, target: RowMapping, actor: RowMapping) -> bool:
    await _refuse_owner(conn, doc["folder_id"], target)
    gone = (await conn.execute(delete(document_managers).where(
        document_managers.c.document_id == doc["id"], document_managers.c.kind == "user",
        document_managers.c.principal_id == target["id"],
    ))).rowcount
    if gone:
        await audit(conn, actor, "manager removed", f"document {doc['name']} → {target['name']}")
        await prune_key_reads(conn, [target["id"]], actor)
    return bool(gone)


async def revoke_folder_manager(conn, folder_id: str, target: RowMapping, actor: RowMapping) -> bool:
    """Removes one manager from a folder.

    Only a direct grant can be removed (an inherited one is removed on the folder it comes
    from). The owner cannot be removed (`_refuse_owner`). Refused when no manager would be
    left: a folder nobody can see would have to be found and reassigned by an admin by hand.
    """
    f = (await conn.execute(select(folders).where(folders.c.id == folder_id))).mappings().first()
    if not f:
        return False
    await _refuse_owner(conn, folder_id, target)
    gone = (await conn.execute(delete(folder_managers).where(
        folder_managers.c.folder_id == folder_id, folder_managers.c.kind == "user",
        folder_managers.c.principal_id == target["id"],
    ))).rowcount
    if not gone:
        return False
    if not await has_active_manager(conn, folder_id):
        raise ApiError(422, "last_manager", "That's the last manager — someone has to keep managing this folder")
    await audit(conn, actor, "manager removed", f"folder {f['name']} → {target['name']}")
    await prune_key_reads(conn, [target["id"]], actor)
    return True


async def prune_key_reads(conn, user_ids: list[str], actor: RowMapping) -> None:
    """Removes from the agent keys of people who lost access what no manager of the key can see.

    A key's scope is written down when the key is made and is not rechecked at search time, so
    without this a person's key would keep reading a folder or document after the share ended.
    Called wherever access is lost (removing a manager, moving). Items in the trash count as
    visible, so that a restore leaves the key reading them as before. Scope entries whose
    target was deleted are left alone. Deactivating a user is not a loss of access and does
    not pass through here: the key stays and the admin who deactivated them takes it over.
    """
    if not user_ids:
        return
    keys_hit = (await conn.execute(text(
        "SELECT DISTINCT m.agent_key_id, a.name FROM agent_key_managers m JOIN agent_keys a ON a.id = m.agent_key_id "
        "WHERE m.user_id = ANY(:u)"), {"u": list(user_ids)})).all()
    for agent_key_id, agent_key_name in keys_hit:
        keepers = [r[0] for r in await conn.execute(text(
            "SELECT user_id FROM agent_key_managers WHERE agent_key_id = :a"), {"a": agent_key_id})]
        seen: set[str] = set()
        for uid in keepers:
            seen |= await visible_folder_ids(conn, uid, include_trashed=True)
        lost = (await conn.execute(text(
            """
            SELECT s.kind, s.target_id, coalesce(f.name, d.name) AS name
            FROM agent_key_scope s
            LEFT JOIN folders f ON s.kind = 'folder' AND f.id = s.target_id
            LEFT JOIN documents d ON s.kind = 'document' AND d.id = s.target_id
            WHERE s.agent_key_id = :a AND (
                (s.kind = 'folder' AND f.id IS NOT NULL AND NOT f.id = ANY(:seen))
             OR (s.kind = 'document' AND d.id IS NOT NULL AND NOT d.folder_id = ANY(:seen)
                 AND NOT EXISTS (SELECT 1 FROM document_managers dm WHERE dm.document_id = d.id
                                 AND dm.kind = 'user' AND dm.principal_id = ANY(:keepers))))
            """), {"a": agent_key_id, "seen": list(seen), "keepers": keepers})).all()
        if not lost:
            continue
        for kind, target, _ in lost:
            await conn.execute(delete(agent_key_scope).where(
                agent_key_scope.c.agent_key_id == agent_key_id, agent_key_scope.c.kind == kind,
                agent_key_scope.c.target_id == target))
        await audit(conn, actor, "agent key reads removed",
                    f"{agent_key_name}: {', '.join(n for _, _, n in lost)} — its owner lost access")


async def agent_key_readers(
    conn, viewer_id: str, folder_ids: list[str], document: RowMapping | None = None
) -> list[dict]:
    """Lists the agent keys that read these folders, directly or through a folder above.

    With `document`, keys whose scope holds just that one document are included. These are the
    rows of "Which keys can read" in the folder and document details panel. Keys managed by
    someone else show up too (that person manages this folder), so each row says whether the
    viewer manages the key (`mine`) and who does. The console does not link other people's
    keys.
    """
    rows = (await conn.execute(text(
        """
        SELECT DISTINCT ON (a.id) a.id, a.name, s.kind AS via_kind,
               EXISTS (SELECT 1 FROM agent_key_managers m
                       WHERE m.agent_key_id = a.id AND m.user_id = :viewer) AS mine
        FROM agent_key_scope s
        JOIN agent_keys a ON a.id = s.agent_key_id
        WHERE (s.kind = 'folder' AND s.target_id = ANY(:anc))
           OR (s.kind = 'document' AND s.target_id = :did)
        ORDER BY a.id, s.kind DESC
        """), {"anc": folder_ids, "did": document["id"] if document else None,
               "viewer": viewer_id})).mappings().all()
    managers: dict[str, list[dict]] = {r["id"]: [] for r in rows}
    if rows:
        for m in (await conn.execute(text(
            "SELECT m.agent_key_id, u.username, u.name FROM agent_key_managers m JOIN users u ON u.id = m.user_id "
            "WHERE m.agent_key_id = ANY(:ids) ORDER BY u.username"), {"ids": list(managers)})).mappings():
            managers[m["agent_key_id"]].append({"username": m["username"], "name": m["name"]})
    return [{"id": r["id"], "name": r["name"], "managers": managers[r["id"]], "mine": r["mine"],
             "via": "folder" if r["via_kind"] == "folder" else "document"}
            for r in sorted(rows, key=lambda r: r["name"])]


def manager_out(m: dict, names_only: bool = False) -> dict:
    """Response shape of one manager row.

    Internally a manager is identified by `principal` (the username). `names_only` is for key
    callers: the username is left empty.
    """
    via = m.get("via_folder_id")
    return {"username": None if names_only else m["principal"], "name": m["name"],
            "inherited_from": {"id": via, "name": m.get("via_folder_name")} if via else None,
            "owner": bool(m.get("owner"))}
