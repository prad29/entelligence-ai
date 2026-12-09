"""Competitive Calendar Extraction: text-layer health check, chunking, row
normalization, column detection, the Bedrock wrapper's response handling,
and the task's text/vision routing.

No network, Bedrock or Postgres: Bedrock is a fake client, the task runs
against in-memory SQLite, and S3 is patched out.
"""

from __future__ import annotations

import json

import pytest
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from app.calendar_extract import extractor, vision
from app.calendar_extract.pdf_text import text_layer_health
from app.models import CalendarExtractJob

CLEAN_TEXT = (
    "Domestic Release Calendar\nDate from Jul-03-2026 Sorted By Date\nJULY - 2026\n"
    + "7/3 MINIONS & MONSTERS - PG (W-07/01)\nBACKROOMS [A24] - R ((2)\n"
    + "7/10 YOUNG WASHINGTON [ANGEL] - PG-13\nMOANA [DIS] - PG\n" * 10
)

# First characters pdfplumber returns for a calendar printed to "Adobe PDF"
# (PScript5 + Acrobat Distiller, Type3 fonts without a ToUnicode map).
PRINTED_TEXT = (
    "(cid:0)(cid:2)(cid:3)(cid:4)(cid:5)(cid:6)(cid:7)(cid:8)(cid:9) (cid:10)(cid:11)(cid:12)"
    "(cid:13)(cid:14)(cid:15)(cid:13)(cid:16)(cid:17)(cid:16)(cid:18) !(cid:8)(cid:7)(cid:3)"
    "(cid:4)\"(cid:5)#$(cid:5)(cid:0)(cid:2)(cid:3)(cid:4)\n"
    "(cid:5)(cid:5)(cid:5)(cid:5)(cid:5)(cid:5)(cid:5)(cid:5)(cid:5)(cid:5)(cid:10)%&'()'"
    "(cid:26)(cid:5)(cid:13)(cid:5)(cid:16)(cid:17)(cid:16)(cid:18) (cid:14)(cid:16)*(cid:16)\n"
) * 20


def _row(**overrides):
    row = {"movie_title": "Moana", "release_date": "2026-07-10", "studio": "DIS", "rating": "PG",
           "release_day_tag": "", "release_day_date": "", "miscellaneous": ""}
    row.update(overrides)
    return row


# ----------------------------------------------------------------------------
# text_layer_health
# ----------------------------------------------------------------------------

def test_health_clean_text_is_ok():
    assert text_layer_health(CLEAN_TEXT).ok


def test_health_printed_type3_text_is_not_ok():
    health = text_layer_health(PRINTED_TEXT)
    assert not health.ok
    assert health.cid_ratio > 0.5
    assert "unmapped glyphs" in health.reason


def test_health_empty_text_is_not_ok():
    health = text_layer_health("  \n ")
    assert not health.ok
    assert health.reason == "no extractable text"


def test_health_long_text_without_dates_or_studios_is_not_ok():
    health = text_layer_health("Quarterly results narrative without any calendar signal. " * 20)
    assert not health.ok
    assert "no dates or studio codes" in health.reason


def test_health_short_text_without_signal_is_left_to_the_classifier():
    assert text_layer_health("Hello world").ok


# ----------------------------------------------------------------------------
# normalize_rows
# ----------------------------------------------------------------------------

def test_normalize_moves_unknown_tag_to_misc_and_keeps_the_row():
    rows, notes = extractor.normalize_rows([
        _row(release_day_tag="NYLA", release_day_date="2026-07-08", miscellaneous="(LTD)"),
        _row(movie_title="Elio"),
    ])
    assert len(rows) == 2
    assert rows[0]["release_day_tag"] == ""
    assert rows[0]["release_day_date"] == ""
    assert rows[0]["miscellaneous"] == "(LTD); NYLA"
    assert any("NYLA" in n for n in notes)


def test_normalize_fills_missing_keys_and_drops_unusable_rows():
    rows, notes = extractor.normalize_rows([
        {"movie_title": "Elio", "release_date": "2026-07-10"},
        {"movie_title": "", "release_date": "2026-07-10"},
        "not a row",
    ])
    assert rows == [_row(movie_title="Elio", studio="", rating="")]
    assert len(notes) == 2


def test_normalize_rejects_non_list():
    rows, notes = extractor.normalize_rows({"rows": []})
    assert rows == []
    assert notes


# ----------------------------------------------------------------------------
# chunking
# ----------------------------------------------------------------------------

def _dense_section(header: str, n: int) -> str:
    lines = [header]
    for i in range(n):
        lines.append(f"11/{(i % 28) + 1} TITLE NUMBER {i:03d} " + "X" * 150 + " [UNI] - PG")
        lines.append(f"SECOND ENTRY {i:03d} " + "Y" * 40 + " [WB]")
    return "\n".join(lines) + "\n"


def test_split_chunk_cuts_at_a_date_line_and_carries_the_header():
    text = "OCTOBER - 2026\n10/2 A [UNI]\nB [WB]\n10/9 C [SNY]\n10/16 D [PAR]\nE [DIS]\n10/23 F [A24]\n"
    first, second = extractor._split_chunk(text)
    assert second.startswith("OCTOBER - 2026\n10/")
    assert first + second[len("OCTOBER - 2026\n"):] == text


