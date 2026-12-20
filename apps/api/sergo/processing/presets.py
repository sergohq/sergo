"""Processing presets, rules and models: picks how a file is processed for queue.submit.

Processors do not read the preset or model tables. The api finds the rule for (preset, format),
lays the rule's options over the processor's defaults, attaches the chosen model when that
processor uses one, and passes it all as a queue.Work. The job keeps its own copy: if an admin
changes the rule or the model after the job was submitted, the job still runs with what it was
submitted with.

The preset in effect (`effective`) is the defaults the install suggests (preset_defaults, in
code) with the admin's changes (in the DB) laid over them. Fields and formats nobody touched
follow the new defaults after an upgrade, and what was changed stays.

Whether processing is paid is decided per row, not per preset. If the processor of the row's rule
has uses_model, the row goes through model, measurement, estimate and reservation; otherwise it
runs for free right away, even inside the same preset. A preset whose availability is admins is
shown only to admins and only they can approve with it: a place to try a new preset out of
sight. off means nobody can use it.
"""

import asyncio
import dataclasses
import json
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any

import jsonschema
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor import queue, registry
from sergo_processor.registry import NoProcessor
from sergo_processor.tables import processor_renditions

from ..core import storage
from ..core.db import documents, processing_preset_rules, processing_presets, processors
from . import preset_defaults
from .preset_defaults import FIELDS, Rule

PROC = processors.c
R = processor_renditions.c


def usable(availability: str, role: str | None) -> bool:
    """Returns whether the person can pick it: nobody when off, only admins when admins."""
    return availability == "all" or (availability == "admins" and role == "admin")


def format_of(name: str, content_type: str | None) -> str | None:
    """Returns the file's format: the extension in lowercase, without the dot.

    None when neither the name nor content_type tells it.
    """
    try:
        return registry.format_of(name, content_type)
    except NoProcessor:
        return None


def options_error(options: dict[str, Any], schema: dict[str, Any] | None) -> str | None:
    """Returns one line, "where — why", when the options do not fit the processor's schema.

    None when they fit.
    """
    try:
        jsonschema.validate(options, schema or {})
    except jsonschema.ValidationError as exc:
        where = "/".join(str(x) for x in exc.absolute_path) or "options"
        return f"{where} — {exc.message}"
    return None


def defaults_of(schema: dict[str, Any] | None) -> dict[str, Any]:
    """Returns the defaults in an options schema.

    The options a job carries are the rule's overrides laid over these.
    """
    props = (schema or {}).get("properties") or {}
    return {k: v["default"] for k, v in props.items() if isinstance(v, dict) and "default" in v}


# ── Presets in effect: the admin's changes over the defaults ─────────


@dataclass
class EffRule:
    """The rule of one format.

    source is default (as the install suggests), changed (an admin edited it) or custom (in a
    preset an admin made). default is the rule the install suggests: for a changed rule the admin
    screen shows it next to the current one.
    """

    processor_id: str
    read_as: str | None
    options: dict[str, Any]
    source: str
    default: Rule | None = None


@dataclass
class EffPreset:
    id: str
    name: str
    description: str
    position: int
    availability: str
    builtin: bool  # a preset the install suggests
    removed: bool = False  # a suggested preset that an admin deleted: hidden from users
    changed: list[str] = field(default_factory=list)  # fields that differ from the default
    rules: dict[str, EffRule] = field(default_factory=dict)
    # Formats the install suggests that an admin took out. "Use the default" brings them back.
    dropped: dict[str, Rule] = field(default_factory=dict)


def _same(rule: Rule, processor_id: str | None, read_as: str | None, options: dict | None) -> bool:
    return (rule.processor_id, rule.read_as, rule.options) == (processor_id, read_as, options or {})


def same_rule(rule: Rule | None, row: dict) -> bool:
    """Returns whether a format about to be saved equals the rule the install suggests.

    Compared on processor_id, read_as and options.
    """
    return rule is not None and _same(rule, row["processor_id"], row["read_as"], row["options"])


