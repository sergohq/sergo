"""Model providers, which an admin registers under Models in the console.

A provider is one of the kinds in `ai_models.KINDS` (OpenAI, Claude, Gemini, an
OpenAI-compatible server and so on) plus its key. The key is kept sealed and never shown
again, except for its first and last four characters. On save the provider's model list is
fetched with the key, which checks the key and the address.
"""

import re

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import RowMapping, delete, func, insert, select, update

from sergo_processor import sealed
from sergo_search.errors import ConfigError

from ... import schemas
from ...access.enforcement import audit
from ...core.db import async_engine, model_providers, models
from ...core.errors import ApiError, not_found
from ...processing import ai_models
from ...processing.ai_models import KINDS, OPENAI_BASE
from ...search import search_models
from ..deps import require_admin

router = APIRouter(prefix="/v1")


ANTHROPIC_BASE = "https://api.anthropic.com/v1"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
CHECK_TIMEOUT = 15


def _check_failed(message: str) -> ApiError:
    return ApiError(422, "provider_check_failed", message)


PUBLIC = [c for c in model_providers.c if c.name != "api_key"]


def _provider_out(p, used_for: dict[str, int]) -> dict:
    return {"id": p["id"], "name": p["name"], "kind": p["kind"], "endpoint": p["endpoint"],
            "external": p["external"], "masked": p["masked"], "used_for": used_for}


async def _used_for(conn, provider_id: str) -> dict[str, int]:
    """Returns how many models are registered with the provider, per use.

    A provider has no use of its own, so it is described by what uses it.
    """
    language = await conn.scalar(select(func.count()).select_from(models)
                                 .where(models.c.provider_id == provider_id))
    return {"language": language, **await search_models.users(conn, provider_id)}


def _kind_out(kind: str) -> dict:
    k = KINDS[kind]
    return {"kind": kind, "name": k.name, "uses": list(k.uses), "key_required": k.key_required,
            "endpoint": k.endpoint}


async def _provider(conn, provider_id: str) -> dict:
    row = (await conn.execute(select(*PUBLIC).where(model_providers.c.id == provider_id))
           ).mappings().first()
    if row is None:
        raise not_found()
    return _provider_out(row, await _used_for(conn, provider_id))


