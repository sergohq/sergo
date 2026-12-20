"""Whether a page has to be viewed: the text alone is not enough to understand it.

Processors store the verdict in chunk metadata (`view`), and agents use it to decide when to ask
for the page image. The input is the amount of text and the PageProfile that pdf.py measures.
"""

from sergo_processor.pdf import PageProfile

# Thresholds for needs_view, set from measurements of 1,588 sample pages.
# Below this much text, even a small picture or a few lines make it a page to view.
FEW_CHARS = 300
# A picture over a quarter of the page makes it a page to view when the text is under 1,200
# characters.
HALF_FIGURE = 0.25
# A picture covering the whole page is a background or an OCR scan: with text, not a page to view.
FULL_FIGURE = 0.9
# The rules of tables and charts. Reading only the text layer loses their structure.
MANY_PATHS = 300


def needs_view(chars: int, profile: PageProfile, text_layer_only: bool) -> bool:
    """Whether the text is not enough and the page itself has to be viewed.

    `chars` is the length of the text an agent will read (the text layer or a transcription).
    `text_layer_only` is set when only the text layer is read, which loses the structure of tables
    and charts, so pages with many lines are flagged too.

    A page without text is flagged only when something is drawn on it: a scan, a picture, a font
    whose text cannot be extracted. A blank page has nothing to see, and a model shown one tends
    to invent content.
    """
    if chars == 0:
        return not profile.blank
    if chars < FEW_CHARS and (profile.figure >= 0.05 or profile.paths >= 50):
        return True
    if HALF_FIGURE <= profile.figure < FULL_FIGURE and chars < 1200:
        return True
    return text_layer_only and profile.paths >= MANY_PATHS


def page_metadata(chars: int, profile: PageProfile, view: bool) -> dict:
    """Page facts stored in chunk metadata. `view` is the verdict. The rest is kept raw so the
    thresholds can be re-evaluated later."""
    counted = {} if profile.objects is None else {"objects": profile.objects}
    return {"chars": chars, "figure": round(profile.figure, 3), "paths": profile.paths, **counted,
            "view": view}
