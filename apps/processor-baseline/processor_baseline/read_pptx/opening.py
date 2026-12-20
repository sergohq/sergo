"""Opens a pptx with python-pptx. A file that cannot be opened becomes a Reject with a message that
says why (processor_baseline.ooxml)."""

import io
import zipfile
from pathlib import Path

from pptx.exc import PackageNotFoundError
from pptx.package import Package

from processor_baseline import ooxml
from sergo_processor.processor import Reject

STRICT = b"purl.oclc.org/ooxml/"
# Entries that are opened as empty: python-pptx reads every zip entry into memory on open. EMF and
# WMF files are kept, because their text is read.
HEAVY = ("ppt/media/", "ppt/embeddings/")


def open_pptx(path: Path):
    """Returns the Presentation, or raises Reject whatever went wrong: the same file fails the same
    way again, so there is no retry."""
    if path.stat().st_size == 0:
        raise Reject("The file is empty")
    if ooxml.is_ole(path):
        raise Reject("This PowerPoint file is password-protected, "
                     "or is an old .ppt renamed to .pptx")
    try:
        slim = _slim(path)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError) as exc:
        raise Reject("This isn't a PowerPoint file — it may be damaged or renamed",
                     detail=ooxml.error_detail(exc)) from exc
    if _strict(slim):
        # python-pptx only knows the Transitional namespaces. LibreOffice reads Strict files, so
        # Standard (AI), which goes through the PDF, can process them.
        raise Reject("This PowerPoint file is saved as Strict Open XML — save it as a normal "
                     ".pptx, or process it with Standard (AI)")
    try:
        # Presentation() only opens a package whose main part is a pptx or pptm. The main part of a
        # .ppsx or .potx is the same PresentationPart, so skipping that check reads them as they
        # are.
        part = Package.open(slim).main_document_part
        return part.presentation
    except Exception as exc:
        if isinstance(exc, AttributeError):  # the main part is not a presentation (e.g. a theme)
            message = "This isn't a PowerPoint presentation"
        else:
            message = ooxml.open_error_message(exc, "PowerPoint", PackageNotFoundError)
        raise Reject(message, detail=ooxml.error_detail(exc)) from exc


def _slim(path: Path) -> io.BytesIO:
    """Returns the zip with pictures, videos and embedded files replaced by empty entries. The
    relationships are untouched, so python-pptx opens it the same way. On a 76 MB deck this took
    memory from 427 MB down to 268 MB."""
    out = io.BytesIO()
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as dst:
        for info in src.infolist():
            name = info.filename
            heavy = name.startswith(HEAVY) and not name.lower().endswith((".emf", ".wmf"))
            dst.writestr(name, b"" if heavy else src.read(name))
    out.seek(0)
    return out


def _strict(slim: io.BytesIO) -> bool:
    """Whether the file is saved as Strict OOXML: its package relationship types start with
    purl.oclc.org/ooxml/."""
    with zipfile.ZipFile(slim) as z:
        try:
            return STRICT in z.read("_rels/.rels")
        except KeyError:
            return False
        finally:
            slim.seek(0)
