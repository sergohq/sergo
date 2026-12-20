"""ooxml: what the docx and pptx readers share. Their own tests cover the messages for files that
cannot be opened."""

from pathlib import Path

import docx
import lxml.etree
import pptx
import pytest
from processor_baseline import ooxml, read_docx, read_pptx

from sergo_processor.processor import Reject


def _raised(code: str, filename: str) -> Exception:
    """Returns the exception raised by code that claims to live in the given file."""
    try:
        exec(compile(code, filename, "exec"), {})  # noqa: S102  # fixed code, a faked location
    except Exception as exc:  # noqa: BLE001
        return exc
    raise AssertionError("the code did not raise")


@pytest.mark.parametrize("package, library", [(read_docx, "docx"), (read_pptx, "pptx")])
def test_an_exception_from_our_own_modules_is_not_a_reject(package, library):
    # The check goes by the path of the file that raised, so no directory of ours may be named
    # after a library. A bug of ours must stay an ordinary exception, which is retried.
    for path in Path(package.__file__).parent.glob("*.py"):
        assert not ooxml.is_library_file(str(path), library)
        exc = _raised("raise KeyError('ours')", str(path))
        ooxml.reject_if_from_library(exc, "Word", library)  # returns without raising


@pytest.mark.parametrize("module, library", [(docx, "docx"), (pptx, "pptx")])
def test_an_exception_from_the_library_or_lxml_is_a_reject(module, library):
    for filename in (module.__file__, "src/lxml/etree.pyx"):
        exc = _raised("raise KeyError('rId9')", filename)
        with pytest.raises(Reject, match="Can't read this Word file's contents") as caught:
            ooxml.reject_if_from_library(exc, "Word", library)
        assert caught.value.detail == "KeyError: 'rId9'" and caught.value.__cause__ is exc
    assert ooxml.is_library_file(lxml.etree.__file__, library)


def test_markdown_table_pads_short_rows_and_marks_the_header():
    assert ooxml.markdown_table([["a", "b", "c"], ["1"]]) == (
        "| a | b | c |\n| --- | --- | --- |\n| 1 |  |  |")
    assert ooxml.markdown_table([]) == ""
    assert ooxml.escape_cell("1|2") == "1\\|2"