async def effective(conn: AsyncConnection) -> dict[str, EffPreset]:
    """Returns preset id → the preset in effect.

    A deleted built-in preset is included with `removed` set, so the admin screen can restore it.
    """
    rows = {r["id"]: r for r in (await conn.execute(select(processing_presets))).mappings()}
    out: dict[str, EffPreset] = {}
    for d in preset_defaults.PRESETS:
        row = rows.get(d.id) or {}
        values = {f: row[f] if row.get(f) is not None else getattr(d, f) for f in FIELDS}
        changed = [f for f in FIELDS if row.get(f) is not None and row[f] != getattr(d, f)]
        out[d.id] = EffPreset(d.id, **values, builtin=True, removed=bool(row.get("removed")),
                              changed=changed,
                              rules={f: EffRule(r.processor_id, r.read_as, dict(r.options), "default", r)
                                     for f, r in d.rules.items()})
    for pid, row in rows.items():
        if pid not in out:
            out[pid] = EffPreset(pid, **{f: row[f] for f in FIELDS}, builtin=False)
    for r in (await conn.execute(select(processing_preset_rules))).mappings():
        p = out.get(r["preset_id"])
        if p is None:
            continue
        default = preset_defaults.BY_ID[p.id].rules.get(r["format"]) if p.builtin else None
        if r["removed"]:
            p.rules.pop(r["format"], None)
            if default is not None:
                p.dropped[r["format"]] = default
            continue
        source = "custom" if not p.builtin else (
            "default" if default and _same(default, r["processor_id"], r["read_as"], r["options"])
            else "changed")
        p.rules[r["format"]] = EffRule(r["processor_id"], r["read_as"], dict(r["options"] or {}),
                                       source, default)
    return out


async def labels(conn: AsyncConnection) -> dict[str, str]:
    """Returns preset id → name, for the processing history.

    A deleted built-in preset keeps its name.
    """
    return {p.id: p.name for p in (await effective(conn)).values()}


# ── Plan and submit ────────────────────────────────────────────


@dataclass(frozen=True)
class Plan:
    """What one row will run with.

    work is what to submit, or None with the reason. uses_model says whether the row uses a
    model. The estimate is looked up by processor_id.
    """

    work: queue.Work | None
    reason: str
    preset_id: str | None = None
    processor_id: str | None = None
    uses_model: bool = False


async def plan_format(
    conn: AsyncConnection, preset_id: str, fmt: str, model: queue.ModelChoice | None = None,
    *, known: dict[str, EffPreset] | None = None,
) -> Plan:
    """Returns the plan for (preset, format).

    For a row that uses a model, a missing `model` gives a Plan with the reason and
    uses_model=True: that is how the caller learns a model is needed. When planning many
    documents at once, compute effective() once and pass it as `known`.

    If the rule's processor has not announced itself yet (the first start of a new version, whose
    defaults point to a new processor), the plan does not fail and follows the rule: the job
    waits as queued until that processor is up. Whether it uses a model is unknown, so the row
    counts as free. A processor that does use a model rejects a job without one, so nothing is
    spent.
    """
    preset = (known if known is not None else await effective(conn)).get(preset_id)
    if preset is None or preset.removed:
        return Plan(None, f"No processing preset {preset_id}", preset_id)
    if preset.availability == "off":
        return Plan(None, f"Processing preset {preset.name} is turned off", preset_id)
    rule = preset.rules.get(fmt)
    if rule is None:
        return Plan(None, f"{preset.name} can't read .{fmt}", preset_id)
    proc = (await conn.execute(
        select(PROC.uses_model, PROC.options_schema).where(PROC.id == rule.processor_id))).first()
    uses_model = bool(proc and proc.uses_model)
    if uses_model and model is None:
        return Plan(None, f"{preset.name} needs a model for .{fmt}", preset_id, rule.processor_id,
                    True)
    options = {**defaults_of(proc.options_schema if proc else None), **rule.options}
    work = queue.Work(rule.processor_id, rule.read_as, options, model if uses_model else None)
    return Plan(work, "", preset_id, rule.processor_id, uses_model)


