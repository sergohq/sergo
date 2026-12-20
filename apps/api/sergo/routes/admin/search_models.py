"""Embedding models and rerankers, which an admin registers under Models.

The source of truth is sergo_search's embedders and rerankers. A row holds no key, only a
reference to the provider (`provider:<id>`). On save the provider is called once as a check:
for an embedding model, one sentence is embedded to measure the dimension. A model that an
index definition uses cannot be deleted.
"""

import re
from dataclasses import replace

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping, delete, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search import embedders as ms_embedders
from sergo_search import rerankers as ms_rerankers
from sergo_search.errors import AlreadyExists, SearchError
from sergo_search.models import EMBEDDER_COLUMNS, RERANKER_COLUMNS, Embedder, Reranker
from sergo_search.runtime import with_key
from sergo_search.tables import IDENTIFIER_PATTERN, embedders, rerankers

from ... import schemas
from ...access.enforcement import audit
from ...core.db import async_engine, model_providers, search_runtime
from ...core.errors import ApiError, not_found
from ...processing.ai_models import KINDS, search_endpoint
from ...search import search_models
from ..deps import require_admin

router = APIRouter(prefix="/v1")

# Default number of texts per request: small for TEI, where one batch takes long on a CPU,
# large for remote APIs.
DEFAULT_BATCH = {"tei": 8, "openai": 64, "cohere": 32}


def _bad(message: str) -> ApiError:
    return ApiError(422, "invalid_model", message)


def _check_failed(message: str) -> ApiError:
    return ApiError(422, "provider_check_failed", message)


async def _provider(conn: AsyncConnection, provider_id: str, use: str) -> RowMapping:
    row = (await conn.execute(select(model_providers)
                              .where(model_providers.c.id == provider_id))).mappings().first()
    if row is None:
        raise _bad(f"No provider {provider_id}")
    if use not in KINDS[row["kind"]].uses:
        raise _bad(f"{KINDS[row['kind']].name} providers don't serve {use} models")
    return row


async def _new_id(conn: AsyncConnection, table, raw: str | None, model: str) -> str:
    """Returns the id that was sent, or one made from the model name.

    It follows sergo_search's id rule: a lowercase letter first, then lowercase letters,
    digits and _.
    """
    if raw:
        if not re.match(IDENTIFIER_PATTERN, raw):
            raise _bad("An id is lowercase letters, digits and underscores, starting with a letter")
        if (await conn.execute(select(table.c.id).where(table.c.id == raw))).first():
            raise ApiError(409, "model_exists", f"{raw} already exists")
        return raw
    base = search_models.suggest_id(model)
    taken = set((await conn.execute(
        select(table.c.id).where(table.c.id.like(f"{base}%")))).scalars())
    n = 1
    while (new := base if n == 1 else f"{base[:29]}_{n}") in taken:
        n += 1
    return new


async def _call(what: str, coro):
    """Turns a failed call to the provider into one line the console can show."""
    try:
        return await coro
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in (401, 403):
            raise _check_failed("The provider rejected the API key") from None
        raise _check_failed(f"The provider answered {status} for {what}") from None
    except httpx.HTTPError as exc:
        raise _check_failed(
            f"Couldn't reach the provider for {what} — {exc.__class__.__name__}") from None
    except SearchError as exc:
        raise _check_failed(str(exc)) from None


# ── Embedding models ────────────────────────────────────


async def _embedding_models(conn: AsyncConnection, only: str | None = None) -> list[dict]:
    by_embedder, _ = await search_models.index_users(conn)
    rows = (await conn.execute(
        select(*(embedders.c[c] for c in EMBEDDER_COLUMNS), model_providers.c.id.label("pid"),
               model_providers.c.name.label("plabel"), model_providers.c.external)
        .select_from(embedders.outerjoin(
            model_providers, embedders.c.api_key == search_models.PREFIX + model_providers.c.id))
        .where(*([embedders.c.id == only] if only else []))
        .order_by(embedders.c.id))).mappings().all()
    return [{
        "id": r["id"], "provider_model": r["provider_model"], "dim": r["dim"] or 0,
        "provider": {"id": r["pid"] or (r["api_key"] or "").removeprefix(search_models.PREFIX),
                     "name": r["plabel"]},
        "query_prefix": r["query_prefix"], "passage_prefix": r["passage_prefix"],
        "batch_size": r["batch_size"],
        # With an unknown provider (a row inserted by hand) the model counts as external: the
        # less risky way to be wrong.
        "external": True if r["external"] is None else r["external"],
        "used_by": by_embedder.get(r["id"], []),
    } for r in rows]


