"""Processing presets and rules: an admin makes the choices that users see.

A rule points to one of the reading processors that the containers registered, and its options
are validated on save against the JSON Schema that processor registered. A processing job
copies what it needs when it is queued, so a change here leaves queued jobs running as they
were.

For the presets the installation suggests (preset_defaults), the DB keeps only what differs
from the default: saving a value equal to the default removes the row, and the default applies
again. A deleted one is kept as `removed`, so that an upgrade does not bring it back, and
"Use the default" clears the edits.
"""

import re
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping, delete, insert, select, update
from sqlalchemy.dialects.postgresql import insert as upsert

from sergo_processor import registry
from sergo_processor.registry import NoProcessor

from ... import schemas
from ...access.enforcement import audit
from ...core.db import async_engine, processing_preset_rules, processing_presets, processors
from ...core.errors import ApiError, not_found
from ...processing import preset_defaults, presets
from ..deps import require_admin

router = APIRouter(prefix="/v1")

ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
FMT = re.compile(r"^[a-z0-9]+$")
PRESET = processing_presets.c


def _bad(message: str) -> ApiError:
    return ApiError(422, "invalid_preset", message)


RULE = processing_preset_rules.c


def _rule_out(r: dict) -> dict:
    out = {k: v for k, v in r.items() if k not in ("processor_id", "processor_name")}
    out["processor"] = {"id": r["processor_id"], "name": r["processor_name"]}
    if out.get("default"):
        out["default"] = _rule_out(out["default"])
    return out


def preset_out(p: dict) -> dict:
    """Turns the internal shape (processor_id …) into the response shape."""
    return {**p, "rules": [_rule_out(r) for r in p["rules"]], "dropped": [_rule_out(r) for r in p["dropped"]]}


async def _one(conn, preset_id: str) -> dict:
    listed = await presets.preset_list(conn, include_removed=True)
    found = next((p for p in listed if p["id"] == preset_id), None)
    if found is None:
        raise not_found()
    return preset_out(found)


@router.get("/admin/presets", response_model=schemas.AdminPresetList)
async def list_presets(user: RowMapping = Depends(require_admin)) -> dict:
    async with async_engine().connect() as conn:
        listed = await presets.preset_list(conn, include_removed=True)
        return {"items": [preset_out(p) for p in listed]}


class PresetPatch(schemas.Patch):
    name: str = schemas.NOT_SENT
    description: str = schemas.NOT_SENT
    position: int = schemas.NOT_SENT
    availability: Literal["off", "admins", "all"] = schemas.NOT_SENT


class NewPreset(BaseModel):
    id: str
    name: str
    description: str = ""
    position: int = 0
    # By default a new preset starts out visible to admins only: open it to all after a trial.
    availability: Literal["off", "admins", "all"] = "admins"


@router.post("/admin/presets", status_code=201, response_model=schemas.AdminPreset)
async def create_preset(body: NewPreset, user: RowMapping = Depends(require_admin)) -> dict:
    if not ID.match(body.id):
        raise ApiError(422, "invalid_preset_id", "A preset id is lowercase letters, digits and dashes")
    if not body.name.strip():
        raise _bad("A preset needs a name")
    async with async_engine().begin() as conn:
        if body.id in preset_defaults.BY_ID:
            raise ApiError(409, "preset_exists", f"Preset {body.id} is one the install suggests — "
                           "restore it with Use the default")
        if (await conn.execute(select(PRESET.id).where(PRESET.id == body.id))).first():
            raise ApiError(409, "preset_exists", f"Preset {body.id} already exists")
        values = {**body.model_dump(), "name": body.name.strip()}
        await conn.execute(insert(processing_presets).values(values))
        await audit(conn, user, "processing preset created", body.id)
        return await _one(conn, body.id)


