"""What processing can use: the presets and models available to a person.

Read by the console's confirm dialog and by callers that pick preset_id and model_id for an
upload through the API (personal keys). An agent key cannot upload, so to it these routes look
like not found. The last choice (last_used_id) is saved per person when they start processing
(users.preferences), and is None when it cannot be used now.
"""

from fastapi import APIRouter, Depends

from .. import schemas
from ..access.principal import Principal
from ..core.db import async_engine
from ..core.errors import not_found
from ..processing import ai_models, estimates, presets
from ..public_api import UPLOAD, errors
from .deps import current_principal

router = APIRouter(prefix="/v1")


def _person(p: Principal):
    if p.user is None:
        raise not_found()
    return p.user


def _last(user, key: str, usable: set[str]) -> str | None:
    last = ((user["preferences"] or {}).get("processing") or {}).get(key)
    return last if last in usable else None


@router.get("/presets", response_model=schemas.PresetList, tags=[UPLOAD], summary="List presets",
            responses=errors(404),
            description="The processing presets the key's owner can use, and what each does with each file type. "
                        "Send an `id` as `preset_id` when you upload. Personal keys only.")
async def list_presets(p: Principal = Depends(current_principal)) -> dict:
    user = _person(p)
    async with async_engine().connect() as conn:
        rows = await presets.preset_list(conn, enabled_only=True, role=user["role"])
    items = [{
        "id": r["id"], "name": r["name"], "description": r["description"],
        "availability": r["availability"], "uses_model": r["uses_model"],
        "rules": [{"formats": g["formats"], "read_as": g["read_as"],
                   "processor": {"id": g["processor_id"], "name": g["processor_name"]},
                   "uses_model": g["uses_model"], "options": g["options"], "missing": g["missing"],
                   "not_running": g["not_running"]}
                  for g in r["rules"]],
    } for r in rows]
    return {"items": items, "last_used_id": _last(user, "preset", {i["id"] for i in items})}


@router.get("/models", response_model=schemas.AiModelList, tags=[UPLOAD], summary="List models",
            responses=errors(404),
            description="The language models that presets can use, with their prices and the tokens per page "
                        "they are expected to use. Send an `id` as `model_id` when you upload a file a model "
                        "reads. Personal keys only.")
async def list_models(p: Principal = Depends(current_principal)) -> dict:
    """Lists the models that are turned on, only when a visible preset uses a model.

    Estimates come per processor that uses a model in the visible rules."""
    user = _person(p)
    async with async_engine().connect() as conn:
        rows = await presets.preset_list(conn, enabled_only=True, role=user["role"])
        paid = sorted({g["processor_id"] for r in rows for g in r["rules"] if g["uses_model"]})
        models = await ai_models.model_list(conn, enabled_only=True) if paid else []
        items = []
        for m in models:
            per = []
            for pid in paid:
                e = await estimates.per_page(conn, m["id"], pid)
                per.append({"processor_id": pid, "input_tokens_per_page": e.input,
                            "output_tokens_per_page": e.output, "source": e.source, "sample_count": e.samples})
            items.append({
                "id": m["id"], "name": m["name"],
                "provider": {"id": m["provider_id"], "name": m["provider_name"]},
                "external": m["external"], "vision": m["vision"],
                "input_price": m["input_price"], "output_price": m["output_price"], "estimates": per,
            })
    ids = {i["id"] for i in items}
    default = next((m["id"] for m in models if m["is_default"]), None)
    return {"items": items, "default_id": default if default in ids else None,
            "last_used_id": _last(user, "model", ids)}
