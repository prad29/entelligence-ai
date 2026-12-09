#!/usr/bin/env python3
"""
calendar_eval_vision: model bake-off for the Competitive Calendar Extraction
vision fallback (docs/plans/2026-12-09-calendar-vision-fallback-design.md).

Calendars printed to PDF through "Adobe PDF" (PScript5 + Acrobat Distiller)
carry Type3 fonts with no ToUnicode map, so their text layer is unreadable.
This harness renders pages, crops them into columns using the table's
vertical rule lines, and scores vision models in two shapes:

  one  page column images + the production extraction prompt -> rows
  two  page column images -> transcribed text -> Mistral Large 3 text
       extraction (the current production text path, same chunking)

Accuracy is scored against calendar_eval.py's 56-row golden set (page 1 of
job 5db0dc84, "Date from Jul-03-2026", whose pdf_text output is byte-equal
to calendar_eval.RAW_TEXT), rendered as images. Row counts on the real
failing uploads are reported alongside as a sanity check.

Usage
-----
    python scripts/calendar_eval_vision.py fetch
    python scripts/calendar_eval_vision.py preflight
    python scripts/calendar_eval_vision.py eval --models mistral,haiku55 --shapes one,two
    python scripts/calendar_eval_vision.py eval --models all
    python scripts/calendar_eval_vision.py report

Results append to out/calendar_eval_vision/results.jsonl as each
(model, shape, document) finishes, so an interrupted run resumes where it
stopped; pass --force to rerun finished combinations.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(REPO / "backend"))

import calendar_eval as ce  # noqa: E402
from app.calendar_extract.extractor import _chunk_text  # noqa: E402

OUT_DIR = REPO / "out" / "calendar_eval_vision"
INPUT_DIR = OUT_DIR / "inputs"
RAW_DIR = OUT_DIR / "raw"
RESULTS = OUT_DIR / "results.jsonl"
CACHE_DIR = OUT_DIR / "cache"

S3_BUCKET = os.environ.get("CALENDAR_EXTRACT_S3_BUCKET", "erica-datastore")
S3_PREFIX = "competitive-calendar-in"

GOLDEN_DOC = "golden"
DOCS: dict[str, dict[str, Any]] = {
    GOLDEN_DOC: {"job_id": "5db0dc84-398d-4bdb-8768-c657d18b3666", "pages": [0],
                 "note": "clean export, Jul-03-2026, page 1 = golden set"},
    "fail37": {"job_id": "1a8429b9-f785-42a2-897c-8f318296e47b", "pages": None,
               "note": "printed, ReportViewer.aspx.pdf, Oct-09-2026"},
    "fail12": {"job_id": "b02e0611-b246-4c46-8d4c-9d6a95e6e892", "pages": None,
               "note": "printed, Nov-13-2026"},
    "fail13": {"job_id": "f268a828-964c-4959-b997-1c1f53c6899b", "pages": None,
               "note": "printed, Nov-20-2026"},
}
FAIL_DOCS = [d for d in DOCS if d != GOLDEN_DOC]

DPI = 200
MIN_RULE_HEIGHT = 200.0
RULE_DEDUPE = 3.0
MAX_TOKENS = 16000
LATENCY_BUDGET_S = 120
MIN_FULL_ROW_ACC = 0.97


@dataclass
class Model:
    alias: str
    model_id: str
    backend: str
    in_per_mtok: float
    out_per_mtok: float
    price_note: str = ""
    supports_temperature: bool = True
    max_tokens: int = MAX_TOKENS


MODELS: dict[str, Model] = {
    "mistral":   Model("mistral",   "mistral.mistral-large-3-675b-instruct", "prompt_only", 0.50, 1.50,
                       "Bedrock pricing page, us-east-1"),
    "pixtral":   Model("pixtral",   "us.mistral.pixtral-large-2502-v1:0",    "prompt_only", 2.00, 6.00,
                       "unverified"),
    "qwen":      Model("qwen",      "qwen.qwen3-vl-235b-a22b",               "prompt_only", 0.53, 2.66,
                       "from calendar_eval.py, unverified"),
    "haiku55":   Model("haiku55",   "us.anthropic.claude-haiku-5-5",         "forced_tool", 0.11, 0.55,
                       "in-region list price"),
    "sonnet55":  Model("sonnet55",  "us.anthropic.claude-sonnet-5-5",        "prompt_only", 2.20, 11.00,
                       "in-region list price"),
    "opus55":    Model("opus55",    "us.anthropic.claude-opus-5-5",          "prompt_only", 4.40, 22.00,
                       "in-region list price"),
    "nova2lite": Model("nova2lite", "us.amazon.nova-2-lite-v1:0",            "forced_tool", 0.33, 2.75,
                       "in-region list price"),
    "gpt55":     Model("gpt55",     "us.openai.gpt-5.5",                     "forced_tool", 5.00, 30.00,
                       "approx. list price, unverified"),
}

EXTRACTOR = Model("mistral-text", "mistral.mistral-large-3-675b-instruct", "prompt_only", 0.50, 1.50,
                  "production text extractor")

TRANSCRIBE_SYSTEM = """\
You transcribe images of a printed movie-studio release calendar into plain \
text. Each image is one column of a page; read each column top to bottom and \
transcribe the images in the order given.