async def with_options(conn: AsyncConnection, p: Plan, overrides: dict[str, Any]) -> Plan:
    """Changes the options of one file (the admin's processing dialog).

    The overrides are laid over the rule's values and checked against the processor's schema.
    Raises ValueError when they do not fit; the caller answers 422 with the document's name.
    """
    if not overrides or p.work is None:
        return p
    schema = (await conn.execute(
        select(PROC.options_schema).where(PROC.id == p.processor_id))).scalar()
    if error := options_error(overrides, schema):
        raise ValueError(error)
    work = dataclasses.replace(p.work, options={**p.work.options, **overrides})
    return dataclasses.replace(p, work=work)


async def plan(
    conn: AsyncConnection, document_id: str, preset_id: str, model: queue.ModelChoice | None = None,
    *, known: dict[str, EffPreset] | None = None,
) -> Plan:
    """Returns what the document will run with: plan_format for the document's format."""
    doc = (await conn.execute(
        select(documents.c.name, documents.c.content_type).where(documents.c.id == document_id)
    )).one()
    fmt = format_of(doc.name, doc.content_type)
    if fmt is None:
        return Plan(None, f"Cannot tell the format of {doc.name!r}", preset_id)
    return await plan_format(conn, preset_id, fmt, model, known=known)


async def submit(
    conn: AsyncConnection, document_id: str, p: Plan, billing: queue.Billing | None = None
) -> int:
    """Submits the document for processing.

    With nothing to run, a failed job row carries the reason. Raises queue.AlreadyProcessing when
    an earlier run has not ended. billing is the reservation of a row that uses a model: the
    caller locks the account row and decides it.
    """
    job_id = await queue.submit(
        conn, document_id, p.work, preset_id=p.preset_id, reason=p.reason or None,
        billing=billing if p.work and p.work.model else None,
    )
    if p.work is not None and p.work.read_as is None:
        await _copy_for_pages(conn, document_id)
    return job_id


# Formats read from the original. Processing one also requests a PDF copy, at low priority: the
# Original pane of the document screen and MCP view_page use it. For docx, once the copy exists
# the estimated pages of the chunks become the pages of the copy (sergo_processor.page_numbers);
# pptx has slide numbers from the start. On an install without a converter the request just
# fails.
COPY_FOR_PAGES = ("docx", "pptx")
# The convert-office release that also exports hidden slides. A pptx copy made before it lacks
# them, so after the first hidden slide its pages are off from the slide numbers.
HIDDEN_SLIDES_SINCE = (1, 1)


async def _copy_for_pages(conn: AsyncConnection, document_id: str) -> None:
    doc = (await conn.execute(
        select(documents.c.name, documents.c.content_type, documents.c.original_path)
        .where(documents.c.id == document_id)
    )).one()
    fmt = format_of(doc.name, doc.content_type)
    if fmt in COPY_FOR_PAGES:
        renew = fmt == "pptx" and await _copy_lacks_hidden_slides(conn, document_id,
                                                                   doc.original_path)
        await queue.request_rendition(conn, document_id, fmt, "pdf", speculative=True, renew=renew)


async def _copy_lacks_hidden_slides(conn: AsyncConnection, document_id: str, key: str) -> bool:
    """Returns whether a pptx copy from an old converter has fewer pages than the deck has slides.

    If so, the copy is made again. Chunks of a pptx read by Basic take slide numbers as pages,
    not the pages of the copy, so replacing the copy does not disturb them.
    """
    row = (await conn.execute(
        select(R.page_count, R.processor_version).where(R.document_id == document_id,
                                                        R.format == "pdf"))).first()
    if row is None or row.page_count is None or _release(row.processor_version) >= HIDDEN_SLIDES_SINCE:
        return False
    slides = await asyncio.to_thread(_slide_count, key)
    return slides is not None and slides != row.page_count


def _release(version: str | None) -> tuple[int, ...]:
    """Returns the leading numbers of a processor version: "1.0+lo25.2.3.2" → (1, 0).

    (0,) when the version is unknown.
    """
    try:
        return tuple(int(x) for x in (version or "").split("+")[0].split("."))
    except ValueError:
        return (0,)


