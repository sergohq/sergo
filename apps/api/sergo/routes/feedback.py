"""Feedback: thumbs up/down on search results. The signal is collected here, measuring is done
outside.

A row keeps the query, document, excerpt, page and verdict together with the ranking that search
used and the settings_fp of the index definition, so that "why did it come out like that" can
be reproduced later. No screen aggregates it: it leaves only through
`GET /admin/feedback/export` (JSONL), and shaping it into a dataset happens outside. A person
reads their own through `GET /me/feedback`, so that the console shows what they already
pressed when they come back and nothing is recorded twice.
"""

import json
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import RowMapping, delete, select

from .. import schemas
from ..access.enforcement import audit
from ..access.scope import shared_document_ids, visible_folder_ids
from ..core.db import async_engine, documents, feedback, users
from ..core.errors import ApiError, not_found
from ..core.ids import insert_new
from ..search import indexes
from .deps import current_user, require_admin

router = APIRouter(prefix="/v1")

class FeedbackBody(BaseModel):
    query: str
    document_id: str
    excerpt: str | None = None
    page: int | None = None
    verdict: Literal["up", "down"]
    ranking: dict | None = None  # the ranking that came in the search response, sent back as is


def _dict(r: RowMapping) -> dict:
    return {
        "id": r["id"],
        "query": r["query"],
        # The document name as it was when the feedback was left, so that what the verdict was
        # about survives the document's deletion.
        "document": {"id": r["document_id"], "name": r["document_name"]} if r["document_id"] else None,
        # The column is named quote; the API says excerpt, as search does.
        "excerpt": r["quote"],
        "page": r["page"],
        "verdict": r["verdict"],
        "ranking": r["ranking"],
        "settings_fp": r["settings_fp"],
        "created_by": {"username": r["by_username"], "name": r["by_name"]},
        "created_at": r["created_at"].astimezone().isoformat(),
    }


def _select():
    return (select(feedback, users.c.name.label("by_name"), users.c.username.label("by_username"))
            .join(users, users.c.id == feedback.c.created_by))


@router.post("/feedback", status_code=201, response_model=schemas.Feedback)
async def add_feedback(body: FeedbackBody, user: RowMapping = Depends(current_user)) -> dict:
    if not body.query.strip():
        raise ApiError(422, "query_required", "Feedback is about a query — send the one that was searched")
    async with async_engine().begin() as conn:
        doc = (await conn.execute(
            select(documents).where(documents.c.id == body.document_id, documents.c.deleted_at.is_(None))
        )).mappings().first()
        if not doc or (doc["folder_id"] not in await visible_folder_ids(conn, user["id"])
                       and doc["id"] not in await shared_document_ids(conn, user["id"])):
            raise not_found()
        excerpt = (body.excerpt or "").strip() or None
        # The same verdict from the same person for the same query and excerpt returns the
        # existing row: reopening the screen and pressing again must not count twice.
        same = (await conn.execute(_select().where(
            feedback.c.created_by == user["id"], feedback.c.query == body.query.strip(),
            feedback.c.document_id == doc["id"], feedback.c.verdict == body.verdict,
            feedback.c.quote.is_(None) if excerpt is None else feedback.c.quote == excerpt,
        ))).mappings().first()
        if same:
            return _dict(same)
        d = await indexes.the_def(conn)
        fid = await insert_new(conn, feedback, {
            "query": body.query.strip(),
            "document_id": doc["id"],
            "document_name": doc["name"],
            "quote": excerpt,
            "page": body.page,
            "verdict": body.verdict,
            "ranking": body.ranking,
            # The server stamps the fingerprint: a value sent by the console is not trusted.
            "settings_fp": d.settings_fp,
            "created_by": user["id"],
        })
        await audit(conn, user, f"feedback {body.verdict}", f'"{body.query.strip()}" → {doc["name"]}')
        row = (await conn.execute(_select().where(feedback.c.id == fid))).mappings().first()
        return _dict(row)


@router.get("/me/feedback", response_model=schemas.FeedbackList)
async def my_feedback(query: str | None = None, document_id: str | None = None,
                      user: RowMapping = Depends(current_user)) -> dict:
    """Returns the feedback I left for one query (search screen) or one document (document screen).

    Refused when neither is given: the whole list is not served."""
    if not (query or "").strip() and not document_id:
        raise ApiError(422, "query_or_document", "Ask for one query or one document")
    q = _select().where(feedback.c.created_by == user["id"])
    if (query or "").strip():
        q = q.where(feedback.c.query == query.strip())
    if document_id:
        q = q.where(feedback.c.document_id == document_id)
    async with async_engine().connect() as conn:
        rows = (await conn.execute(q.order_by(feedback.c.created_at))).mappings().all()
    return {"items": [_dict(r) for r in rows]}


@router.delete("/feedback/{feedback_id}", status_code=204)
async def remove_feedback(feedback_id: str, user: RowMapping = Depends(current_user)) -> None:
    """Takes feedback back. Only the person who left it may.

    Anyone else gets 404: missing and forbidden are not told apart."""
    async with async_engine().begin() as conn:
        row = (await conn.execute(select(feedback).where(feedback.c.id == feedback_id))).mappings().first()
        if not row or row["created_by"] != user["id"]:
            raise not_found()
        await conn.execute(delete(feedback).where(feedback.c.id == feedback_id))
        await audit(conn, user, "feedback removed", f'"{row["query"]}"')


@router.get("/admin/feedback/export")
async def export_feedback(since: datetime | None = None, verdict: Literal["up", "down"] | None = None,
                          user: RowMapping = Depends(require_admin)) -> StreamingResponse:
    """Exports feedback as JSONL, one item per line: what outside tools build gold sets from."""
    q = _select().order_by(feedback.c.created_at)
    if since is not None:
        q = q.where(feedback.c.created_at >= since)
    if verdict is not None:
        q = q.where(feedback.c.verdict == verdict)
    async with async_engine().connect() as conn:
        rows = (await conn.execute(q)).mappings().all()
    body = "".join(json.dumps(_dict(r), ensure_ascii=False) + "\n" for r in rows)
    return StreamingResponse(iter([body]), media_type="application/x-ndjson")