Reproduce the text exactly as printed:
- Keep every "MONTH - YEAR" section header on its own line.
- Put each "M/D" date label at the start of its line, followed by the first \
entry for that date.
- Keep studio codes in square brackets, ratings, and every parenthetical note \
exactly as printed, including day tags such as (W-11/25) and rollout notes \
such as ((2) EXPANSION).
- When an entry wraps onto a second printed line, put the continuation on \
the next line, as printed.
- Ignore colors, logos, the page title, the "Date from" line and the footer.

Output only the transcribed text, with no commentary, headings or markdown."""

ONE_STEP_INTRO = (
    "The images below are the columns of page {page} of a studio domestic release calendar, "
    "in left-to-right reading order; each column reads top to bottom. {context}"
    "Extract every movie-release row from these images."
)

_tls = threading.local()
_write_lock = threading.Lock()


def client():
    if not hasattr(_tls, "client"):
        _tls.client = ce.make_client()
    return _tls.client


# ----------------------------------------------------------------------------
# Inputs: download and render
# ----------------------------------------------------------------------------

def pdf_path(doc: str) -> Path:
    return INPUT_DIR / f"{doc}.pdf"


def cmd_fetch(args) -> int:
    import boto3

    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    s3 = boto3.client("s3", region_name=os.environ.get("CALENDAR_EXTRACT_S3_REGION", "us-east-1"))
    for doc, meta in DOCS.items():
        dest = pdf_path(doc)
        if dest.exists() and not args.force:
            print(f"{doc:<7} already at {dest}")
            continue
        s3.download_file(S3_BUCKET, f"{S3_PREFIX}/{meta['job_id']}.pdf", str(dest))
        print(f"{doc:<7} {meta['job_id']} -> {dest} ({dest.stat().st_size} bytes)")
    return 0


def _column_bounds(page) -> tuple[list[float], float, float] | None:
    rules = [e for e in (page.lines + page.rects + page.edges)
             if abs(e["x0"] - e["x1"]) < 1.5 and (e["bottom"] - e["top"]) > MIN_RULE_HEIGHT]
    if not rules:
        return None
    xs: list[float] = []
    for x in sorted(e["x0"] for e in rules):
        if not xs or x - xs[-1] > RULE_DEDUPE:
            xs.append(x)
    if len(xs) < 2:
        return None
    return xs, min(e["top"] for e in rules), max(e["bottom"] for e in rules)


def page_images(doc: str) -> list[list[bytes]]:
    """PNG bytes per column, per page, for the pages of `doc` under test."""
    import pdfplumber

    pages_out: list[list[bytes]] = []
    with pdfplumber.open(pdf_path(doc)) as pdf:
        indexes = DOCS[doc]["pages"] or range(len(pdf.pages))
        for i in indexes:
            page = pdf.pages[i]
            img = page.to_image(resolution=DPI).original.convert("RGB")
            scale = DPI / 72.0
            bounds = _column_bounds(page)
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
            pages_out.append(crops)
    return pages_out


# ----------------------------------------------------------------------------
# Bedrock calls
# ----------------------------------------------------------------------------

def _image_blocks(pngs: list[bytes]) -> list[dict]:
    return [{"image": {"format": "png", "source": {"bytes": b}}} for b in pngs]


def _kwargs(model: Model, system: str, content: list[dict], structured: bool) -> dict[str, Any]:
    backend = model.backend if structured else "text"
    system_text = system + (ce.PROMPT_ONLY_SUFFIX if backend == "prompt_only" else "")
    kw: dict[str, Any] = {
        "modelId": model.model_id,
        "messages": [{"role": "user", "content": content}],
        "system": [{"text": system_text}],
        "inferenceConfig": {"maxTokens": model.max_tokens},
    }
    if model.supports_temperature:
        kw["inferenceConfig"]["temperature"] = 0.0
    if backend == "output_config":
        kw["outputConfig"] = {"textFormat": {"type": "json_schema", "structure": {
            "jsonSchema": {"name": "calendar_rows", "schema": json.dumps(ce.SCHEMA)}}}}
    elif backend == "forced_tool":
        kw["toolConfig"] = {
            "tools": [{"toolSpec": {"name": ce.TOOL_NAME, "description": "Emit the extracted calendar rows.",
                                    "inputSchema": {"json": ce.SCHEMA}}}],
            "toolChoice": {"tool": {"name": ce.TOOL_NAME}},
        }
    return kw


def _cache_key(kw: dict) -> str:
    def enc(o):
        if isinstance(o, bytes):
            return "sha256:" + hashlib.sha256(o).hexdigest()
        raise TypeError(type(o))
    return hashlib.sha256(json.dumps(kw, sort_keys=True, default=enc).encode()).hexdigest()[:32]


def _cache_get(key: str) -> dict | None:
    path = CACHE_DIR / f"{key}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _cache_put(key: str, payload: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CACHE_DIR / f"{key}.tmp{threading.get_ident()}"
    tmp.write_text(json.dumps(payload, default=str), encoding="utf-8")
    tmp.replace(CACHE_DIR / f"{key}.json")


def converse(model: Model, system: str, content: list[dict], structured: bool) -> tuple[dict, dict, float]:
    """One Converse call with the harness's usual fallbacks: drop temperature,
    relax toolChoice, then fall back to prompt_only, and lower maxTokens when a
    model caps output below MAX_TOKENS. Fallbacks stick to the model object."""
    last: Exception | None = None
    for _ in range(5):
        kw = _kwargs(model, system, content, structured)
        key = _cache_key(kw)
        cached = _cache_get(key)
        if cached is not None:
            return cached["resp"], cached["resp"].get("usage", {}), cached["secs"]
        t0 = time.time()
        try:
            resp = client().converse(**kw)
            secs = time.time() - t0
            resp = {k: resp[k] for k in ("output", "usage", "stopReason") if k in resp}
            _cache_put(key, {"resp": resp, "secs": secs})
            return resp, resp.get("usage", {}), secs
        except Exception as exc:  # noqa: BLE001
            last = exc
            msg = str(exc).lower()
            if "temperature" in msg and "temperature" in kw["inferenceConfig"]:
                model.supports_temperature = False
            elif "maxtokens" in msg.replace(" ", "") or "max_tokens" in msg or "max tokens" in msg:
                if model.max_tokens <= 4096:
                    raise
                model.max_tokens = 8192 if model.max_tokens > 8192 else 4096
            elif ("tool" in msg or "outputconfig" in msg.replace(" ", "")) and structured \
                    and ("toolConfig" in kw or "outputConfig" in kw):
                model.backend = "prompt_only"
            else:
                raise
    raise RuntimeError(f"converse failed after fallbacks: {last}")


def _text_of(resp: dict) -> str:
    blocks = resp["output"]["message"]["content"]
    text = "".join(b.get("text", "") for b in blocks).strip()
    return re.sub(r"^```[a-z]*\s*|```$", "", text, flags=re.MULTILINE).strip()


def _cost(model: Model, usage: dict) -> float:
    return (usage.get("inputTokens", 0) / 1e6 * model.in_per_mtok
            + usage.get("outputTokens", 0) / 1e6 * model.out_per_mtok)


def _dump_raw(name: str, payload: Any) -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    (RAW_DIR / name).write_text(payload if isinstance(payload, str) else json.dumps(payload, default=str, indent=1),
                                encoding="utf-8")


def normalize_rows(rec: dict) -> None:
    """Mirror the planned production per-row fix: an unknown release_day_tag
    becomes "" and the raw value moves to miscellaneous, so one odd row does
    not void a whole page."""
    for row in rec.get("rows") or []:
        if not isinstance(row, dict):
            continue
        tag = row.get("release_day_tag")
        if tag not in ce.DAY_TAGS:
            row["release_day_tag"] = ""
            if tag:
                misc = str(row.get("miscellaneous") or "").strip()
                row["miscellaneous"] = f"{misc}; {tag}" if misc else str(tag)


def structured_rows(model: Model, system: str, content: list[dict], tag: str, acc: dict) -> list[dict]:
    """Structured row extraction with one repair retry, the same budget as
    production's call_converse_json."""
    extra: list[dict] = []
    for attempt in range(2):
        resp, usage, secs = converse(model, system, content + extra, structured=True)
        acc["secs"] += secs
        acc["in_tok"] += usage.get("inputTokens", 0)
        acc["out_tok"] += usage.get("outputTokens", 0)
        acc["cost"] += _cost(model, usage)
        acc["calls"] += 1
        try:
            rec = ce.parse_response(resp, model.backend)
            if isinstance(rec, list):
                rec = {"rows": rec}
            normalize_rows(rec)
            errs = ce.validate(rec)
        except Exception as exc:  # noqa: BLE001
            rec, errs = {}, [str(exc)]
        if not errs:
            return rec["rows"]
        acc["retries"] += attempt == 0
        _dump_raw(f"{tag}_attempt{attempt}.json", {"errors": errs, "stop": resp.get("stopReason"),
                                                     "output": resp.get("output")})
        extra = [{"text": f"\n\nYour previous response failed validation: {'; '.join(errs[:3])}. "
                          "Return corrected JSON only."}]
    raise ValueError(f"{tag}: invalid structured output after retry")


