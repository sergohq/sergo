"""Index definitions: a changed index is built alongside, then switched to.

Settings used at query time (query_defaults) are edited in place. For settings used at build
time (backend, embedder, index_config), a new definition modelled on the current one is built
in the background, and an admin switches search over to it. The old definition stays until it
is deleted, so the switch can be undone. To build again with the settings unchanged (after a
sergo_search upgrade changed the fingerprint, for example), there is the in-place Rebuild.
"""

import json
import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import RowMapping, text

from sergo_search import IndexDef
from sergo_search import indexes as search_indexes
from sergo_search.backends.postgres import df_stats
from sergo_search.config import dump, merge
from sergo_search.errors import AlreadyExists, ConfigError
from sergo_search.pgsql import pgvector_problem
from sergo_search.tables import IDENTIFIER_PATTERN

from ... import schemas
from ...access.enforcement import audit
from ...core.db import async_engine, search_runtime
from ...core.errors import ApiError, not_found
from ...search import indexes, opensearch
from ..deps import require_admin

router = APIRouter(prefix="/v1")


def _bad(message: str) -> ApiError:
    return ApiError(422, "invalid_index", message)


async def _backends(conn) -> list[str]:
    # OpenSearch needs a cluster: offered only on an installation that has connected one
    # (opensearch.py).
    return ["postgres", *(["opensearch"] if await opensearch.target(conn) else [])]


async def _view(conn, d: IndexDef, in_use: bool) -> dict:
    row = d.backend == "postgres" and await df_stats.status(conn, d.index_config.lexical)
    stats = {"chunk_count": row["chunk_count"], "built_at": row["built_at"].isoformat()} if row else None
    building, error = indexes.build_state(d.id)
    progress = await indexes.vector_progress(conn, d)
    return {
        "id": d.id,
        "backend": d.backend,
        "dense_embedder_id": d.dense_embedder.id if d.dense_embedder else None,
        "sparse_embedder_id": d.sparse_embedder.id if d.sparse_embedder else None,
        "reranker_id": d.reranker.id if d.reranker else None,
        "status": {"unbuilt": "not_built"}.get(d.status, d.status),
        "building": building,
        "build_error": error,
        "vectors": {"done": progress[0], "total": progress[1]} if progress else None,
        "applied_index_fp": d.applied_index_fp,
        "in_use": in_use,
        "df_stats": stats,
        "query_defaults": d.query_defaults.model_dump(mode="json"),
        "index_config": d.index_config.model_dump(mode="json"),
    }


async def _in_use(conn, defs: list[IndexDef]) -> str | None:
    return await indexes.chosen_name(conn) or (defs[0].id if len(defs) == 1 else None)


async def _all(conn) -> list[dict]:
    defs = await search_indexes.load_all(conn)
    chosen = await _in_use(conn, defs)
    return [await _view(conn, d, d.id == chosen) for d in defs]


async def _one(conn, name: str) -> dict:
    d = await _load(conn, name)
    return await _view(conn, d, d.id == await _in_use(conn, await search_indexes.load_all(conn)))


async def _load(conn, name: str) -> IndexDef:
    try:
        return await search_indexes.load(conn, name)
    except LookupError:
        raise not_found() from None


