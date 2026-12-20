"""sergo doctor: says why the server does not start.

Run:  docker compose run --rm api python -m sergo.doctor

Each failed check also says who can fix it.
"""

import asyncio
import sys
from dataclasses import dataclass

from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import OperationalError, ProgrammingError

from sergo_processor import registry
from sergo_search import indexes

from .core import config
from .core.db import async_engine, dispose, users


@dataclass
class Result:
    name: str
    ok: bool
    detail: str
    fix: str | None = None
    fixable_by: str | None = None


def check_postgres() -> Result:
    try:
        eng = create_engine(config.DATABASE_URL, connect_args={"connect_timeout": 5})
        with eng.connect() as conn:
            version = conn.scalar(text("show server_version"))
        return Result("postgres", True,
                      f"connected — {eng.url.render_as_string(hide_password=True)} (server {version})")
    except OperationalError as e:
        msg = str(e.orig or e)
        if "translate host name" in msg or "Connection refused" in msg:
            fix = "the postgres service is not up — docker compose ps · docker compose logs postgres"
        elif "password authentication" in msg:
            fix = "the credentials in SERGO_DATABASE_URL differ from POSTGRES_USER/PASSWORD in compose"
        elif "does not exist" in msg:
            fix = "no such database — POSTGRES_DB in compose differs from SERGO_DATABASE_URL"
        else:
            fix = "check docker compose logs postgres"
        return Result("postgres", False, msg.strip().splitlines()[0], fix, "admin")


def check_schema() -> Result:
    from .serve import alembic_config

    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    try:
        with create_engine(config.DATABASE_URL).connect() as conn:
            current = MigrationContext.configure(conn).get_current_revision()
    except OperationalError:
        return Result("schema", False, "cannot check — postgres is unreachable", "fix postgres first", "admin")
    if current == head:
        return Result("schema", True, f"head ({current})")
    return Result("schema", False, f"at {current} — head is {head}",
                  "startup runs the migrations — check that docker compose up restarts the api", "admin")


def check_admin() -> Result:
    try:
        with create_engine(config.DATABASE_URL).connect() as conn:
            n = conn.scalar(select(func.count()).select_from(users).where(users.c.role == "admin"))
    except (OperationalError, ProgrammingError):
        return Result("admin", False, "cannot check — no schema", "fix schema first", "admin")
    if n:
        return Result("admin", True, "there is an admin")
    return Result("admin", False, "no admin account",
                  "create it on the console's setup screen, open for 15 minutes after the api starts "
                  "(docker compose restart api opens it again), or run "
                  "docker compose exec api python -m sergo.users set-password admin",
                  "admin")


# Same threshold as the processor side: an instance that missed three heartbeats is down
STALE_SECONDS = registry.STALE_SECONDS


def check_processors() -> Result:
    """Checks what processors announced (`processors`) and the heartbeat of their instances.

    With none, uploads are still accepted and processing waits.
    """
    try:
        with create_engine(config.DATABASE_URL).connect() as conn:
            rows = conn.execute(text(
                "SELECT p.id, extract(epoch FROM now() - max(i.last_seen_at)) AS age "
                "FROM processors p LEFT JOIN processor_instances i ON p.id = ANY(i.processor_ids) "
                "GROUP BY p.id ORDER BY p.id"
            )).all()
    except (OperationalError, ProgrammingError):
        return Result("processors", False, "cannot check — no processors table", "fix schema first", "admin")
    if not rows:
        return Result("processors", False, "no processor has announced itself — uploads are accepted, processing waits",
                      "docker compose logs baseline-cpu baseline-io", "admin")
    stale = [f"{r.id} ({'no instance' if r.age is None else f'{int(r.age) // 60}m ago'})"
             for r in rows if r.age is None or r.age > STALE_SECONDS]
    detail = " · ".join(r.id for r in rows)
    if stale:
        return Result("processors", False, f"{detail} — stopped answering: {', '.join(stale)}",
                      "that container is not up or died — jobs routed to it wait", "admin")
    return Result("processors", True, detail)