# ----------------------------------------------------------------------------
# The two shapes
# ----------------------------------------------------------------------------

def run_one_step(model: Model, doc: str, pages: list[list[bytes]], acc: dict) -> list[dict]:
    rows: list[dict] = []
    for n, crops in enumerate(pages, start=1):
        context = ""
        if rows:
            context = (f"The previous page ended in the section for release date {rows[-1].get('release_date')}; "
                       "entries at the top of this page with no date line of their own belong to it. ")
        content = [{"text": ONE_STEP_INTRO.format(page=n, context=context)}] + _image_blocks(crops)
        rows += structured_rows(model, ce.SYSTEM_PROMPT, content, f"{model.alias}_one_{doc}_p{n}", acc)
    return rows


def _transcribe_page(model: Model, doc: str, n: int, crops: list[bytes], acc: dict) -> str:
    content = [{"text": "Transcribe these calendar column images."}] + _image_blocks(crops)
    resp, usage, secs = converse(model, TRANSCRIBE_SYSTEM, content, structured=False)
    with _write_lock:
        acc["transcribe_secs"] = max(acc.get("transcribe_secs", 0.0), secs)
        acc["in_tok"] += usage.get("inputTokens", 0)
        acc["out_tok"] += usage.get("outputTokens", 0)
        acc["cost"] += _cost(model, usage)
        acc["calls"] += 1
    text = _text_of(resp)
    _dump_raw(f"{model.alias}_two_{doc}_p{n}_transcript.txt", text)
    if not text:
        raise ValueError(f"empty transcription for page {n} (stop={resp.get('stopReason')})")
    return text


