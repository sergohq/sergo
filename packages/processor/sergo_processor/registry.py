"""What processors announce, which instances are alive, and which converter makes a rendition.

Only this module writes the `processors` and `processor_instances` tables. It does not decide what
runs a process job: the API finds that in its preset rules and passes it to queue.submit. It does
choose converters. A rule names only the format to read, and the system finds the `convert`
processor that makes that format from the original, so each document has one rendition per format.
"""

import logging
import mimetypes
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from sergo_processor.tables import processor_instances, processors

log = logging.getLogger(__name__)

# Three missed heartbeats (contract.HEARTBEAT is 60 seconds) mean the instance is down. A single
# beat can be lost to a brief DB outage.
STALE_SECONDS = 180
# An instance row with no heartbeat for this long is deleted. Until then it shows as offline.
PRUNE_AFTER = "1 day"


class NoProcessor(Exception):
    """Any routing failure. `str(exc)` is the reason, which the caller stores as the error of a
    failed job row."""


@dataclass(frozen=True)
class Announcement:
    """What one processor writes to the registry. Code fills in every field.

    `kind` is `read` (reads `input_formats` into chunks) or `convert` (turns `input_formats` into
    `output_format`). `options_schema` is the JSON Schema of the options and carries the defaults.
    """

    id: str
    version: str
    kind: str
    name: str
    input_formats: list[str]
    output_format: str | None = None
    description: str = ""
    options_schema: dict[str, Any] = field(default_factory=dict)
    uses_model: bool = False
    default_input_tokens_per_page: int | None = None
    default_output_tokens_per_page: int | None = None


# The columns code owns. announce() updates only these, so a restart never clears a column an
# admin owns.
CODE_COLUMNS = ("version", "kind", "name", "description", "input_formats", "output_format",
                "options_schema", "uses_model", "default_input_tokens_per_page",
                "default_output_tokens_per_page")


@dataclass(frozen=True)
class Instance:
    """One running process. Its id is hostname:pid, the same as `processor_jobs.claimed_by`."""

    id: str
    image: str
    processor_ids: list[str]
    slots: int


async def announce(
    db: AsyncEngine, items: Iterable[Announcement], image: str | None = None
) -> None:
    """Upserts the processors on startup, since a new image may have changed what they can do.

    `image` is the image that announced last: when several images serve one processor, the later
    one wins. Without it, the stored value is kept.
    """
    values = [{"id": a.id, "image": image, **{c: getattr(a, c) for c in CODE_COLUMNS}}
              for a in items]
    if not values:
        return
    stmt = insert(processors).values(values)
    async with db.begin() as conn:
        await conn.execute(
            stmt.on_conflict_do_update(
                index_elements=[processors.c.id],
                set_={
                    **{c: getattr(stmt.excluded, c) for c in CODE_COLUMNS},
                    "image": func.coalesce(stmt.excluded.image, processors.c.image),
                },
            )
        )
    log.info("announced %s", ", ".join(v["id"] for v in values))


async def heartbeat(db: AsyncEngine, instance: Instance) -> None:
    """Upserts the instance row and deletes other rows that have been silent for PRUNE_AFTER.

    It is an upsert so that an instance whose row was pruned (a laptop asleep for a day) comes
    back with its next beat.
    """
    stmt = insert(processor_instances).values(
        id=instance.id, image=instance.image, processor_ids=instance.processor_ids,
        slots=instance.slots,
    )
    async with db.begin() as conn:
        await conn.execute(
            stmt.on_conflict_do_update(
                index_elements=[processor_instances.c.id],
                set_={
                    "image": stmt.excluded.image,
                    "processor_ids": stmt.excluded.processor_ids,
                    "slots": stmt.excluded.slots,
                    "last_seen_at": func.now(),
                },
            )
        )
        await conn.execute(
            delete(processor_instances).where(
                processor_instances.c.last_seen_at < func.now() - text(f"interval '{PRUNE_AFTER}'")
            )
        )


async def leave(db: AsyncEngine, instance_id: str) -> None:
    """Deletes the instance row on a clean stop, so it shows as down at once."""
    async with db.begin() as conn:
        await conn.execute(
            delete(processor_instances).where(processor_instances.c.id == instance_id))


