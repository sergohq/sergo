"""Detects a broken text layer. When a PDF font has no character map (ToUnicode), its text comes
out as unrelated characters.

This is common in PDFs made from hwp files: the page picture is good Korean, but the text is a mix
of Arabic letters, rare Han characters and symbols, like "㦹䚝ᴸ…ٻډ⦒". Real text sticks to one or
two scripts (Hangul and Latin, Hangul and Han, kana and Han, and so on), so the check looks at how
the non-Latin letters are spread over scripts. Punctuation and symbols are left out. Control
characters are ignored, because many good PDFs write spaces as \x01. A wrong verdict costs one
page, not the document: that page is read from its picture (AI) or treated as empty (Basic).
"""

import unicodedata
from collections import Counter

# No verdict below this many non-Latin letters, so a short page number or header is not misjudged
MIN_LETTERS = 20
# Broken if the two most common scripts cover less than this share of the non-Latin letters
TOP_TWO_SHARE = 0.7
# CJK Extension A (U+3400–4DBF) hardly occurs in Korean, modern Chinese or Japanese text, and
# broken characters tend to land there. It does occur in old texts, Cantonese and personal names,
# so a page that is mostly Han (Chinese text) is not called broken on this alone. On a broken page
# the rare Han characters are mixed with unrelated scripts such as Arabic or Hangul, so the Han
# share is low (about 40% on one sample).
RARE_HAN_SHARE = 0.1
HAN_ONLY_SHARE = 0.8


# Scripts that one language writes together count as one: Japanese mixes both kana with Han
_COUNTED_AS = {"HIRAGANA": "CJK", "KATAKANA": "CJK", "HALFWIDTH": "CJK", "FULLWIDTH": "CJK"}


def looks_broken(text: str) -> bool:
    """Whether the text of a page looks like the output of a font without a character map: its
    non-Latin letters are spread over more than two scripts, or many of them are rare Han characters
    on a page that is not mostly Han. False when there are too few letters for a verdict."""
    letters = [ch for ch in text if ord(ch) > 0x24F and unicodedata.category(ch).startswith("L")]
    if len(letters) < MIN_LETTERS:
        return False
    per_script = Counter(_script(ch) for ch in letters)
    top_two = sum(count for _, count in per_script.most_common(2))
    rare_han = sum(1 for ch in letters if 0x3400 <= ord(ch) <= 0x4DBF)
    han = per_script.get("CJK", 0)
    return (top_two / len(letters) < TOP_TWO_SHARE
            or (rare_han / len(letters) > RARE_HAN_SHARE and han / len(letters) < HAN_ONLY_SHARE))


def _script(ch: str) -> str:
    """Returns the first word of the Unicode name (HANGUL, CJK, ARABIC, ...): roughly the script."""
    try:
        first = unicodedata.name(ch).split()[0]
    except ValueError:
        return "UNKNOWN"
    return _COUNTED_AS.get(first, first)