def run_two_step(model: Model, doc: str, pages: list[list[bytes]], acc: dict) -> list[dict]:
    with ThreadPoolExecutor(max_workers=len(pages)) as pool:
        futures = [pool.submit(_transcribe_page, model, doc, n, crops, acc)
                   for n, crops in enumerate(pages, start=1)]
        texts = [f.result() for f in futures]
    text = "\n".join(texts)
    vision_cost = acc["cost"]
    rows: list[dict] = []
    for i, chunk in enumerate(_chunk_text(text)):
        content = [{"text": ce.USER_TEXT_PREFIX + chunk}]
        rows += structured_rows(EXTRACTOR, ce.SYSTEM_PROMPT, content, f"{model.alias}_two_{doc}_chunk{i}", acc)
    acc["extract_cost"] = acc["cost"] - vision_cost
    return rows


# ----------------------------------------------------------------------------
# Scoring
# ----------------------------------------------------------------------------

def score_golden(predicted: list[dict]) -> dict[str, Any]:
    matches = ce.match_predictions(ce.GOLDEN, predicted)
    hits = {f: 0 for f in ce.SCORE_FIELDS}
    full = 0
    mismatches = []
    for g, m in zip(ce.GOLDEN, matches):
        ok_row = True
        for f in ce.SCORE_FIELDS:
            ok = ce.field_match(f, g[f], m.get(f) if m else None)
            hits[f] += int(ok)
            ok_row = ok_row and ok
        full += int(ok_row)
        if not ok_row:
            mismatches.append({"expected": g, "predicted": m})
    n = len(ce.GOLDEN)
    return {
        "full_row_acc": round(full / n, 4),
        "rows_missed": sum(1 for m in matches if m is None),
        "field_acc": {f: round(hits[f] / n, 4) for f in ce.SCORE_FIELDS},
        "mismatches": mismatches,
    }


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def sanity(rows: list[dict]) -> dict[str, int]:
    bad_dates = sum(1 for r in rows if not _DATE_RE.match(str(r.get("release_date", ""))))
    keys = [(r.get("release_date"), ce.norm_title(r.get("movie_title", "")), r.get("studio")) for r in rows]
    return {"bad_dates": bad_dates, "duplicates": len(keys) - len(set(keys))}


