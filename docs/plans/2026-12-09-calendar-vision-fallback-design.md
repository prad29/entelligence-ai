# Competitive Calendar Extraction: Vision Fallback for Unreadable PDFs

Status: validated with user 2026-12-09. Extends `2026-09-04-competitive-calendar-extraction-design.md`, which put OCR/vision out of scope.

## 1. Problem

Five of the last eleven Run History entries are `rejected`, all of them Universal `OneSheetCalendar` PDFs that look normal on screen. Four rejection reasons say the text is "garbled"; the fifth (job `b02e0611`) failed Stage A with zero dates or month headers.

Comparing S3 copies of failing jobs (`b02e0611`, `f268a828`, `1a8429b9`) with passing ones (`6bdc0e8c`, `6b091d98`):

| | Passing | Failing |
|---|---|---|
| Producer | Microsoft Reporting Services PDF Rendering Extension | PScript5.dll + Acrobat Distiller 26.0 (Windows) |
| Fonts | Helvetica / Helvetica-Bold, WinAnsiEncoding | Type3, glyph names `/0 /1 /2 ...`, no ToUnicode |
| Size | ~49 KB | ~125 KB |
| pdfplumber page 1 | `Domestic Release Calendar ...` | `(cid:0)(cid:2)(cid:3)(cid:4) ...` |

The failing files were printed to the "Adobe PDF" printer from the ReportViewer page (one is titled `ReportViewer.aspx.pdf`) instead of exported from the report. The printer driver turns each character into a Type3 glyph numbered per document and drops the Unicode mapping. The text cannot be recovered by any parser. The pages still render perfectly, and the table's vertical rule lines survive as vector lines.

## 2. Detection and routing

New step in `calendar_extract_task.py`, after `extract_calendar_text()` and before `classify()`.

`pdf_text.text_layer_health(text) -> {ok, cid_ratio, reason}` marks the text layer broken when either:

- `(cid:N)` tokens make up more than 20% of non-whitespace characters, or
- the text is longer than 500 characters with zero `M/D` matches and zero `[XXX]` studio codes.

Broken PDFs go to the vision path. Clean exports keep the current text path unchanged.

## 3. Vision path (`calendar_extract/vision.py`)

1. Render each page at 200 DPI with pdfplumber `to_image` (pypdfium2 is already a pdfplumber dependency).
2. Find column boundaries from vertical rule lines taller than 200pt, grouped by x. Observed layouts: `43 / 218 / 393 / 569` and `38 / 190 / 342 / 495`; the last page often has one column. Crop one image per column in reading order. Without rule lines, send the full page.
3. Then one of two shapes, chosen by the bake-off (section 5):
   - Two-step: the vision model transcribes the column crops to plain text in the shape `pdf_text.py` produces, and the existing classify, Mistral extraction and xlsx steps run unchanged.
   - One-step: the vision model gets the crops plus the existing `SYSTEM_PROMPT` and `SCHEMA` and returns rows directly. Classification is skipped.

One Converse call per page. The Bedrock client uses `Config(read_timeout=CALENDAR_EXTRACT_TIMEOUT_SECONDS, retries={"max_attempts": 2})`.

## 4. Data model and status

- Add `extraction_mode: str` (`text` | `vision`) to `CalendarExtractJob`, guarded Alembic migration.
- `rejected` stays reserved for documents that are not calendars.
- If the vision path also fails, the job is `failed` with "PDF text layer unreadable (printed/Type3 fonts) and vision fallback failed".
- If some pages fail, the job completes with the rest and records which pages failed, matching current chunk behavior.
- Run History shows a "Vision" badge for `extraction_mode == "vision"`.

## 5. Model bake-off (`scripts/calendar_eval.py vision`)

Ground truth: the existing 56-row golden set from page 1 (Jul-Dec 2026) of the original `OneSheetCalendar.pdf`, rendered to images. The original PDF is pulled from S3 by job id; if it has expired, a clean export is relabeled.

Real-world check: each model also runs fail12, fail13 and fail37; the harness records row counts (comparable weeks produce about 290-310 rows), and the top two models get a 20-row manual spot check against the rendered pages.

Shapes: two-step and one-step, scored separately.

Shortlist (all confirmed image-capable in the account via `list_foundation_models`, us-east-1): Mistral Large 3, Pixtral Large, Qwen3-VL-235B-A22B, Claude Sonnet 5.5, Claude Haiku 5.5, Amazon Nova 2 Lite, GPT-5.5, Claude Opus 5.5 (ceiling). Qwen's backend is re-checked first, since its 0% text-harness score with 1.1s latency points to a parse failure.

Output: `out/calendar_eval_vision/eval.xlsx` and `summary.md` with per-field accuracy, rows missed, cost per document, latency, retries, and row counts on the failing files.

