"""The MCP surface (/mcp): where an AI app searches and reads documents with an agent key.

Permissions are not checked separately here. The key is verified by the same `key_principal` as
the API, search goes through `enforcement.search`, and documents through the functions of
`sergo.documents` that the routes call. So a key's scope and its revocation apply exactly as they
do on the API.

Each key has to present itself under its own name and introduction (its description and the
folders it reads), or a model cannot tell when to use this MCP server. The SDK's server fixes the
name and introduction at construction, so a server is built for the key on every request,
answers once without connection state (stateless), and is dropped. Several api processes can run
side by side.

Personal keys are not accepted: their scope is "everything that person can see", and there is
nothing to introduce.
"""

import base64
import json
from typing import Any

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from sqlalchemy import func, select
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from .access import enforcement
from .access.principal import Principal, bearer, key_principal
from .access.scope import descendant_folder_ids, key_folder_path
from .core import VERSION
from .core.db import agent_key_scope, agent_keys, async_engine, documents, folders
from .core.errors import ApiError
from .documents import page_view, reading, state
from .documents.lookup import load_visible, scope_query

TOP_MAX = 20  # the most excerpts one search call returns
OFFSET_MAX = 80  # how deep search can page; the definition's candidates usually end sooner
LIST_MAX = 100
TEXT_CAP = 24000  # characters read_document returns without `page`; the rest is read by page


def _error(e: ApiError) -> JSONResponse:
    # A failure before MCP starts (authentication, rate limit) answers in the API's shape, not
    # as JSON-RPC.
    return JSONResponse({"code": e.code, "message": e.message}, status_code=e.status, headers=e.headers)


async def _agent(request: Request) -> tuple[Principal, dict]:
    """Resolves the key to (principal, the agent key's name, description and folders).

    Anything but an agent key is refused.
    """
    token = bearer(request)
    if not token.startswith("sgk_"):
        raise ApiError(401, "no_auth", "MCP takes an agent key (sgk_s_…) in the Authorization header")
    p = await key_principal(request, token)
    if p.key["type"] != "agent":
        raise ApiError(403, "personal_key",
                       "Personal keys work with the API only — make a key for an agent to use MCP")
    p.via = "mcp"
    async with async_engine().connect() as conn:
        acc = (await conn.execute(select(agent_keys).where(agent_keys.c.id == p.key["agent_key_id"]))).mappings().first()
        roots = [r[0] for r in await conn.execute(
            select(agent_key_scope.c.target_id).where(
                agent_key_scope.c.agent_key_id == acc["id"], agent_key_scope.c.kind == "folder"))]
        # Names of the folders the key holds, not their paths: the first part of a path is the
        # owner's personal root (a person's name), and "My documents" and "Shared with me" depend
        # on a viewer, which means nothing to an agent.
        tops = [r[0] for r in await conn.execute(
            select(folders.c.name).where(folders.c.id.in_(roots), folders.c.deleted_at.is_(None))
            .order_by(folders.c.name))] if roots else []
        # Narrowing takes folders by name (or path), only among the folders the key reads,
        # subfolders included.
        under = await descendant_folder_ids(conn, roots)
        rows = (await conn.execute(
            select(folders.c.id, folders.c.name, folders.c.parent_id)
            .where(folders.c.id.in_(under), folders.c.deleted_at.is_(None))
        )).mappings().all() if under else []
        # The path parts above each top folder, so that the `folder_path` value of a result
        # ("<owner>'s documents/…") is accepted as it is.
        above = {fid: (await key_folder_path(conn, fid)).split("/")[:-1] for fid in roots}
    return p, {"name": acc["name"], "description": acc["description"], "tops": tops,
               "folder_names": {r["id"]: r["name"] for r in rows},
               "folder_parents": {r["id"]: r["parent_id"] for r in rows}, "above_tops": above}


