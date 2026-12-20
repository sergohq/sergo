"""Language models, which an admin registers under Models in the console.

A model belongs to a provider (model_providers.py). A processing job copies the model and the
provider's sealed key when it is approved, so changing or deleting them here leaves approved
jobs running as they were.
"""

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping, delete, insert, select, update

from ... import schemas
from ...access.enforcement import audit
from ...core.db import async_engine, model_providers, models
from ...core.errors import ApiError, not_found
from ...processing import ai_models, credits
from ...processing.ai_models import KINDS
from ..deps import require_admin

router = APIRouter(prefix="/v1")


# Provider and model ids go into paths (/admin/models/{id}) as they are, and people type them
# in API requests, so only URL-safe characters are allowed. They are stored in lowercase so
# that no two ids differ by case alone.
ID = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def _id(raw: str) -> str:
    return raw.strip().lower()


def _model_out(m: dict) -> dict:
    """Turns the internal shape into the response shape: the provider becomes {id, name}."""
    keep = ("id", "external", "input_cost", "output_cost", "margin_percent", "input_price",
            "output_price", "max_concurrency", "retry_seconds", "vision", "enabled", "is_default")
    return {**{k: m[k] for k in keep}, "name": m["name"], "provider_model": m["provider_model"],
            "provider": {"id": m["provider_id"], "name": m["provider_name"]}}


async def _model(conn, model_id: str) -> dict:
    found = next((m for m in await ai_models.model_list(conn) if m["id"] == model_id), None)
    if found is None:
        raise not_found()
    return _model_out(found)


@router.get("/admin/models", response_model=schemas.AdminModelList)
async def list_models(user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        return {"items": [_model_out(m) for m in await ai_models.model_list(conn)]}


class NewModel(BaseModel):
    """A new model. Fields left out get the table defaults: 8 concurrent, retry after 30 s, reads
    images, turned on, the installation's margin."""

    id: str | None = None  # empty: made from the provider's model name
    provider_id: str
    name: str
    provider_model: str  # the name the provider uses
    # cost per 1M tokens in the display unit; stored as micro
    input_cost: float = Field(ge=0)
    output_cost: float = Field(ge=0)
    margin_percent: int | None = Field(default=None, ge=0, le=500)
    max_concurrency: int | None = Field(default=None, ge=1, le=100)
    retry_seconds: int | None = Field(default=None, ge=1, le=3600)
    vision: bool | None = None
    enabled: bool | None = None


class ModelPatch(schemas.Patch):
    provider_id: str = schemas.NOT_SENT
    name: str = schemas.NOT_SENT
    provider_model: str = schemas.NOT_SENT
    input_cost: float = Field(schemas.NOT_SENT, ge=0)
    output_cost: float = Field(schemas.NOT_SENT, ge=0)
    # null: the installation's margin applies
    margin_percent: int | None = Field(default=None, ge=0, le=500)
    max_concurrency: int = Field(schemas.NOT_SENT, ge=1, le=100)
    retry_seconds: int = Field(schemas.NOT_SENT, ge=1, le=3600)
    vision: bool = schemas.NOT_SENT
    enabled: bool = schemas.NOT_SENT
    # The model the confirm dialog preselects for a person with no last choice. Only one:
    # true clears the mark on any other model.
    is_default: bool = schemas.NOT_SENT


async def _model_values(conn, sent: dict) -> dict:
    """Maps the model fields a request carried to table columns."""
    values = {k: sent[k] for k in ("provider_id", "margin_percent", "max_concurrency", "retry_seconds",
                                   "vision", "enabled") if k in sent}
    if "name" in sent:
        if not sent["name"].strip():
            raise ai_models.invalid_model("A model needs a name")
        values["name"] = sent["name"].strip()
    if "provider_model" in sent:
        if not sent["provider_model"].strip():
            raise ai_models.invalid_model("A model needs the provider's model name")
        values["provider_model"] = sent["provider_model"].strip()
    for key in ("input_cost", "output_cost"):
        if key in sent:
            values[key] = round(sent[key] * credits.MICRO)
    pid = values.get("provider_id")
    if pid is not None:
        kind = await conn.scalar(select(model_providers.c.kind).where(model_providers.c.id == pid))
        if kind is None:
            raise ai_models.invalid_model(f"No provider {pid}")
        if "language" not in KINDS[kind].uses:
            raise ai_models.invalid_model(f"{KINDS[kind].name} providers don't serve language models")
    return values


@router.post("/admin/models", status_code=201, response_model=schemas.AdminModel)
async def create_model(body: NewModel, user: RowMapping = Depends(require_admin)) -> dict:
    mid = _id(body.id or "")
    if mid and not ID.match(mid):
        raise ai_models.invalid_model("A model id is letters, digits, dots, dashes and underscores")
    async with async_engine().begin() as conn:
        if not mid:
            mid = await ai_models.free_id(conn, models.c.id, body.provider_model, "model")
        elif (await conn.execute(select(models.c.id).where(models.c.id == mid))).first():
            raise ApiError(409, "model_exists", f"Model {mid} already exists")
        # exclude_none: a field left out, or sent as null, gets the table default
        values = await _model_values(conn, body.model_dump(exclude={"id"}, exclude_none=True))
        await conn.execute(insert(models).values(id=mid, **values))
        await audit(conn, user, "model created", mid)
        return await _model(conn, mid)


@router.patch("/admin/models/{model_id}", response_model=schemas.AdminModel)
async def patch_model(model_id: str, body: ModelPatch,
                      user: RowMapping = Depends(require_admin)) -> dict:
    """Edits a model.

    A price change leaves approved jobs alone: they settle at the price from their approval.
    Turning a model off only stops it from being picked from then on. When the default model
    is turned off, the confirm dialog preselects none."""
    async with async_engine().begin() as conn:
        if not (await conn.execute(select(models.c.id).where(models.c.id == model_id))).first():
            raise not_found()
        values = await _model_values(conn, body.sent())
        if values:
            await conn.execute(update(models).where(models.c.id == model_id).values(**values))
            await audit(conn, user, "model changed", model_id)
        if body.is_default is True:
            await conn.execute(update(models).where(models.c.is_default).values(is_default=False))
            await conn.execute(update(models).where(models.c.id == model_id)
                               .values(is_default=True))
            await audit(conn, user, "default model set", model_id)
        elif body.is_default is False:
            result = await conn.execute(update(models)
                                        .where(models.c.id == model_id, models.c.is_default)
                                        .values(is_default=False))
            if result.rowcount:
                await audit(conn, user, "default model cleared", model_id)
        return await _model(conn, model_id)


@router.delete("/admin/models/{model_id}", status_code=204)
async def remove_model(model_id: str, user: RowMapping = Depends(require_admin)) -> None:
    async with async_engine().begin() as conn:
        result = await conn.execute(delete(models).where(models.c.id == model_id))
        if result.rowcount == 0:
            raise not_found()
        await audit(conn, user, "model removed", model_id)
