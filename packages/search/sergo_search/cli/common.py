"""What the commands share: options, input files, opening a Runtime, running async commands.

Progress goes to logging (stderr) and final results to typer.echo or a table (stdout). An error
the user can fix (errors.SearchError, a missing or already existing file) ends with a one-line
message and exit code 1. Any other exception is a bug, so its traceback is left as is.
"""

import asyncio
import functools
import json
import os
from collections.abc import AsyncGenerator, Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import typer
from sqlalchemy.engine import URL

from sergo_search.errors import ConfigError, SearchError
from sergo_search.runtime import Runtime

# The postgres service of this repository's compose.yaml, reached through its published port.
# --db or SEARCH_DATABASE replaces the database name
DEFAULT_DSN = "postgresql+psycopg://sergo:sergo@127.0.0.1:5432/sergo"

Dsn = Annotated[
    str, typer.Option(envvar="SEARCH_DATABASE_URL", help="Connection DSN in SQLAlchemy async form")
]
# Takes only the database name, so a separate database per experiment does not need the whole
# DSN again
Database = Annotated[
    str | None,
    typer.Option(
        "--db",
        envvar="SEARCH_DATABASE",
        help="Database to use instead of the default. Replaces only the database part of --dsn",
    ),
]
IndexName = Annotated[
    str, typer.Argument(help="Index definition name. index list shows the names")
]
IndexNames = Annotated[
    list[str], typer.Argument(help="Index definition names. index list shows the names")
]
Overrides = Annotated[
    str | None,
    typer.Option(
        help="query_defaults for this run only (JSON). Give only the keys to change. "
        """Example: '{"rerank": {"reranker": null}}'""",
    ),
]


def parse_overrides(value: str | None) -> dict | None:
    """Parses the value of --overrides. Returns None when the option was not given."""
    if value is None:
        return None
    try:
        data = json.loads(value)
    except json.JSONDecodeError as e:
        raise ConfigError(f"--overrides: invalid JSON: {e}") from None
    if not isinstance(data, dict):
        raise ConfigError("--overrides: expected a JSON object")
    return data


def read_config(
    path: Path | None, *, allowed: Collection[str], required: Collection[str] = ()
) -> dict[str, Any]:
    """Reads the JSON object of a --config file and checks its top-level keys.

    Returns an empty dict when no file was given. An unknown key is rejected, so a typo is not
    silently ignored.
    """
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path}: invalid JSON: {e}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a JSON object")
    unknown = set(data) - set(allowed)
    if unknown:
        raise ConfigError(f"{path}: unknown keys {', '.join(sorted(unknown))}")
    missing = [key for key in required if key not in data]
    if missing:
        raise ConfigError(f"{path}: missing keys {', '.join(missing)}")
    return data


def api_key_from_env(variable: str | None) -> str | None:
    """Returns the API key held in an environment variable, or None when no variable is named.

    Raises ConfigError when the named variable is not set.
    """
    if not variable:
        return None
    key = os.environ.get(variable)
    if not key:
        raise ConfigError(f"environment variable {variable} is not set")
    return key


@dataclass(frozen=True)
class CliContext:
    """What the root command hands to the subcommands (ctx.obj): the database to connect to."""

    url: URL


@asynccontextmanager
async def runtime(ctx: typer.Context) -> AsyncGenerator[Runtime]:
    """Opens the Runtime of one command on the database the root options chose."""
    async with Runtime.open(ctx.obj.url.render_as_string(hide_password=False)) as rt:
        yield rt


def coro(fn):
    """Runs an async command with asyncio.run and ends a user error with a one-line message.

    Typer follows __wrapped__ to read the parameters of the original function.
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return asyncio.run(fn(*args, **kwargs))
        except (SearchError, FileNotFoundError, FileExistsError) as e:
            typer.secho(f"error: {e}", err=True, fg="red")
            raise typer.Exit(1) from None

    return wrapper