def test_chunk_text_splits_an_oversized_section_and_keeps_every_line_once():
    text = _dense_section("NOVEMBER - 2026", 40)
    assert len(text) > extractor._TARGET_CHUNK_CHARS
    chunks = extractor._chunk_text(text)
    assert len(chunks) > 1
    assert all(c.startswith("NOVEMBER - 2026\n") for c in chunks)
    body = [line for c in chunks for line in c.splitlines() if line != "NOVEMBER - 2026"]
    assert body == [line for line in text.splitlines() if line != "NOVEMBER - 2026"]


def test_failed_chunk_is_split_and_retried(monkeypatch):
    import app.calendar_extract.bedrock as bedrock

    section = _dense_section("NOVEMBER - 2026", 16)
    assert len(extractor._chunk_text(section)) == 1
    limit = int(len(section) * 0.75)
    calls = []

    def fake_call(**kwargs):
        text = kwargs["user_text"]
        calls.append(len(text))
        if len(text) > limit:
            raise RuntimeError("calendar_extract Bedrock call failed after retry: truncated JSON")
        return {"rows": [_row(movie_title=f"T{len(calls)}")]}, None

    monkeypatch.setattr(bedrock, "call_converse_json", fake_call)
    outcome = extractor.extract_calendar_rows(section)
    assert outcome.chunks_failed == 0
    assert len(outcome.rows) == 2
    assert calls[0] > limit and all(n <= limit for n in calls[1:])


# ----------------------------------------------------------------------------
# vision column detection
# ----------------------------------------------------------------------------

class _FakePage:
    def __init__(self, xs, top=60.0, bottom=760.0):
        self.lines = [{"x0": x, "x1": x, "top": top, "bottom": bottom} for x in xs]
        self.rects = []
        self.edges = [{"x0": x + 0.4, "x1": x + 0.4, "top": top, "bottom": bottom} for x in xs]


def test_column_bounds_from_rule_lines():
    bounds = vision.column_bounds(_FakePage([43, 218, 219, 393, 394, 569]))
    assert bounds == ([43, 218, 393, 569], 60.0, 760.0)


def test_column_bounds_other_layout_and_single_column_page():
    assert vision.column_bounds(_FakePage([38, 190, 342, 343, 495]))[0] == [38, 190, 342, 495]
    assert vision.column_bounds(_FakePage([43, 218]))[0] == [43, 218]


def test_column_bounds_ignores_short_lines_and_pages_without_rules():
    page = _FakePage([43, 218, 393])
    for e in page.lines + page.edges:
        e["bottom"] = e["top"] + 50
    assert vision.column_bounds(page) is None


# ----------------------------------------------------------------------------
# Bedrock wrapper
# ----------------------------------------------------------------------------

class _FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return {"output": {"message": {"content": [{"text": item}]}},
                "usage": {"inputTokens": 10, "outputTokens": 5}}


@pytest.fixture
def fake_bedrock(monkeypatch):
    import app.calendar_extract.bedrock as bedrock

    monkeypatch.setattr(bedrock, "log_llm_call", lambda *a, **k: None)

    def install(responses):
        client = _FakeClient(responses)
        monkeypatch.setattr(bedrock, "_client", client)
        return client

    return bedrock, install


def _call(bedrock, **overrides):
    kwargs = dict(system_prompt="sys", prompt_only_suffix=" json only", schema={"type": "object"},
                  user_text="calendar text", tool_name="emit", task_type="calendar_extract",
                  model_id="mistral.mistral-large-3-675b-instruct")
    kwargs.update(overrides)
    return bedrock.call_converse_json(**kwargs)


def test_configured_models_have_an_explicit_backend():
    import app.calendar_extract.bedrock as bedrock
    from app.config import settings

    assert settings.CALENDAR_EXTRACT_MODEL_ID in bedrock._MODEL_BACKENDS
    assert settings.CALENDAR_EXTRACT_VISION_MODEL_ID in bedrock._MODEL_BACKENDS


def test_bare_list_response_is_wrapped_as_rows(fake_bedrock):
    bedrock, install = fake_bedrock
    install([json.dumps([_row()])])
    rec, _ = _call(bedrock)
    assert rec == {"rows": [_row()]}


def test_temperature_rejection_does_not_use_up_the_repair_retry(fake_bedrock):
    bedrock, install = fake_bedrock
    client = install([RuntimeError("`temperature` is deprecated for this model"),
                      "not json", json.dumps({"rows": []})])
    rec, _ = _call(bedrock)
    assert rec == {"rows": []}
    assert len(client.calls) == 3
    assert "temperature" in client.calls[0]["inferenceConfig"]
    assert "temperature" not in client.calls[2]["inferenceConfig"]
    assert "failed to parse" in client.calls[2]["messages"][0]["content"][-1]["text"]


