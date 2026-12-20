"""Upload limits: the size of one file, and the storage total per person.

The total is the size of the originals a person uploaded (`documents.uploaded_by`). Files in the
trash count too, because they use disk until they are deleted for good. Renditions and chunks do
not count. An admin has no storage total, only the file limit.
"""

import json

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection

from ..core import settings
from ..core.db import async_engine
from ..core.errors import ApiError

MB = 1024 * 1024
# Content-Length also covers the multipart headers and the other fields. A request is refused
# before its body is read only when it is over the limit by more than this
SLACK = 64 * 1024


def _mb(n: int) -> str:
    return f"{n / MB:,.1f}".removesuffix(".0") + " MB"


def file_too_large(limit: int) -> ApiError:
    return ApiError(413, "file_too_large", f"This file is larger than {_mb(limit)}, the most one file can be")


def storage_full(used: int, limit: int) -> ApiError:
    return ApiError(413, "storage_full",
                    f"Not enough room — {_mb(used)} of your {_mb(limit)} is used, trash included. "
                    "Delete files and remove them from the trash for good to make room")


async def used_bytes(conn: AsyncConnection, user_id: str) -> int:
    return (await conn.execute(text(
        "SELECT coalesce(sum(size_bytes), 0) FROM documents WHERE uploaded_by = :u"), {"u": user_id})).scalar()


async def limits_for(conn: AsyncConnection, user: RowMapping) -> tuple[int, int | None]:
    """Returns (limit for one file, storage total for this person or None), in bytes."""
    values = await settings.current(conn)
    total = values["user_storage_mb"]
    return values["max_file_mb"] * MB, (total * MB if total and user["role"] != "admin" else None)


async def room_for(conn: AsyncConnection, user: RowMapping, size: int | None) -> tuple[int, int | None]:
    """Checks the limits before an upload and raises 413 when it would go over.

    Returns (file limit, room left or None without a storage total). The write is cut off at
    the smaller of the two. With a storage total, uploads by the same person are serialized
    until the end of the transaction, so two of them cannot see the same room and both overshoot.
    """
    max_file, total = await limits_for(conn, user)
    if size is not None and size > max_file:
        raise file_too_large(max_file)
    if total is None:
        return max_file, None
    await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"storage:{user['id']}"})
    used = await used_bytes(conn, user["id"])
    if size is not None and used + size > total:
        raise storage_full(used, total)
    return max_file, total - used


class EarlySizeCheck:
    """Answers 413 before reading the body when the Content-Length of POST /v1/documents is over
    the file limit.

    By the time a request reaches the route, Starlette has spooled the whole multipart body to a
    temporary file, using container disk beyond the limit. The exact check (storage total, real
    size) is the route's.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"] == "/v1/documents":
            length = dict(scope["headers"]).get(b"content-length")
            if length and length.isdigit():
                async with async_engine().connect() as conn:
                    max_file = (await settings.current(conn))["max_file_mb"] * MB
                if int(length) > max_file + SLACK:
                    err = file_too_large(max_file)
                    body = json.dumps({"code": err.code, "message": err.message}).encode()
                    await send({"type": "http.response.start", "status": 413, "headers": [
                        (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                        (b"connection", b"close")]})
                    await send({"type": "http.response.body", "body": body})
                    return
        await self.app(scope, receive, send)
