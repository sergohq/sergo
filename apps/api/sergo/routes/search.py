from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import schemas
from ..access import enforcement
from ..access.principal import Principal
from ..core import ratelimit
from ..core.db import agent_key_managers, agent_keys, async_engine
from ..core.errors import ApiError, not_found
from ..public_api import CONSOLE_FIELD, SEARCH, errors
from .deps import current_principal

router = APIRouter(prefix="/v1")


class SearchFilter(BaseModel):
    folder_ids: list[str] = Field([], description="Only these folders, and the folders inside them")
    document_ids: list[str] = Field([], description="Only these documents")


# Fields only the console uses: left out of the public HTTP API reference.
CONSOLE_ONLY = {CONSOLE_FIELD: True}


class SearchRequest(BaseModel):
    query: str = Field(description="What to look for — plain words or a question")
    limit: int = Field(10, description="How many documents to return, up to 50")
    offset: int = Field(0, ge=0, le=enforcement.OFFSET_MAX,
                        description="Skip this many documents — `next_offset` from the last response gives the "
                                    "next page")
    filter: SearchFilter | None = Field(None, description="Narrow the search. It can't reach past what the "
                                                          "key can read")
    # Console only: search with this agent key's scope. For a manager of that key or an admin.
    agent_key_id: str | None = Field(None, json_schema_extra=CONSOLE_ONLY)
    # Console, admins only: search this index definition instead of the one in use, with
    # these query settings and without saving them (the comparison in Search index).
    index: str | None = Field(None, json_schema_extra=CONSOLE_ONLY)
    overrides: dict | None = Field(None, json_schema_extra=CONSOLE_ONLY)
    # Admins only: when false, results are not grouped by document and `limit` chunks come
    # back in score order (for evaluation under the same conditions as offline ranking).
    group_by_document: bool = Field(True, json_schema_extra=CONSOLE_ONLY)


async def _as_agent(p: Principal, agent_key_id: str) -> Principal:
    """Lets a person preview what an agent gets.

    The key itself is not used, only its scope is borrowed. Paths show as the key sees them.
    """
    if p.kind != "user":
        raise ApiError(422, "as_agent_from_key", "Only a person can search as an agent key")
    async with async_engine().connect() as conn:
        ak = (await conn.execute(select(agent_keys).where(agent_keys.c.id == agent_key_id))).mappings().first()
        manages = ak is not None and (await conn.execute(select(agent_key_managers.c.user_id).where(
            agent_key_managers.c.agent_key_id == agent_key_id,
            agent_key_managers.c.user_id == p.user["id"]))).first()
    if not ak or not (manages or p.user["role"] == "admin"):
        raise not_found()
    key = {"type": "agent", "id": ak["id"], "masked": ak["name"], "access": "read", "agent_key_id": ak["id"],
           "agent_key_name": ak["name"], "user_id": None, "folder_ids": []}
    return Principal(kind="key", key=key, via="console", tried_by=p.user)


@router.post("/search", response_model=schemas.SearchResponse, tags=[SEARCH], summary="Search documents",
             responses=errors(422),
             description="Searches the text of the documents the key can read, and the file names. Returns the best "
                         "passage of each document, best first, with up to 3 more passages of the same document. "
                         "Each passage has its page, and its heading: the section heading in Word "
                         "files, the slide title in PowerPoint files. `next_offset` says where the next "
                         "page starts when there are more.\n\n"
                         "Only processed documents are searched — see `indexed` on a document.")
async def search(body: SearchRequest, p: Principal = Depends(current_principal)):
    # A token and a key go through the same assembly: there is one point of enforcement.
    if p.kind == "user" and p.user["role"] != "admin":
        ratelimit.SEARCH.take(p.user["id"])
    if (body.index or body.overrides or not body.group_by_document) and (
            p.kind != "user" or p.user["role"] != "admin"):
        raise ApiError(403, "admin_only",
                       "Only an admin can pick a definition or try search settings")
    if body.agent_key_id:
        p = await _as_agent(p, body.agent_key_id)
    return await enforcement.search(async_engine(), p, body.model_dump())
