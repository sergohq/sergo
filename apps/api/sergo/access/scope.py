"""Visibility: a person sees only the folders they are an effective manager of.

Only direct grants are stored. Effective managers are computed here: the managers of folder f
come from f itself plus those of its parent, recursively up to the root. Inheritance is never
cut off. Expanding the folder tree is far cheaper than any work that grows with the number of
documents.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


def _chain(start: str = "") -> str:
    """The folders above: for each starting folder, one row per folder on the way up to its root.

    `anc_id` is the folder itself first (depth 0), then its parent, and so on. Managers are
    inherited along this chain, and a folder is in Trash when any folder on it is. `start` is
    the WHERE that picks the starting folders; left empty, every folder starts a chain.
    """
    return f"""
WITH RECURSIVE chain (folder_id, anc_id, parent_id, depth) AS (
    SELECT f.id, f.id, f.parent_id, 0 FROM folders f {start}
    UNION ALL
    SELECT c.folder_id, p.id, p.parent_id, c.depth + 1
    FROM chain c JOIN folders p ON p.id = c.parent_id
)
"""


def _down(start: str) -> str:
    """The folders below: the starting folders (the WHERE in `start`) and every folder under them."""
    return f"""
WITH RECURSIVE down (id) AS (
    SELECT f.id FROM folders f {start}
    UNION ALL
    SELECT c.id FROM folders c JOIN down ON c.parent_id = down.id
)
"""


_CHAIN = _chain()  # of every folder
_CHAIN_OF = _chain("WHERE f.id = ANY(:fids)")  # of the given folders only


async def trashed_folder_ids(conn: AsyncConnection) -> set[str]:
    """Returns the folders in Trash and everything under them.

    `deleted_at` is set only on the top folder that was trashed, so the tree is expanded downward.
    """
    rows = await conn.execute(text(
        _down("WHERE f.deleted_at IS NOT NULL") + "SELECT DISTINCT id FROM down"))
    return {r[0] for r in rows}


async def in_trash(conn: AsyncConnection, folder_id: str) -> bool:
    """Returns whether the folder, or any folder above it, is in Trash."""
    row = await conn.execute(
        text(_CHAIN_OF + "SELECT 1 FROM chain c JOIN folders a ON a.id = c.anc_id "
                         "WHERE a.deleted_at IS NOT NULL LIMIT 1"), {"fids": [folder_id]})
    return row.first() is not None


async def visible_folder_ids(
    conn: AsyncConnection, user_id: str, include_trashed: bool = False,
) -> set[str]:
    """Returns the folders the person is an effective manager of.

    include_trashed is only for the Trash list and for restoring. Everything else treats folders
    in Trash as absent.
    """
    rows = await conn.execute(
        text(
            _CHAIN
            + """
            SELECT DISTINCT c.folder_id
            FROM chain c
            JOIN folder_managers m ON m.folder_id = c.anc_id
            WHERE m.kind = 'user' AND m.principal_id = :uid
            """
        ),
        {"uid": user_id},
    )
    vis = {r[0] for r in rows}
    return vis if include_trashed else vis - await trashed_folder_ids(conn)


async def is_manager(
    conn: AsyncConnection, user_id: str, folder_id: str, include_trashed: bool = False,
) -> bool:
    if not include_trashed and await in_trash(conn, folder_id):
        return False
    row = (await conn.execute(
        text(
            _CHAIN_OF
            + """
            SELECT 1
            FROM chain c
            JOIN folder_managers m ON m.folder_id = c.anc_id
            WHERE m.kind = 'user' AND m.principal_id = :uid
            LIMIT 1
            """
        ),
        {"uid": user_id, "fids": [folder_id]},
    )).first()
    return row is not None


async def effective_managers(conn: AsyncConnection, folder_ids: list[str]) -> dict[str, list[dict]]:
    """Returns the effective managers of each folder, with where each one comes from.

    The console's "inherited from this folder" label is built from it. `principal` is the
    username: display names repeat but usernames are unique, and a manager list has to tell
    people apart.
    """
    if not folder_ids:
        return {}
    rows = (await conn.execute(
        text(
            _CHAIN_OF
            + """
            SELECT c.folder_id, u.id AS uid, u.username AS principal, u.name, m.kind, c.anc_id,
                   af.name AS anc_name
            FROM chain c
            JOIN folder_managers m ON m.folder_id = c.anc_id
            JOIN users u ON u.id = m.principal_id
            JOIN folders af ON af.id = c.anc_id
            ORDER BY c.folder_id, (c.anc_id = c.folder_id) DESC, u.username, c.depth
            """
        ),
        {"fids": list(folder_ids)},
    )).mappings()
    owners = await root_owners(conn, folder_ids)
    out: dict[str, list[dict]] = {fid: [] for fid in folder_ids}
    for r in rows:
        # A person who is a manager of several folders on the chain gets one row. The rows are
        # ordered with the direct grant first, then the nearest folder above.
        if any(m["principal"] == r["principal"] for m in out[r["folder_id"]]):
            continue
        inherited = r["anc_id"] != r["folder_id"]
        out[r["folder_id"]].append(
            {
                "principal": r["principal"], "name": r["name"], "kind": "user",
                "via_folder_id": r["anc_id"] if inherited else None,
                "via_folder_name": r["anc_name"] if inherited else None,
                "owner": r["uid"] == owners.get(r["folder_id"]),
            }
        )
    # The owner goes first. The rest keep their order, direct then inherited (the sort is stable).
    return {fid: sorted(ms, key=lambda m: not m["owner"]) for fid, ms in out.items()}


async def root_owners(conn: AsyncConnection, folder_ids: list[str]) -> dict[str, str]:
    """Returns the owner of the personal root each folder is in, walking up to the top.

    Every folder starts under someone's root, so there is always exactly one owner. The owner is
    listed first among the managers and cannot be removed anywhere.
    """
    if not folder_ids:
        return {}
    rows = await conn.execute(text(
        _CHAIN_OF
        + """
        SELECT c.folder_id, r.created_by FROM chain c JOIN folders r ON r.id = c.anc_id
        WHERE c.parent_id IS NULL AND r.personal
        """
    ), {"fids": list(folder_ids)})
    return {r[0]: r[1] for r in rows}


async def folder_path(conn: AsyncConnection, folder_id: str) -> str:
    """Returns the canonical path, with the stored names as they are. The audit log uses it."""
    return await folder_path_for(conn, folder_id, None)


async def owner_labels(conn: AsyncConnection) -> dict[str, str]:
    """Returns the label that stands for each person in a path.

    It is the display name, with a short id added when two or more people share the name. A
    username can be an email address, so it never goes into a path (paths reach outside models
    over MCP). Right after sign-up the display name is the username; if that is an email address,
    only the part before @ is used and the id is always added, to tell apart the same local part
    on different domains. The id is the shortest prefix (at least 4 characters) that
    distinguishes the people with the same name, the way git shortens hashes.
    """
    rows = (await conn.execute(text("SELECT id, username, name FROM users"))).mappings().all()
    base: dict[str, tuple[str, bool]] = {}
    for r in rows:
        name = (r["name"] or r["username"]).strip()
        if name == r["username"] and "@" in name:
            base[r["id"]] = (name.split("@", 1)[0], True)
        else:
            base[r["id"]] = (name, False)
    groups: dict[str, list[str]] = {}
    for uid, (b, _) in base.items():
        groups.setdefault(b.casefold(), []).append(uid)
    out: dict[str, str] = {}
    for uid, (b, always) in base.items():
        same = groups[b.casefold()]
        if len(same) == 1 and not always:
            out[uid] = b
            continue
        n = min(4, len(uid))
        while n < len(uid) and any(o != uid and o[:n] == uid[:n] for o in same):
            n += 1
        out[uid] = f"{b} ({uid[:n]})"
    return out


async def key_folder_path(conn: AsyncConnection, folder_id: str) -> str:
    """Returns the path given to a key (an agent).

    A key has no viewer, so there is no "My documents": the root is always the owner's
    "<name>'s documents". That keeps the key owner's folders and folders shared by someone else
    apart even when they have the same name.
    """
    return await folder_path_for(conn, folder_id, "")


async def folder_path_for(conn: AsyncConnection, folder_id: str, viewer_id: str | None) -> str:
    """Returns the path for display, where a personal root is not a bare person name.

    The stored name of a root folder is its owner's name, so "Ava Bennett/Contracts" would not
    say whether the first part is a person or a folder. The viewer's own root becomes
    "My documents", as in the console tree, and someone else's root "<name>'s documents"
    (owner_labels adds a short id for people with the same name). viewer_id None gives the
    canonical path, and "" gives the path with no viewer (for a key).
    """
    rows = (await conn.execute(
        text(
            _CHAIN_OF
            + """
            SELECT a.name, a.personal, a.created_by
            FROM chain c JOIN folders a ON a.id = c.anc_id ORDER BY c.depth DESC
            """
        ),
        {"fids": [folder_id]},
    )).mappings().all()
    if not rows:
        return "(deleted)"
    names = [r["name"] for r in rows]
    root = rows[0]
    if viewer_id is not None and root["personal"]:
        if viewer_id and root["created_by"] == viewer_id:
            names[0] = "My documents"
        else:
            label = (await owner_labels(conn)).get(root["created_by"], root["name"])
            names[0] = f"{label}'s documents"
    return "/".join(names)


async def descendant_folder_ids(conn: AsyncConnection, roots: list[str]) -> set[str]:
    """Returns the given folders and every folder under them.

    A folder in a scope includes its subfolders: containment does not depend on who manages what.
    """
    if not roots:
        return set()
    rows = await conn.execute(
        text(_down("WHERE f.id = ANY(:roots)") + "SELECT DISTINCT id FROM down"), {"roots": list(roots)})
    return {r[0] for r in rows}


async def ancestor_folder_ids(conn: AsyncConnection, folder_id: str) -> set[str]:
    """Returns the folder and its ancestors. Used to find which scope folders cover a folder."""
    rows = await conn.execute(text(_CHAIN_OF + "SELECT anc_id FROM chain"), {"fids": [folder_id]})
    return {r[0] for r in rows}


async def has_active_manager(conn: AsyncConnection, folder_id: str) -> bool:
    """Returns whether at least one effective manager is an active user.

    A folder without one is an orphan.
    """
    row = (await conn.execute(
        text(
            _CHAIN_OF
            + """
            SELECT 1
            FROM chain c
            JOIN folder_managers m ON m.folder_id = c.anc_id
            JOIN users u ON u.id = m.principal_id AND u.status = 'active'
            WHERE m.kind = 'user'
            LIMIT 1
            """
        ),
        {"fids": [folder_id]},
    )).first()
    return row is not None


async def personal_root_id(conn: AsyncConnection, user_id: str) -> str | None:
    row = (await conn.execute(
        text("SELECT id FROM folders WHERE personal AND created_by = :uid LIMIT 1"),
        {"uid": user_id},
    )).first()
    return row[0] if row else None


# ── Sharing single files ────────────────────────────────────

async def shared_document_ids(conn: AsyncConnection, user_id: str) -> set[str]:
    """Returns the documents shared directly with the person (document_managers).

    Such a document is visible on its own, not through its folder.
    """
    rows = await conn.execute(text(
        """
        SELECT dm.document_id FROM document_managers dm
        JOIN documents d ON d.id = dm.document_id
        WHERE dm.kind = 'user' AND dm.principal_id = :uid AND d.deleted_at IS NULL
        """
    ), {"uid": user_id})
    return {r[0] for r in rows}


async def direct_document_managers(conn: AsyncConnection, doc_ids: list[str]) -> dict[str, list[dict]]:
    """Returns the managers added to each document itself.

    Rows have the same shape as in effective_managers. Managers who come from the folder are in
    effective_managers.
    """
    out: dict[str, list[dict]] = {d: [] for d in doc_ids}
    if not doc_ids:
        return out
    rows = await conn.execute(text(
        """
        SELECT dm.document_id, u.username AS principal, u.name FROM document_managers dm
        JOIN users u ON u.id = dm.principal_id
        WHERE dm.kind = 'user' AND dm.document_id = ANY(:ids) ORDER BY dm.added_at, u.username
        """
    ), {"ids": list(doc_ids)})
    for r in rows.mappings():
        out[r["document_id"]].append(
            {"principal": r["principal"], "name": r["name"], "kind": "user",
             "via_folder_id": None, "via_folder_name": None, "owner": False})
    return out


async def is_document_manager(conn: AsyncConnection, user_id: str, doc_row) -> bool:
    """Returns whether the person can change the document.

    They can when they manage its folder, or when the document was shared with them directly.
    """
    if await is_manager(conn, user_id, doc_row["folder_id"]):
        return True
    row = await conn.execute(text(
        "SELECT 1 FROM document_managers WHERE document_id = :d AND kind = 'user' AND principal_id = :u"
    ), {"d": doc_row["id"], "u": user_id})
    return row.first() is not None


async def label_sources(conn: AsyncConnection, managers: list[dict], viewer_id: str) -> list[dict]:
    """Rewrites the folder name of each manager's source for the viewer.

    The stored name of a personal root is its owner's name, so "Inherited from Ava Bennett" read
    as if the access came from a person. The name follows the path labels instead: the viewer's
    root is "My documents" and anyone else's is "<name>'s documents".
    """
    ids = {m["via_folder_id"] for m in managers if m.get("via_folder_id")}
    if not ids:
        return managers
    rows = (await conn.execute(text(
        "SELECT id, name, personal, created_by FROM folders WHERE id = ANY(:ids)"), {"ids": list(ids)}
    )).mappings().all()
    labels = await owner_labels(conn)
    names = {
        r["id"]: ("My documents" if r["created_by"] == viewer_id
                  else f"{labels.get(r['created_by'], r['name'])}'s documents")
        for r in rows if r["personal"]
    }
    return [{**m, "via_folder_name": names.get(m.get("via_folder_id"), m.get("via_folder_name"))}
            for m in managers]