@router.get("/admin/indexes", response_model=schemas.IndexDefList)
async def list_indexes(user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        chunks = await conn.scalar(text("SELECT count(*) FROM chunks WHERE NOT skip_dense"))
        # A listing only looks, so the extension is not created here: that is for bootstrap
        # and for creating a definition.
        problem = await pgvector_problem(conn, create=False)
        backends = await _backends(conn)
        return {"items": await _all(conn), "backends": backends, "chunk_count": chunks,
                "pgvector_problem": problem,
                "index_config_defaults": {
                    b: search_indexes.defaults(b)["index_config"] for b in backends},
                "text_search_configs": await _text_search_configs(conn)}


async def _text_search_configs(conn) -> list[str]:
    return list(await conn.scalars(text("SELECT cfgname FROM pg_ts_config ORDER BY cfgname")))


class NewIndex(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    backend: schemas.Backend | None = None  # empty: that of the definition it is modelled on
    dense_embedder_id: str | None = None  # empty: lexical only
    # the definition to model on; empty: the one in use
    from_: str | None = Field(default=None, alias="from")
    # Build-time settings, merged over the copied ones (over the backend's defaults when the
    # backend differs). Only the keys to change.
    index_config: dict | None = None


def _settings_from(template: IndexDef, backend: str,
                   dense_embedder: str | None) -> tuple[dict | None, dict]:
    """Returns the settings copied from the template definition.

    With the same backend they are taken as they are. With a different one, that backend's
    defaults are used and only top_k and the reranker carry over, because the shapes differ.
    """
    q = dump(template.query_defaults)
    if backend == template.backend:
        index_config, query = dump(template.index_config), q
    else:
        index_config = None
        query = {**search_indexes.defaults(backend)["query_defaults"],
                 "top_k": q["top_k"], "rerank": q["rerank"]}
    # Attaching an embedder with a weight of 0 would build vectors that nothing uses: give
    # it the lexical weight. Detaching sets the weight to 0.
    weight = query["dense"]["weight"] or query["lexical"]["weight"]
    query["dense"] = {**query["dense"], "weight": weight if dense_embedder else 0}
    return index_config, query


@router.post("/admin/indexes", status_code=201, response_model=schemas.IndexDef)
async def create_index(body: NewIndex, user: RowMapping = Depends(require_admin)) -> dict:
    """Creates a definition modelled on the one in use (or on `from`).

    It is built in the background. Once it is built, an admin switches search over to it."""
    name = body.id.strip()
    if not re.match(IDENTIFIER_PATTERN, name):
        raise _bad("An id is lowercase letters, digits and underscores, starting with a letter")
    async with async_engine().begin() as conn:
        defs = await search_indexes.load_all(conn)
        source = body.from_ or await _in_use(conn, defs)
        if source is None:
            raise _bad("Say which definition to start from")
        template = await _load(conn, source)
        backend = body.backend or template.backend
        if backend not in await _backends(conn):
            raise _bad(f"{backend} isn't available here — connect OpenSearch first"
                       if backend == "opensearch" else f"No backend {backend}")
        index_config, query = _settings_from(template, backend, body.dense_embedder_id)
        if body.index_config:
            index_config = merge(index_config or {}, body.index_config)
        if await indexes.chosen_name(conn) is None and len(defs) == 1:
            # The only definition was the one in use by default. With two that is no longer
            # known, so the current one is recorded as chosen.
            await indexes.choose(conn, defs[0].id)
        try:
            d = await search_indexes.create(
                conn, name, backend, dense_embedder=body.dense_embedder_id,
                index_config=index_config, query_defaults=query)
        except AlreadyExists:
            raise ApiError(409, "index_exists", f"{name} already exists") from None
        except (ConfigError, LookupError) as exc:
            raise _bad(str(exc)) from None
        # sergo_search only checks the shape of the text search config name. A config the
        # server lacks would fail during the build, so it is refused here.
        ts_config = d.index_config.lexical.config if backend == "postgres" else None
        if ts_config and ts_config not in await _text_search_configs(conn):
            raise _bad(f"Postgres has no text search config {ts_config!r}")
        changed = (f", index settings {json.dumps(body.index_config, sort_keys=True)}"
                   if body.index_config else "")
        await audit(conn, user, "index created",
                    f"{name} from {source} ({backend}, embedding "
                    f"{body.dense_embedder_id or 'none'}{changed})")
    indexes.build(name)
    async with async_engine().connect() as conn:
        return await _one(conn, name)


class IndexPatch(schemas.Patch):
    in_use: bool = schemas.NOT_SENT  # true: search uses this definition; only for a fully built one
    # query-time settings, merged over the current values; in effect from the next query
    query_defaults: dict = schemas.NOT_SENT


@router.patch("/admin/indexes/{id}", response_model=schemas.IndexDef)
async def patch_index(id: str, body: IndexPatch,
                      user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().begin() as conn:
        d = await _load(conn, id)
        if body.query_defaults:
            try:
                await search_indexes.update_query_defaults(conn, id, body.query_defaults)
            except (ConfigError, LookupError) as exc:
                raise _bad(str(exc)) from None
            await audit(conn, user, "index search settings changed", id)
        if body.in_use is False:
            raise _bad("Pick the definition to use instead")
        if body.in_use and d.status == "unbuilt":
            raise ApiError(409, "index_not_built", f"{id} isn't built yet")
        if body.in_use:
            before = await _in_use(conn, await search_indexes.load_all(conn))
            if before != id:
                await indexes.choose(conn, id)
                await audit(conn, user, "index switched", f"{before} → {id}")
        return await _one(conn, id)


@router.delete("/admin/indexes/{id}", status_code=204)
async def remove_index(id: str, user: RowMapping = Depends(require_admin)) -> None:
    """Deletes the definition and its index.

    The vectors stay, since they belong to the embedder: an index built with the same embedder
    later reuses them."""
    async with async_engine().connect() as conn:
        await _load(conn, id)
        if await _in_use(conn, await search_indexes.load_all(conn)) == id:
            raise ApiError(409, "index_in_use", f"{id} is the one search uses — switch first")
    if indexes.build_state(id)[0]:
        raise ApiError(409, "index_building", f"{id} is being built — wait for it to finish")
    await search_indexes.drop(search_runtime(), id)
    async with async_engine().begin() as conn:
        await audit(conn, user, "index removed", id)


@router.post("/admin/indexes/{id}/rebuild", status_code=202,
             response_model=schemas.RebuildStarted)
async def rebuild_index(id: str, user: RowMapping = Depends(require_admin)) -> dict:
    """Builds the index again with the same settings.

    A new index is built alongside and swapped in, so search is not interrupted. The build
    runs in the background and the answer is 202."""
    async with async_engine().connect() as conn:
        await _load(conn, id)
    if not indexes.build(id):
        raise ApiError(409, "index_building", f"{id} is being built already")
    async with async_engine().begin() as conn:
        await audit(conn, user, "index rebuild", id)
    return {"id": id}