# ----------------------------------------------------------------------------
# Eval and report
# ----------------------------------------------------------------------------

def _done() -> set[tuple[str, str, str]]:
    if not RESULTS.exists():
        return set()
    done = set()
    for line in RESULTS.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            if not r.get("error"):
                done.add((r["model"], r["shape"], r["doc"]))
    return done


def run_case(alias: str, shape: str, doc: str, images: dict[str, list[list[bytes]]]) -> dict:
    model = MODELS[alias]
    acc = {"in_tok": 0, "out_tok": 0, "cost": 0.0, "calls": 0, "retries": 0, "extract_cost": 0.0, "secs": 0.0}
    t0 = time.time()
    rec: dict[str, Any] = {"model": alias, "model_id": model.model_id, "shape": shape, "doc": doc,
                           "pages": len(images[doc]), "error": ""}
    rows: list[dict] = []
    try:
        fn = run_one_step if shape == "one" else run_two_step
        rows = fn(model, doc, images[doc], acc)
    except Exception as exc:  # noqa: BLE001
        rec["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    if not rec["error"] and not rows:
        rec["error"] = "no rows returned"
    rec.update({
        "latency_s": round(acc["secs"] + acc.get("transcribe_secs", 0.0), 1),
        "wall_s": round(time.time() - t0, 1), "rows": len(rows), "rows_data": rows,
        "cost_usd": round(acc["cost"], 5), "extract_cost_usd": round(acc["extract_cost"], 5),
        "in_tok": acc["in_tok"], "out_tok": acc["out_tok"], "calls": acc["calls"], "retries": acc["retries"],
        "backend_used": model.backend,
    })
    rec.update(sanity(rows))
    if doc == GOLDEN_DOC and rows:
        rec["golden"] = score_golden(rows)
    with _write_lock:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        with RESULTS.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, default=str) + "\n")
    return rec


def cmd_preflight(args) -> int:
    print(f"golden set : {len(ce.GOLDEN)} rows")
    print(f"auth       : {ce.ENV_VAR} {'set' if os.environ.get(ce.ENV_VAR) else 'NOT set (falls back to AWS keys)'}")
    for doc in DOCS:
        p = pdf_path(doc)
        if not p.exists():
            print(f"  {doc:<7} missing, run `fetch` first")
            continue
        pages = page_images(doc)
        print(f"  {doc:<7} pages={len(pages)} columns per page={[len(c) for c in pages]} "
              f"png_kb={[round(sum(map(len, c)) / 1024) for c in pages]}")
    for m in MODELS.values():
        print(f"  {m.alias:<10} {m.model_id:<42} backend={m.backend:<12} ${m.in_per_mtok}/${m.out_per_mtok} ({m.price_note})")
    return 0


