"""The first admin: the setup screen's window, and the server command that can stand in for it."""

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from sergo import users
from sergo.access import auth, bootstrap
from sergo.core import db
from sergo.core.db import audit_log, folders

PASSWORD = "first-admin-pw"


def open_window(minutes: float = 10) -> None:
    bootstrap._setup_until = datetime.now(timezone.utc) + timedelta(minutes=minutes)


async def setup_state(api) -> str | None:
    return (await api.get("/v1/settings")).json()["setup"]


async def admin_count(database) -> int:
    async with database.connect() as conn:
        return await conn.scalar(select(func.count()).select_from(db.users)
                                 .where(db.users.c.role == "admin"))


async def test_bootstrap_opens_the_window_only_without_an_admin(api, database):
    await bootstrap.bootstrap(db.search_runtime())
    assert await setup_state(api) == "open"
    assert await admin_count(database) == 0

    bootstrap._setup_until = None
    async with database.begin() as conn:
        await bootstrap.create_admin(conn, auth.hash_password(PASSWORD), change_required=False)
    await bootstrap.bootstrap(db.search_runtime())
    assert await setup_state(api) is None


async def test_setup_creates_the_admin_and_signs_it_in(api, database):
    open_window()
    r = await api.post("/v1/auth/setup", json={"password": PASSWORD})
    assert r.status_code == 200
    body = r.json()
    assert body["user"]["username"] == "admin"
    assert body["user"]["role"] == "admin"
    # The admin chose the password, so it is not asked to change it
    assert body["user"]["password_change_required"] is False

    me = await api.get("/v1/me", headers={"Authorization": f"Bearer {body['token']}"})
    assert me.json()["user"]["username"] == "admin"
    assert await setup_state(api) is None
    assert (await api.post("/v1/auth/setup", json={"password": PASSWORD})).status_code == 404

    async with database.connect() as conn:
        assert await conn.scalar(select(func.count()).select_from(folders)
                                 .where(folders.c.personal, folders.c.created_by == "admin")) == 1
        actions = (await conn.execute(select(audit_log.c.action))).scalars().all()
    assert actions == ["admin created at setup"]


async def test_setup_refuses_a_short_password(api, database):
    open_window()
    r = await api.post("/v1/auth/setup", json={"password": "short"})
    assert (r.status_code, r.json()["code"]) == (422, "weak_password")
    assert await setup_state(api) == "open"


async def test_setup_after_the_window(api, database):
    open_window(minutes=-1)
    assert await setup_state(api) == "expired"
    r = await api.post("/v1/auth/setup", json={"password": PASSWORD})
    assert (r.status_code, r.json()["code"]) == (403, "setup_expired")
    assert await admin_count(database) == 0


async def test_no_setup_without_a_window(api, database):
    assert await setup_state(api) is None
    assert (await api.post("/v1/auth/setup", json={"password": PASSWORD})).status_code == 404


async def test_two_setups_at_once_make_one_admin(api, database):
    open_window()
    a, b = await asyncio.gather(
        api.post("/v1/auth/setup", json={"password": PASSWORD}),
        api.post("/v1/auth/setup", json={"password": PASSWORD + "2"}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 404]
    assert await admin_count(database) == 1


async def test_server_command_creates_the_admin_and_closes_the_window(api, database):
    open_window()
    # The command runs in another process; here only the table tells that it made the admin
    assert await users._set_password("admin", PASSWORD, change_required=False) == "created"
    assert await setup_state(api) is None

    r = await api.post("/v1/auth/login", json={"username": "admin", "password": PASSWORD})
    assert r.status_code == 200
    assert r.json()["user"]["password_change_required"] is False


async def test_server_command_creates_no_one_else(database):
    assert await users._set_password("bob", PASSWORD, change_required=False) is None
    assert await admin_count(database) == 0


async def test_server_command_resets_an_existing_admin(api, database):
    async with database.begin() as conn:
        await bootstrap.create_admin(conn, auth.hash_password(PASSWORD), change_required=False)
    assert await users._set_password("admin", "made-up-pw", change_required=True) == "active"

    r = await api.post("/v1/auth/login", json={"username": "admin", "password": "made-up-pw"})
    assert r.json()["user"]["password_change_required"] is True
