"""File storage for the api: only what the api needs, on the same Store the processors use
(sergo_processor.storage).

Building keys and choosing the backend are in sergo_processor.storage. This module saves
uploads, fetches a file to local disk, serves files, and deletes them for good.
"""

import asyncio
from contextlib import AbstractContextManager, ExitStack
from functools import cache
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask

from sergo_processor.storage import Store, document_prefixes, open_store


@cache
def store() -> Store:
    return open_store()


def save(key: str, stream: BinaryIO, limit: int | None = None) -> int:
    """Writes to a new key only and returns the size.

    It fails when the key exists, so one upload never overwrites another's original. Over
    `limit` it raises TooLarge and leaves no oversized original behind.
    """
    return store().put(key, stream, limit=limit)


def local(key: str) -> AbstractContextManager[Path]:
    """Opens a stored file as a local path, for readers that need one (PDFium, zip).

    The path is valid only inside the with block. Call it inside to_thread.
    """
    return store().local(key)


# Types a browser may open in place: images and text, which cannot carry scripts, and PDF, which
# the viewer sandboxes. Everything else (html and svg included) loses its type and is served as
# a download only. Opened under the Content-Type the uploader chose, a script in it would run on
# the same origin as the console
INLINE_TYPES = {"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "text/plain"}
# Sent with every original, rendition and page response: the browser does not sniff the type,
# and even when opened as a document the file has no scripts, no forms and no origin
FILE_HEADERS = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"}


def served_as(media_type: str) -> tuple[str, str]:
    """Returns the (Content-Type, disposition) to serve.

    A type outside INLINE_TYPES becomes octet-stream and attachment.
    """
    base = media_type.split(";")[0].strip().lower()
    if base not in INLINE_TYPES:
        return "application/octet-stream", "attachment"
    return ("text/plain; charset=utf-8" if base == "text/plain" else base), "inline"


def disposition(kind: str, filename: str) -> str:
    """Builds Content-Disposition. A non-ASCII name goes in filename*, as FileResponse does it."""
    quoted = quote(filename)
    return f"{kind}; filename*=utf-8''{quoted}" if quoted != filename else f'{kind}; filename="{filename}"'


def bytes_response(data: bytes, media_type: str, filename: str, headers: dict[str, str] | None = None) -> Response:
    """Serves bytes built in memory (a page image, for example) by the rules of file_response."""
    served, kind = served_as(media_type)
    return Response(data, media_type=served, headers={
        **FILE_HEADERS, **(headers or {}), "Content-Disposition": disposition(kind, filename)})


async def file_response(key: str, media_type: str, filename: str) -> Response:
    """Serves a stored file.

    It is fetched to a local file so that FileResponse handles Range and the length. The local
    copy is released after the response has been sent.
    """
    served, kind = served_as(media_type)
    held = ExitStack()
    path = await asyncio.to_thread(held.enter_context, local(key))
    return FileResponse(path, media_type=served, filename=filename, headers=FILE_HEADERS,
                        content_disposition_type=kind, background=BackgroundTask(held.close))


def purge(document_id: str) -> None:
    """Deletes a document's original and all its renditions. Called only when deleting for good."""
    for prefix in document_prefixes(document_id):
        store().delete_prefix(prefix)
