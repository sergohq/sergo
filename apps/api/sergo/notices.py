"""Notices: the ones admins write, and system notices computed from the current state.

Read and dismissed are not stored on the server: the console keeps them in the browser, per
person. So this module only works out what to show this person now. The id of a system notice
carries the level of the state (`storage-90`, then `storage-full`). A new level is a new id, so
the notice shows again even if the earlier one was dismissed.
"""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import RowMapping, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from .core.db import notices, users
from .core.errors import ApiError
from .documents import uploads
from .processing import credits

TITLE_MAX = 120
BODY_MAX = 2000
LABEL_MAX = 40
STORAGE_WARN = 0.9  # where the storage bar on the Account page turns red


def _iso(t: datetime | None) -> str | None:
    return t.astimezone().isoformat() if t else None


def check(values: dict[str, Any]) -> dict[str, Any]:
    """Cleans and validates the values of a create or an edit. Raises 422 when they are wrong.

    For an edit, pass the values merged with the current row.
    """
    out = dict(values)
    out["title"] = (out.get("title") or "").strip()
    out["body"] = (out.get("body") or "").strip()
    url = (out.get("link_url") or "").strip() or None
    label = (out.get("link_label") or "").strip() or None
    why = []
    if not out["title"]:
        why.append("Give it a title")
    elif len(out["title"]) > TITLE_MAX:
        why.append(f"Keep the title under {TITLE_MAX} characters")
    if len(out["body"]) > BODY_MAX:
        why.append(f"Keep the text under {BODY_MAX} characters")
    # Only a path in the console (/search) or an outside http(s) URL, so that something like
    # javascript: never becomes a link
    if url and not (url.startswith(("https://", "http://")) or (url.startswith("/") and not url.startswith("//"))):
        why.append("A link starts with https:// or, for a page in Sergo, with /")
    if label and len(label) > LABEL_MAX:
        why.append(f"Keep the link text under {LABEL_MAX} characters")
    starts, ends = out.get("starts_at"), out.get("ends_at")
    if starts and ends and ends <= starts:
        why.append("It has to end after it starts")
    if why:
        raise ApiError(422, "invalid_notice", "; ".join(why))
    out["link_url"] = url
    out["link_label"] = (label or "Learn more") if url else None
    return out


def admin_view(row: RowMapping) -> dict:
    return {
        "id": row["id"], "kind": row["kind"], "title": row["title"], "body": row["body"],
        "placement": row["placement"], "audience": row["audience"],
        "link_url": row["link_url"], "link_label": row["link_label"],
        "starts_at": _iso(row["starts_at"]), "ends_at": _iso(row["ends_at"]),
        "created_by": ({"username": row["author_username"], "name": row["author_name"]}
                       if row["author_username"] else None),
        "created_at": _iso(row["created_at"]),
    }


def with_author():
    """Returns a select of notice rows with their author.

    `created_by` points to the user by value, without an FK, so a notice outlives its author's
    row.
    """
    return (select(notices, users.c.username.label("author_username"), users.c.name.label("author_name"))
            .select_from(notices.outerjoin(users, users.c.id == notices.c.created_by)))


async def for_person(conn: AsyncConnection, user: RowMapping) -> list[dict]:
    """Returns what to show this person now.

    Ordered: not dismissible first, then warnings, then newest. The console's banner shows only
    the first.
    """
    now = datetime.now(timezone.utc)
    audiences = ["all", "admins"] if user["role"] == "admin" else ["all"]
    rows = (await conn.execute(with_author().where(
        notices.c.starts_at <= now,
        or_(notices.c.ends_at.is_(None), notices.c.ends_at > now),
        notices.c.audience.in_(audiences),
    ))).mappings().all()
    items = [{
        "id": r["id"], "kind": r["kind"], "title": r["title"], "body": r["body"],
        "placement": r["placement"], "link_url": r["link_url"], "link_label": r["link_label"],
        "dismissible": True,
        "created_by": ({"username": r["author_username"], "name": r["author_name"]}
                       if r["author_username"] else None),
        "starts_at": _iso(r["starts_at"]),
    } for r in rows]
    items += await _system(conn, user)
    items.sort(key=lambda n: n["starts_at"] or "", reverse=True)
    items.sort(key=lambda n: (n["dismissible"], n["kind"] != "warning"))
    return items


def _mb(n: int) -> str:
    """Formats bytes like the console's bytes(), so the number matches Storage on Account."""
    return f"{n / 1024 ** 2:.1f} MB"


async def _system(conn: AsyncConnection, user: RowMapping) -> list[dict]:
    out = []
    _, limit = await uploads.limits_for(conn, user)
    if limit:
        used = await uploads.used_bytes(conn, user["id"])
        trash = "Files in Trash count too — empty it to free up space."
        if used >= limit:
            out.append(_sys("storage-full", "Your storage is full",
                            f"New uploads won't go through until you free up space. {trash}",
                            "Open Trash", "/documents?view=trash", dismissible=False))
        elif used >= limit * STORAGE_WARN:
            out.append(_sys("storage-90", f"You've used {used * 100 // limit}% of your storage",
                            f"{_mb(used)} of {_mb(limit)}. {trash}", "Open Trash", "/documents?view=trash"))
    # AI processing is refused while the balance is negative. Dismissible, because some people
    # only use Basic
    acct = await credits.account(conn, user["id"])
    if acct["balance"] < 0:
        out.append(_sys("credits-negative", "Your credit balance is below zero",
                        "AI processing is paused until an admin adds credits. Processing without AI keeps "
                        "working.", "See credits", "/account"))
    return out


def _sys(nid: str, title: str, body: str, label: str, url: str, *, dismissible: bool = True) -> dict:
    return {"id": nid, "kind": "warning", "title": title, "body": body, "placement": "banner",
            "link_url": url, "link_label": label, "dismissible": dismissible, "created_by": None,
            "starts_at": None}
