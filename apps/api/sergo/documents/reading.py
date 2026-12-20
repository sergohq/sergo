"""Reading a document's text: the chunks of one page, or the text in page order.

A key reads the text this way, so each read is audited like search and listing. The action names
the door: "text read" for the API, "mcp text read" for MCP.
"""

from sqlalchemy import RowMapping, text

from ..access.enforcement import audit
from ..access.principal import Principal
from .lookup import load_visible


async def page_chunks(conn, p: Principal, document_id: str, page: int) -> dict:
    """Returns the chunks that start on one page, with the counts the page turner needs.

    To sit side by side with the original they have to be on the same page. A format without
    pages has everything on page 1.
    """
    row = await load_visible(conn, p, document_id)
    # This is how a key reads the text, so it is audited like search and listing. The
    # action names the door: "text read" or "mcp text read".
    if p.kind == "key":
        action = "text read" if p.via == "api" else f"{p.via} text read"
        await audit(conn, p, action, f"{row['name']} (page {page})", p.end_user)
    # Empty chunks of pages without text count toward the page count and the pages to
    # view, but not toward the list or the chunk count.
    stats = (await conn.execute(text(
        "SELECT count(*) FILTER (WHERE text <> '') AS total, "
        "       coalesce(max((metadata->>'page')::int), 1) AS pages, "
        "       count(*) FILTER (WHERE text <> '' AND coalesce((metadata->>'page')::int, 1) < :page) "
        "         AS offset_, "
        "       coalesce(array_agg(DISTINCT (metadata->>'page')::int) "
        "         FILTER (WHERE (metadata->>'view')::bool AND metadata->>'page' IS NOT NULL), '{}') "
        "         AS to_view, "
        "       coalesce(bool_or(metadata ? 'page_estimated'), false) AS estimated "
        "FROM chunks WHERE document_id = :d"), {"d": document_id, "page": page})).one()
    items = (await conn.execute(text(
        "SELECT id, text, (metadata->>'page')::int AS page, metadata->>'heading' AS heading FROM chunks "
        "WHERE document_id = :d AND text <> '' AND coalesce((metadata->>'page')::int, 1) = :page "
        "ORDER BY id"), {"d": document_id, "page": page})).mappings().all()
    return {
        "page": page, "page_count": stats.pages, "chunk_count": stats.total, "offset": stats.offset_,
        "pages_to_view": sorted(stats.to_view),
        "pages_estimated": stats.estimated,
        "items": [{"seq": int(r["id"].rsplit(":", 1)[1]), "page": r["page"],
                   "char_count": len(r["text"]), "text": r["text"], "heading": r["heading"]} for r in items],
    }


async def document_text(conn, p: Principal, row: RowMapping, cap: int, first: int = 1,
                        last: int | None = None) -> dict:
    """Returns the text in page order, within `cap` characters.

    Serves MCP read_document, called without a page (the whole document) or with page and
    to_page (a range). The text is cut at a page boundary and the first page always goes in.
    If that one page is longer than `cap` (old chunks that were read without pages), it is cut
    at a chunk boundary and `cut` names the page. Returns pages (the document's page count),
    read_to (the last page included), text, estimated (the page numbers are estimates) and
    cut. For a range each page gets a header, and a page whose original should be looked at
    says so right in its header: when that was said only at the top, models looked at other
    pages.
    """
    rows = (await conn.execute(text(
        "SELECT text, coalesce((metadata->>'page')::int, 1) AS page, "
        "coalesce((metadata->>'view')::bool, false) AS view, metadata ? 'page_estimated' AS estimated "
        "FROM chunks WHERE document_id = :d ORDER BY id"), {"d": row["id"]})).mappings().all()
    pages = max((r["page"] for r in rows), default=1)
    ranged = last is not None
    last = min(last or pages, pages)
    by_page: dict[int, list[str]] = {}
    view: set[int] = set()
    for r in rows:
        if first <= r["page"] <= last:
            by_page.setdefault(r["page"], [])
            if r["text"]:  # an empty chunk of a page without text only adds its page and header
                by_page[r["page"]].append(r["text"])
            if r["view"]:
                view.add(r["page"])
    parts: list[str] = []
    size, read_to, cut = 0, 0, None
    for n in sorted(by_page) if ranged else sorted(n for n, t in by_page.items() if t):
        body = "\n\n".join(by_page[n])
        if size and size + len(body) > cap:
            break
        if not size and len(body) > cap:
            body, cut = capped(by_page[n], cap), n
        if ranged:
            parts.append(f"--- page {n}{_page_note(bool(by_page[n]), n in view)} ---\n"
                         + (body or "(nothing on this page)"))
        else:
            parts.append(body)
        size += len(body) + 2
        read_to = n
        if cut is not None:
            break
    if p.kind == "key":
        action = "text read" if p.via == "api" else f"{p.via} text read"
        span = ("all pages" if first == 1 and read_to >= pages
                else f"pages {first}-{max(read_to, first)} of {pages}")
        await audit(conn, p, action, f"{row['name']} ({span})", p.end_user)
    return {"pages": pages, "read_to": max(read_to, first), "text": "\n\n".join(parts),
            "estimated": any(r["estimated"] for r in rows), "cut": cut}


def capped(texts: list[str], cap: int) -> str:
    """Joins chunk texts within `cap` characters, cutting at a chunk boundary.

    The first chunk always goes in.
    """
    kept, size = [], 0
    for t in texts:
        if kept and size + len(t) > cap:
            break
        kept.append(t)
        size += len(t) + 2
    return "\n\n".join(kept)


def _page_note(has_text: bool, view: bool) -> str:
    if not view:
        return ""
    if not has_text:
        return " (no text, only a picture — view_page shows it)"
    return " (view_page may help — the text may miss a figure, chart or table)"


async def image_only_pages(conn, ids: list[str]) -> dict[str, list[int]]:
    """Returns, per document, the pages that hold a picture and no text.

    Their chunks are empty and can never be a search hit, so MCP search results carry them per
    document. Pages to view that do have text are flagged by a hit's view_page_may_help. The
    caller has already checked the scope.
    """
    if not ids:
        return {}
    rows = await conn.execute(text(
        "SELECT document_id, array_agg(DISTINCT (metadata->>'page')::int) AS pages FROM chunks "
        "WHERE document_id = ANY(:ids) AND (metadata->>'view')::bool AND metadata->>'page' IS NOT NULL "
        "AND text = '' GROUP BY document_id"), {"ids": ids})
    return {r.document_id: sorted(r.pages) for r in rows}
