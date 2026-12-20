"""No two things with the same name in the same place, so that a path points to one thing.

This holds among the documents of one folder, and among the folders under one parent. Case is
ignored, and things in the trash do not count. The partial unique indexes in the DB are the last
line of defense.

A name a person typed (new folder, rename) is refused when it is taken. A name nobody typed
(upload, move, restore) gets the first free number, as in "name (1).pdf", so that dropping many
files at once is not blocked.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from ..core.errors import ApiError


def numbered(name: str, n: int, *, is_file: bool) -> str:
    """Turns "report.pdf" into "report (1).pdf". A folder name stays whole even with a dot in it."""
    if is_file and "." in name.strip(".")[1:]:
        stem, ext = name.rsplit(".", 1)
        return f"{stem} ({n}).{ext}"
    return f"{name} ({n})"


# First key of the advisory lock that serializes picking a name within one folder. A fixed
# number, so it does not clash with other uses of advisory locks
_NAME_LOCK = 7301


async def _taken(conn: AsyncConnection, *, folder: str, is_file: bool, exclude: str | None) -> set[str]:
    # Two people uploading the same name to one folder at the same time would both see it as
    # free, and the second insert would hit the unique index and answer 500. The folder stays
    # locked from picking the name to the end of the transaction (the insert), so the later
    # caller sees the name the earlier one inserted
    await conn.execute(text("SELECT pg_advisory_xact_lock(:k, hashtext(:p))"), {"k": _NAME_LOCK, "p": folder})
    if is_file:
        sql = "SELECT lower(name) FROM documents WHERE folder_id = :p AND deleted_at IS NULL AND id <> :x"
    else:
        sql = "SELECT lower(name) FROM folders WHERE parent_id = :p AND deleted_at IS NULL AND id <> :x"
    return {r[0] for r in await conn.execute(text(sql), {"p": folder, "x": exclude or ""})}


async def free_name(conn: AsyncConnection, folder: str, name: str, *, is_file: bool,
                    exclude: str | None = None) -> str:
    """Returns a free name in `folder`: `name` itself if free, else the first free of (1), (2)…"""
    taken = await _taken(conn, folder=folder, is_file=is_file, exclude=exclude)
    if name.lower() not in taken:
        return name
    n = 1
    while numbered(name, n, is_file=is_file).lower() in taken:
        n += 1
    return numbered(name, n, is_file=is_file)


async def assert_free(conn: AsyncConnection, folder: str, name: str, *, is_file: bool,
                      exclude: str | None = None) -> None:
    """Raises 422 when a name a person typed is taken, so they can change it."""
    if name.lower() in await _taken(conn, folder=folder, is_file=is_file, exclude=exclude):
        raise ApiError(409, "name_taken", f"There's already something called “{name}” here")
