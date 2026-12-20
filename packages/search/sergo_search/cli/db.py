"""The db commands create the test database and tables and register the default definitions."""

from typing import Annotated

import typer
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from sergo_search import indexes, tables
from sergo_search.cli.common import coro, runtime
from sergo_search.errors import AlreadyExists
from sergo_search.pgsql import pgvector_problem

app = typer.Typer(no_args_is_help=True, help="Manages the test database.")

# The default definitions. Both keep the backend defaults (English lexical), so they have no
# embedder. A rebuild then embeds nothing and runs without an embedding server
DEFAULT_INDEXES = (("pg_default", "postgres"), ("os_default", "opensearch"))


async def _create_database(url: URL) -> bool:
    """Creates the database named in the DSN if it is missing. Returns True if it created one.

    Connects to the `postgres` database on the same server. CREATE DATABASE cannot run inside a
    transaction, so the connection uses AUTOCOMMIT. The name is checked against the identifier
    rule and then quoted: the default database name `default` is an SQL reserved word and is a
    syntax error without quotes.
    """
    tables.check_identifier(url.database, "database")
    admin = create_async_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
            )
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{url.database}"'))
            return not exists
    finally:
        await admin.dispose()


@app.command("init")
@coro
async def init(
    ctx: typer.Context,
    create: Annotated[
        bool, typer.Option(help="Create the database first if it does not exist")
    ] = False,
    seed: Annotated[
        bool, typer.Option(help="Register the default definitions pg_default and os_default")
    ] = True,
) -> None:
    """Creates the tables and registers the default definitions. Safe to call repeatedly.

    To start over, drop the database and call this again.
    """
    url = ctx.obj.url
    if create and await _create_database(url):
        typer.echo(f"created database {url.database}")
    async with runtime(ctx) as rt, rt.db.begin() as conn:
        await conn.run_sync(tables.metadata.create_all)
        problem = await pgvector_problem(conn)
        seeded = []
        if seed:
            for index_name, backend in DEFAULT_INDEXES:
                try:
                    await indexes.create(conn, index_name, backend)
                    seeded.append(index_name)
                except AlreadyExists:
                    pass
    typer.echo(f"tables ready: {', '.join(tables.metadata.tables)}")
    if problem:
        typer.echo(
            f"{problem} — dense vectors are kept as real[] and only opensearch searches them"
        )
    if seeded:
        typer.echo(f"created index definitions: {', '.join(seeded)}")