@router.patch("/admin/presets/{preset_id}", response_model=schemas.AdminPreset)
async def patch_preset(preset_id: str, body: PresetPatch,
                       user: RowMapping = Depends(require_admin)) -> dict:
    values = body.sent()
    if "name" in values:
        if not values["name"].strip():
            raise _bad("A preset needs a name")
        values["name"] = values["name"].strip()
    async with async_engine().begin() as conn:
        await _store(conn, preset_id, values)
        await audit(conn, user, "processing preset changed",
                    f"{preset_id}: {', '.join(f'{k}={v}' for k, v in values.items())}")
        return await _one(conn, preset_id)


@router.post("/admin/presets/{preset_id}/restore", response_model=schemas.AdminPreset)
async def restore_preset(preset_id: str, user: RowMapping = Depends(require_admin)) -> dict:
    """Brings back a deleted default preset. Its edits stay (use-default clears everything)."""
    if preset_id not in preset_defaults.BY_ID:
        raise _bad("Only a preset the install suggests can be brought back")
    async with async_engine().begin() as conn:
        await _store(conn, preset_id, {"removed": False})
        await audit(conn, user, "processing preset restored", preset_id)
        return await _one(conn, preset_id)


async def _store(conn, preset_id: str, values: dict) -> None:
    default = preset_defaults.BY_ID.get(preset_id)
    if default is not None and values:
        # A field equal to the default is stored as NULL: the default applies again.
        stored = {k: v if k == "removed" or v != getattr(default, k) else None
                  for k, v in values.items()}
        stmt = upsert(processing_presets).values(id=preset_id, **stored)
        await conn.execute(stmt.on_conflict_do_update(index_elements=[PRESET.id], set_=stored))
        await _tidy(conn, preset_id)
    elif values:
        result = await conn.execute(
            update(processing_presets).where(PRESET.id == preset_id).values(**values))
        if result.rowcount == 0:
            raise not_found()


async def _tidy(conn, preset_id: str) -> None:
    """Deletes the row of a default preset that has no edited field and no removed mark.

    What remains in the table is then exactly what an admin changed.
    """
    await conn.execute(delete(processing_presets).where(
        PRESET.id == preset_id, ~PRESET.removed,
        *[getattr(PRESET, f).is_(None) for f in preset_defaults.FIELDS]))


@router.delete("/admin/presets/{preset_id}", status_code=204)
async def remove_preset(preset_id: str, user: RowMapping = Depends(require_admin)) -> None:
    """Deletes a preset, together with its rules.

    Past processing jobs keep only the preset_id; the name is gone. For a person whose last
    choice it was, the confirm dialog preselects nothing. A preset the installation suggests
    is kept as `removed`, so that an upgrade does not bring it back: its name stays in the
    processing history, and "Use the default" brings it back."""
    async with async_engine().begin() as conn:
        if preset_id in preset_defaults.BY_ID:
            stmt = upsert(processing_presets).values(id=preset_id, removed=True)
            await conn.execute(stmt.on_conflict_do_update(index_elements=[PRESET.id],
                                                          set_={"removed": True}))
        else:
            result = await conn.execute(delete(processing_presets).where(PRESET.id == preset_id))
            if result.rowcount == 0:
                raise not_found()
            await conn.execute(delete(processing_preset_rules).where(RULE.preset_id == preset_id))
        await audit(conn, user, "processing preset removed", preset_id)


class UseDefault(BaseModel):
    """What goes back to the default.

    Without formats, the whole preset (fields, rules, removed mark); otherwise only the rules
    of those formats.
    """

    formats: list[str] | None = None


