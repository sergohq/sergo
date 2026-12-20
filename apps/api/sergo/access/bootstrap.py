"""Bootstrap: the first admin, the personal roots and the default index.

The first admin (username admin) is not made here. Its password is chosen by a person: on the
console's setup screen, open for a short while after the api starts with no admin, or with
`python -m sergo.users set-password admin` on the server. A password in an env file would stay
there in plain text.
"""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search import Runtime, indexes
from sergo_search.pgsql import pgvector_problem

from ..core.db import folder_managers, folders, users
from ..core.ids import insert_new

log = logging.getLogger(__name__)

# How long the setup screen stays open after the api starts with no admin. Whoever opens the
# console first becomes the admin, so the time is short: compose publishes the console on
# 127.0.0.1 only, and a server put behind a proxy before the admin exists is exposed for this
# long at most. Restarting the api opens it again
SETUP_MINUTES = 15
# Kept in this process's memory, like the rate limits: the api is one process. The admin can
# also be made by the set-password command in another process, so setup_state looks at the
# table too
_setup_until: datetime | None = None

ADMIN = {"id": "admin", "username": "admin", "name": "Site Admin", "title": "Bootstrap admin",
         "role": "admin"}


async def has_admin(conn: AsyncConnection) -> bool:
    found = await conn.execute(select(users.c.id).where(users.c.role == "admin").limit(1))
    return found.first() is not None


async def setup_state(conn: AsyncConnection) -> str | None:
    """"open" while the setup screen can create the admin, "expired" when its time ran out with no
    admin yet, None when there is nothing to set up."""
    global _setup_until
    if _setup_until is None:
        return None
    if await has_admin(conn):
        _setup_until = None
        return None
    return "open" if datetime.now(timezone.utc) < _setup_until else "expired"


def setup_done() -> None:
    global _setup_until
    _setup_until = None
    log.warning("created the first admin from the setup screen")


async def ensure_personal_root(conn: AsyncConnection, user_id: str, name: str) -> None:
    """Creates the user's personal root folder if missing: named after the user, managed by them."""
    exists = (await conn.execute(
        select(folders.c.id).where(folders.c.personal, folders.c.created_by == user_id).limit(1)
    )).first()
    if exists:
        return
    fid = await insert_new(conn, folders, {"name": name, "personal": True, "created_by": user_id})
    await conn.execute(
        insert(folder_managers).values(folder_id=fid, kind="user", principal_id=user_id, added_by=user_id)
    )


async def create_admin(conn: AsyncConnection, password_hash: str, change_required: bool) -> bool:
    """Creates the first admin with a personal root. False when an admin already exists.

    Two setups sent at once both pass the first check; the unique id makes the second insert a
    no-op, so only one wins.
    """
    if await has_admin(conn):
        return False
    made = await conn.scalar(
        pg_insert(users)
        .values(**ADMIN, password_hash=password_hash, password_change_required=change_required)
        .on_conflict_do_nothing()
        .returning(users.c.id)
    )
    if made is None:
        return False
    await ensure_personal_root(conn, ADMIN["id"], ADMIN["name"])
    return True


async def bootstrap(rt: Runtime) -> None:
    global _setup_until
    engine = rt.db
    # The pgvector extension is tried here, not in a migration, so the api also starts on a
    # Postgres without it (plain or managed). Without it only meaning search on Postgres is off
    async with engine.begin() as conn:
        if problem := await pgvector_problem(conn):
            log.warning("%s — meaning search on Postgres is off; opensearch can still do it", problem)
    async with engine.begin() as conn:
        if not await has_admin(conn):
            _setup_until = datetime.now(timezone.utc) + timedelta(minutes=SETUP_MINUTES)
            log.warning("no admin yet — open the console and create the admin account within %d "
                        "minutes (until %s UTC), or run: docker compose exec api python -m "
                        "sergo.users set-password admin", SETUP_MINUTES, f"{_setup_until:%H:%M}")

        # Users waiting for approval are skipped: their personal root is created on approval.
        # A pending user must own nothing, so that rejecting them is just deleting the row
        for row in (await conn.execute(select(users.c.id, users.c.name).where(users.c.status == "active"))).all():
            await ensure_personal_root(conn, row[0], row[1])

        # The default index definition, created only when there is none. It is on the postgres
        # backend and lexical only, so search works without an embedder. An admin adds dense under
        # Models and Search index. The query settings are the sergo_search defaults: lexical alone,
        # scored with BM25, which beat the earlier ts_rank + idf on every set we measured
        if not await indexes.load_all(conn):
            await indexes.create(conn, "default", "postgres")

    # On the first start no index is built yet. Building is quick because there is nothing to
    # index. Later rebuilds are started by whoever changes the settings, with
    # POST /admin/indexes/{id}/rebuild
    async with engine.connect() as conn:
        pending = [d.id for d in await indexes.load_all(conn) if d.status == "unbuilt"]
    for name in pending:
        await indexes.rebuild(rt, name)
