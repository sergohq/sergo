"""The sign-up credit is given once, where an account becomes active, and only when it is set."""

import pytest
from sqlalchemy import select

from sergo.access import auth, bootstrap
from sergo.core import settings
from sergo.core.db import credit_accounts, credit_entries, users
from sergo.processing.credits import MICRO

ADMIN_PASSWORD = "the-admin-pw"


async def configure(database, **values):
    async with database.begin() as conn:
        await settings.save(conn, {"require_name": False, **values})


async def sign_up(api, username: str):
    r = await api.post("/v1/auth/signup", json={"username": username, "password": "a-long-password"})
    assert r.status_code in (200, 201), r.text
    return r.json()


async def ledger(database, username: str):
    async with database.connect() as conn:
        uid = (await conn.execute(select(users.c.id).where(users.c.username == username))).scalar_one()
        balance = (await conn.execute(select(credit_accounts.c.balance)
                                      .where(credit_accounts.c.user_id == uid))).scalar()
        entries = (await conn.execute(select(credit_entries.c.kind, credit_entries.c.delta_balance,
                                             credit_entries.c.actor_id, credit_entries.c.note)
                                      .where(credit_entries.c.user_id == uid))).all()
    return uid, balance, [tuple(e) for e in entries]


async def test_open_sign_up_gets_the_credit_once(api, database):
    await configure(database, signup="open", signup_credit=0.5)
    assert (await sign_up(api, "ava"))["status"] == "active"
    _, balance, entries = await ledger(database, "ava")
    assert balance == MICRO // 2
    assert entries == [("grant", MICRO // 2, None, "Sign-up credit")]


async def test_no_credit_by_default(api, database):
    await configure(database, signup="open")
    await sign_up(api, "noah")
    _, balance, entries = await ledger(database, "noah")
    assert (balance or 0, entries) == (0, [])


async def test_approval_gives_it_when_the_admin_approves(api, database):
    await configure(database, signup="approval", signup_credit=0.5)
    async with database.begin() as conn:
        await bootstrap.create_admin(conn, auth.hash_password(ADMIN_PASSWORD), change_required=False)
    assert (await sign_up(api, "mia"))["status"] == "pending"
    uid, balance, entries = await ledger(database, "mia")
    assert (balance or 0, entries) == (0, [])

    login = await api.post("/v1/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD})
    headers = {"Authorization": f"Bearer {login.json()['token']}"}
    assert (await api.post(f"/v1/admin/users/{uid}/approve", headers=headers)).status_code == 200
    _, balance, entries = await ledger(database, "mia")
    assert balance == MICRO // 2 and len(entries) == 1


@pytest.mark.parametrize("value", [-1, 1001, True, "0.5"])
def test_the_amount_is_a_number_in_range(value):
    assert settings.check("signup_credit", value)


def test_a_whole_number_is_a_fine_amount():
    assert settings.check("signup_credit", 2) is None
    assert settings.check("signup_credit", 0.25) is None
