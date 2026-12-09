"""Vision fallback: page images -> calendar rows.

Used when `pdf_text.text_layer_health` says the PDF's text layer is
unusable (see docs/plans/2026-12-09-calendar-vision-fallback-design.md).
Each page is rendered and cropped into one image per table column, using
the table's vertical rule lines, which survive printing even when the
fonts do not. Pages are sent in order, one Converse call each, to
CALENDAR_EXTRACT_VISION_MODEL_ID with the production extraction prompt and
schema ("one-step"); the previous page's last release date is passed along
so entries that continue at the top of a page keep their date.

Model and shape were chosen by scripts/calendar_eval_vision.py on
2026-12-09: Claude Sonnet 5.5 one-step, 98.2% full-row accuracy on the
golden page rendered as images, 97.8% row agreement with Opus 5.5 on the
real printed uploads, about $0.37 and 2.5 minutes per 3-page calendar.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

from app.calendar_extract.extractor import normalize_rows
from app.calendar_extract.prompt import PROMPT_ONLY_SUFFIX, SCHEMA, SYSTEM_PROMPT

DPI = 200
MAX_PAGES = 12
_MIN_RULE_HEIGHT = 200.0
_RULE_DEDUPE = 3.0

_PAGE_INTRO = (
    "The images below are the columns of page {page} of a studio domestic release calendar, "
    "in left-to-right reading order; each column reads top to bottom. {context}"
    "Extract every movie-release row from these images."
)


def column_bounds(page) -> tuple[list[float], float, float] | None:
    """x positions of the table's vertical rules plus their top and bottom,
    or None when the page has fewer than two such rules."""
    rules = [e for e in (page.lines + page.rects + page.edges)
             if abs(e["x0"] - e["x1"]) < 1.5 and (e["bottom"] - e["top"]) > _MIN_RULE_HEIGHT]
    xs: list[float] = []
    for x in sorted(e["x0"] for e in rules):
        if not xs or x - xs[-1] > _RULE_DEDUPE:
            xs.append(x)
    if len(xs) < 2:
        return None
    return xs, min(e["top"] for e in rules), max(e["bottom"] for e in rules)


def page_column_images(page) -> list[bytes]:
    """PNG bytes, one per table column (or the whole page without rules)."""
    img = page.to_image(resolution=DPI).original.convert("RGB")
    scale = DPI / 72.0
    bounds = column_bounds(page)
    if bounds is None:
        boxes = [(0, 0, img.width, img.height)]
    else:
        xs, top, bottom = bounds
        boxes = [(int((xs[k] - 2) * scale), int((top - 4) * scale),
                  int((xs[k + 1] + 2) * scale), int((bottom + 2) * scale))
                 for k in range(len(xs) - 1)]
    crops = []
    for box in boxes:
        buf = io.BytesIO()
        img.crop(box).save(buf, format="PNG", optimize=True)
        crops.append(buf.getvalue())
    return crops


@dataclass
class VisionOutcome:
    rows: list[dict] = field(default_factory=list)
    pages_total: int = 0
    pages_failed: int = 0
    errors: list[str] = field(default_factory=list)


def extract_rows_from_images(pdf_bytes: bytes, job_id: str | None = None) -> VisionOutcome:
    import pdfplumber

    from app.calendar_extract.bedrock import call_converse_json
    from app.config import settings
    from app.observability.constants import TASK_CALENDAR_EXTRACT

    outcome = VisionOutcome()
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        pages = pdf.pages
        if len(pages) > MAX_PAGES:
            outcome.errors.append(f"only the first {MAX_PAGES} of {len(pages)} pages were read")
            pages = pages[:MAX_PAGES]
        outcome.pages_total = len(pages)
        for n, page in enumerate(pages, start=1):
            context = ""
            if outcome.rows:
                context = (f"The previous page ended in the section for release date "
                           f"{outcome.rows[-1]['release_date']}; entries at the top of this page "
                           "with no date line of their own belong to it. ")
            try:
                images = page_column_images(page)
                content = [{"text": _PAGE_INTRO.format(page=n, context=context)}] + [
                    {"image": {"format": "png", "source": {"bytes": b}}} for b in images
                ]
                rec, _usage = call_converse_json(
                    system_prompt=SYSTEM_PROMPT,
                    prompt_only_suffix=PROMPT_ONLY_SUFFIX,
                    schema=SCHEMA,
                    user_text="",
                    content=content,
                    tool_name="emit_calendar_rows",
                    task_type=TASK_CALENDAR_EXTRACT,
                    job_id=job_id,
                    max_tokens=16000,
                    model_id=settings.CALENDAR_EXTRACT_VISION_MODEL_ID,
                )
            except Exception as exc:  # noqa: BLE001
                outcome.pages_failed += 1
                outcome.errors.append(f"page {n}: {exc}")
                continue
            rows, notes = normalize_rows(rec.get("rows"))
            if not rows and notes:
                outcome.pages_failed += 1
                outcome.errors.append(f"page {n}: " + "; ".join(notes[:5]))
                continue
            outcome.rows.extend(rows)
    return outcome