def _about(a: dict) -> str:
    """Builds the introduction a model gets on connecting: what this is about and how to use it.

    The readable scope is not in it. What the documents are about is said by the description,
    and the folder names are given where they are used (the `folders` argument of search).
    """
    lines = [
        f"{a['name']} — a document store you can search.",
        a["description"] or "",
        ("Use `search` first; it returns the best-matching excerpts, grouped by document. "
         "Use `read_document` with an id from this server's `search` to read more of one "
         "document — a page, the pages around an excerpt, or the whole. "
         "Use `list_documents` to see what is here without searching, or when a search finds nothing. "
         "Use `view_page` to look at a page as a picture when its text is missing or a table, "
         "chart or figure matters — it costs more tokens than text."),
    ]
    return "\n".join(line for line in lines if line)


def _tools(a: dict) -> list[types.Tool]:
    # Clients that ignore the server introduction still show tool descriptions to the model, so
    # the name and description go here as well. The description's final period is stripped
    # before joining, or the text would read "questions..".
    what = f"{a['name']}: {a['description'].rstrip('. ')}" if a["description"] else a["name"]
    return [
        types.Tool(
            name="search",
            description=f"Search {what}. Returns the best-matching excerpts — at most half of "
                        "them from one document — grouped by document, with the "
                        "document id, name and folder path, and each excerpt's page (and heading: "
                        "the section in Word files, the slide title in PowerPoint files). "
                        "`pages_estimated: true` on a document means its page numbers "
                        "are estimates — `read_document` takes them, `view_page` may show other "
                        "pages. `view_page_may_help: true` on an excerpt means the "
                        "text of that page may miss a figure, chart or table — `view_page` shows "
                        "the page. `image_only_pages` lists pages of that document with no text, "
                        "only a picture, which search cannot find. When the excerpts do not "
                        "answer, the answer may be on one of those, or on the pages next to an "
                        "excerpt (`read_document` with `page` and `to_page`).",
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What to look for — plain words or a question"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": TOP_MAX, "default": 10,
                              "description": "How many excerpts to return (at most half of them "
                                             "from one document)"},
                    "offset": {"type": "integer", "minimum": 0, "maximum": OFFSET_MAX, "default": 0,
                               "description": "Skip this many excerpts — the result says the offset of "
                                              "the next ones when there are more"},
                    "folders": {"type": "array", "items": {"type": "string"},
                                "description": _folders_hint(a, "search")},
                },
                "required": ["query"],
            },
        ),
        types.Tool(
            name="list_documents",
            description=f"List the documents in {a['name']} — newest first, with the id, name, "
                        "folder path, format, page count and the pages to view (figures or tables "
                        "the text does not carry) of each. Use it to see what is here without "
                        "searching, or when a search finds nothing. `indexed: false` means search "
                        "cannot find a document yet: with `processing` it will show up soon, "
                        "otherwise someone has to process it. `pages_estimated` means the page "
                        "count and numbers are estimates.",
            input_schema={
                "type": "object",
                "properties": {
                    "folders": {"type": "array", "items": {"type": "string"},
                                "description": _folders_hint(a, "list")},
                    "limit": {"type": "integer", "minimum": 1, "maximum": LIST_MAX, "default": 50},
                    "offset": {"type": "integer", "minimum": 0, "default": 0,
                               "description": "Skip this many — use `next_offset` from the last result"},
                },
            },
        ),
        types.Tool(
            name="read_document",
            # An app with several keys gets this tool once per server: the name says whose ids
            # it takes.
            description=f"Read the text of a document from {a['name']} — use an id from "
                        f"{a['name']}'s `search` or `list_documents`. Returns its name, folder, how many "
                        "pages it has, and the text: one page when `page` is given, pages `page` "
                        "to `to_page` when both are given (such as the pages around a search "
                        "excerpt), otherwise the whole document up to a limit (then it says up to "
                        "which page it got). `pages_to_view` lists pages whose text may miss a "
                        "figure, chart or table — use `view_page` on those when they matter. "
                        "`view_page_may_help: true` says the one page read is such a page.",
            input_schema={
                "type": "object",
                "properties": {
                    "document_id": {"type": "string", "description": "The id from a search result"},
                    "page": {"type": "integer", "minimum": 1,
                             "description": "One page's text, or the first page with `to_page` — "
                                            "leave out for the whole document"},
                    "to_page": {"type": "integer", "minimum": 1,
                                "description": "With `page`: read through this page too"},
                },
                "required": ["document_id"],
            },
        ),
        types.Tool(
            name="view_page",
            description=f"Look at one page of a document from {a['name']} as a picture (or a one-page "
                        "PDF) — for pages where `read_document` gives little or no text, or when a "
                        "table, chart or figure matters. Costs more tokens than text, so read the "
                        "text first. Only for PDFs and files with a PDF copy.",
            input_schema={
                "type": "object",
                "properties": {
                    "document_id": {"type": "string",
                                    "description": "The id from a search result or list_documents"},
                    "page": {"type": "integer", "minimum": 1,
                             "description": "The page to look at — usually one marked "
                                            "`view_page_may_help`, or in `image_only_pages` or "
                                            "`pages_to_view`"},
                    "format": {"type": "string", "enum": ["image", "pdf"], "default": "image",
                               "description": "image (PNG) works everywhere; pdf keeps the text layer"},
                },
                "required": ["document_id", "page"],
            },
        ),
    ]


