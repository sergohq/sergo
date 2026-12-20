"""The processing presets an install comes with. Defaults live in code, and the DB holds only
what an admin changed.

presets.py overlays the rows of `processing_presets` and `processing_preset_rules` (what an admin
changed, deleted or created) on these defaults to get the presets in effect. A change here
reaches an untouched install with the upgrade alone. Fields an admin changed stay as they are,
and the admin screen shows the new default. No migration is needed to change a default.

A rule always states its read_as, so that what it reads is known even before the processor has
announced itself (the first start of a new version).
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Rule:
    processor_id: str
    read_as: str | None = None
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    description: str
    position: int
    rules: dict[str, Rule]
    availability: str = "all"  # off · admins · all


# Office formats that go through a PDF rendition. In Basic, docx and pptx are read from the
# original instead
OFFICE = ("docx", "pptx", "xlsx", "doc", "ppt", "xls", "odt", "odp", "ods")
TEXT = ("txt", "md")

_PDF_TEXT = Rule("read-pdf.pypdfium2")
_VIA_PDF = Rule("read-pdf.pypdfium2", "pdf")
_PLAIN = Rule("read-text.plain")
_AI = Rule("transcribe-page.llm")
_AI_VIA_PDF = Rule("transcribe-page.llm", "pdf")

PRESETS: tuple[Preset, ...] = (
    Preset(
        "basic", "Basic",
        "Reads the text already in the file. Fast and free; scanned pages come out empty.",
        position=0,
        rules={
            "pdf": _PDF_TEXT,
            **{f: _PLAIN for f in TEXT},
            **{f: _VIA_PDF for f in OFFICE},
            # Read from the original: headings, lists and tables survive, and there is no wait
            # for LibreOffice. docx pages are estimated first and later matched to the pages of
            # the PDF rendition. pptx pages are slide numbers
            "docx": Rule("read-docx.python-docx"),
            "pptx": Rule("read-pptx.python-pptx"),
        },
    ),
    Preset(
        "standard-ai", "Standard (AI)",
        "A language model reads each page. Better on scans, tables and slides; costs credits. "
        "Plain text is read as-is, free.",
        position=1,
        rules={
            "pdf": _AI,
            **{f: _AI_VIA_PDF for f in OFFICE},
            # Free rows inside the same preset: no model, no measuring, no credits
            **{f: _PLAIN for f in TEXT},
        },
    ),
)

BY_ID: dict[str, Preset] = {p.id: p for p in PRESETS}
# Preset fields that can be overridden. NULL in the DB means the default applies
FIELDS = ("name", "description", "position", "availability")
