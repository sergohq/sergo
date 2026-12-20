"""Opens a docx with python-docx. A file that cannot be opened becomes a Reject with a message that
says why (processor_baseline.ooxml)."""

import zipfile
from pathlib import Path

import docx
from docx.document import Document as DocxDocument
from docx.opc.exceptions import PackageNotFoundError

from processor_baseline import ooxml
from sergo_processor.processor import Reject


def open_docx(path: Path) -> DocxDocument:
    """Opens the docx, or raises Reject whatever went wrong: the same file fails the same way again,
    so there is no retry."""
    if path.stat().st_size == 0:
        raise Reject("The file is empty")
    try:
        return docx.Document(str(path))
    except Exception as exc:
        not_a_package = isinstance(exc, (PackageNotFoundError, zipfile.BadZipFile))
        if not_a_package and ooxml.is_ole(path):
            message = "This Word file is password-protected, or is an old .doc renamed to .docx"
        else:
            message = ooxml.open_error_message(exc, "Word", PackageNotFoundError)
        raise Reject(message, detail=ooxml.error_detail(exc)) from exc
