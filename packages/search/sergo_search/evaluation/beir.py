"""Reads an evaluation set in BEIR format and loads its corpus into chunks.

    <dataset>/
      DATASET.json        optional. When present, the corpus and queries file names and the
                          kind are read from it
      corpus.jsonl        {"_id", "title", "text"}
      queries.jsonl       {"_id", "text"}
      qrels/<split>.tsv   not read. Scoring is left to an external scorer

The chunk id is prefixed with the dataset name. A MIRACL docid is a Wikipedia article number, so
ko and en use the same values, and loading both would collide on the primary key. The original id
stays in document_id and the dataset name in metadata.dataset. runs uses the two to map results
back to the original ids.

The formats of chunk_id() and embed_text() must not change. Backed-up vectors that cost money to
compute are reattached by chunk id and by the fingerprint of the embedding input
(chunks.embed_input_fp), so a format change means embedding everything again
(tests/test_invariants.py).
"""

import json
import logging
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search.chunks import upsert_chunks
from sergo_search.models import Chunk

log = logging.getLogger(__name__)

MANIFEST = "DATASET.json"

# The load source and options kept in chunks.metadata. The options are baked into chunks and do
# not show in the definition, so runs reads them and records them in RUN.json
DATASET_KEY = "dataset"
LOAD_OPTIONS = ("embed_title", "strip_html_comments")

# Things like the page markers (<!-- Page 3 -->) left in text converted from PDF to markdown.
# Nobody searches for them, so they are only noise in the lexical index and the embedding input.
# The runs of blank lines that removal leaves behind are collapsed to one blank line
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_BLANK_LINES = re.compile(r"\n{3,}")


def remove_html_comments(text: str) -> str:
    """Removes HTML comments and collapses the blank lines they leave behind."""
    return _BLANK_LINES.sub("\n\n", _HTML_COMMENT.sub("", text)).strip()


def chunk_id(dataset_id: str, doc_id: str) -> str:
    """Returns the chunk id of a corpus document: the original id behind the dataset prefix."""
    return f"{dataset_id}:{doc_id}"


def embed_text(title: str, text: str) -> str:
    """Prepends the title, because dense and sparse embedders take a single string as input.

    The separator and order follow the AWS blog post on ko-splade, but nothing is stripped: the
    existing vectors were made from this exact value.
    """
    return f"{title}\n{text}"


def default_dataset_id(dataset: Path) -> str:
    """Returns the directory name, which is the default load prefix."""
    return dataset.resolve().name


def manifest(dataset: Path) -> dict[str, Any]:
    """Reads DATASET.json. Returns an empty dict if the file is missing.

    Distributions without this file, such as original BEIR, are accepted too.
    """
    path = dataset / MANIFEST
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _data_file(dataset: Path, key: str, default: str) -> Path:
    """Returns the path of the corpus or queries file: the name in DATASET.json, or default."""
    path = dataset / manifest(dataset).get(key, default)
    if not path.exists():
        raise FileNotFoundError(path)
    return path


def _iter_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def read_corpus(dataset: Path) -> Iterator[dict[str, Any]]:
    """Yields the corpus documents ({"_id", "title", "text"}) one by one."""
    return _iter_jsonl(_data_file(dataset, "corpus", "corpus.jsonl"))


def read_queries(dataset: Path) -> list[tuple[str, str]]:
    """Returns the list of (query_id, text).

    Reads everything up front because progress reporting needs the total. The file has a few
    thousand lines at most.
    """
    path = _data_file(dataset, "queries", "queries.jsonl")
    return [(str(q["_id"]), q["text"]) for q in _iter_jsonl(path)]


def to_chunks(
    docs: Iterable[dict[str, Any]],
    *,
    dataset_id: str,
    folder_id: str | None,
    embed_title: bool,
    strip_html_comments: bool,
    limit: int | None = None,
) -> Iterator[Chunk]:
    """Turns BEIR documents into chunks rows.

    The documents are already short and are not split, so one document is one chunk.
    """
    meta = {
        DATASET_KEY: dataset_id,
        "embed_title": embed_title,
        "strip_html_comments": strip_html_comments,
    }
    for seq, doc in enumerate(docs):
        if limit is not None and seq >= limit:
            return
        title = (doc.get("title") or "").strip()
        text = doc["text"]
        # A document that is nothing but comments keeps its original text. An empty text would
        # leave every signal with nothing to index, which is worse
        if strip_html_comments:
            text = remove_html_comments(text) or text
        # A document with no text (a page with only a picture, in sets made from PDFs) stays in
        # chunks but every signal skips it, as in the processor output: search never returns an
        # empty passage, and an API embedder rejects an empty input with 400
        empty = not text.strip()
        yield Chunk(
            id=chunk_id(dataset_id, doc["_id"]),
            document_id=str(doc["_id"]),
            folder_id=folder_id,
            text=text,
            title=title or None,
            skip_lexical=empty,
            # With None, dense embeds text as is
            embed_text=embed_text(title, text) if embed_title and title else None,
            skip_dense=empty,
            skip_sparse=empty,
            metadata=meta,
        )


async def load_corpus(
    conn: AsyncConnection,
    dataset: Path,
    *,
    dataset_id: str,
    folder_id: str | None = None,
    embed_title: bool = True,
    strip_html_comments: bool = False,
    limit: int | None = None,
    no_sync: bool = False,
) -> int:
    """Loads the corpus into chunks.

    Calling again with the same dataset_id overwrites only the chunks that changed. embed_title
    is baked into chunks as a string, so it cannot differ per definition: comparing the two
    setups takes a reload and an index rebuild. strip_html_comments changes text itself, so the
    comments are also gone from the text shown in citations. no_sync means the same as in
    chunks.upsert_chunks.
    """
    log.info(
        "loading BEIR corpus %s as dataset=%s folder=%s (embed_title=%s, strip_html_comments=%s)",
        dataset,
        dataset_id,
        folder_id,
        embed_title,
        strip_html_comments,
    )
    rows = to_chunks(
        read_corpus(dataset),
        dataset_id=dataset_id,
        folder_id=folder_id,
        embed_title=embed_title,
        strip_html_comments=strip_html_comments,
        limit=limit,
    )
    total = await upsert_chunks(conn, rows, no_sync=no_sync)
    if limit is not None:
        # qrels still point at the documents that were cut off, so scores from this load cannot
        # be trusted
        log.warning("--limit is set: qrels reference documents that were not loaded")
    return total