@router.post("/admin/presets/{preset_id}/use-default", response_model=schemas.AdminPreset)
async def use_default(preset_id: str, body: UseDefault,
                      user: RowMapping = Depends(require_admin)) -> dict:
    """Clears an admin's edits in favour of the values the installation suggests.

    From then on, new defaults that come with an upgrade apply again."""
    if preset_id not in preset_defaults.BY_ID:
        raise ApiError(422, "not_a_default", f"{preset_id} is not a preset the install suggests")
    async with async_engine().begin() as conn:
        rules = delete(processing_preset_rules).where(RULE.preset_id == preset_id)
        if body.formats is None:
            await conn.execute(rules)
            await conn.execute(delete(processing_presets).where(PRESET.id == preset_id))
        else:
            await conn.execute(rules.where(RULE.format.in_([f.lower() for f in body.formats])))
        await audit(conn, user, "processing preset back to default",
                    preset_id + (f": {', '.join(body.formats)}" if body.formats else ""))
        return await _one(conn, preset_id)


class RuleBody(BaseModel):
    """Formats that are processed the same way. Stored as one row per format."""

    formats: list[str] = Field(min_length=1)
    read_as: str | None = None
    processor_id: str
    options: dict = Field(default_factory=dict)


class RulesBody(BaseModel):
    rules: list[RuleBody]


async def _check(conn, rule: RuleBody) -> list[dict]:
    """Checks that a group of rules can be saved, and returns the rows to store (one per format).

    The reading processor has to be known. For every format it has to be able to read the
    original or read_as (with a converter to make it). The options have to fit the processor's
    schema. An empty read_as is decided per format: the original when the processor takes it,
    otherwise a format it takes that a converter can make."""
    fmt_in = rule.read_as.lower().lstrip(".") if rule.read_as else None
    formats = sorted({f.lower().lstrip(".") for f in rule.formats})
    if any(not FMT.match(f) for f in [*formats, *([fmt_in] if fmt_in else [])]):
        raise _bad("Formats are file extensions like pdf or docx")
    schema = (await conn.execute(
        select(processors.c.options_schema).where(processors.c.id == rule.processor_id))).scalar()
    rows = []
    for f in formats:
        try:
            read_as = await registry.read_as_for(conn, rule.processor_id, f, fmt_in)
        except NoProcessor as exc:
            raise _bad(str(exc)) from None
        rows.append({"format": f, "read_as": read_as, "processor_id": rule.processor_id,
                     "options": rule.options})
    if error := presets.options_error(rule.options, schema):
        raise _bad(f"Options for {rule.processor_id}: {error}")
    return rows


@router.put("/admin/presets/{preset_id}/rules", response_model=schemas.AdminPreset)
async def set_rules(preset_id: str, body: RulesBody,
                    user: RowMapping = Depends(require_admin)) -> dict:
    """Replaces the rules as a whole. A format that is in two groups is refused.

    For a preset the installation suggests, a format whose rule equals the default gets no row
    (the default applies), and a format that the default has but the request lacks is kept as
    `removed`. Saving back exactly what the console received then leaves only the edits."""
    default = preset_defaults.BY_ID.get(preset_id)
    async with async_engine().begin() as conn:
        if default is None and not (
                await conn.execute(select(PRESET.id).where(PRESET.id == preset_id))).first():
            raise not_found()
        rows: list[dict] = []
        for rule in body.rules:
            rows += await _check(conn, rule)
        seen: set[str] = set()
        for r in rows:
            if r["format"] in seen:
                raise _bad(f".{r['format']} is in more than one rule")
            seen.add(r["format"])
        await conn.execute(delete(processing_preset_rules).where(RULE.preset_id == preset_id))
        stored = rows
        if default is not None:
            stored = [r for r in rows if not presets.same_rule(default.rules.get(r["format"]), r)]
            stored += [{"format": f, "read_as": None, "processor_id": None, "options": {}, "removed": True}
                       for f in default.rules if f not in seen]
        if stored:
            await conn.execute(insert(processing_preset_rules).values(
                [{"preset_id": preset_id, "removed": False, **r} for r in stored]))
        await audit(conn, user, "processing rules",
                    f"{preset_id}: " + (", ".join(f"{r['format']} → {r['processor_id']}" for r in rows)
                                        or "cleared"))
        return await _one(conn, preset_id)