def test_content_blocks_and_model_override_are_sent(fake_bedrock):
    bedrock, install = fake_bedrock
    client = install([json.dumps({"rows": []})])
    content = [{"text": "page 1"}, {"image": {"format": "png", "source": {"bytes": b"png"}}}]
    _call(bedrock, content=content, model_id="qwen.qwen3-vl-235b-a22b")
    sent = client.calls[0]
    assert sent["modelId"] == "qwen.qwen3-vl-235b-a22b"
    assert sent["messages"][0]["content"] == content


# ----------------------------------------------------------------------------
# Task routing
# ----------------------------------------------------------------------------

@pytest.fixture
def task_env(monkeypatch):
    import app.tasks.calendar_extract_task as task_mod

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(task_mod, "engine", engine)
    monkeypatch.setattr(task_mod.storage, "get_bytes", lambda key: b"%PDF-fake")
    written = {}
    monkeypatch.setattr(task_mod.storage, "put_bytes", lambda key, data: written.setdefault(key, data))
    monkeypatch.setattr(task_mod.batch_io, "build_output_xlsx", lambda rows: b"xlsx")

    with Session(engine) as s:
        s.add(CalendarExtractJob(id="job-1", file_hash="h", file_path="competitive-calendar-in/job-1.pdf"))
        s.commit()

    def get_job():
        with Session(engine) as s:
            return s.get(CalendarExtractJob, "job-1")

    yield task_mod, get_job, written
    engine.dispose()


def _fail_if_called(*a, **k):
    raise AssertionError("should not be called")


def test_printed_pdf_goes_to_vision_and_completes(task_env, monkeypatch):
    task_mod, get_job, written = task_env
    monkeypatch.setattr(task_mod, "extract_calendar_text", lambda b: PRINTED_TEXT)
    monkeypatch.setattr(task_mod, "classify", _fail_if_called)
    monkeypatch.setattr(task_mod, "extract_calendar_rows", _fail_if_called)
    monkeypatch.setattr(task_mod, "extract_rows_from_images",
                        lambda b, job_id=None: vision.VisionOutcome(rows=[_row(), _row(movie_title="Elio")],
                                                                    pages_total=3))
    task_mod.process_calendar_job("job-1")
    job = get_job()
    assert job.status == "completed"
    assert job.extraction_mode == "vision"
    assert job.rows_extracted == 2
    assert job.is_release_calendar is True
    assert job.model_id == task_mod.settings.CALENDAR_EXTRACT_VISION_MODEL_ID
    assert job.error is None
    assert written


def test_printed_pdf_with_partial_page_failure_completes_with_a_note(task_env, monkeypatch):
    task_mod, get_job, _ = task_env
    monkeypatch.setattr(task_mod, "extract_calendar_text", lambda b: PRINTED_TEXT)
    monkeypatch.setattr(task_mod, "extract_rows_from_images",
                        lambda b, job_id=None: vision.VisionOutcome(rows=[_row()], pages_total=3,
                                                                    pages_failed=1, errors=["page 3: timeout"]))
    task_mod.process_calendar_job("job-1")
    job = get_job()
    assert job.status == "completed"
    assert job.error.startswith("1/3 page(s) failed")


def test_vision_with_every_page_failing_marks_the_job_failed(task_env, monkeypatch):
    task_mod, get_job, _ = task_env
    monkeypatch.setattr(task_mod, "extract_calendar_text", lambda b: PRINTED_TEXT)
    monkeypatch.setattr(task_mod, "extract_rows_from_images",
                        lambda b, job_id=None: vision.VisionOutcome(pages_total=3, pages_failed=3,
                                                                    errors=["page 1: boom"]))
    task_mod.process_calendar_job("job-1")
    job = get_job()
    assert job.status == "failed"
    assert job.extraction_mode == "vision"
    assert "vision fallback failed" in job.error


def test_vision_finding_no_rows_rejects_the_document(task_env, monkeypatch):
    task_mod, get_job, _ = task_env
    monkeypatch.setattr(task_mod, "extract_calendar_text", lambda b: "")
    monkeypatch.setattr(task_mod, "extract_rows_from_images",
                        lambda b, job_id=None: vision.VisionOutcome(pages_total=1))
    task_mod.process_calendar_job("job-1")
    job = get_job()
    assert job.status == "rejected"
    assert job.is_release_calendar is False
    assert "no release-calendar rows" in job.classification_reason


def test_clean_pdf_stays_on_the_text_path(task_env, monkeypatch):
    from app.calendar_extract.classify import ClassifyResult

    task_mod, get_job, _ = task_env
    monkeypatch.setattr(task_mod, "extract_calendar_text", lambda b: CLEAN_TEXT)
    monkeypatch.setattr(task_mod, "extract_rows_from_images", _fail_if_called)
    monkeypatch.setattr(task_mod, "classify", lambda text, job_id=None: ClassifyResult(True, "calendar"))
    monkeypatch.setattr(task_mod, "extract_calendar_rows",
                        lambda text, job_id=None: extractor.ExtractionOutcome(rows=[_row()], chunks_total=1))
    task_mod.process_calendar_job("job-1")
    job = get_job()
    assert job.status == "completed"
    assert job.extraction_mode == "text"
    assert job.model_id == task_mod.settings.CALENDAR_EXTRACT_MODEL_ID
