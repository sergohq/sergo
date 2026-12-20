"""Shared by the api tests.

Pure functions need nothing. The `api` fixture calls the app in this process, against a Postgres
it may wipe: SERGO_TEST_DATABASE_URL, the same variable as the processor tests. Without it those
tests are skipped. The schema is made once per run by the migrations, the same path as api
startup, every table is emptied before each test, and the schema is left empty at the end so the
processor tests can use the same database.

config reads the environment when it is imported, so the variables are set here, before anything
from sergo is imported. The lifespan does not run: its timers (housekeeping, index sync,
settling) would race the tests, and nothing here needs them.
"""

import os
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import pytest

URL = os.environ.get("SERGO_TEST_DATABASE_URL")
if URL:
    os.environ["SERGO_DATABASE_URL"] = URL
os.environ.setdefault("SERGO_SECRET_KEY_FILE", str(Path(tempfile.mkdtemp()) / "master.key"))
# Without mail, as an install that has none: no test sends anything by accident
os.environ["SERGO_SMTP_HOST"] = ""

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import create_async_engine

from sergo import serve
from sergo.access import bootstrap
from sergo.app import app
from sergo.core import db, ratelimit
from sergo.core.tables import metadata as api_metadata
from sergo_processor.tables import metadata as processor_metadata
from sergo_search.tables import metadata as search_metadata

TABLES = sorted({t.name for m in (api_metadata, processor_metadata, search_metadata)
                 for t in m.sorted_tables})


def _empty_schema() -> None:
    engine = create_engine(URL)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()


@pytest.fixture(scope="session")
def migrated():
    if not URL:
        pytest.skip("SERGO_TEST_DATABASE_URL is not set")
    # Every table is dropped: refuse a database whose name does not say it is for tests
    name = urlparse(URL).path.lstrip("/")
    if "test" not in name:
        pytest.exit(f"SERGO_TEST_DATABASE_URL points at {name!r} — use a database named *test*")
    _empty_schema()
    from alembic import command
    command.upgrade(serve.alembic_config(), "head")
    yield
    _empty_schema()


@pytest.fixture
async def database(migrated):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
    # State kept in this process's memory, as in the running api
    for limiter in vars(ratelimit).values():
        if isinstance(limiter, ratelimit.Limiter):
            limiter.reset()
    bootstrap._setup_until = None
    try:
        yield engine
    finally:
        await engine.dispose()
        # The app's engine is bound to this test's event loop
        await db.dispose()


@pytest.fixture
async def api(database):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