async def _embedding_model(conn: AsyncConnection, embedder_id: str) -> dict:
    found = await _embedding_models(conn, embedder_id)
    if not found:
        raise not_found()
    return found[0]


class NewEmbeddingModel(BaseModel):
    provider_id: str
    provider_model: str
    id: str | None = None  # empty: made from the model name
    query_prefix: str | None = None  # empty: the value of a known model, "" for an unknown one
    passage_prefix: str | None = None
    batch_size: int | None = Field(default=None, ge=1, le=2048)


class EmbeddingModelPatch(schemas.Patch):
    # Fields that determine the vectors cannot be changed: make a new model and build a new
    # index definition with it.
    batch_size: int = Field(ge=1, le=2048)


@router.get("/admin/embedding-models", response_model=schemas.EmbeddingModelList)
async def list_embedding_models(user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        return {"items": await _embedding_models(conn)}


@router.post("/admin/embedding-models", status_code=201, response_model=schemas.EmbeddingModel)
async def create_embedding_model(body: NewEmbeddingModel,
                                 user: RowMapping = Depends(require_admin)) -> dict:
    model = body.provider_model.strip()
    if not model:
        raise _bad("An embedding model needs the provider's model name")
    async with async_engine().connect() as conn:
        p = await _provider(conn, body.provider_id, "embedding")
        eid = await _new_id(conn, embedders, (body.id or "").strip() or None, model)
    kind = KINDS[p["kind"]]
    query, passage = search_models.known_prefixes(model)
    e = Embedder(
        id=eid, provider_model=model, variant="", kind="dense", dim=None,
        passage_prefix=passage if body.passage_prefix is None else body.passage_prefix,
        query_prefix=query if body.query_prefix is None else body.query_prefix,
        api=kind.embedder, endpoint=search_endpoint(p["kind"], p["endpoint"]),
        batch_size=body.batch_size or DEFAULT_BATCH[kind.embedder],
        api_key=search_models.ref(p["id"]))
    # Check that the server serves the model, and embed one sentence to measure the
    # dimension, so that nobody has to type it in.
    rt = search_runtime()
    mod = ms_embedders.module(e.api)
    keyed = await with_key(rt, e)
    await _call("the model check", mod.check(rt.http, keyed))
    vectors = await _call("a test embedding", mod.embed_query(rt.http, keyed, ["dimension check"]))
    e = replace(e, dim=len(vectors[0]))
    async with async_engine().begin() as conn:
        try:
            await ms_embedders.add(conn, e)
        except AlreadyExists:
            raise ApiError(409, "model_exists", f"{eid} already exists") from None
        await audit(conn, user, "embedding model created", f"{eid} ({model}, {e.dim} dims)")
        return await _embedding_model(conn, eid)


@router.patch("/admin/embedding-models/{embedder_id}", response_model=schemas.EmbeddingModel)
async def patch_embedding_model(embedder_id: str, body: EmbeddingModelPatch,
                                user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().begin() as conn:
        result = await conn.execute(update(embedders).where(embedders.c.id == embedder_id)
                                    .values(batch_size=body.batch_size))
        if result.rowcount == 0:
            raise not_found()
        await audit(conn, user, "embedding model changed",
                    f"{embedder_id}: batch size {body.batch_size}")
        return await _embedding_model(conn, embedder_id)


@router.delete("/admin/embedding-models/{embedder_id}", status_code=204)
async def remove_embedding_model(embedder_id: str,
                                 user: RowMapping = Depends(require_admin)) -> None:
    """Deletes an embedding model.

    Its vector table stays and is used again if the same model is created again. Clearing out
    tables that are no longer used is a separate task."""
    async with async_engine().begin() as conn:
        by_embedder, _ = await search_models.index_users(conn)
        if by_embedder.get(embedder_id):
            used = ", ".join(by_embedder[embedder_id])
            raise ApiError(409, "model_in_use",
                           f"{embedder_id} is used by {used} — remove those definitions first")
        result = await conn.execute(delete(embedders).where(embedders.c.id == embedder_id))
        if result.rowcount == 0:
            raise not_found()
        await audit(conn, user, "embedding model removed", embedder_id)


# ── Rerankers ──────────────────────────────────────


async def _rerankers(conn: AsyncConnection, only: str | None = None) -> list[dict]:
    _, by_reranker = await search_models.index_users(conn)
    rows = (await conn.execute(
        select(*(rerankers.c[c] for c in RERANKER_COLUMNS), model_providers.c.id.label("pid"),
               model_providers.c.name.label("plabel"), model_providers.c.external)
        .select_from(rerankers.outerjoin(
            model_providers, rerankers.c.api_key == search_models.PREFIX + model_providers.c.id))
        .where(*([rerankers.c.id == only] if only else []))
        .order_by(rerankers.c.id))).mappings().all()
    return [{
        "id": r["id"], "provider_model": r["provider_model"],
        "provider": {"id": r["pid"] or (r["api_key"] or "").removeprefix(search_models.PREFIX),
                     "name": r["plabel"]},
        "batch_size": r["batch_size"],
        "external": True if r["external"] is None else r["external"],
        "used_by": by_reranker.get(r["id"], []),
    } for r in rows]


async def _reranker(conn: AsyncConnection, reranker_id: str) -> dict:
    found = await _rerankers(conn, reranker_id)
    if not found:
        raise not_found()
    return found[0]


class NewRerankerModel(BaseModel):
    provider_id: str
    provider_model: str
    id: str | None = None
    batch_size: int | None = Field(default=None, ge=1, le=1000)


class RerankerModelPatch(schemas.Patch):
    """Edit of a reranker.

    A reranker stores nothing, so its model name can be edited too. The results of the
    definitions that use it change from the next query on.
    """

    provider_model: str = schemas.NOT_SENT
    batch_size: int = Field(schemas.NOT_SENT, ge=1, le=1000)


async def _checked(r: Reranker) -> None:
    rt = search_runtime()
    mod = ms_rerankers.module(r.api)
    await _call("the model check", mod.check(rt.http, await with_key(rt, r)))


@router.get("/admin/rerankers", response_model=schemas.RerankerModelList)
async def list_rerankers(user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        return {"items": await _rerankers(conn)}


@router.post("/admin/rerankers", status_code=201, response_model=schemas.RerankerModel)
async def create_reranker(body: NewRerankerModel, user: RowMapping = Depends(require_admin)) -> dict:
    model = body.provider_model.strip()
    if not model:
        raise _bad("A reranker needs the provider's model name")
    async with async_engine().connect() as conn:
        p = await _provider(conn, body.provider_id, "rerank")
        rid = await _new_id(conn, rerankers, (body.id or "").strip() or None, model)
    kind = KINDS[p["kind"]]
    r = Reranker(id=rid, provider_model=model, variant="", api=kind.reranker,
                 endpoint=search_endpoint(p["kind"], p["endpoint"]),
                 batch_size=body.batch_size or DEFAULT_BATCH[kind.reranker],
                 api_key=search_models.ref(p["id"]))
    await _checked(r)
    async with async_engine().begin() as conn:
        try:
            await ms_rerankers.add(conn, r)
        except AlreadyExists:
            raise ApiError(409, "model_exists", f"{rid} already exists") from None
        await audit(conn, user, "reranker created", f"{rid} ({model})")
        return await _reranker(conn, rid)


@router.patch("/admin/rerankers/{reranker_id}", response_model=schemas.RerankerModel)
async def patch_reranker(reranker_id: str, body: RerankerModelPatch,
                         user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        try:
            r = await ms_rerankers.load(conn, reranker_id)
        except LookupError:
            raise not_found() from None
    values = {}
    if body.provider_model is not None:
        if not body.provider_model.strip():
            raise _bad("A reranker needs the provider's model name")
        values["provider_model"] = body.provider_model.strip()
    if body.batch_size is not None:
        values["batch_size"] = body.batch_size
    if not values:
        async with async_engine().connect() as conn:
            return await _reranker(conn, reranker_id)
    if values.get("provider_model", r.provider_model) != r.provider_model:
        await _checked(replace(r, **values))
    async with async_engine().begin() as conn:
        await conn.execute(update(rerankers).where(rerankers.c.id == reranker_id).values(**values))
        await audit(conn, user, "reranker changed",
                    f"{reranker_id}: " + ", ".join(f"{k} {v}" for k, v in values.items()))
        return await _reranker(conn, reranker_id)


@router.delete("/admin/rerankers/{reranker_id}", status_code=204)
async def remove_reranker(reranker_id: str, user: RowMapping = Depends(require_admin)) -> None:
    async with async_engine().begin() as conn:
        _, by_reranker = await search_models.index_users(conn)
        if by_reranker.get(reranker_id):
            used = ", ".join(by_reranker[reranker_id])
            raise ApiError(409, "model_in_use",
                           f"{reranker_id} is used by {used} — turn reranking off there first")
        result = await conn.execute(delete(rerankers).where(rerankers.c.id == reranker_id))
        if result.rowcount == 0:
            raise not_found()
        await audit(conn, user, "reranker removed", reranker_id)
