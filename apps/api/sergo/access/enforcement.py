"""Where permissions are actually enforced.

A console session token and an agent's key pass through the same place. The principal is resolved
to a set of folder ids (`resolve_scope`), intersected with the request filter, and search results
are limited to that scope. The audit log is written here too: the point of enforcement is the
point of record.

The scope is passed to sergo_search as a filter and applied inside the index (`_index_filters`),
so chunks outside the scope cannot fill the top ranks and leave too few results. After the hits
come back they are checked once more against the document's folder and Trash: the folder on a
chunk is a copy that follows moves, and the chunks of a document in Trash stay in the index
through the retention period.
"""

from collections.abc import Mapping
from typing import Any

from sqlalchemy import insert, or_, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from sergo_search import IndexDef, retrieval
from sergo_search import indexes as search_indexes
from sergo_search.errors import ConfigError, NotBuilt

from ..core.db import agent_key_scope, audit_log, documents, search_runtime
from ..core.errors import ApiError
from ..search import indexes
from .principal import Principal
from .scope import (
    descendant_folder_ids,
    folder_path_for,
    key_folder_path,
    shared_document_ids,
    visible_folder_ids,
)

# Hits are chunks, collapsed to one result per document, so filling the requested number of
# documents takes more chunks than that.
OVERFETCH = 5
TOP_MAX = 50  # where the console's "Show more" ends: more is too much for one page
# How deep `offset` can go. The definition's fetch and rerank.candidates usually end the results
# before this.
OFFSET_MAX = 150
MORE_PASSAGES = 3  # passages of the same document shown next to its best one


async def audit(
    conn: AsyncConnection, actor: Principal | Mapping[str, Any], action: str, target: str,
    end_user: str | None = None, detail: dict | None = None,
) -> None:
    """Writes one audit row.

    actor is who acted: a person (a users row, or anything with id and name) or a Principal. For
    a key the row gets the key's id and its masked value, for a person their id and their name at
    that time. detail is the target in a machine-readable form.
    """
    if isinstance(actor, Principal):
        if actor.kind == "key":
            actor_id, name = actor.key["id"], actor.key["masked"]
        else:
            actor_id, name = actor.user["id"], actor.user["name"]
    else:
        actor_id, name = actor["id"], actor["name"]
    await conn.execute(insert(audit_log).values(
        actor_id=actor_id, actor=name, action=action, target=target, end_user=end_user, detail=detail))


def counted(n: int, word: str) -> str:
    """Returns a count with its noun for audit and error text: "1 result", "3 results".

    Only for words whose plural adds an s.
    """
    return f"{n} {word}{'' if n == 1 else 's'}"


async def resolve_scope(conn: AsyncConnection, p: Principal) -> tuple[set[str], set[str]]:
    """Resolves a principal to (folder ids, ids of single documents).

    Subfolders are expanded here.
    """
    if p.kind == "user":
        # What is visible through folders, plus documents shared on their own.
        return await visible_folder_ids(conn, p.user["id"]), await shared_document_ids(conn, p.user["id"])

    key = p.key
    if key["type"] == "agent":
        rows = (await conn.execute(
            select(agent_key_scope.c.kind, agent_key_scope.c.target_id)
            .where(agent_key_scope.c.agent_key_id == key["agent_key_id"])
        )).all()
        roots = [t for k, t in rows if k == "folder"]
        docs = {t for k, t in rows if k == "document"}
        return await descendant_folder_ids(conn, roots), docs

    # Personal key: everything its owner can read, shared documents included. A key narrowed to
    # folders gets the intersection only: narrowing picks folders, so single documents shared
    # with the owner are left out.
    folders = await visible_folder_ids(conn, key["user_id"])
    if key["folder_ids"]:
        folders &= await descendant_folder_ids(conn, key["folder_ids"])
        return folders, set()
    return folders, await shared_document_ids(conn, key["user_id"])


async def assert_document_visible(conn: AsyncConnection, p: Principal, doc_row) -> None:
    """Checks one document against the same scope resolution as search.

    A document outside the scope gets the same answer as one that does not exist.
    """
    folders, docs = await resolve_scope(conn, p)
    if doc_row["folder_id"] not in folders and doc_row["id"] not in docs:
        raise ApiError(
            404, "not_found",
            "Not found, or not yours to see — the two are deliberately indistinguishable",
        )


def _empty_scope(p: Principal) -> ApiError:
    return ApiError(
        422, "empty_scope",
        "This key's scope is empty. That's an error rather than zero results, "
        "so a broken scope can't look like a real answer. The account's manager can add folders "
        "to it"
        if p.kind == "key" else "No folder to search — an explicit error, not a quiet zero",
    )


