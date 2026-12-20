"""The text in EMF and WMF pictures. An Excel table pasted as a picture and the preview of an OLE
object are metafiles: a list of drawing records, and the records that draw text carry it as
characters. Bytes in, text out; nothing here knows about slides."""

import struct
from itertools import pairwise

EMR_EXTTEXTOUTA, EMR_EXTTEXTOUTW, EMR_EOF = 83, 84, 14
ETO_GLYPH_INDEX = 0x10
META_TEXTOUT, META_EXTTEXTOUT = 0x0521, 0x0A32
WMF_PLACEABLE = b"\xd7\xcd\xc6\x9a"

Piece = tuple[int, int, str]  # (y, x, text): where one record draws its text


def emf_text(blob: bytes) -> str:
    """Returns the text of EMR_EXTTEXTOUTW and EMR_EXTTEXTOUTA records. Text written as glyph
    indices (ETO_GLYPH_INDEX) is not characters and is skipped."""
    pieces, i = [], 0
    while i + 8 <= len(blob):
        kind, size = struct.unpack_from("<II", blob, i)
        if size < 8 or i + size > len(blob) or kind == EMR_EOF:
            break
        if kind in (EMR_EXTTEXTOUTA, EMR_EXTTEXTOUTW) and size >= 76:
            x, y, n, off, options = struct.unpack_from("<iiIII", blob, i + 36)
            wide = kind == EMR_EXTTEXTOUTW
            length = n * (2 if wide else 1)
            if not options & ETO_GLYPH_INDEX and 0 < n < 10_000 and off + length <= size:
                raw = blob[i + off:i + off + length]
                text = raw.decode("utf-16-le" if wide else "cp1252", "replace")
                pieces.append((y, x, text.replace("\x00", "")))
        i += size
    return _lines(pieces)


def wmf_text(blob: bytes) -> str:
    """Returns the text (ANSI) of META_TEXTOUT and META_EXTTEXTOUT records. The records follow the
    headers: 22 bytes if placeable, then 18 bytes."""
    i = 22 if blob[:4] == WMF_PLACEABLE else 0
    if i + 18 > len(blob):
        return ""
    i += struct.unpack_from("<H", blob, i + 2)[0] * 2
    pieces = []
    while i + 6 <= len(blob):
        size, func = struct.unpack_from("<IH", blob, i)
        if size < 3 or i + size * 2 > len(blob) or func == 0:
            break
        rec = blob[i + 6:i + size * 2]
        if func == META_TEXTOUT and len(rec) >= 2:
            n = max(0, struct.unpack_from("<h", rec, 0)[0])
            pad = 2 + n + (n % 2)
            if len(rec) >= pad + 4:
                y, x = struct.unpack_from("<hh", rec, pad)
                pieces.append((y, x, rec[2:2 + n].decode("cp1252", "replace")))
        elif func == META_EXTTEXTOUT and len(rec) >= 8:
            y, x, n, options = struct.unpack_from("<hhhH", rec, 0)
            start = 8 + (8 if options & 0x0006 else 0)  # ETO_OPAQUE or ETO_CLIPPED adds a rectangle
            pieces.append((y, x, rec[start:start + max(0, n)].decode("cp1252", "replace")))
        i += size * 2
    return _lines(pieces)


def _lines(pieces: list[Piece]) -> str:
    """Joins the pieces into lines: pieces whose reference points have a close y share a line, in x
    order."""
    if not pieces:
        return ""
    pieces.sort()
    rows, current, last_y = [], [], None
    span = max(1, (pieces[-1][0] - pieces[0][0]) // 200)
    for y, x, t in pieces:
        if last_y is not None and abs(y - last_y) > span:
            rows.append(sorted(current))
            current = []
        current.append((x, t))
        last_y = y
    rows.append(sorted(current))
    return "\n".join(line for line in (_join(r).strip() for r in rows) if line)


def _join(row: list[tuple[int, str]]) -> str:
    """Joins the (x, text) pieces of one line. Many pictures write every character as its own
    record, so the median step between single-character pieces is taken as the character width, and
    a space is added only where the gap is wider."""
    steps = sorted(b[0] - a[0] for a, b in pairwise(row) if len(a[1]) == 1 and b[0] > a[0])
    if len(steps) < 2:
        return " ".join(t for _, t in row)
    width = steps[len(steps) // 2]
    out = row[0][1]
    for (x1, t1), (x2, t2) in pairwise(row):
        gap = x2 - x1 - len(t1) * width
        out += ("" if gap < 0.5 * width or t1.endswith(" ") else " ") + t2
    return out