Decision rule: the cheapest model and shape with full-row accuracy of at least 97%, zero missed rows and under 120s per document. If none qualifies, the most accurate.

### Estimated cost per document (vision path, 3 pages, ~300 rows)

Assumes ~15k input tokens (images + prompt); one-step emits ~30k output tokens; two-step emits ~5k tokens of transcription plus ~$0.05 of Mistral extraction. Prices are per 1M tokens, us-east-1, on-demand, to be replaced by measured usage from the harness.

| Model | In / out | One-step | Two-step |
|---|---|---|---|
| Claude Haiku 5.5 | 0.11 / 0.55 | ~$0.02 | ~$0.05 |
| Mistral Large 3 | 0.50 / 1.50 | ~$0.05 | ~$0.07 |
| Nova 2 Lite | 0.33 / 2.75 | ~$0.09 | ~$0.07 |
| Qwen3-VL-235B | 0.53 / 2.66 | ~$0.09 | ~$0.07 |
| Claude Sonnet 5.5 | 2.20 / 11.00 | ~$0.36 | ~$0.14 |
| Claude Opus 5.5 | 4.40 / 22.00 | ~$0.73 | ~$0.23 |
| GPT-5.5 | ~5 / 30 | ~$0.98 | ~$0.28 |
| Pixtral Large | to confirm | measured | measured |

At roughly one calendar a week, even the most expensive option is under $50 a year, so accuracy decides.

## 6. Fixes to the existing text path (same PR)

1. Pass `CALENDAR_EXTRACT_TIMEOUT_SECONDS` (raised to 240) into the Bedrock client in `bedrock.py`; it currently uses boto3's 60s default and the setting is unused.
2. Per-row validation in `extractor.py`: an unknown `release_day_tag` becomes `""` with the raw tag appended to `miscellaneous`, instead of discarding the whole chunk.
3. Guard against a bare JSON list response before `rec.get("rows")`.
4. On `stopReason == "max_tokens"`, split the chunk in half and retry instead of resending the same request.
5. Split any single month section longer than `_TARGET_CHUNK_CHARS`.
6. Correct Mistral Large 3 pricing in `scripts/calendar_eval.py` (recorded as $2.00/$6.00; Bedrock lists $0.50/$1.50) and the cost note in `config.py`.

## 7. Testing

- Unit: `text_layer_health` on extracted-text fixtures from a broken and a clean file; rule-line column detection for both observed layouts. Fixtures are text snippets, not the PDFs, which are marked confidential.
- Unit: per-row validation and list-response guard.
- Integration (staging): `b02e0611`, `f268a828`, `1a8429b9` complete in `vision` mode with 280-320 rows each; `6bdc0e8c` stays in `text` mode with 290 rows.
- Manual: upload a printed PDF and a clean export in the portal, check badges and downloads.

## 8. Process note

Ask whoever pulls the calendar to use the report's Export to PDF instead of printing to PDF. The fallback handles printed copies, but clean exports stay cheaper and faster.

## 9. Bake-off result and decision (2026-12-09)

Run with `scripts/calendar_eval_vision.py` (8 models, both shapes, golden page plus the three printed uploads; total Bedrock spend about $9). Full results in `out/calendar_eval_vision/summary.md` and `eval.xlsx`.

| Option | Golden full-row acc (adjusted) | Agreement with Opus 5.5 on printed uploads | $/printed calendar | Serial latency |
|---|---|---|---|---|
| Opus 5.5 one-step | 100% | reference | 0.71 | ~196s |
| Sonnet 5.5 one-step | 98.2% | 97.8% | 0.37 | ~142s |
| Haiku 5.5 two-step | 98.2% | 93.9% | 0.04 | ~136s |
| Haiku 5.5 one-step | 96.4% | 92.4% | 0.014 | ~59s |
| Mistral Large 3 two-step | 82.1% | 84.8% | 0.05 | ~118s |

"Adjusted" counts the golden row "Mob Psycho 100 Celebrates Its 10th Anniv" as correct when a model reconstructs "Anniversary", which the prompt asks for; unadjusted figures are 1.8 points lower. GPT-5.5 one-step dropped most rows on multi-page uploads, Qwen3-VL one-step returned empty rows, and Pixtral and Mistral one-step scored 25-48%.

Decision: Claude Sonnet 5.5 (`us.anthropic.claude-sonnet-5-5`), one-step, pages processed in order with the previous page's last release date passed as context. The latency budget is raised from 120s to 180s because the job runs asynchronously. Two-step was rejected because the Mistral text step introduced the errors (article reordering, studio codes not printed, dropped wrapped lines), not the transcription.