def _slide_count(key: str) -> int | None:
    """Returns the number of entries in the slide list of presentation.xml.

    None when the file cannot be opened, which leaves the copy as it is.
    """
    try:
        with storage.local(key) as path, zipfile.ZipFile(path) as z:
            info = z.getinfo("ppt/presentation.xml")
            if info.file_size > 20 * 2**20:
                return None
            return len(re.findall(rb"<(?:\w+:)?sldId\b", z.read(info)))
    except (OSError, KeyError, zipfile.BadZipFile, ValueError):
        return None


async def preset_on(conn: AsyncConnection, preset_id: str, role: str | None = None) -> bool:
    """Returns whether processing can be approved with the preset.

    It must be on, and the person must be able to pick it. With role None, who asks is not
    checked.
    """
    p = (await effective(conn)).get(preset_id)
    return bool(p and not p.removed and p.availability != "off"
                and (role is None or usable(p.availability, role)))


async def preset_list(conn, *, enabled_only: bool = False, role: str | None = None,
                      include_removed: bool = False) -> list[dict]:
    """Returns the presets, each with its rules grouped by identical processing.

    With `role`, only the presets that person sees. include_removed adds deleted built-in presets
    (so the admin screen can restore them).

    A group is the formats that share (format to read, processor, options, source): the screen
    shows them as one row and edits them together. not_running: no live instance serves that
    processor (picking it is not blocked; jobs wait as queued). missing: the processor has never
    announced itself (jobs wait until it does). uses_model on a preset: whether any of its rules
    points to a processor that uses a model. source and default are for comparing with what the
    install suggests.
    """
    alive = await registry.alive(conn)
    procs = {p["id"]: p for p in (await conn.execute(
        select(PROC.id, PROC.name, PROC.uses_model, PROC.kind))).mappings()}
    out = []
    for p in sorted((await effective(conn)).values(), key=lambda p: (p.position, p.id)):
        if p.removed and not include_removed:
            continue
        if enabled_only and p.availability == "off":
            continue
        if role is not None and not usable(p.availability, role):
            continue
        groups: dict[tuple, dict] = {}
        for fmt, r in sorted(p.rules.items()):
            key = (r.read_as, r.processor_id, json.dumps(r.options, sort_keys=True), r.source,
                   _rule_key(r.default) if r.source == "changed" else None)
            if key not in groups:
                proc = procs.get(r.processor_id)
                groups[key] = {
                    "formats": [], "read_as": r.read_as, "processor_id": r.processor_id,
                    "processor_name": proc["name"] if proc else r.processor_id,
                    "uses_model": bool(proc and proc["uses_model"]),
                    "options": r.options,
                    "missing": proc is None,
                    "not_running": r.processor_id not in alive,
                    "source": r.source,
                    "default": _rule_out(r.default, procs) if r.source == "changed" else None,
                }
            groups[key]["formats"].append(fmt)
        dropped: dict[tuple, dict] = {}
        for fmt, r in sorted(p.dropped.items()):
            dropped.setdefault(_rule_key(r), {**_rule_out(r, procs), "formats": []})["formats"].append(fmt)
        out.append({
            "id": p.id, "name": p.name, "description": p.description, "position": p.position,
            "availability": p.availability,
            "uses_model": any(g["uses_model"] for g in groups.values()),
            "rules": list(groups.values()),
            "builtin": p.builtin, "removed": p.removed, "changed": p.changed,
            "dropped": list(dropped.values()),
        })
    return out


def _rule_key(r: Rule | None) -> tuple | None:
    return None if r is None else (r.read_as, r.processor_id, json.dumps(r.options, sort_keys=True))


def _rule_out(r: Rule, procs: dict) -> dict:
    proc = procs.get(r.processor_id)
    return {"processor_id": r.processor_id, "read_as": r.read_as, "options": dict(r.options),
            "processor_name": proc["name"] if proc else r.processor_id}
