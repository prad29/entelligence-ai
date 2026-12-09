"""Row extraction: calendar text -> validated list of row dicts.

One Converse call per chunk (see `_chunk_text`), each chunk holding as many
whole "MONTH - YEAR" sections as fit under `_TARGET_CHUNK_CHARS` — sized to
match scripts/calendar_eval.py's harness-validated single-call shape (the
harness fed one page, ~5-6k chars, in one call at 98% full-row accuracy). A
calendar spanning many months (like the multi-year sample) is therefore
split across a handful of calls rather than one call per month, keeping each
chunk's cross-references (e.g. the un-truncated "Studio Ghibli Fest" form
needed to fix truncated instances elsewhere) as complete as practical.

A single section longer than the target is split at a date line, and so is
a chunk whose call fails (typically output truncated at max_tokens); the
second half always carries the enclosing "MONTH - YEAR" header so bare
"M/D" dates still resolve to the right year.

Rows are normalized one by one (`normalize_rows`) rather than validated as
a block, so one odd row (an unknown day tag, a missing key) no longer
discards every other row in its chunk.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.calendar_extract.prompt import (
    DAY_TAGS,
    FIELD_ORDER,
    PROMPT_ONLY_SUFFIX,
    SCHEMA,
    SYSTEM_PROMPT,
    USER_TEXT_PREFIX,
)

_TARGET_CHUNK_CHARS = 6000
_MIN_SPLIT_CHARS = 1500
_MAX_SPLIT_DEPTH = 2
_SECTION_RE = re.compile(
    r"(?m)^\s*(JAN(?:UARY)?|FEB(?:RUARY)?|MAR(?:CH)?|APR(?:IL)?|MAY|JUN(?:E)?|JUL(?:Y)?|"
    r"AUG(?:UST)?|SEP(?:TEMBER)?|OCT(?:OBER)?|NOV(?:EMBER)?|DEC(?:EMBER)?)\s*-\s*\d{4}\s*$"
)
_DATE_LINE_RE = re.compile(r"^\s*\d{1,2}/\d{1,2}\b")


def _split_chunk(text: str) -> list[str]:
    """Split `text` in two at the date line nearest its middle. The second
    part is prefixed with the last "MONTH - YEAR" header of the first part.
    Returns [text] unchanged when there is no usable date line."""
    lines = text.splitlines(keepends=True)
    if len(lines) < 4:
        return [text]
    mid = len(lines) // 2
    cut = next((i for i in range(mid, len(lines)) if _DATE_LINE_RE.match(lines[i])), None)
    if cut is None:
        cut = next((i for i in range(mid, 0, -1) if _DATE_LINE_RE.match(lines[i])), None)
    if not cut:
        return [text]
    header = None
    for line in lines[:cut]:
        if _SECTION_RE.match(line.rstrip("\n")):
            header = line if line.endswith("\n") else line + "\n"
    tail = "".join(lines[cut:])
    if header and not _SECTION_RE.match(lines[cut].rstrip("\n")):
        tail = header + tail
    return ["".join(lines[:cut]), tail]


def _split_to_size(text: str, target: int) -> list[str]:
    if len(text) <= target:
        return [text]
    parts = _split_chunk(text)
    if len(parts) == 1:
        return parts
    return [piece for part in parts for piece in _split_to_size(part, target)]


def _chunk_text(text: str, target_chars: int = _TARGET_CHUNK_CHARS) -> list[str]:
    starts = [m.start() for m in _SECTION_RE.finditer(text)]
    if not starts:
        return _split_to_size(text, target_chars)
    sections = [text[starts[i]:starts[i + 1] if i + 1 < len(starts) else len(text)]
                for i in range(len(starts))]
    pieces = [piece for section in sections for piece in _split_to_size(section, target_chars)]
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if current and len(current) + len(piece) > target_chars:
            chunks.append(current)
            current = piece
        else:
            current += piece
    if current:
        chunks.append(current)
    return chunks


def normalize_rows(rows: object) -> tuple[list[dict], list[str]]:
    """Coerce model output into clean rows. Returns (rows, notes).

    - non-object entries and rows without a title or release date are dropped
    - missing keys are filled with ""
    - an unknown release_day_tag becomes "" (with release_day_date cleared)
      and the raw tag is appended to miscellaneous
    """
    if not isinstance(rows, list):
        return [], ["'rows' is not a list"]
    out: list[dict] = []
    notes: list[str] = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            notes.append(f"row {i}: not an object, dropped")
            continue
        clean = {k: "" if row.get(k) is None else str(row.get(k)).strip() for k in FIELD_ORDER}
        if not clean["movie_title"] or not clean["release_date"]:
            notes.append(f"row {i}: missing title or release date, dropped")
            continue
        tag = clean["release_day_tag"]
        if tag not in DAY_TAGS:
            notes.append(f"row {i}: unknown release_day_tag {tag!r} moved to miscellaneous")
            clean["release_day_tag"] = ""
            clean["release_day_date"] = ""
            clean["miscellaneous"] = f"{clean['miscellaneous']}; {tag}" if clean["miscellaneous"] else tag
        out.append(clean)
    return out, notes


@dataclass
class ExtractionOutcome:
    rows: list[dict] = field(default_factory=list)
    chunks_total: int = 0
    chunks_failed: int = 0
    errors: list[str] = field(default_factory=list)


def _extract_chunk(chunk: str, label: str, outcome: ExtractionOutcome, job_id: str | None,
                   depth: int = 0) -> None:
    from app.calendar_extract.bedrock import call_converse_json
    from app.observability.constants import TASK_CALENDAR_EXTRACT

    try:
        rec, _usage = call_converse_json(
            system_prompt=SYSTEM_PROMPT,
            prompt_only_suffix=PROMPT_ONLY_SUFFIX,
            schema=SCHEMA,
            user_text=USER_TEXT_PREFIX + chunk,
            tool_name="emit_calendar_rows",
            task_type=TASK_CALENDAR_EXTRACT,
            job_id=job_id,
            # 6000-char chunks can hold 100+ dense entries in the later,
            # terser years of a multi-year calendar; 8000 truncated mid-
            # JSON on a real run (confirmed: that chunk needed 8133).
            max_tokens=16000,
        )
    except Exception as exc:  # noqa: BLE001
        if depth < _MAX_SPLIT_DEPTH and len(chunk) >= _MIN_SPLIT_CHARS:
            parts = _split_chunk(chunk)
            if len(parts) == 2:
                for j, part in enumerate(parts):
                    _extract_chunk(part, f"{label}.{j}", outcome, job_id, depth + 1)
                return
        outcome.chunks_failed += 1
        outcome.errors.append(f"chunk {label}: {exc}")
        return

    rows, notes = normalize_rows(rec.get("rows"))
    if not rows and notes:
        outcome.chunks_failed += 1
        outcome.errors.append(f"chunk {label}: " + "; ".join(notes[:5]))
        return
    outcome.rows.extend(rows)


def extract_calendar_rows(text: str, job_id: str | None = None) -> ExtractionOutcome:
    outcome = ExtractionOutcome()
    chunks = _chunk_text(text)
    outcome.chunks_total = len(chunks)
    for i, chunk in enumerate(chunks):
        _extract_chunk(chunk, str(i), outcome, job_id)
    return outcome
