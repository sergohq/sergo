"""Failed sign-ins are limited per IP and username, and a right password does not count."""

import pytest

from sergo.access import auth, bootstrap
from sergo.core import ratelimit

PASSWORD = "the-right-pw"


@pytest.fixture
async def admin(database):
    async with database.begin() as conn:
        await bootstrap.create_admin(conn, auth.hash_password(PASSWORD), change_required=False)


async def login(api, password: str, username: str = "admin"):
    return await api.post("/v1/auth/login", json={"username": username, "password": password})


async def test_failures_run_out_and_then_even_the_right_password_waits(api, admin):
    count = ratelimit.LOGIN.rate[0]
    for _ in range(count):
        assert (await login(api, "wrong")).status_code == 401
    r = await login(api, PASSWORD)
    # The answer must not tell whether the password was right
    assert (r.status_code, r.json()["code"]) == (429, "rate_limited")
    assert int(r.headers["Retry-After"]) > 0


async def test_a_right_password_gives_its_try_back(api, admin):
    count = ratelimit.LOGIN.rate[0]
    for _ in range(count - 1):
        await login(api, "wrong")
    assert (await login(api, PASSWORD)).status_code == 200
    # The success refunded its own try, so one failure is still left
    assert (await login(api, "wrong")).status_code == 401
    assert (await login(api, "wrong")).status_code == 429


async def test_another_username_is_counted_apart(api, admin):
    count = ratelimit.LOGIN.rate[0]
    for _ in range(count):
        await login(api, "wrong", username="someone")
    assert (await login(api, PASSWORD)).status_code == 200


async def test_username_is_matched_in_lowercase(api, admin):
    assert (await login(api, PASSWORD, username="  ADMIN ")).status_code == 200
