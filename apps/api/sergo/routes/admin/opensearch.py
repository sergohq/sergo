"""The OpenSearch connection of Admin › Search index: address and basic authentication.

The connection is tried before it is saved. When it works, the search runtime reconnects to
the new address without a restart of the api. A definition's index lives in the cluster, so
the connection does not move to a cluster that lacks the index of the definition in use, and
it is not removed while OpenSearch definitions exist.
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import RowMapping

from sergo_processor import sealed
from sergo_search import indexes as search_indexes

from ... import schemas
from ...access.enforcement import audit
from ...core.db import async_engine, search_runtime
from ...core.errors import ApiError
from ...search import indexes, opensearch
from ..deps import require_admin

router = APIRouter(prefix="/v1")


def _bad(message: str) -> ApiError:
    return ApiError(422, "invalid_opensearch", message)


def _view(t: opensearch.Target | None, problem: str | None = None,
          missing: list[str] | None = None) -> dict:
    return {
        "url": t.url if t else None,
        "username": t.username if t else None,
        "masked": t.masked if t else None,
        "source": t.source if t else None,
        "problem": problem,
        "missing": missing or [],
    }


async def _defs() -> list:
    async with async_engine().connect() as conn:
        return [d for d in await search_indexes.load_all(conn) if d.backend == "opensearch"]


@router.get("/admin/opensearch", response_model=schemas.OpenSearchConnection)
async def get_connection(user: RowMapping = Depends(require_admin)) -> dict:
    """Returns the current connection and whether it can be reached.

    Trying the connection can take a few seconds."""
    async with async_engine().connect() as conn:
        t = await opensearch.target(conn)
    if t is None:
        return _view(None)
    try:
        auth = t.auth()
    except sealed.NoMasterKey:
        return _view(t, "The saved password can't be read any more — connect again")
    problem, missing = await opensearch.check(t.url, auth, search_runtime(),
                                              [d.id for d in await _defs() if d.status != "unbuilt"])
    return _view(t, problem, missing)


class OpenSearchConnect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    username: str | None = None  # empty: no authentication
    # empty: the saved password is kept; an empty username clears the password too
    password: str | None = None


@router.put("/admin/opensearch", response_model=schemas.OpenSearchConnection)
async def connect(body: OpenSearchConnect, user: RowMapping = Depends(require_admin)) -> dict:
    """Connects, or changes the address.

    Saved only after the connection was tried; the next search and indexing use the new
    address."""
    try:
        url = opensearch.address(body.url)
    except ValueError as exc:
        raise _bad(str(exc)) from None
    username = (body.username or "").strip() or None
    async with async_engine().connect() as conn:
        before = await opensearch.target(conn)
        try:
            in_use = (await indexes.the_def(conn)).id
        except ApiError:
            in_use = None
    sealed_password, masked = None, None
    if username and body.password:
        sealed_password, masked = sealed.seal(body.password), sealed.hint(body.password)
    elif username and before and before.username and before.password:
        sealed_password, masked = before.password, before.masked
    try:
        auth = opensearch.Target(url=url, username=username, password=sealed_password).auth()
    except sealed.NoMasterKey:
        raise _bad("The saved password can't be read any more — enter it again") from None

    defs = await _defs()
    if building := [d.id for d in defs if indexes.build_state(d.id)[0]]:
        raise ApiError(409, "index_building", f"{', '.join(building)} is being built — wait for it to finish")
    problem, missing = await opensearch.check(url, auth, search_runtime(),
                                              [d.id for d in defs if d.status != "unbuilt"])
    if problem:
        raise ApiError(422, "opensearch_check_failed", problem)
    if in_use in missing:
        raise ApiError(409, "index_not_on_cluster",
                       f"{in_use} is in use and its index isn't on that cluster — switch to another definition first")

    async with async_engine().begin() as conn:
        await opensearch.save(conn, {"url": url, "username": username, "password": sealed_password,
                                     "masked": masked})
        await audit(conn, user, "opensearch connected", url)
        t = await opensearch.target(conn)
    await opensearch.apply(search_runtime())
    return _view(t, None, missing)


@router.delete("/admin/opensearch", status_code=204)
async def disconnect(user: RowMapping = Depends(require_admin)) -> None:
    """Disconnects. An address in the environment is not picked up again either.

    Refused while OpenSearch definitions exist: there would be no way left to delete their
    indexes."""
    if defs := await _defs():
        raise ApiError(409, "opensearch_in_use",
                       f"Remove the OpenSearch definitions first — {', '.join(d.id for d in defs)}")
    async with async_engine().begin() as conn:
        before = await opensearch.target(conn)
        await opensearch.save(conn, {"url": None})
        await audit(conn, user, "opensearch disconnected", before.url if before else "-")
    await opensearch.apply(search_runtime())