def _named(a: dict, want: str) -> list[str]:
    """Resolves one name to the folders with that name.

    When no name matches and the text has a `/`, it is read as a path: the last part is the
    folder and the parts before it must match the real folders above. A path from a top folder
    (`basic/memos`) and the `folder_path` value of a result (`<owner>'s documents/…`) are both
    accepted. Models often copy the path from a result, which would otherwise waste a call each
    time, and a path is also the way to pick one of several folders with the same name.
    """
    names, key = a["folder_names"], want.strip().casefold()
    hits = [fid for fid, n in names.items() if n.casefold() == key]
    parts = [x.strip().casefold() for x in want.split("/") if x.strip()]
    if hits or len(parts) < 2:
        return hits
    for fid, n in names.items():
        if n.casefold() != parts[-1]:
            continue
        chain, cur = [], fid
        while cur in names:  # upward inside the key, stopping at a top folder
            chain.append(names[cur].casefold())
            top, cur = cur, a["folder_parents"].get(cur)
        full = [x.casefold() for x in a["above_tops"].get(top, [])] + chain[::-1]
        if len(parts) <= len(full) and full[-len(parts):] == parts:
            hits.append(fid)
    return hits


def _folder_ids(a: dict, wanted: list) -> list[str] | types.CallToolResult:
    """Resolves folder names (or paths) to ids.

    Dropping a wrong name silently would make a wide search look like a narrowed one, so the call
    fails instead: it returns an error result that lists the names that can be used.
    """
    ids: list[str] = []
    for want in wanted:
        hits = _named(a, str(want))
        if not hits and not a["tops"]:
            return _text(f"No folder named {want!r} here — this key reads single files, not folders. "
                         "Leave `folders` out.", error=True)
        if not hits:
            # Same wording as the argument's description: top folders, and folders inside them
            # by name.
            inside = sorted(set(a["folder_names"].values()) - set(a["tops"]))[:30]
            return _text(f"No folder named {want!r} here. Use one of: {', '.join(a['tops'][:20])}"
                         + (f" — or a folder inside them: {', '.join(inside)}" if inside else ""), error=True)
        ids += hits
    return ids


def _folders_hint(a: dict, verb: str) -> str:
    """Builds the description of `folders` for search and list_documents.

    Both tools include subfolders, so only the verb differs.
    """
    names = a["tops"][:20]
    if not names:
        # A key that reads only files: saying there is no folder to pick keeps the model from
        # filling this in.
        return "This key reads single files, not folders — leave this out"
    more = " …" if len(a["tops"]) > 20 else ""
    return (f"Only {verb} these folders, by name: {', '.join(names)}{more} — or any folder inside them, "
            "by its own name")


def _text(value: Any, error: bool = False) -> types.CallToolResult:
    # No indentation or spaces: a model reads it just as well, and every result costs fewer
    # tokens.
    body = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return types.CallToolResult(content=[types.TextContent(text=body)], is_error=error)


