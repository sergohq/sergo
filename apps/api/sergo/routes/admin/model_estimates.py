"""Token estimates per page, for each model and processor: what an AI estimate is built from."""


from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping, delete, func, select
from sqlalchemy.dialects.postgresql import insert as upsert

from ... import schemas
from ...access.enforcement import audit
from ...core.db import async_engine, models, processing_estimates, processors
from ...core.errors import ApiError, not_found
from ...processing import estimates
from ..deps import require_admin

router = APIRouter(prefix="/v1")


def _tokens(i: int, o: int) -> dict:
    return {"input_tokens_per_page": i, "output_tokens_per_page": o}


async def _estimates(conn, model_id: str, processor_id: str | None = None) -> list[dict]:
    """Returns the observed, manual and default values and the one in use.

    One item for the model with each processor that uses a model.
    """
    ms = (await conn.execute(select(models.c.id, models.c.name)
                             .where(models.c.id == model_id))).all()
    ps = (await conn.execute(
        select(processors.c.id, processors.c.name)
        .where(processors.c.uses_model,
               *([processors.c.id == processor_id] if processor_id else []))
        .order_by(processors.c.id))).all()
    out = []
    for m in ms:
        for p in ps:
            i, o, n = seen = await estimates.observed(conn, m.id, p.id)
            manual = await estimates.manual(conn, m.id, p.id)
            default = await estimates.default(conn, p.id)
            used = estimates.choose(seen, manual, default)
            out.append({
                "model": {"id": m.id, "name": m.name}, "processor": {"id": p.id, "name": p.name},
                "observed": {**_tokens(i, o), "sample_count": n} if n else None,
                "manual": _tokens(*manual) if manual else None,
                "default": _tokens(*default) if default else None,
                "used": _tokens(used.input, used.output),
                "source": used.source, "min_sample_count": estimates.MIN_SAMPLES,
            })
    return out


async def _model_exists(conn, model_id: str) -> None:
    if not (await conn.execute(select(models.c.id).where(models.c.id == model_id))).first():
        raise not_found()


@router.get("/admin/models/{model_id}/token-estimates", response_model=schemas.TokenEstimateList)
async def list_estimates(model_id: str, user: RowMapping = Depends(require_admin)) -> dict:
    """Token estimates of the model with each processor that uses a model.

    For the model details panel."""
    async with async_engine().connect() as conn:
        await _model_exists(conn, model_id)
        return {"items": await _estimates(conn, model_id)}


class EstimateBody(BaseModel):
    input_tokens_per_page: int = Field(ge=0)
    output_tokens_per_page: int = Field(ge=0)


@router.put("/admin/models/{model_id}/token-estimates/{processor_id}",
            response_model=schemas.TokenEstimate)
async def set_estimate(model_id: str, processor_id: str, body: EstimateBody,
                       user: RowMapping = Depends(require_admin)) -> dict:
    """Sets the admin's value, which estimates use until enough samples have been observed."""
    async with async_engine().begin() as conn:
        await _model_exists(conn, model_id)
        uses = (await conn.execute(select(processors.c.uses_model)
                                   .where(processors.c.id == processor_id))).scalar()
        if not uses:
            raise ApiError(422, "invalid_estimate", f"{processor_id} does not use a model")
        values = {"input_tokens_per_page": body.input_tokens_per_page,
                  "output_tokens_per_page": body.output_tokens_per_page, "updated_at": func.now()}
        stmt = upsert(processing_estimates).values(model_id=model_id, processor_id=processor_id,
                                                **values)
        await conn.execute(stmt.on_conflict_do_update(
            index_elements=[processing_estimates.c.model_id, processing_estimates.c.processor_id], set_=values))
        await audit(conn, user, "processing estimate",
                    f"{model_id} × {processor_id}: {body.input_tokens_per_page} in, "
                    f"{body.output_tokens_per_page} out per page")
        return (await _estimates(conn, model_id, processor_id))[0]


@router.delete("/admin/models/{model_id}/token-estimates/{processor_id}", status_code=204)
async def remove_estimate(model_id: str, processor_id: str,
                          user: RowMapping = Depends(require_admin)) -> None:
    """Removes the admin's value: estimates follow the observed value or the processor default."""
    async with async_engine().begin() as conn:
        result = await conn.execute(delete(processing_estimates).where(
            processing_estimates.c.model_id == model_id, processing_estimates.c.processor_id == processor_id))
        if result.rowcount == 0:
            raise not_found()
        await audit(conn, user, "processing estimate removed",
                    f"{model_id} × {processor_id}")
