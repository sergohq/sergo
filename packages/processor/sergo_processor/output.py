"""Writes `chunks`: deletes a document's old chunks and upserts the new ones.

sergo_search owns the table, and its trigger records the changes in `unsynced_chunks`, so writing
here is enough for sync to embed and index them. `documents` is not modified.

A chunk's `folder_id` is a search filter (sergo_search.retrieval.Filters). It is the document's
folder at the moment of writing. When a document moves later, the API updates its chunks in the
same transaction.
"""

from dataclasses import replace

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor.split import Piece
from sergo_search.chunks import Chunk, upsert_chunks

NUL = "\x00"


def to_chunks(document_id: str, title: str, processor_id: str, pieces: list[Piece]) -> list[Chunk]:
    """Chunk rows with id `{document_id}:{seq:05d}`. Sorted ids give document order, and the first
    chunk with text is the preview.

    A piece without text (a page with only a picture) keeps its metadata but is skipped by every
    signal, so search never returns an empty passage."""
    rows = []
    for seq, piece in enumerate(pieces):
        empty = not piece.text.strip()
        rows.append(Chunk(
            id=f"{document_id}:{seq:05d}",
            document_id=document_id,
            text=piece.text,
            title=title,
            skip_lexical=empty, skip_dense=empty, skip_sparse=empty,
            metadata={**piece.metadata, "page": piece.page, "processor_id": processor_id},
        ))
    return rows


def strip_nul(pieces: list[Piece]) -> tuple[list[Piece], int]:
    """Removes NUL, which Postgres text cannot hold. Returns the pieces and how many had one."""
    cleaned, touched = [], 0
    for piece in pieces:
        if NUL in piece.text:
            touched += 1
            piece = Piece(piece.text.replace(NUL, ""), piece.page, piece.metadata)
        cleaned.append(piece)
    return cleaned, touched


async def write_chunks(conn: AsyncConnection, document_id: str, rows: list[Chunk]) -> int:
    """Replaces the document's chunks inside the caller's transaction, so it commits or rolls back
    together with finish().

    The folder and title (the document name) are read from the document row with FOR SHARE. That
    serializes with an API transaction moving or renaming the document: neither a stale folder or
    name is written after it, nor does its update miss chunks that do not exist yet. The name the
    job read at its start may have changed while it ran.
    """
    folder_id, name = (await conn.execute(
        text("SELECT folder_id, name FROM documents WHERE id = :d FOR SHARE"), {"d": document_id}
    )).one()
    await conn.execute(text("DELETE FROM chunks WHERE document_id = :d"), {"d": document_id})
    if not rows:
        return 0
    return await upsert_chunks(conn, [replace(r, folder_id=folder_id, title=name) for r in rows])