def cmd_eval(args) -> int:
    aliases = list(MODELS) if args.models == "all" else [a.strip() for a in args.models.split(",") if a.strip()]
    unknown = [a for a in aliases if a not in MODELS]
    if unknown:
        print(f"unknown alias(es): {unknown}. Known: {', '.join(MODELS)}")
        return 1
    shapes = [s.strip() for s in args.shapes.split(",")]
    docs = [GOLDEN_DOC] if args.golden_only else list(DOCS)
    missing = [d for d in docs if not pdf_path(d).exists()]
    if missing:
        print(f"missing inputs {missing}; run `fetch` first")
        return 1

    images = {d: page_images(d) for d in docs}
    done = set() if args.force else _done()
    cases = [(a, s, d) for a in aliases for s in shapes for d in docs if (a, s, d) not in done]
    print(f"{len(cases)} case(s) to run, {args.workers} worker(s)")
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(run_case, a, s, d, images): (a, s, d) for a, s, d in cases}
        for f in as_completed(futures):
            r = f.result()
            extra = f" acc={r['golden']['full_row_acc']:.3f} missed={r['golden']['rows_missed']}" if "golden" in r else ""
            print(f"[{time.strftime('%H:%M:%S')}] {r['model']:<9} {r['shape']} {r['doc']:<7} rows={r['rows']:<4}"
                  f"{extra} ${r['cost_usd']:.4f} {r['latency_s']}s {r['error'] or ''}", flush=True)
    return cmd_report(args)


def _latest() -> dict[tuple[str, str, str], dict]:
    latest: dict[tuple[str, str, str], dict] = {}
    for line in RESULTS.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            key = (r["model"], r["shape"], r["doc"])
            if key not in latest or not r.get("error") or latest[key].get("error"):
                latest[key] = r
    return latest


