"""The OpenSearch connection: an install setting (one row of `settings`), or else the env
variable SEARCH_OPENSEARCH_URL.

The address is applied to the Runtime of sergo_search (use_opensearch), so changing it does not
need an api restart. The basic auth password is sealed with the master key, like provider keys.
A stored row whose url is null means an admin disconnected it, so the env variable is not used
even when set.
"""

import logging
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from opensearchpy import AsyncOpenSearch
from opensearchpy import exceptions as errors
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor import sealed
from sergo_search import Runtime
from sergo_search.backends.opensearch import names

from ..core import config
from ..core.db import async_engine, settings

log = logging.getLogger(__name__)

KEY = "opensearch"
# For the check before saving and the status view: short and without retries, so a dead address
# does not keep anyone waiting
CHECK_TIMEOUT = 5


@dataclass(frozen=True)
class Target:
    url: str
    username: str | None = None
    password: str | None = None  # sealed
    masked: str | None = None
    source: Literal["settings", "env"] = "settings"

    def auth(self) -> tuple[str, str] | None:
        """Returns the basic auth pair. Raises sealed.NoMasterKey if the password won't unseal."""
        if not self.username:
            return None
        return self.username, sealed.unseal(self.password) if self.password else ""


async def target(conn: AsyncConnection) -> Target | None:
    """Returns the connection in use: the stored one, else the env one.

    None when it was disconnected or neither exists.
    """
    row = (await conn.execute(select(settings.c.value).where(settings.c.key == KEY))).first()
    if row is None:
        return Target(url=config.OPENSEARCH_URL, source="env") if config.OPENSEARCH_URL else None
    v = row[0]
    if not v.get("url"):
        return None
    return Target(url=v["url"], username=v.get("username"), password=v.get("password"),
                  masked=v.get("masked"))


async def save(conn: AsyncConnection, value: dict) -> None:
    stmt = upsert(settings).values(key=KEY, value=value)
    await conn.execute(stmt.on_conflict_do_update(index_elements=[settings.c.key], set_={"value": value}))


def address(raw: str) -> str:
    """Normalizes an address. Raises ValueError with a message that is shown to the admin as is."""
    url = raw.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Enter the address as http://host:9200 or https://host:9200")
    if parts.username or parts.password:
        raise ValueError("Put the username and password in their own fields, not in the address")
    if parts.path or parts.query or parts.fragment:
        raise ValueError("Enter only the scheme, host and port — no path")
    try:
        _ = parts.port  # raises ValueError when it is not a number
    except ValueError:
        raise ValueError("The port isn't a number") from None
    return url


def _client(url: str, auth: tuple[str, str] | None) -> AsyncOpenSearch:
    return AsyncOpenSearch(hosts=[url], http_auth=auth, timeout=CHECK_TIMEOUT, max_retries=0)


def _why(url: str, exc: Exception) -> str:
    if isinstance(exc, (errors.AuthenticationException, errors.AuthorizationException)):
        return f"{url} refused the username or password"
    if isinstance(exc, errors.ConnectionError):
        return f"Can't reach {url} — check the address and that OpenSearch is running"
    if isinstance(exc, errors.TransportError):
        return f"{url} answered {exc.status_code}: {exc.error}"
    return f"{url}: {exc}"


async def check(url: str, auth: tuple[str, str] | None, rt: Runtime,
                index_ids: list[str]) -> tuple[str | None, list[str]]:
    """Tries the connection. Returns (why it failed, definitions with no index on this cluster).

    The reason is None when the connection works.
    """
    client = _client(url, auth)
    try:
        await client.cluster.health()
        db = await rt.db_name()
        missing = [i for i in index_ids if not await client.indices.exists_alias(name=names.alias(db, i))]
        return None, missing
    # Whatever goes wrong becomes one line for the admin
    except Exception as exc:  # noqa: BLE001
        return _why(url, exc), []
    finally:
        await client.close()


async def apply(rt: Runtime) -> None:
    """Applies the stored connection to the search runtime, at startup and after a change.

    The next use connects to the new address.
    """
    async with async_engine().connect() as conn:
        t = await target(conn)
    if t is None:
        await rt.use_opensearch(None)
        return
    try:
        auth = t.auth()
    except sealed.NoMasterKey:
        log.warning("opensearch: the saved password can't be unsealed; connecting without it")
        auth = None
    await rt.use_opensearch(t.url, auth)