async def check_index() -> Result:
    """Checks that the index definitions exist and that each has a built index to serve."""
    try:
        async with async_engine().connect() as conn:
            defs = await indexes.load_all(conn)
    except (OperationalError, ProgrammingError):
        return Result("index", False, "cannot check — no index_defs", "fix schema first", "admin")
    if not defs:
        return Result("index", False, "no index definition", "bootstrap seeds one — docker compose logs api", "admin")
    bad = [d.id for d in defs if d.status == "unbuilt"]
    stale = [d.id for d in defs if d.status == "needs_rebuild"]
    detail = " · ".join(f"{d.id} ({d.backend}) → {d.applied_index_fp or 'not built'}"
                        for d in defs)
    if bad:
        return Result("index", False, detail, f"rebuild pending for {', '.join(bad)} — POST /admin/indexes/{{name}}/rebuild", "admin")
    if stale:
        return Result("index", False, f"{detail} — settings changed: {', '.join(stale)}",
                      "search answers from the old index until you rebuild", "admin")
    return Result("index", True, detail)


def check_queue() -> Result:
    """Counts jobs by status, and expired leases.

    Counting `running` alone would hide a processor that died holding a job.
    """
    try:
        with create_engine(config.DATABASE_URL).connect() as conn:
            rows = conn.execute(text("SELECT status, count(*) FROM processor_jobs GROUP BY status")).all()
            expired = conn.scalar(text(
                "SELECT count(*) FROM processor_jobs WHERE status = 'running' AND lease_until < now()"))
    except (OperationalError, ProgrammingError):
        return Result("queue", False, "cannot check — no processor_jobs table", "fix schema first", "admin")
    by = {s: n for s, n in rows}
    detail = " · ".join(f"{s} {n}" for s, n in sorted(by.items())) or "empty"
    if expired:
        return Result("queue", False, f"{detail} — {expired} lease(s) expired",
                      "a processor died holding a job — a live one reclaims it on its next poll", "admin")
    if by.get("failed"):
        return Result("queue", False, detail, "there are failed jobs — the document screen shows why", "admin")
    return Result("queue", True, detail)


def check_credits() -> Result:
    """Checks that each account row equals the sum of its ledger.

    The account row is a cache, so a difference means something changed it without a ledger line.
    """
    try:
        with create_engine(config.DATABASE_URL).connect() as conn:
            off = conn.execute(text(
                "SELECT a.user_id FROM credit_accounts a LEFT JOIN ("
                "  SELECT user_id, sum(delta_balance) AS b, sum(delta_reserved) AS r "
                "  FROM credit_entries GROUP BY user_id) e ON e.user_id = a.user_id "
                "WHERE a.balance <> coalesce(e.b, 0) OR a.reserved <> coalesce(e.r, 0)")).scalars().all()
            pending = conn.scalar(text(
                "SELECT count(*) FROM processor_jobs WHERE billed_to IS NOT NULL AND settled_at IS NULL"))
    except (OperationalError, ProgrammingError):
        return Result("credits", False, "cannot check — no credit tables", "fix schema first", "admin")
    if off:
        return Result("credits", False, f"{len(off)} account(s) differ from the ledger: {', '.join(off[:5])}",
                      "the account row was changed without a ledger line — find it before granting more", "admin")
    return Result("credits", True, f"accounts match the ledger · {pending} job(s) not settled yet")


async def main() -> int:
    print("sergo doctor — startup diagnosis\n")
    results = [
        check_postgres(),
        check_schema(),
        check_admin(),
        check_processors(),
        await check_index(),
        check_queue(),
        check_credits(),
    ]
    for r in results:
        mark = "ok  " if r.ok else "fail"
        print(f"[{mark}] {r.name:<10} {r.detail}")
        if not r.ok and r.fix:
            print(f"       → {r.fix} (fixable_by: {r.fixable_by})")
    await dispose()

    failed = [r for r in results if not r.ok]
    print()
    if failed:
        print(f"{len(failed)} check(s) failed — work down the list from the top.")
        return 1
    print("all clear — if it still does not work, docker compose logs api.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
