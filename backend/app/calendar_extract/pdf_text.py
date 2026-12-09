"""Column-aware text extraction for multi-column release-calendar PDFs.

`pdfplumber`'s default `extract_text()` (with or without `layout=True`)
reads a page left-to-right by y-position, which interleaves side-by-side
table columns into nonsense on documents like this one (observed directly:
a 3-column "Domestic Release Calendar" comes out with column 1, 2 and 3
scrambled together line-by-line). Movie release calendars are consistently
laid out as N side-by-side date-sorted columns, so column boundaries are
detected from the x-position of the `M/D` date tokens themselves (the one
token guaranteed to start flush-left in every column), then each column is
extracted independently via `within_bbox` (which — unlike `crop` — drops
words that only partially overlap the box instead of splitting a character
in half at the boundary) and concatenated in reading order.

Falls back to plain `extract_text()` when a page doesn't yield a clean
N-way clustering of date tokens (e.g. a sparse page with too few dated
rows, or a genuinely single-column layout) — correctness degrades to
"whatever plain extraction gives you" rather than raising.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_DATE_TOKEN_RE = re.compile(r"^\d{1,2}/\d{1,2}$")
_MIN_CLUSTER_GAP = 25.0
_BOUNDARY_MARGIN = 8.0
_CANDIDATE_COLUMN_COUNTS = (3, 2)


def _cluster_x0(values: list[float], min_gap: float) -> list[list[float]]:
    clusters: list[list[float]] = [[values[0]]]
    for x in values[1:]:
        if x - clusters[-1][-1] <= min_gap:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    return clusters


def _detect_column_bounds(page, n_cols: int) -> list[float] | None:
    words = page.extract_words()
    anchor_x0 = sorted(w["x0"] for w in words if _DATE_TOKEN_RE.match(w["text"]))
    if not anchor_x0:
        return None
    clusters = _cluster_x0(anchor_x0, _MIN_CLUSTER_GAP)
    if len(clusters) != n_cols:
        return None
    centers = [sum(c) / len(c) for c in clusters]
    return [0.0] + [c - _BOUNDARY_MARGIN for c in centers[1:]] + [page.width]


def _extract_page_text(page) -> str:
    for n_cols in _CANDIDATE_COLUMN_COUNTS:
        bounds = _detect_column_bounds(page, n_cols)
        if bounds is not None:
            columns = [
                page.within_bbox((bounds[i], 0, bounds[i + 1], page.height)).extract_text() or ""
                for i in range(len(bounds) - 1)
            ]
            return "\n".join(columns)
    return page.extract_text() or ""


def extract_calendar_text(pdf_bytes: bytes) -> str:
    """Return the calendar's text, one page's columns concatenated left-to-right,
    pages concatenated in order."""
    import pdfplumber

    with pdfplumber.open(__import__("io").BytesIO(pdf_bytes)) as pdf:
        return "\n".join(_extract_page_text(page) for page in pdf.pages)


# ----------------------------------------------------------------------------
# Text-layer health check
#
# Calendars printed to PDF through the "Adobe PDF" printer (PScript5 +
# Acrobat Distiller) instead of exported from the report carry Type3 fonts
# with no ToUnicode map: the page renders fine but pdfplumber reads
# "(cid:0)(cid:2)...". Such files go to the vision fallback (vision.py)
# instead of the text classifier, which would reject them as "garbled".
# ----------------------------------------------------------------------------


_CID_RE = re.compile(r"\(cid:\d+\)")
_ANY_DATE_RE = re.compile(r"\b\d{1,2}/\d{1,2}\b")
_STUDIO_CODE_RE = re.compile(r"\[[A-Z0-9][A-Z0-9 /&.\-]*\]")
_MAX_CID_RATIO = 0.20
_MIN_CHARS_FOR_SIGNAL_CHECK = 500


@dataclass
class TextLayerHealth:
    ok: bool
    cid_ratio: float
    reason: str


def text_layer_health(text: str) -> TextLayerHealth:
    """Whether `text` is usable for the text path. Not ok when there is no
    text at all, when `(cid:N)` placeholders make up more than 20% of the
    non-whitespace characters, or when a non-trivial amount of text has no
    M/D date and no [STUDIO] code anywhere."""
    compact = re.sub(r"\s+", "", text or "")
    if not compact:
        return TextLayerHealth(False, 0.0, "no extractable text")
    cid_chars = sum(len(m) for m in _CID_RE.findall(compact))
    ratio = cid_chars / len(compact)
    if ratio > _MAX_CID_RATIO:
        return TextLayerHealth(False, round(ratio, 3),
                               f"{ratio:.0%} of the text is unmapped glyphs (printed/Type3 fonts)")
    if (len(compact) >= _MIN_CHARS_FOR_SIGNAL_CHECK
            and not _ANY_DATE_RE.search(text) and not _STUDIO_CODE_RE.search(text)):
        return TextLayerHealth(False, round(ratio, 3), "text has no dates or studio codes")
    return TextLayerHealth(True, round(ratio, 3), "ok")
