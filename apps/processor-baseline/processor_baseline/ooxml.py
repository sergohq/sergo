"""What the docx and pptx readers share. Both formats are OOXML packages (a zip of XML parts) that a
python-* library opens and parses with lxml. Here are the ways such a file fails to open, telling a
library's exception from a bug of ours, and writing a table as Markdown.

A file that fails once fails the same way every time, so the readers answer with Reject (no retry).
Each cause gets its own message for the user. The library's own text (exception name and message)
goes to detail, and the original exception is chained for the traceback in the log.
"""

import os
import traceback
import zipfile
from pathlib import Path

from lxml import etree

from sergo_processor.processor import Reject

# A password-protected Office file (or an old .doc or .ppt renamed to the new extension) is an OLE
# file, not a zip. The first 8 bytes tell.
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def is_ole(path: Path) -> bool:
    with path.open("rb") as f:
        return f.read(len(OLE_MAGIC)) == OLE_MAGIC


def error_detail(exc: BaseException) -> str:
    """Returns the library's own words for Reject.detail, which only reaches the log."""
    return f"{type(exc).__name__}: {exc}"


def open_error_message(exc: Exception, app: str, not_a_package: type[Exception]) -> str:
    """Returns the message for an exception the library raised while opening a file of `app`
    ("Word", "PowerPoint"). `not_a_package` is the library's own "this is no package" exception."""
    if isinstance(exc, (not_a_package, zipfile.BadZipFile)):
        return f"This isn't a {app} file — it may be damaged or renamed"
    if isinstance(exc, KeyError):
        return f"This {app} file is missing parts — it may be damaged"
    if isinstance(exc, etree.XMLSyntaxError):
        # Broken XML, nesting that is too deep (lxml stops at 256 levels) and the like share one
        # message. detail says which it was.
        return f"This {app} file's XML can't be read — it may be damaged"
    return f"Can't open this {app} file"


def reject_if_from_library(exc: Exception, app: str, library: str) -> None:
    """Raises Reject if `exc`, caught while a file of `app` was being read, was raised inside the
    `library` package ("docx", "pptx") or lxml. Returns if it was raised by this image's own code.

    An exception from a library (a relationship that is missing, for example) is the same every
    time for the same file, so the job fails at once. A bug of ours is left to propagate: the job
    is retried, because a fix can make it succeed, and the traceback stays in the log."""
    if raised_in_library(exc, library):
        raise Reject(f"Can't read this {app} file's contents — it may be damaged",
                     detail=error_detail(exc)) from exc


def raised_in_library(exc: BaseException, library: str) -> bool:
    """Whether the innermost frame of the exception's traceback is library code."""
    frames = traceback.extract_tb(exc.__traceback__)
    return bool(frames) and is_library_file(frames[-1].filename, library)


def is_library_file(filename: str, library: str) -> bool:
    """Whether a source file belongs to the `library` package or to lxml, judged by its path: a
    directory with the library's name, or "lxml" anywhere (lxml is compiled, so its frames read
    "src/lxml/…"). No directory of this image may be named after a library for that reason."""
    return f"{os.sep}{library}{os.sep}" in filename or "lxml" in filename


def escape_cell(text: str) -> str:
    """Escapes '|', which would otherwise end the cell of a Markdown table."""
    return text.replace("|", "\\|")


def markdown_table(rows: list[list[str]]) -> str:
    """Returns the rows as a Markdown table whose first row is the header, or "" without rows.
    Short rows are padded to the widest. Cells are written as they are: escape them first."""
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    lines = ["| " + " | ".join(row + [""] * (width - len(row))) + " |" for row in rows]
    lines.insert(1, "|" + " --- |" * width)
    return "\n".join(lines)