async def _search(p: Principal, a: dict, args: dict) -> types.CallToolResult:
    query = str(args.get("query") or "").strip()
    if not query:
        return _text("Give a query to search for.", error=True)
    limit = max(1, min(int(args.get("limit") or 10), TOP_MAX))
    offset = max(0, min(int(args.get("offset") or 0), OFFSET_MAX))
    folder_ids = _folder_ids(a, args.get("folders") or [])
    if isinstance(folder_ids, types.CallToolResult):
        return folder_ids
    if folder_ids:
        # Subfolders included, as with `folders` in list_documents. filter.folder_ids of the REST
        # API means those folders only, so they are expanded here. Models tend to pass the top
        # folder names from the description.
        async with async_engine().connect() as conn:
            folder_ids = sorted(await descendant_folder_ids(conn, folder_ids))
    # The number of candidate documents is the same whatever the offset: if it changed from page
    # to page, the order of excerpts would shift between pages. In practice the definition's
    # fetch ends the results before this limit.
    body = {"query": query, "limit": enforcement.TOP_MAX,
            "filter": {"folder_ids": folder_ids} if folder_ids else None}
    # Collapsing to one excerpt per document loses an answer that sits on another page of the
    # same document, so the passages that ride along are ranked by score together with the
    # representatives. One document gets at most half of `limit`, rounded up: with a fixed cap
    # and a small `limit`, one document takes every slot in a scope of few documents. The cap
    # applies to the whole stream, not to each page.
    per_document = (limit + 1) // 2
    res = await enforcement.search(async_engine(), p, body, more=per_document - 1,
                                   note={"passages": limit, **({"passage_offset": offset} if offset else {})})
    ranked = sorted(((x["scores"]["score"], r, x)
                     for r in res["results"] for x in [r, *r["passages"]]),
                    key=lambda t: -t[0])  # the sort is stable: ties keep the search order
    stream: list[tuple[dict, dict]] = []
    per: dict[str, int] = {}
    for _, r, x in ranked:
        did = r["document"]["id"]
        if per.get(did, 0) < per_document:
            per[did] = per.get(did, 0) + 1
            stream.append((r["document"], x))
    page = stream[offset:offset + limit]
    # Documents come in the order of their best excerpt on this page.
    groups: dict[str, tuple[dict, list[dict]]] = {}
    for doc, x in page:
        groups.setdefault(doc["id"], (doc, []))[1].append(x)
    async with async_engine().connect() as conn:
        image_only = await reading.image_only_pages(conn, list(groups))
    # The same names as the REST result. What is null, false or empty is left out: every field
    # costs tokens on every call.
    out = _text([
        {"document": {"id": doc["id"], "name": doc["name"], "folder_path": doc["folder_path"],
                      **({"pages_estimated": True} if doc["pages_estimated"] else {}),
                      **({"image_only_pages": image_only[doc["id"]]}
                         if image_only.get(doc["id"]) else {})},
         "hits": [{**({"page": x["page"]} if x["page"] is not None else {}),
                   **({"heading": x["heading"]} if x.get("heading") else {}),
                   **({"view_page_may_help": True} if x["view_page_may_help"] else {}),
                   "excerpt": x["excerpt"]} for x in hits]}
        for doc, hits in groups.values()
    ] or ("Nothing matched." if not offset else "Nothing past this point."))
    if len(stream) > offset + limit:
        # The result list keeps its shape and one line follows it, so the model can ask for the
        # next batch.
        out.content.append(types.TextContent(text=f"More excerpts past these: search again with offset "
                                                  f"{offset + limit}."))
    return out


def search_state(d: dict) -> dict:
    """Marks a listed document that search cannot find yet, and whether it will appear soon.

    `processing` is the REST processing.status while a job is queued or running, and
    `indexing` once the text is there and only the index has yet to take it. A document
    marked `indexed: false` without `processing` needs a person to process it.
    """
    if d["indexed"]:
        return {}
    status = d["processing"]["status"]
    if status in ("queued", "running"):
        return {"indexed": False, "processing": status}
    if d["chunk_count"]:
        return {"indexed": False, "processing": "indexing"}
    return {"indexed": False}


