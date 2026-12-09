"""Competitive Calendar Extraction — single Celery task per job.

Unlike deleted_showtime_task's chord-based per-theater fan-out, one calendar
PDF is small enough (a handful of `extractor._chunk_text` calls, or one
vision call per page) to classify + extract + build the xlsx in one task,
matching lobby_check_task's simpler single-job shape rather than the
heavier dispatch-window machinery.

Two paths, recorded in `job.extraction_mode`:
- text: the PDF has a usable text layer -> classify -> Mistral extraction.
- vision: the text layer is unreadable (`pdf_text.text_layer_health`, e.g. a
  calendar printed to "Adobe PDF" with Type3 fonts) -> page images ->
  vision model. Classification is skipped; a document whose pages yield no
  calendar rows is rejected instead.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlmodel import Session

from app.calendar_extract import batch_io, storage
from app.calendar_extract.classify import classify
from app.calendar_extract.extractor import extract_calendar_rows
from app.calendar_extract.pdf_text import extract_calendar_text, text_layer_health
from app.calendar_extract.vision import extract_rows_from_images
from app.celery_app import celery
from app.config import settings
from app.database import engine

logger = logging.getLogger(__name__)

QUEUE = "calendar-extract"


def _save(session: Session, job) -> None:
    session.add(job)
    session.commit()


def _complete(session: Session, job, job_id: str, rows: list[dict], model_id: str,
              failed: int, total: int, errors: list[str], unit: str) -> None:
    xlsx_bytes = batch_io.build_output_xlsx(rows)
    out_key = storage.output_key(job_id)
    storage.put_bytes(out_key, xlsx_bytes)

    job.output_path = out_key
    job.rows_extracted = len(rows)
    job.model_id = model_id
    job.status = "completed"
    job.completed_at = datetime.utcnow()
    job.ttl = job.completed_at + timedelta(hours=settings.CALENDAR_EXTRACT_JOB_TTL_HOURS)
    if failed or errors:
        job.error = (
            f"{failed}/{total} {unit}(s) failed and were skipped: {'; '.join(errors[:3])}"
            if failed else "; ".join(errors[:3])
        )
    _save(session, job)


def _run_text_path(session: Session, job, job_id: str, text: str) -> None:
    job.extraction_mode = "text"
    result = classify(text, job_id=job_id)
    job.is_release_calendar = result.is_release_calendar
    job.classification_reason = result.reasoning

    if not result.is_release_calendar:
        job.status = "rejected"
        _save(session, job)
        return

    job.status = "processing"
    _save(session, job)

    outcome = extract_calendar_rows(text, job_id=job_id)
    if not outcome.rows:
        job.status = "failed"
        job.error = "No rows extracted" + (
            f" ({'; '.join(outcome.errors[:3])})" if outcome.errors else ""
        )
        _save(session, job)
        return

    _complete(session, job, job_id, outcome.rows, settings.CALENDAR_EXTRACT_MODEL_ID,
              outcome.chunks_failed, outcome.chunks_total, outcome.errors, "chunk")


def _run_vision_path(session: Session, job, job_id: str, pdf_bytes: bytes, reason: str) -> None:
    job.extraction_mode = "vision"
    job.status = "processing"
    _save(session, job)

    outcome = extract_rows_from_images(pdf_bytes, job_id=job_id)
    if not outcome.rows:
        if outcome.pages_failed:
            job.status = "failed"
            job.error = (
                f"PDF text layer unreadable ({reason}) and vision fallback failed: "
                + "; ".join(outcome.errors[:3])
            )
        else:
            job.status = "rejected"
            job.is_release_calendar = False
            job.classification_reason = (
                f"PDF text layer unreadable ({reason}), and the page images contain no "
                "release-calendar rows."
            )
        _save(session, job)
        return

    job.is_release_calendar = True
    job.classification_reason = f"PDF text layer unreadable ({reason}); rows read from page images."
    _complete(session, job, job_id, outcome.rows, settings.CALENDAR_EXTRACT_VISION_MODEL_ID,
              outcome.pages_failed, outcome.pages_total, outcome.errors, "page")


@celery.task(name="app.tasks.calendar_extract_task.process_calendar_job", queue=QUEUE)
def process_calendar_job(job_id: str) -> None:
    from app.models import CalendarExtractJob

    with Session(engine) as session:
        job = session.get(CalendarExtractJob, job_id)
        if job is None:
            logger.warning("calendar_extract_job_not_found job_id=%s", job_id)
            return

        try:
            job.status = "classifying"
            _save(session, job)

            pdf_bytes = storage.get_bytes(job.file_path)
            text = extract_calendar_text(pdf_bytes)
            health = text_layer_health(text)
            if health.ok:
                _run_text_path(session, job, job_id, text)
            else:
                logger.info("calendar_extract_vision_fallback job_id=%s reason=%s cid_ratio=%s",
                            job_id, health.reason, health.cid_ratio)
                _run_vision_path(session, job, job_id, pdf_bytes, health.reason)
        except Exception as exc:  # noqa: BLE001
            logger.exception("calendar_extract_job_failed job_id=%s", job_id)
            job.status = "failed"
            job.error = str(exc)
            _save(session, job)
