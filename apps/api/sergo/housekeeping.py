"""Housekeeping: periodically clears what would otherwise grow without bound.

Expired trash, expired sessions, old audit rows (kept forever by default), and recounting stale
df statistics (indexes). It runs on a timer inside the api process. Everything it does is
idempotent, so several api processes can run it safely.

The `purge` command is for cleaning a dev stack: it deletes what test scripts created right away,
skipping the trash. The original files are on the api container's volume, so run it in there:
    docker compose exec -T api python -m sergo.housekeeping purge --folder <id> --document <id>
"""

import asyncio
import logging

import typer
from sqlalchemy import insert, text

from sergo_processor import queue

from .core import settings, storage
from .core.db import async_engine, audit_log
from .search import indexes

log = logging.getLogger(__name__)

EVERY_SECONDS = 600.0


async def purge_trash() -> None:
    """Deletes for good the documents and folders whose time in the trash has run out.

    There are no FKs between these tables, so the rows go in order: jobs, then `chunks` (a
    trigger takes them out of the index), then the original and rendition files, then
    `documents`. If the process dies between deleting the files and deleting the row, the row
    remains and the next sweep picks it up again.
    """
    eng = async_engine()
    async with eng.connect() as conn:
        days = (await settings.current(conn))["trash_days"]
        rows = (await conn.execute(text(
            "SELECT id, name, original_path FROM documents "
            "WHERE deleted_at IS NOT NULL AND deleted_at < now() - make_interval(days => :d)"),
            {"d": days})).mappings().all()
    for r in rows:
        await _purge_document(eng, r)
    await _purge_folders(eng, days)


async def _purge_document(eng, r, why: str = "retention expired") -> None:
    async with eng.begin() as conn:
        await queue.purge_document(conn, r["id"])
        await conn.execute(text("DELETE FROM chunks WHERE document_id = :id"), {"id": r["id"]})
    await asyncio.to_thread(storage.purge, r["id"])
    async with eng.begin() as conn:
        await conn.execute(text("DELETE FROM documents WHERE id = :id"), {"id": r["id"]})
        await conn.execute(insert(audit_log).values(
            actor="system", action=f"purged ({why})", target=r["name"]))
    log.info("purged %s", r["name"])


async def _purge_folders(eng, days: int) -> None:
    """Deletes folders whose time in the trash has run out.

    The documents below go first, one at a time, with their files and chunks, and then the folder
    row. Deleting the folder row first would let the FK cascade remove only the document rows and
    leave the original files and chunks behind.
    """
    async with eng.connect() as conn:
        tops = (await conn.execute(text(
            "SELECT id, name FROM folders "
            "WHERE deleted_at IS NOT NULL AND deleted_at < now() - make_interval(days => :d)"),
            {"d": days})).mappings().all()
    for f in tops:
        async with eng.connect() as conn:
            docs = (await conn.execute(text(
                """
                WITH RECURSIVE down (id) AS (
                    SELECT CAST(:f AS text) UNION ALL
                    SELECT c.id FROM folders c JOIN down ON c.parent_id = down.id
                )
                SELECT id, name, original_path FROM documents WHERE folder_id IN (SELECT id FROM down)
                """), {"f": f["id"]})).mappings().all()
        for r in docs:
            await _purge_document(eng, r)
        async with eng.begin() as conn:
            await conn.execute(text("DELETE FROM folders WHERE id = :id"), {"id": f["id"]})
            await conn.execute(insert(audit_log).values(
                actor="system", action="folder purged (retention expired)", target=f["name"]))
        log.info("purged folder %s", f["name"])


async def sweep() -> None:
    await purge_trash()
    await indexes.refresh_df_stats()
    await indexes.resume_builds()
    async with async_engine().begin() as conn:
        expired = (await conn.execute(text("DELETE FROM sessions WHERE expires_at < now()"))).rowcount
        # Links and codes sent by mail. They already stopped working, so this only clears the
        # rows. An unconfirmed sign-up goes away here, which frees its address to sign up again
        links = 0
        for table in ("signup_confirmations", "password_resets", "email_codes", "oauth_states"):
            gone = await conn.execute(text(f"DELETE FROM {table} WHERE expires_at < now()"))
            links += gone.rowcount
        old_audit = 0
        audit_days = (await settings.current(conn))["audit_days"]
        if audit_days:  # 0 keeps the audit log forever. Trimming it is an explicit choice
            old_audit = (await conn.execute(text(
                "DELETE FROM audit_log WHERE created_at < now() - make_interval(days => :d)"),
                {"d": audit_days})).rowcount
        # Parts are kept for each document's last two successful jobs only: they are what runs
        # are compared by, and the samples for observed estimates
        parts = await queue.prune_parts(conn)
        # Old values of rolled keys whose cutoff has passed. The key check already refuses them,
        # so this only clears the columns
        old_values = 0
        for table in ("agent_keys", "personal_keys"):
            old_values += (await conn.execute(text(
                f"UPDATE {table} SET previous_secret_hash = NULL, previous_masked = NULL, previous_expires_at = NULL, "
                "previous_last_used_at = NULL WHERE previous_expires_at <= now()"))).rowcount
    if expired or links or old_audit or parts or old_values:
        log.info("swept %d expired session(s) · %d expired email link(s) · %d old audit row(s)"
                 " · %d old part(s) · %d old key value(s)", expired, links, old_audit, parts, old_values)


async def purge_now(document_ids: list[str], folder_ids: list[str], why: str = "dev cleanup") -> tuple[int, int]:
    """Deletes the given documents and folders (with everything below them) for good, right away.

    It does not wait for the trash retention: this is for cleaning a dev stack and for Delete
    forever in the trash. The order is the same as purge_trash: documents one at a time (with
    jobs, chunks and files), then the folder rows. Subfolders go with the FK cascade. Returns
    (documents deleted, folders deleted).
    """
    eng = async_engine()
    async with eng.connect() as conn:
        docs = (await conn.execute(text(
            """
            WITH RECURSIVE down (id) AS (
                SELECT f.id FROM folders f WHERE f.id = ANY(:fids)
                UNION ALL
                SELECT c.id FROM folders c JOIN down ON c.parent_id = down.id
            )
            SELECT id, name, original_path FROM documents
            WHERE id = ANY(:dids) OR folder_id IN (SELECT id FROM down)
            """), {"fids": folder_ids, "dids": document_ids})).mappings().all()
    for r in docs:
        await _purge_document(eng, r, why=why)
    async with eng.begin() as conn:
        gone = (await conn.execute(text("DELETE FROM folders WHERE id = ANY(:fids) AND NOT personal"),
                                   {"fids": folder_ids})).rowcount
    return len(docs), gone


cli = typer.Typer(add_completion=False, no_args_is_help=True)


@cli.callback()
def main() -> None:
    """Housekeeping commands — the timed sweep runs inside the api process."""
    # Keeps `purge` a named command although it is the only one. Without a callback Typer
    # drops the name of a single command


@cli.command()
def purge(
    folder: list[str] = typer.Option([], "--folder", help="Folder id — everything under it goes too"),
    document: list[str] = typer.Option([], "--document", help="Document id"),
) -> None:
    """Delete documents and folders right away, skipping the trash. For cleaning a dev stack."""
    docs, folders = asyncio.run(purge_now(document, folder))
    print(f"purged {docs} document(s) and {folders} folder(s)")


if __name__ == "__main__":
    cli()
