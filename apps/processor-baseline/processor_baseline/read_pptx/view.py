"""Whether a slide has to be viewed in the original (metadata.view), decided from its shapes: the
number of pictures, charts, SmartArt and shapes without text, and the length of the slide text.

These are the thresholds of the PDF rule (sergo_processor.page_view.needs_view), applied to the
shapes of a slide. They were set by looking at the rendered slides for which a review of this
reader's output found the verdict wrong.
"""

from processor_baseline.read_pptx.slide import SlideContent

FEW_CHARS = 300  # with less text than this, a small picture, SmartArt or a few shapes is enough
SOME_FIGURE = 0.05
# A picture covering 15% or more of the slide counts when the text is under 1,200 characters. This
# is lower than the 1/4 of the PDF rule, because logos are not counted here.
HALF_FIGURE = 0.15
FULL_FIGURE = 0.9  # a slide-covering picture is background: no view if there is text
MANY_CHARS = 1200
DIAGRAM = 10  # this many shapes without text are a diagram drawn with shapes
FEW_DRAWINGS = 3


def view_metadata(s: SlideContent, chars: int) -> dict:
    """Returns the facts about a page: view is the verdict, and the rest are raw numbers so the
    thresholds can be tuned again later. chars is the slide text without the notes, because notes do
    not explain a picture."""
    figure = round(min(1.0, sum(s.pictures)), 3)
    if chars == 0:
        view = bool(s.pictures or s.background or s.charts or s.smartart or s.drawings)
    else:
        view = (s.charts > 0 or s.drawings >= DIAGRAM
                or (chars < FEW_CHARS and (figure >= SOME_FIGURE or s.smartart > 0
                                           or s.drawings >= FEW_DRAWINGS))
                or (HALF_FIGURE <= figure < FULL_FIGURE and chars < MANY_CHARS))
    return {"chars": chars, "figure": figure, "pictures": len(s.pictures), "charts": s.charts,
            "smartart": s.smartart, "drawings": s.drawings, "view": view}