async def _list(p: Principal, a: dict, args: dict) -> types.CallToolResult:
    limit = max(1, min(int(args.get("limit") or 50), LIST_MAX))
    offset = max(0, int(args.get("offset") or 0))
    wanted = [str(w) for w in args.get("folders") or []]
    roots = _folder_ids(a, wanted)
    if isinstance(roots, types.CallToolResult):
        return roots
    async with async_engine().begin() as conn:
        # Narrowing to folders includes subfolders, as `folders` does in search.
        folder_ids = await descendant_folder_ids(conn, roots) if wanted else None
        q = await scope_query(conn, p, folder_ids)
        rows, total = [], 0
        if q is not None:
            total = (await conn.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
            rows = (await conn.execute(
                q.order_by(documents.c.uploaded_at.desc()).limit(limit).offset(offset))).mappings().all()
        # Recorded per surface, like search and reading: the counterpart of the REST "listing".
        where = f"folders {', '.join(wanted)}" if wanted else "whole scope"
        await enforcement.audit(conn, p, "mcp listing", f"{where} ({total} documents)", p.end_user)
        items = await state.listing_items(conn, rows)
        paths: dict[str, str] = {}
        for d in items:
            if d["folder_id"] not in paths:
                paths[d["folder_id"]] = await key_folder_path(conn, d["folder_id"])
    # The names of the REST document. The upload date is enough for a model.
    out = [{
        "id": d["id"], "name": d["name"], "folder_path": paths[d["folder_id"]],
        **({"format": d["format"]} if d["format"] else {}),
        **({"page_count": d["page_count"]} if d["page_count"] else {}),
        **({"pages_estimated": True} if d["pages_estimated"] else {}),
        **({"pages_to_view": d["pages_to_view"]} if d["pages_to_view"] else {}),
        "uploaded_at": d["uploaded_at"][:10],
        **search_state(d),
    } for d in items]
    if not out:
        return _text("No documents here." if not offset else "Nothing past this point.")
    body: dict[str, Any] = {"total": total, "items": out}
    if offset + len(out) < total:
        body["next_offset"] = offset + len(out)
    return _text(body)


async def _read(p: Principal, args: dict) -> types.CallToolResult:
    did = str(args.get("document_id") or "")
    async with async_engine().begin() as conn:
        doc = await state.details(conn, p, did)
    ranged = args.get("to_page") is not None
    async with async_engine().begin() as conn:
        folder = await key_folder_path(conn, doc["folder_id"])
        if args.get("page") is None and not ranged:
            # No page given: the whole text up to the cap, so that a short document is not read
            # page by page.
            row = await load_visible(conn, p, did)
            got = await reading.document_text(conn, p, row, TEXT_CAP)
            body: dict[str, Any] = {"name": doc["name"], "folder_path": folder,
                                    "page_count": got["pages"],
                                    **_estimated(got["estimated"]), **_to_view(doc["pages_to_view"]),
                                    "text": got["text"] or "(no text in this document)"}
            if got["read_to"] < got["pages"]:
                body["pages_read"] = f"1-{got['read_to']}"
                body["more"] = (f"Pages {got['read_to'] + 1}-{got['pages']} not included — "
                                "ask for a page to read on")
            if got["cut"] is not None:
                body["more"] = _cut_note(got["cut"])
            return _text(body)
        if ranged:
            # A range in one call, so the pages around a search excerpt do not take a call each.
            first, last = max(1, int(args.get("page") or 1)), int(args["to_page"])
            if last < first:
                return _text("`to_page` must not be before `page`", error=True)
            if first > (doc["page_count"] or 1):
                return _out_of_range(doc["page_count"] or 1)
            row = await load_visible(conn, p, did)
            got = await reading.document_text(conn, p, row, TEXT_CAP, first, last)
            body = {"name": doc["name"], "folder_path": folder, "page_count": got["pages"],
                    "pages_read": f"{first}-{got['read_to']}", **_estimated(got["estimated"]),
                    **_to_view(doc["pages_to_view"]), "text": got["text"]}
            if got["read_to"] < min(last, got["pages"]):
                rest = f"{got['read_to'] + 1}-{min(last, got['pages'])}"
                body["more"] = f"Pages {rest} not included — ask for them"
            if got["cut"] is not None:
                body["more"] = _cut_note(got["cut"])
            return _text(body)
    page = max(1, int(args.get("page") or 1))
    async with async_engine().begin() as conn:
        chunks = await reading.page_chunks(conn, p, did, page)
    if page > chunks["page_count"]:
        return _out_of_range(chunks["page_count"])
    texts = [c["text"] for c in chunks["items"]]
    body = reading.capped(texts, TEXT_CAP)
    return _text({
        "name": doc["name"], "folder_path": folder,
        "page": page, "page_count": chunks["page_count"],
        **_estimated(chunks["pages_estimated"]), **_to_view(chunks["pages_to_view"]),
        # Says right here when this page is one to view, so the list need not be read again.
        **({"view_page_may_help": True} if page in chunks["pages_to_view"] else {}),
        **({"more": _cut_note(page)} if len(body) < len("\n\n".join(texts)) else {}),
        "text": body or "(nothing on this page)",
    })


def _out_of_range(n: int) -> types.CallToolResult:
    # Same wording as view_page. Answering as if the page were empty makes a model keep paging
    # past the end.
    return _text(f"This document has {n} page{'s' if n != 1 else ''}", error=True)


def _to_view(pages: list[int]) -> dict:
    return {"pages_to_view": pages} if pages else {}


def _estimated(yes: bool) -> dict:
    # Pages of a format without pages (docx, txt) are estimates until matched to the PDF copy,
    # and can differ from the pages view_page shows.
    return {"pages_estimated": True} if yes else {}


def _cut_note(page: int) -> str:
    # One page is longer than the cap. Old chunks read without pages make the whole document one
    # page; processing the file again gives it pages.
    return (f"Page {page} is longer than {TEXT_CAP:,} characters — only its start is included. "
            "The file needs processing again to get page numbers.")


async def _view(p: Principal, args: dict) -> types.CallToolResult:
    """Returns one page as a picture (the default) or as a one-page PDF.

    The picture is an ImageContent, which every host passes to the model as an image. The PDF is
    an EmbeddedResource (blob), which only some hosts can use, so it is an option.
    """
    did = str(args.get("document_id") or "")
    page = max(1, int(args.get("page") or 1))
    fmt = "pdf" if args.get("format") == "pdf" else "png"
    async with async_engine().begin() as conn:
        row = await load_visible(conn, p, did)
        data, count = await page_view.render(conn, p, row, page, fmt)
    b64 = base64.b64encode(data).decode()
    caption = types.TextContent(text=f"{row['name']} — page {page} of {count}")
    if fmt == "png":
        block = types.ImageContent(data=b64, mime_type="image/png")
    else:
        block = types.EmbeddedResource(resource=types.BlobResourceContents(
            uri=f"sergo://documents/{did}/pages/{page}.pdf", mime_type="application/pdf", blob=b64))
    return types.CallToolResult(content=[caption, block])


def _server(p: Principal, a: dict) -> Server:
    async def list_tools(_ctx, _params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=_tools(a))

    async def call_tool(_ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        args = params.arguments or {}
        try:
            if params.name == "search":
                return await _search(p, a, args)
            if params.name == "list_documents":
                return await _list(p, a, args)
            if params.name == "read_document":
                return await _read(p, args)
            if params.name == "view_page":
                return await _view(p, args)
            return _text(f"No tool named {params.name!r}.", error=True)
        except ApiError as e:
            # A failure inside a tool is returned as a result, so the model can see it and
            # correct itself (as MCP recommends).
            return _text(e.message, error=True)

    return Server(**identity(a), on_list_tools=list_tools, on_call_tool=call_tool)


def identity(a: dict) -> dict:
    """Returns what the server presents on connecting: name, version, description, introduction.

    The contract snapshot (contracts/mcp.json) is built from it too.
    """
    return {"name": a["name"], "version": VERSION, "title": a["name"], "description": a["description"],
            "instructions": _about(a)}


def tools(a: dict) -> list[types.Tool]:
    """Returns the tool list of one key. Public for the contract snapshot."""
    return _tools(a)


class McpApp:
    """ASGI app: verifies the key and handles this one request with that key's server."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)
        try:
            p, a = await _agent(request)
        except ApiError as e:
            await _error(e)(scope, receive, send)
            return
        manager = StreamableHTTPSessionManager(app=_server(p, a), stateless=True, json_response=True)
        async with manager.run():
            await manager.handle_request(scope, receive, send)
