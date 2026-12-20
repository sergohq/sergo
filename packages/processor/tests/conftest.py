"""registry and queue rely on SKIP LOCKED, jsonb and partial indexes, so the tests need a real
Postgres.

Everything is skipped without SERGO_TEST_DATABASE_URL. Tables are created and dropped for each
test. `documents` belongs to the API, so it is created in a minimal form with only the columns this
package reads.
"""

import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from sergo_processor.tables import metadata
from sergo_search.tables import metadata as search_metadata

URL = os.environ.get("SERGO_TEST_DATABASE_URL")

_API_TABLES = (
    """
    CREATE TABLE documents (
      id text PRIMARY KEY, name text NOT NULL, content_type text,
      original_path text NOT NULL DEFAULT 'originals/none',
      folder_id text, deleted_at timestamptz)
    """,
)


@pytest.fixture
async def db():
    if not URL:
        pytest.skip("SERGO_TEST_DATABASE_URL is not set")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS documents CASCADE"))
        await conn.run_sync(metadata.drop_all)
        await conn.run_sync(search_metadata.drop_all)
        await conn.run_sync(metadata.create_all)
        # chunks, unsynced_chunks and their trigger: where chunks are written
        await conn.run_sync(search_metadata.create_all)
        for ddl in _API_TABLES:
            await conn.execute(text(ddl))
    try:
        yield engine
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DROP TABLE IF EXISTS documents CASCADE"))
            await conn.run_sync(metadata.drop_all)
            await conn.run_sync(search_metadata.drop_all)
        await engine.dispose()
