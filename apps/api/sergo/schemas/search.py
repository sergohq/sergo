"""Search results, and feedback on them."""

from typing import Literal

from pydantic import ConfigDict, Field

from .base import Model, PersonRef, Ref


class SearchStep(Model):
    name: str
    detail: str


# Descriptions of the passage fields, shared by SearchPassage and SearchResult (the best one).
_EXCERPT = "The passage that matched"
_PAGE = "The page it is on"
_HEADING = "The heading of its section in Word files, or the slide title in PowerPoint files"
_VIEW = ("Its page may hold a figure, chart or table that the text misses — viewing the page may "
         "help")
_SCORES = ("`score` sets the order — only the order matters, not the number. `lexical_rank` and "
           "`dense_rank` are its place by keywords and by meaning, when it was found that way. Other keys "
           "depend on the index")


class SearchPassage(Model):
    chunk_id: str
    excerpt: str | None = Field(description=_EXCERPT)
    page: int | None = Field(description=_PAGE)
    heading: str | None = Field(None, description=_HEADING)
    # The text of this page is not enough: the original has to be looked at.
    view_page_may_help: bool = Field(False, description=_VIEW)
    scores: dict[str, float] = Field(description=_SCORES)


class SearchDocument(Model):
    id: str
    name: str
    folder_path: str = Field(description="Its folder, starting with the owner's name: "
                                         "`Ava Bennett's documents/Handbook`")
    # Estimated for the whole document, not page by page: matching to the PDF copy drops the
    # mark from every chunk at once.
    pages_estimated: bool = Field(False, description="`page` is an estimate, for a file without "
                                                     "pages of its own")


class SearchResult(Model):
    document: SearchDocument
    chunk_id: str = Field(description="The id of this document's best passage")
    excerpt: str | None = Field(description=_EXCERPT)
    page: int | None = Field(description=_PAGE)
    heading: str | None = Field(None, description=_HEADING)
    view_page_may_help: bool = Field(False, description=_VIEW)
    scores: dict[str, float] = Field(description=_SCORES)
    # The next passages of the same document that ranked: what collapsing to one result per
    # document left over.
    passages: list[SearchPassage] = Field([], description="Up to 3 more passages of the same document that "
                                                          "ranked, best first")


# Example for the public HTTP API reference. Without it the docs plugin builds one from the
# defaults alone, which gives an empty shell.
SEARCH_EXAMPLE = {
    "results": [{
        "document": {"id": "4kTq8Wmz", "name": "Leave policy.pdf",
                     "folder_path": "Ava Bennett's documents/Handbook", "pages_estimated": False},
        "chunk_id": "9fHc2RxN", "page": 4, "heading": None, "view_page_may_help": False,
        "excerpt": "Unused annual leave carries over to the next year, up to five days.",
        "scores": {"score": 0.94, "lexical_rank": 1},
        "passages": [{
            "chunk_id": "Bv7Lq3Ps", "page": 5, "heading": None, "view_page_may_help": True,
            "excerpt": "Table 2 shows the carry-over limits by grade.",
            "scores": {"score": 0.61, "lexical_rank": 3},
        }],
    }],
    "steps": [
        {"name": "Scope", "detail": "key scope — 2 folders (including children)"},
        {"name": "Index", "detail": "default (postgres)"},
        {"name": "Matched", "detail": "12 passages by keywords"},
    ],
    "warnings": [],
    "modes": ["lexical"],
}


class SearchResponse(Model):
    model_config = ConfigDict(json_schema_extra={"examples": [SEARCH_EXAMPLE]})

    results: list[SearchResult] = Field(description="One per document, best first")
    # The next page. null once the candidates the definition collects (fetch,
    # rerank.candidates) run out.
    next_offset: int | None = Field(None, description="Pass as `offset` for the next page — null when there "
                                                       "are no more")
    steps: list[SearchStep] = Field(description="What the search did, for people to read")
    # Only when something happened. filter_outside_scope: the filter does not overlap what the
    # caller can read, so nothing was searched.
    warnings: list[Literal["filter_outside_scope"]] = Field(
        [], description="`filter_outside_scope`: the filter names nothing the caller can read, so nothing was "
                        "searched")
    # How this index searches. Without dense (meaning), the console leaves out the
    # rank-by-meaning column.
    modes: list[Literal["lexical", "dense"]] = Field(description="How it searched: by keywords, and by meaning "
                                                                 "when the install has an embedding model")


class Feedback(Model):
    id: str
    query: str
    document: Ref | None  # None when the document was deleted
    excerpt: str | None
    page: int | None
    verdict: Literal["up", "down"]
    ranking: dict | None
    settings_fp: str | None  # settings fingerprint of the index definition at the time
    created_by: PersonRef
    created_at: str


class FeedbackList(Model):
    items: list[Feedback]