def cmd_report(args) -> int:
    import pandas as pd

    if not RESULTS.exists():
        print("no results yet")
        return 1
    latest = _latest()
    combos = sorted({(m, s) for m, s, _ in latest})
    summary, mismatches, fail_rows, errors = [], [], [], []
    for alias, shape in combos:
        g = latest.get((alias, shape, GOLDEN_DOC), {})
        gs = g.get("golden") or {}
        fails = [latest.get((alias, shape, d)) for d in FAIL_DOCS]
        ok_fails = [r for r in fails if r and not r.get("error")]
        avg_cost = sum(r["cost_usd"] for r in ok_fails) / len(ok_fails) if ok_fails else None
        avg_lat = sum(r["latency_s"] for r in ok_fails) / len(ok_fails) if ok_fails else None
        row = {
            "model": alias, "shape": shape,
            "full_row_acc": gs.get("full_row_acc"), "rows_missed": gs.get("rows_missed"),
            "golden_page_rows": g.get("rows"), "golden_page_cost_usd": g.get("cost_usd"),
            "golden_page_latency_s": g.get("latency_s"),
        }
        for d, r in zip(FAIL_DOCS, fails):
            row[f"{d}_rows"] = (r or {}).get("rows") if r and not r.get("error") else "ERR"
        row.update({
            "avg_cost_per_doc_usd": round(avg_cost, 4) if avg_cost is not None else None,
            "cost_per_1000_docs_usd": round(avg_cost * 1000, 2) if avg_cost is not None else None,
            "avg_latency_per_doc_s": round(avg_lat, 1) if avg_lat is not None else None,
            "bad_dates": sum(r.get("bad_dates", 0) for r in ok_fails),
            "duplicates": sum(r.get("duplicates", 0) for r in ok_fails),
            "errors": sum(1 for r in [g, *fails] if not r or r.get("error")),
        })
        row.update({f"acc[{f}]": (gs.get("field_acc") or {}).get(f) for f in ce.SCORE_FIELDS})
        row["qualifies"] = bool(
            row["full_row_acc"] is not None and row["full_row_acc"] >= MIN_FULL_ROW_ACC
            and row["rows_missed"] == 0 and row["errors"] == 0
            and row["avg_latency_per_doc_s"] is not None and row["avg_latency_per_doc_s"] <= LATENCY_BUDGET_S)
        summary.append(row)
        for mm in gs.get("mismatches", []):
            mismatches.append({"model": alias, "shape": shape,
                               "release_date": mm["expected"]["release_date"],
                               "movie_title": mm["expected"]["movie_title"],
                               "expected": json.dumps(mm["expected"]), "predicted": json.dumps(mm["predicted"])})
        for d, r in zip(FAIL_DOCS, fails):
            if r:
                if r.get("error"):
                    errors.append({"model": alias, "shape": shape, "doc": d, "error": r["error"]})
                for x in r.get("rows_data") or []:
                    fail_rows.append({"model": alias, "shape": shape, "doc": d, **{k: x.get(k, "") for k in ce.FIELD_ORDER}})
        if g.get("error"):
            errors.append({"model": alias, "shape": shape, "doc": GOLDEN_DOC, "error": g["error"]})

    df = pd.DataFrame(summary).sort_values(["qualifies", "full_row_acc", "avg_cost_per_doc_usd"],
                                           ascending=[False, False, True], na_position="last")
    qualified = df[df["qualifies"]].sort_values("avg_cost_per_doc_usd")
    if not qualified.empty:
        w = qualified.iloc[0]
        verdict = (f"**Winner: `{w['model']}` / {w['shape']}-step**, the cheapest combination with full-row "
                   f"accuracy >= {MIN_FULL_ROW_ACC:.0%}, no missed rows, no errors and <= {LATENCY_BUDGET_S}s per "
                   f"document (acc={w['full_row_acc']:.3f}, ${w['avg_cost_per_doc_usd']:.4f}/doc, "
                   f"{w['avg_latency_per_doc_s']}s/doc).")
    else:
        best = df.sort_values("full_row_acc", ascending=False, na_position="last").iloc[0]
        verdict = (f"**No combination met the bar.** Most accurate: `{best['model']}` / {best['shape']}-step "
                   f"(acc={best['full_row_acc']}).")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dest = OUT_DIR / "eval.xlsx"
    with pd.ExcelWriter(dest, engine="openpyxl") as xl:
        df.to_excel(xl, sheet_name="Summary", index=False)
        for name, frame in [("Golden mismatches", mismatches), ("Failing-doc rows", fail_rows), ("Errors", errors)]:
            (pd.DataFrame(frame) if frame else pd.DataFrame([{"note": "none"}])).to_excel(xl, sheet_name=name, index=False)
        for ws in xl.sheets.values():
            ws.freeze_panes = "A2"
    cols = ["model", "shape", "full_row_acc", "rows_missed", *[f"{d}_rows" for d in FAIL_DOCS],
            "avg_cost_per_doc_usd", "cost_per_1000_docs_usd", "avg_latency_per_doc_s", "errors", "qualifies"]
    md = [
        "# calendar_eval_vision summary", "",
        f"Golden set: {len(ce.GOLDEN)} hand-labeled rows from page 1 of job {DOCS[GOLDEN_DOC]['job_id']} "
        "(clean export, Jul-03-2026), rendered as column images. Failing docs are the real printed uploads "
        f"({', '.join(FAIL_DOCS)}); comparable clean weeks extract roughly 290-310 rows.", "",
        "Two-step cost includes the Mistral Large 3 text extraction. Prices per model are in the script's MODELS "
        "registry; Pixtral, Qwen and GPT-5.5 prices are unverified.", "",
        df[cols].to_markdown(index=False), "", verdict, "",
    ]
    (OUT_DIR / "summary.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))
    print(f"wrote {dest} and {OUT_DIR / 'summary.md'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="calendar_eval_vision", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env", help="path to .env (default: search upward from cwd)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fetch")
    p.add_argument("--force", action="store_true")
    sub.add_parser("preflight")
    p = sub.add_parser("eval")
    p.add_argument("--models", required=True, help="comma-separated aliases, or 'all'")
    p.add_argument("--shapes", default="one,two")
    p.add_argument("--golden-only", action="store_true")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--force", action="store_true")
    sub.add_parser("report")
    args = ap.parse_args()
    env_path = ce.find_and_load_env(args.env)
    if env_path:
        print(f"loaded env: {env_path}")
    return {"fetch": cmd_fetch, "preflight": cmd_preflight, "eval": cmd_eval, "report": cmd_report}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