async def _scope_for(conn: AsyncConnection, p: Principal, body: dict) -> tuple[dict, dict]:
    """Intersects the principal's scope with the request filter.

    The filter can narrow the scope but never widen it.
    """
    req_filter = body.get("filter") or {}
    scope_folders, scope_docs = await resolve_scope(conn, p)
    if not scope_folders and not scope_docs:
        raise _empty_scope(p)

    allowed_folders, allowed_docs, disjoint = scope_folders, scope_docs, False
    req_folders = set(req_filter.get("folder_ids") or [])
    if req_folders:
        allowed_folders = scope_folders & req_folders
        if scope_docs:
            rows = (await conn.execute(
                select(documents.c.id, documents.c.folder_id).where(documents.c.id.in_(scope_docs))
            )).all()
            allowed_docs = {d for d, f in rows if f in req_folders}
        else:
            allowed_docs = set()
        disjoint = not allowed_folders and not allowed_docs
    req_docs = set(req_filter.get("document_ids") or [])

    def n_of(count: int, noun: str) -> str:
        return f"{count} {noun}{'' if count == 1 else 's'}"

    detail = (
        (f"key scope — {n_of(len(scope_folders), 'folder')} (including children)"
         + (f" · {n_of(len(scope_docs), 'single document')}" if scope_docs else "")
         if p.kind == "key" else f"{n_of(len(scope_folders), 'folder')} you can read"
         + (f" · {n_of(len(scope_docs), 'file')} shared with you" if scope_docs else ""))
        + (f" → {len(allowed_folders)} after intersecting the filter" if req_folders else "")
    )
    scope = {"folders": allowed_folders, "documents": allowed_docs, "only_documents": req_docs,
             "disjoint": disjoint}
    return scope, {"name": "Scope", "detail": detail}


async def _index_filters(conn: AsyncConnection, scope: dict) -> retrieval.Filters:
    """Turns the scope into filters for the index.

    A chunk passes when it is in a readable folder or belongs to a document shared on its own
    (match="any"). When the request narrows to documents, the matching document ids are computed
    here: that condition is ANDed with the folder condition, which one Filters cannot express.
    """
    folders, docs = sorted(scope["folders"]), sorted(scope["documents"])
    if not scope["only_documents"]:
        if not docs:
            return retrieval.Filters(folder_ids=folders)
        if not folders:
            return retrieval.Filters(document_ids=docs)
        return retrieval.Filters(folder_ids=folders, document_ids=docs, match="any")
    q = select(documents.c.id).where(
        documents.c.deleted_at.is_(None),
        or_(documents.c.folder_id.in_(folders), documents.c.id.in_(docs)),
    )
    q = q.where(documents.c.id.in_(sorted(scope["only_documents"])))
    return retrieval.Filters(document_ids=sorted((await conn.execute(q)).scalars().all()))


async def _visible_chunks(conn: AsyncConnection, hits: list[retrieval.Hit], scope: dict) -> list[dict]:
    """Joins the hit chunks to their documents and drops those out of scope or in Trash.

    The rank order is kept.
    """
    if not hits:
        return []
    rows = (await conn.execute(text(
        "SELECT c.id, c.text, c.metadata, d.id AS document_id, d.name, d.folder_id "
        "FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE c.id = ANY(:ids) AND d.deleted_at IS NULL"
    ), {"ids": [h.chunk_id for h in hits]})).mappings().all()
    by_id = {r["id"]: r for r in rows}
    out = []
    for h in hits:
        r = by_id.get(h.chunk_id)
        if r is None:
            continue
        if r["folder_id"] not in scope["folders"] and r["document_id"] not in scope["documents"]:
            continue
        if scope["only_documents"] and r["document_id"] not in scope["only_documents"]:
            continue
        out.append({**r, "score": h.score, "detail": h.detail})
    return out


async def _named_def(conn: AsyncConnection, name: str) -> IndexDef:
    try:
        return await search_indexes.load(conn, name)
    except LookupError:
        raise ApiError(404, "not_found", f"No index definition {name}") from None