async def instances(conn: AsyncConnection) -> list[Any]:
    """Instances that are up or sent a heartbeat within PRUNE_AFTER, for the admin screen. `alive`
    is whether the last beat is within STALE_SECONDS. `running_count` is the number of jobs held
    now."""
    rows = await conn.execute(text(
        "SELECT i.id, i.image, i.processor_ids, i.slots, i.started_at, i.last_seen_at, "
        "       i.last_seen_at > now() - make_interval(secs => :stale) AS alive, "
        "       (SELECT count(*) FROM processor_jobs j "
        "        WHERE j.claimed_by = i.id AND j.status = 'running') AS running_count "
        "FROM processor_instances i ORDER BY i.image, i.id"), {"stale": STALE_SECONDS})
    return list(rows.mappings())


async def alive(conn: AsyncConnection) -> set[str]:
    """Ids of the processors served by an instance that is alive."""
    stale_before = func.now() - text(f"interval '{STALE_SECONDS} seconds'")
    rows = await conn.execute(
        select(func.unnest(processor_instances.c.processor_ids)).where(
            processor_instances.c.last_seen_at > stale_before
        )
    )
    return {r[0] for r in rows}


async def forget(conn: AsyncConnection, processor_id: str) -> None:
    """Deletes the `processors` row. Call queue.remove_processor instead: it also fails the jobs
    waiting for this processor."""
    await conn.execute(delete(processors).where(processors.c.id == processor_id))


def format_of(name: str, content_type: str | None) -> str:
    """The format of a document: its extension, lower case, without the dot. Falls back to
    `content_type` when the name has none."""
    stem, dot, ext = name.rpartition(".")
    if dot and stem and ext:
        return ext.lower()
    if content_type:
        guessed = mimetypes.guess_extension(content_type.split(";")[0].strip())
        if guessed:
            return guessed.lstrip(".").lower()
    raise NoProcessor(f"Cannot tell the format of {name!r}")


async def route_render(conn: AsyncConnection, ext: str, target: str) -> str:
    """The one converter that makes a `target` rendition from an `ext` original.

    Several candidates are narrowed to those that are alive. If more than one remains the routing
    is ambiguous and fails: there is no implicit rule such as alphabetical order. A sole converter
    is chosen even when it is down, and its render job waits as `queued`.
    """
    rows = await conn.execute(
        select(processors.c.id).where(
            processors.c.kind == "convert",
            processors.c.output_format == target,
            processors.c.input_formats.any(ext),
        )
    )
    candidates = {r.id for r in rows}
    if not candidates:
        raise NoProcessor(f"No conversion from .{ext} to .{target}")
    if len(candidates) > 1:
        candidates = (candidates & await alive(conn)) or candidates
    if len(candidates) > 1:
        raise NoProcessor(f"Ambiguous converter for .{ext}: {', '.join(sorted(candidates))}")
    return next(iter(candidates))


async def read_as_for(
    conn: AsyncConnection, processor_id: str, ext: str, read_as: str | None = None
) -> str | None:
    """What a `read` processor has to read for an `ext` original: None for the original itself,
    otherwise the rendition format.

    A given `read_as` (the value stored in a rule) is only checked. Without one, the answer is the
    original if the processor accepts it, else the one accepted format that a converter can make
    from `ext`. Zero or several such formats raise NoProcessor with the reason. The API calls
    this when it saves a rule.
    """
    row = (
        await conn.execute(
            select(processors.c.kind, processors.c.input_formats)
            .where(processors.c.id == processor_id)
        )
    ).first()
    if row is None:
        raise NoProcessor(f"Processor {processor_id} has not announced itself")
    if row.kind != "read":
        raise NoProcessor(f"{processor_id} converts files; it does not read them")
    inputs = list(row.input_formats)
    if read_as is not None and read_as != ext:
        if read_as not in inputs:
            raise NoProcessor(f"{processor_id} does not read .{read_as}")
        await route_render(conn, ext, read_as)
        return read_as
    if ext in inputs:
        return None
    if read_as == ext:
        raise NoProcessor(f"{processor_id} does not read .{ext}")
    found = []
    for target in inputs:
        try:
            await route_render(conn, ext, target)
            found.append(target)
        except NoProcessor:
            continue
    if len(found) != 1:
        reason = "no conversion" if not found else f"more than one way ({', '.join(found)})"
        raise NoProcessor(f"{processor_id} cannot read .{ext}: {reason}")
    return found[0]