@router.get("/admin/model-providers", response_model=schemas.ModelProviderList)
async def list_providers(user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        rows = (await conn.execute(select(*PUBLIC).order_by(model_providers.c.name))
                ).mappings().all()
        return {"items": [_provider_out(p, await _used_for(conn, p["id"])) for p in rows],
                "kinds": [_kind_out(k) for k in KINDS]}


async def provider_models(api: str, endpoint: str | None, key: str | None) -> list[str]:
    """Returns the model names the provider lists for the key.

    This is also how a key and an address are checked.
    """
    if api == "anthropic":
        url, headers = f"{ANTHROPIC_BASE}/models?limit=1000", {"x-api-key": key or "",
                                                               "anthropic-version": "2023-06-01"}
    elif api == "gemini":
        url, headers = f"{GEMINI_BASE}/models?pageSize=1000", {"x-goog-api-key": key or ""}
    else:
        url = f"{(endpoint or OPENAI_BASE).rstrip('/')}/models"
        headers = {"authorization": f"Bearer {key}"} if key else {}
    try:
        async with httpx.AsyncClient(timeout=CHECK_TIMEOUT) as client:
            res = await client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        raise _check_failed(f"Couldn't reach {url} — {exc.__class__.__name__}") from None
    # Gemini answers a wrong key with 400 (API_KEY_INVALID).
    if res.status_code in (401, 403) or (api == "gemini" and res.status_code == 400):
        raise _check_failed("The provider rejected the API key")
    if res.status_code >= 400:
        raise _check_failed(f"The provider answered {res.status_code} for {url}")
    try:
        if api == "gemini":
            # Only models that generate text: embedding, live audio and the like have no
            # generateContent.
            return sorted({m["name"].removeprefix("models/") for m in res.json()["models"]
                           if "generateContent" in m.get("supportedGenerationMethods", [])})
        return sorted({m["id"] for m in res.json()["data"]})
    except (ValueError, KeyError, TypeError):
        raise _check_failed(f"{url} didn't answer like an OpenAI-compatible API") from None


class NewModelProvider(BaseModel):
    kind: schemas.ProviderKind
    name: str | None = None
    endpoint: str | None = None
    api_key: str | None = None
    external: bool = True


class ModelProviderPatch(schemas.Patch):
    """Edit of a provider.

    An empty api_key keeps the current key. The kind cannot be changed: make a new provider.
    """

    name: str = schemas.NOT_SENT
    endpoint: str | None = None  # null or "": the default address, for a kind that has one
    api_key: str = schemas.NOT_SENT
    external: bool = schemas.NOT_SENT


def _endpoint(kind: str, endpoint: str | None) -> str | None:
    """Normalizes the endpoint by the rule of the kind.

    A kind that takes no address always gives None (the API's default address). Where the
    address is optional, empty means the default address.
    """
    rule = KINDS[kind].endpoint
    if rule == "none":
        return None
    endpoint = (endpoint or "").strip().rstrip("/") or None
    if endpoint is None and rule == "optional":
        return None
    if not endpoint or not re.match(r"^https?://", endpoint):
        raise ai_models.invalid_model("The endpoint is a URL like http://llm.internal:8000/v1")
    return endpoint


async def _check_provider(kind: str, endpoint: str | None, key: str | None) -> None:
    """Calls the provider once on save to check the key and the address.

    Cohere-style APIs that only rerank each list models their own way, so those are checked
    when a reranker is saved.
    """
    k = KINDS[kind]
    if k.adapter:
        await provider_models(k.adapter, endpoint, key)
    elif kind == "tei":
        try:
            await search_models.tei_info(endpoint or "")
        except ConfigError as exc:
            raise _check_failed(str(exc)) from None


def _sealed(key: str) -> dict:
    return {"api_key": sealed.seal(key), "masked": sealed.hint(key)}


@router.post("/admin/model-providers", status_code=201, response_model=schemas.ModelProvider)
async def create_provider(body: NewModelProvider, user: RowMapping = Depends(require_admin)) -> dict:
    kind = KINDS[body.kind]
    label = (body.name or "").strip() or kind.name
    endpoint = _endpoint(body.kind, body.endpoint)
    key = (body.api_key or "").strip() or None
    if kind.key_required and not key:
        raise ai_models.invalid_model("Enter the API key")
    await _check_provider(body.kind, endpoint, key)
    values = {"name": label, "kind": body.kind, "endpoint": endpoint,
              # An official API with a fixed address is always external. For a kind that takes
              # an address, the admin says.
              "external": body.external if kind.endpoint != "none" else True,
              **(_sealed(key) if key else {})}
    async with async_engine().begin() as conn:
        # An official provider gets its kind as id (openai, openai-2 …); a server that needs
        # an address gets its id from the name.
        raw = body.kind if kind.endpoint != "required" else label
        pid = await ai_models.free_id(conn, model_providers.c.id, raw, "custom")
        await conn.execute(insert(model_providers).values(id=pid, **values))
        await audit(conn, user, "model provider created", pid)
        return await _provider(conn, pid)


@router.patch("/admin/model-providers/{provider_id}", response_model=schemas.ModelProvider)
async def patch_provider(provider_id: str, body: ModelProviderPatch,
                         user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        row = (await conn.execute(select(model_providers)
                                  .where(model_providers.c.id == provider_id))).mappings().first()
    if row is None:
        raise not_found()
    name = row["name"] if body.name is None else body.name.strip()
    if not name:
        raise ai_models.invalid_model("A provider needs a name")
    endpoint = _endpoint(row["kind"], body.endpoint if "endpoint" in body.model_fields_set else row["endpoint"])
    key = (body.api_key or "").strip() or None
    external = row["external"] if body.external is None else body.external
    values = {"name": name, "endpoint": endpoint,
              "external": external if KINDS[row["kind"]].endpoint != "none" else True}
    if key:
        values.update(_sealed(key))
    if key or endpoint != row["endpoint"]:
        await _check_provider(row["kind"], endpoint, key or _opened(row))
    async with async_engine().begin() as conn:
        await conn.execute(update(model_providers).where(model_providers.c.id == provider_id)
                           .values(**values))
        if endpoint != row["endpoint"]:
            await search_models.follow_endpoint(conn, provider_id, row["kind"], endpoint)
        await audit(conn, user, "model provider changed", provider_id)
        return await _provider(conn, provider_id)


def _opened(row) -> str | None:
    if not row["api_key"]:
        return None
    try:
        return sealed.unseal(row["api_key"])
    except sealed.NoMasterKey:
        raise _check_failed("The saved key can't be read any more — enter it again") from None


@router.get("/admin/model-providers/{provider_id}/available-models",
            response_model=schemas.AvailableModels)
async def available_models(provider_id: str, use: schemas.ModelUse = "language",
                           user: RowMapping = Depends(require_admin)) -> dict:
    """Returns the model names that can be picked for that use.

    The list is empty when there is no way to know; the console then takes a typed name."""
    async with async_engine().connect() as conn:
        row = (await conn.execute(select(model_providers)
                                  .where(model_providers.c.id == provider_id))).mappings().first()
    if row is None:
        raise not_found()
    kind = KINDS[row["kind"]]
    if use not in kind.uses:
        raise ai_models.invalid_model(f"{kind.name} providers don't serve {use} models")
    if row["kind"] == "tei":
        try:
            info = await search_models.tei_info(row["endpoint"])
        except ConfigError as exc:
            raise _check_failed(str(exc)) from None
        serves = search_models.tei_serves(info)
        if serves != use:
            raise ai_models.invalid_model(f"This TEI server serves {serves or 'something else'}, not {use}")
        return {"items": [info["model_id"]]}
    if kind.adapter is None:
        return {"items": []}
    names = await provider_models(kind.adapter, row["endpoint"], _opened(row))
    if use == "embedding" and row["kind"] == "openai":
        names = [n for n in names if "embedding" in n]
    return {"items": names}


@router.delete("/admin/model-providers/{provider_id}", status_code=204)
async def remove_provider(provider_id: str, user: RowMapping = Depends(require_admin)) -> None:
    async with async_engine().begin() as conn:
        if any((await _used_for(conn, provider_id)).values()):
            raise ApiError(409, "provider_in_use", "This provider still has models — delete them first")
        result = await conn.execute(delete(model_providers)
                                    .where(model_providers.c.id == provider_id))
        if result.rowcount == 0:
            raise not_found()
        await audit(conn, user, "model provider removed", provider_id)