async def search(eng: AsyncEngine, p: Principal, body: dict, more: int = MORE_PASSAGES,
                 note: dict | None = None) -> dict:
    """Runs a search and records it in the audit log.

    Resolves the scope, gets the ranking from sergo_search, drops what is out of scope, and
    returns `limit` results starting at `offset`. The highest chunk of each document represents
    it, and up to `more` further chunks of the same document ride along (collapse). MCP ranks
    those by score again, together with the representatives. With group_by_document false in the
    body (the admin's evaluation) nothing is grouped and each chunk is a result. The next page
    runs the same search again and drops the front: with the same definition settings the
    ranking is the same, so no results are kept between calls. note is added to the audit detail
    (MCP's passage count and offset). A connection is held only while reading.
    """
    q = (body.get("query") or "").strip()
    top = max(1, min(int(body.get("limit") or 10), TOP_MAX))
    offset = max(0, min(int(body.get("offset") or 0), OFFSET_MAX))
    # One extra result tells whether there is a next page.
    want = offset + top + 1
    group = body.get("group_by_document", True)

    async with eng.connect() as conn:
        scope, scope_note = await _scope_for(conn, p, body)
        # Compare (admin): search with the named definition instead of the one in use.
        d = await (_named_def(conn, body["index"]) if body.get("index") else indexes.the_def(conn))
        filters = None if scope["disjoint"] else await _index_filters(conn, scope)

    results: list[dict] = []
    by_doc: dict[str, dict] = {}
    matched = {"lexical": 0, "dense": 0}
    if not scope["disjoint"]:
        try:
            hits = await retrieval.search(search_runtime(), d.id, q, top_k=want * OVERFETCH,
                                          filters=filters, overrides=body.get("overrides"))
        except ConfigError as exc:
            if not body.get("overrides"):
                raise
            raise ApiError(422, "invalid_overrides", str(exc)) from None
        except NotBuilt:
            if not body.get("index"):
                raise
            raise ApiError(409, "index_not_built", f"{d.id} isn't built yet") from None
        viewer_id = p.user["id"] if p.kind == "user" else None
        async with eng.connect() as conn:
            for r in await _visible_chunks(conn, hits, scope):
                # The backend attaches a rank per signal ({"ranks": {"lexical": 3, "dense": 1}}),
                # flattened here to "lexical_rank" and so on. Which signal found the chunk is
                # counted for "How this search ran" in the console.
                ranks = r["detail"].get("ranks") or {}
                matched["lexical"] += "lexical" in ranks
                matched["dense"] += "dense" in ranks
                meta = r["metadata"] or {}
                passage = {
                    "chunk_id": r["id"],
                    "excerpt": r["text"],
                    "page": meta.get("page"),
                    # The section heading of a docx, the slide title of a pptx.
                    "heading": meta.get("heading"),
                    # The text of this page is not enough: an agent can view the page itself.
                    "view_page_may_help": bool(meta.get("view")),
                    "scores": {"score": r["score"], **{f"{k}_rank": v for k, v in ranks.items()},
                               **{k: v for k, v in r["detail"].items() if isinstance(v, (int, float))}},
                }
                # An estimated page of a format without pages (docx, txt), not yet matched to the
                # PDF copy. Matching drops the mark from the whole document, so it goes on the
                # document.
                estimated = bool(meta.get("page_estimated"))
                # One result per document: its highest chunk represents it, and a few more of
                # the same document ride along.
                if group and (res := by_doc.get(r["document_id"])) is not None:
                    res["document"]["pages_estimated"] |= estimated
                    if len(res["passages"]) < more:
                        res["passages"].append(passage)
                    continue
                if len(results) >= want:
                    continue
                res = {
                    "document": {
                        "id": r["document_id"],
                        "name": r["name"],
                        # A key has no viewer: the root is always "<owner>'s documents".
                        "folder_path": await (folder_path_for(conn, r["folder_id"], viewer_id) if viewer_id
                                              else key_folder_path(conn, r["folder_id"])),
                        "pages_estimated": estimated,
                    },
                    **passage,
                    "passages": [],
                }
                by_doc[r["document_id"]] = res
                results.append(res)

    # A query that ran no search by meaning (no embedder, or weight 0) should not report a count
    # that is always "0 by meaning". Compare can change the weights through overrides, so this
    # looks at the settings of this query, not at the definition.
    try:
        meaning = (d.dense_embedder is not None
                   and retrieval.query_params(d, body.get("overrides")).dense.active)
    except ConfigError:
        meaning = False
    found = f"{_passages(matched['lexical'])} by keywords"
    if meaning:
        found += f" · {matched['dense']} by meaning"
    steps = [scope_note, {"name": "Index", "detail": f"{d.id} ({d.backend})"},
             {"name": "Matched", "detail": found}]

    more_after = len(results) > offset + top
    results = results[offset:offset + top]

    # Enough to run the same query again later against another definition. The result list
    # itself is not stored.
    flt = body.get("filter") or {}
    detail = {"query": q, "results": len(results), "limit": top, "index": d.id, "settings_fp": d.settings_fp,
              **({"offset": offset} if offset else {}), **(note or {}),
              **({"filter": {k: v for k, v in flt.items() if v}} if any(flt.values()) else {}),
              **({"overrides": body["overrides"]} if body.get("overrides") else {}),
              **({} if group else {"group_by_document": False})}

    # A later page says where it starts: "→ 10 results from 11".
    found_line = f'"{q}" → {counted(len(results), "result")}' + (f" from {offset + 1}" if offset else "")

    # Record before returning the results, in a transaction of its own. If the write fails, the
    # request fails too.
    async with eng.begin() as conn:
        if p.tried_by is not None:
            # A person tried the key from the console. It is recorded under their name, so that
            # it does not mix with what the key itself did.
            await audit(conn, p.tried_by, "search as agent key",
                        f'{found_line} ({p.key["agent_key_name"]})',
                        detail={**detail, "agent_key_id": p.key["agent_key_id"]})
        else:
            await audit(conn, p, "search" if p.via == "api" else f"{p.via} search",
                        # An install with one index ("default"): its name tells a reader nothing.
                        found_line + ("" if d.id == "default" else f" (index {d.id})"), p.end_user, detail)

    return {
        "results": results,
        "next_offset": offset + top if more_after else None,
        "steps": steps,
        "warnings": ["filter_outside_scope"] if scope["disjoint"] else [],
        "modes": ["lexical", "dense"] if meaning else ["lexical"],
    }


def _passages(n: int) -> str:
    return f"{n} {'passage' if n == 1 else 'passages'}"
