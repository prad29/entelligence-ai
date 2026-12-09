from sqlmodel import SQLModel, Field
from sqlalchemy import BigInteger, Column, Index, UniqueConstraint
from typing import Optional
from datetime import datetime
import uuid


class MovieFormatMapping(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    keyword: str = Field(index=True)
    format: str                         # "70MM" | "35MM" | "3D" | "2D"
    priority_tier: int                  # 1=70MM, 2=35MM, 3=3D, 4=2D
    status: str = Field(default="approved")
    notes: Optional[str] = None
    created_by: Optional[str] = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    version: int = Field(default=1)


class MovieFormatReviewItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    type: str
    payload: Optional[str] = None
    source_string: Optional[str] = None
    suggested_format: Optional[str] = None
    confidence: Optional[float] = None
    reasoning: Optional[str] = None
    status: str = Field(default="pending")
    reviewer: Optional[str] = None
    decided_at: Optional[datetime] = None
    mapping_id: Optional[int] = None


class MovieFormatJob(SQLModel, table=True):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    status: str = Field(default="queued")
    total: int = Field(default=0)
    processed: int = Field(default=0)
    file_path: Optional[str] = None
    output_path: Optional[str] = None
    include_diagnostics: bool = Field(default=False)
    audit_mode: bool = Field(default=False)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    ttl: Optional[datetime] = None
    stats: Optional[str] = None


class MovieTitleBatchJob(SQLModel, table=True):
    """Batch job for the Mode B agentic title matching pipeline."""

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    status: str = Field(default="queued")  # queued|processing|completed|failed
    total: int = Field(default=0)
    processed: int = Field(default=0)
    matched: int = Field(default=0)
    no_match: int = Field(default=0)
    failed: int = Field(default=0)
    error: Optional[str] = None  # top-level job failure message (not per-row)
    use_poster_vision: bool = Field(default=False)
    file_path: Optional[str] = None
    output_path: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    ttl: Optional[datetime] = None
    stats: Optional[str] = None  # JSON string
    # Phase 4/5 (agentic batch fairness project): `dispatched` is the
    # windowed-dispatch cursor — unused/unwritten until Phase 5's round-robin
    # dispatcher, but added now so its migration backfill (dispatched=total
    # for jobs already `processing`) ships ahead of that dispatcher, per
    # finding #4 in the plan. `finalize_claimed_at` is the counter-based
    # finalize claim (see title_matching/dispatch_window.claim_finalize) —
    # active starting Phase 4, running alongside the still-active chord.
    dispatched: int = Field(default=0)
    finalize_claimed_at: Optional[datetime] = None
    # Which matching pipeline processes this job's rows. NULL/absent == "v1"
    # (every job created before v2 existed). "v2" routes each row through
    # runner.run_agentic_match(variant="v2") -- metadata-aware prompt +
    # deterministic incomplete-metadata guardrail. A discriminator column on
    # this SHARED table (not a second table) so the cross-pipeline scheduler
    # (agentic_scheduler_task) counts, windows, sweeps and stall-logs v2 jobs
    # identically with zero changes there.
    pipeline_variant: Optional[str] = None


class AmenityMapping(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    amenity_keyword: str = Field(index=True)
    screen_format: str
    priority_tier: int
    circuit_name: Optional[str] = Field(default=None, index=True)
    na_default: Optional[str] = None
    status: str = Field(default="pending")  # draft|pending|approved|rejected
    notes: Optional[str] = None
    created_by: Optional[str] = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    version: int = Field(default=1)



class CircuitAlias(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    raw_or_alias: str = Field(index=True, unique=True)
    canonical: str


class DetectionJob(SQLModel, table=True):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    status: str = Field(default="queued")
    total: int = Field(default=0)
    processed: int = Field(default=0)
    file_path: Optional[str] = None
    output_path: Optional[str] = None
    include_diagnostics: bool = Field(default=False)
    audit_mode: bool = Field(default=False)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    ttl: Optional[datetime] = None
    stats: Optional[str] = None


class IntlAmenityMapping(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    amenity_keyword: str = Field(index=True)
    screen_format: str
    priority_tier: int
    circuit_name: Optional[str] = Field(default=None, index=True)  # dormant — intl has no circuit data yet
    na_default: Optional[str] = None  # dormant — carried through for future-proofing, not part of the write contract
    status: str = Field(default="pending")  # draft|pending|approved|rejected
    notes: Optional[str] = None
    created_by: Optional[str] = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    version: int = Field(default=1)


class IntlDetectionJob(SQLModel, table=True):
    """Batch job for the International Amenity Detection feature.

    One-table-per-feature convention, matching DetectionJob above (see also
    MovieTitleIntlBatchJob at models.py:153-159) — kept as its own table
    rather than a shared table with a market discriminator.
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    status: str = Field(default="queued")
    total: int = Field(default=0)
    processed: int = Field(default=0)
    file_path: Optional[str] = None
    output_path: Optional[str] = None
    include_diagnostics: bool = Field(default=False)
    audit_mode: bool = Field(default=False)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    ttl: Optional[datetime] = None
    stats: Optional[str] = None


class ReviewItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    type: str
    payload: Optional[str] = None
    source_string: Optional[str] = None
    circuit: Optional[str] = None
    suggested_format: Optional[str] = None
    confidence: Optional[float] = None
    reasoning: Optional[str] = None
    status: str = Field(default="pending")
    reviewer: Optional[str] = None
    decided_at: Optional[datetime] = None
    mapping_id: Optional[int] = None


class AuditLog(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    table_name: str
    record_id: str
    action: str
    before_json: Optional[str] = None
    after_json: Optional[str] = None
    actor: Optional[str] = None
    ts: datetime = Field(default_factory=datetime.utcnow)


class MovieMaster(SQLModel, table=True):
    id: int = Field(primary_key=True)
    movie_title: str = Field(index=True)
    release_date: Optional[str] = None
    imdb_id: Optional[str] = None
    cover_image: Optional[str] = None
    director: Optional[str] = None
    cast_list: Optional[str] = None
    genre: Optional[str] = None
    synopsis: Optional[str] = None
    running_time: Optional[int] = None
    parent_id: Optional[int] = None
    search_tags: Optional[str] = None
    title_tag: Optional[str] = None
    short_name: Optional[str] = None
    cover_image_phash: Optional[str] = None


class MovieTitleAlias(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    normalized_alias: str = Field(index=True)
    country_code: Optional[str] = None
    movie_master_id: int = Field(foreign_key="moviemaster.id")
    source: str = Field(default="human")
    created_at: datetime = Field(default_factory=datetime.utcnow)


class MovieTitleIntlBatchJob(SQLModel, table=True):
    """Batch job for the Mode B agentic international title matching pipeline.

    Kept as a separate table from MovieTitleBatchJob (not a shared table with
    a type discriminator) to match this codebase's one-table-per-feature
    convention (MovieFormatJob, DetectionJob, MovieTitleBatchJob).
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    status: str = Field(default="queued")  # queued|processing|completed|failed
    total: int = Field(default=0)
    processed: int = Field(default=0)
    matched: int = Field(default=0)
    no_match: int = Field(default=0)
    failed: int = Field(default=0)
    error: Optional[str] = None  # top-level job failure message (not per-row)
    use_poster_vision: bool = Field(default=False)
    file_path: Optional[str] = None
    output_path: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    ttl: Optional[datetime] = None
    stats: Optional[str] = None  # JSON string
    # See MovieTitleBatchJob's identical fields above — same Phase 4/5
    # rationale, kept symmetrical across the domestic/international split.
    dispatched: int = Field(default=0)
    finalize_claimed_at: Optional[datetime] = None
    # Which matching pipeline processes this job's rows. NULL/absent == "v1"
    # (every job created before v2 existed). International v2 reuses this
    # SAME table via this discriminator (not a third table) -- mirrors
    # MovieTitleBatchJob.pipeline_variant's identical rationale: the
    # cross-pipeline fairness scheduler needs zero changes either way.
    pipeline_variant: Optional[str] = None


class MovieMasterSyncJob(SQLModel, table=True):
    """Background job for syncing MovieMaster/MovieMasterIntl from the
    production MySQL DB (fq_movie_master / fq_movie_master_intl).

    Uses a single shared table with a `market` discriminator column,
    deliberately DIFFERENT from the one-table-per-market convention used for
    MovieTitleBatchJob/MovieTitleIntlBatchJob above. Those are split because
    each market's *processing logic* differs materially (country param,
    different prompt); this sync job's lifecycle/fields are identical for
    both markets and only the source query differs, so a discriminator
    column avoids two near-duplicate tables for no benefit.

    This sync is upsert-only in both directions (Postgres and Vespa) — it
    never deletes MovieMaster/MovieMasterIntl rows that were removed
    upstream in the production MySQL tables, nor removes stale Vespa
    documents. A "sync" in the everyday sense implies mirroring deletions
    too; this feature deliberately does not do that in v1.
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    market: str  # "domestic" | "international"
    status: str = Field(default="queued")  # queued|processing|completed|failed
    total: int = Field(default=0)
    processed: int = Field(default=0)
    inserted: int = Field(default=0)
    updated: int = Field(default=0)
    skipped: int = Field(default=0)
    skipped_undefined_country: int = Field(default=0)  # international only; always 0 for domestic
    error: Optional[str] = None  # top-level job failure message, scrubbed of connection details
    created_at: datetime = Field(default_factory=datetime.utcnow)
    ttl: Optional[datetime] = None


class MovieMasterIntl(SQLModel, table=True):
    """International Movie Master, grain (movie_id, country, release_date)."""

    __table_args__ = (
        UniqueConstraint("movie_id", "country", "release_date", name="uq_intl_movie_country_date"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    source_row_id: Optional[int] = Field(default=None, index=True)
    movie_id: int = Field(index=True)  # soft reference, not a FK to moviemaster.id
    movie_title: str = Field(index=True)
    master_movie_title: Optional[str] = None
    country: str = Field(index=True)
    country_id: Optional[int] = None
    release_date: Optional[str] = None
    studio: Optional[str] = None
    rating: Optional[str] = None
    genre: Optional[str] = None
    genre2: Optional[str] = None
    running_time: Optional[int] = None
    updated_on: Optional[str] = None


class DeletedShowtimeJob(SQLModel, table=True):
    """Batch job for the Deleted Showtimes Check feature (ported from the
    standalone showtime_serp_check.py script).

    One-table-per-feature convention, matching MovieTitleBatchJob /
    MovieTitleIntlBatchJob above. `total`/`processed` count ROWS (not
    theater x date batches) since that's the unit the UI progress bar
    tracks; `consecutive_failures` is the DB-durable counter the abort
    guardrail checks before each batch task proceeds, replacing the
    script's in-process counter (batches now run as independent Celery
    tasks with no shared memory).
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    status: str = Field(default="queued")  # queued|processing|completed|failed
    total: int = Field(default=0)
    processed: int = Field(default=0)
    true_count: int = Field(default=0)
    false_count: int = Field(default=0)
    unknown_count: int = Field(default=0)
    consecutive_failures: int = Field(default=0)
    aborted: bool = Field(default=False)
    error: Optional[str] = None  # top-level job failure message (not per-row)
    # Advanced options (all default to showtime_serp_check.py's own defaults).
    title_missing_is_deleted: bool = Field(default=False)
    strict_screen_count: bool = Field(default=False)
    theater_verify: str = Field(default="warn")  # off|warn|strict
    fallback: str = Field(default="auto")  # off|auto|plain|movie
    workers: int = Field(default=4)
    file_path: Optional[str] = None
    output_path: Optional[str] = None
    audit_output_path: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    ttl: Optional[datetime] = None
    original_filename: Optional[str] = None
    # Site-verification counters (see docs/plans/2026-09-23-deleted-showtimes-
    # site-verification-design.md) — additive to true_count/false_count/
    # unknown_count above, which already reflect the COMBINED (Google + site)
    # verdict. These exist purely so the job-history UI can show how much
    # site-checking actually happened/cost, independent of the final verdict
    # mix. site_verified_count = rows where the site confirmed Google's call
    # (site_verdict FALSE); site_wrong_count = rows where the site overrode
    # Google (site_verdict TRUE); site_unavailable_count = rows where no
    # adapter matched or the site check was inconclusive.
    site_verified_count: int = Field(default=0)
    site_wrong_count: int = Field(default=0)
    site_unavailable_count: int = Field(default=0)
    scrape_credits_used: int = Field(default=0)


class TheaterSiteUrl(SQLModel, table=True):
    """Persistent theater-name -> resolved showtimes-page URL cache for
    site_adapters that must resolve a URL via a search step (currently just
    AMC, via SerpApi). Real replacement for the research session's throwaway
    SQLite AMC-URL cache, generalized to any adapter that needs one.

    Caches only the URL/slug mapping (effectively permanent — a theater's
    market+slug doesn't change), never the showtime listing itself, which
    must stay live per serp_client.py's no-caching rule.
    """

    theater_name: str = Field(primary_key=True)
    circuit_name: str
    resolved_url: str
    resolved_at: datetime = Field(default_factory=datetime.utcnow)
    source: str = Field(default="serpapi")


class ScrapeDoTokenSlot(SQLModel, table=True):
    """Rotation state for scrape.do tokens used by the Deleted Showtimes Check
    site-verification step. Direct structural copy of SerpApiKeySlot below —
    same absence-means-available / fingerprint-mismatch-means-available
    semantics, same never-lazily-seeded rationale (insert race across
    concurrent Celery workers)."""

    slot: int = Field(primary_key=True)
    key_fingerprint: str
    exhausted_at: Optional[datetime] = None
    last_error: Optional[str] = None
    failure_count: int = Field(default=0)


class ScrapeDoCallLog(SQLModel, table=True):
    """One row per scrape.do fetch attempt against one token slot. Direct
    structural copy of SerpApiCallLog below, tracking credits_used (scrape.do
    bills per-request by render/proxy tier) instead of calls_made. Not
    pruned — same rationale as SerpApiCallLog."""

    id: Optional[int] = Field(default=None, primary_key=True)
    ts: datetime = Field(default_factory=datetime.utcnow, index=True)
    job_id: Optional[str] = Field(default=None, index=True)  # DeletedShowtimeJob.id
    slot: int = Field(index=True)  # ScrapeDoTokenSlot.slot the attempt used
    success: bool = Field(default=True)
    credits_used: int = Field(default=0)
    latency_ms: int = Field(default=0)
    error_type: Optional[str] = None


class SerpApiKeySlot(SQLModel, table=True):
    """Rotation state for SerpApi keys used by the Deleted Showtimes Check
    feature. One row per configured key slot (see Settings.SERPAPI_API_KEYS).
    `key_fingerprint` detects when the physical key in a slot's env var has
    been swapped for a different key, so stale exhaustion state doesn't leak
    onto a replacement key. Absence of a row (or a fingerprint mismatch) means
    "available" — rows are written only on exhaustion, never lazily seeded,
    to avoid a race between concurrent Celery workers inserting the same PK."""

    slot: int = Field(primary_key=True)
    key_fingerprint: str
    exhausted_at: Optional[datetime] = None
    last_error: Optional[str] = None
    failure_count: int = Field(default=0)


class ApiKey(SQLModel, table=True):
    """External API tenancy record. Keys are stored hashed (SHA-256) — the
    plaintext key is shown to the client once at creation and never
    persisted. `key_prefix` (first 8 chars of the plaintext) exists only so
    an admin listing can identify a key without ever storing/logging the
    full secret.
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    key_hash: str = Field(index=True, unique=True)
    key_prefix: str
    label: Optional[str] = None
    active: bool = Field(default=True)
    max_rows_per_batch: Optional[int] = None  # falls back to settings.MAX_BATCH_ROWS if null
    max_concurrent_jobs: int = Field(default=5)
    requests_per_minute: int = Field(default=60)
    db_update_allowed: bool = Field(default=False)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    rotated_at: Optional[datetime] = None


class ApiTitleMatchJob(SQLModel, table=True):
    """External-API job for the singletitle/batchtitle endpoints.

    A separate job model and Celery task module from MovieTitleBatchJob /
    MovieTitleIntlBatchJob (see external_match_task.py) — this surface needs
    durable, individually addressable rows for partial retrieval and
    row-scoped retry across a job that can run for over an hour, which the
    existing xlsx + ephemeral-Redis-hash pipeline was never built for. A v1
    job on either path calls the same run_agentic_match core; see
    pipeline_variant below for how a v2 job picks its matcher instead.
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    api_key_id: str = Field(foreign_key="apikey.id", index=True)
    market: str  # "domestic" | "international"
    db_update: bool = Field(default=False)
    phase: str = Field(default="queued")  # queued|syncing|processing|completed|completed_with_errors|failed
    rows_total: int = Field(default=0)
    rows_processed: int = Field(default=0)
    rows_matched: int = Field(default=0)
    rows_no_match: int = Field(default=0)
    rows_failed: int = Field(default=0)
    error: Optional[str] = None  # top-level job failure message (not per-row)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    ttl: Optional[datetime] = None
    # Phase 4 counter-based finalize claim (see
    # title_matching/dispatch_window.claim_finalize). No `dispatched` cursor
    # here — external already has per-row ApiTitleMatchRow.status as its
    # dispatch state, so there's nothing for a cursor to duplicate.
    finalize_claimed_at: Optional[datetime] = None
    # Which matching pipeline processes this job's rows. NULL/absent == "v1"
    # (every job created before the /api/v2 submit surface existed). "v2"
    # routes each row through the market-appropriate v2 runner
    # (runner_v2.run_agentic_match_v2 for domestic,
    # runner_intl_v2.run_agentic_match_intl_v2 for international) -- see
    # external_match_task.external_match_row's dispatch branch. Set only by
    # app/routers/external_title_match_v2.py; the v1 router leaves it NULL.
    #
    # A discriminator column on this SHARED table (not a fourth job table),
    # mirroring MovieTitleBatchJob/MovieTitleIntlBatchJob.pipeline_variant's
    # identical rationale: job status/results/retry semantics are byte-for-byte
    # identical between v1 and v2 jobs, so the endpoints serving them (and the
    # row/job bookkeeping in external_match_task) need zero changes.
    pipeline_variant: Optional[str] = Field(default=None, index=False)


class ApiTitleMatchRow(SQLModel, table=True):
    """One row of an ApiTitleMatchJob. row_uuid is client-supplied and is the
    sole join key between input and output — never parsed or interpreted,
    only echoed back. Unique per job (not globally) via the composite
    constraint below.
    """

    __table_args__ = (
        UniqueConstraint("job_id", "row_uuid", name="uq_api_row_job_uuid"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    job_id: str = Field(foreign_key="apititlematchjob.id", index=True)
    row_uuid: str = Field(index=True)
    input_json: str  # the submitted row as received, including metadata
    # pending|dispatched|completed|failed. `dispatched` (Phase 5 — windowed
    # dispatch/round-robin fairness) means "claimed and published to
    # external_match_row, not yet terminal" -- external's per-row dispatch
    # cursor, mirroring domestic/international's integer `dispatched` column
    # on the job itself. Never surfaced externally: GET .../results only
    # returns rows with status in (completed, failed).
    status: str = Field(default="pending")
    mapped_title: Optional[str] = None
    confidence: Optional[float] = None
    reasoning: Optional[str] = None
    present_in_db: bool = Field(default=False)
    attempts: int = Field(default=0)
    error: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class LobbyCheckJob(SQLModel, table=True):
    """Job for the /api/v1/lobby-check API (cinema-lobby marketing-material
    image extraction, Qwen 3-VL on Bedrock — app/lobby_check/). Mirrors
    ApiTitleMatchJob field-for-field where the semantics carry over; no
    `syncing` phase here (no prod-MySQL write-back analog for lobby-check).
    See docs/plans/2026-09-01-lobby-check-design.md §1.1.
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    api_key_id: str = Field(foreign_key="apikey.id", index=True)
    phase: str = Field(default="queued")  # queued|processing|completed|completed_with_errors|failed
    rows_total: int = Field(default=0)
    rows_processed: int = Field(default=0)
    rows_succeeded: int = Field(default=0)
    rows_failed: int = Field(default=0)
    # count of rows where min(confidence_*) < LOBBY_CHECK_REVIEW_CONFIDENCE_THRESHOLD
    rows_needs_review: int = Field(default=0)
    error: Optional[str] = None  # top-level job failure message (not per-row)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    ttl: Optional[datetime] = None
    # Counter-based finalize claim — see
    # title_matching/dispatch_window.claim_finalize. No `dispatched` cursor
    # here: LobbyCheckRow.status IS the per-row dispatch state, same
    # rationale as ApiTitleMatchJob/ApiTitleMatchRow.
    finalize_claimed_at: Optional[datetime] = None


class LobbyCheckRow(SQLModel, table=True):
    """One image of a LobbyCheckJob. photo_id is client-supplied (a plain
    numeric id, matching mmvision.py's original photo_id convention) and is
    the sole join key between input and output — never interpreted beyond
    that, only echoed back. Unique per job (not globally) via the composite
    constraint below.

    Diagnostic columns (framing/model_id/input_tokens/output_tokens/
    cost_usd/latency_ms/parse_retries) are for direct per-row debugging only
    — LlmCallLog is the source of truth for spend analytics, and these
    fields are NEVER serialized into any API response (design doc §6.6).
    """

    __table_args__ = (
        UniqueConstraint("job_id", "photo_id", name="uq_lobby_row_job_photo"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    job_id: str = Field(foreign_key="lobbycheckjob.id", index=True)
    # BigInteger, not the default 32-bit Integer -- real photo_ids observed in
    # production (e.g. 1787248984204) exceed Postgres's int32 range (max ~2.1B).
    photo_id: int = Field(sa_column=Column(BigInteger(), index=True))
    image_url: str  # first-class column, not only inside input_json
    input_json: str  # the submitted row as received
    # pending|dispatched|completed|failed — see LobbyCheckJob's docstring;
    # unlike ApiTitleMatchRow, GET .../results DOES surface pending/
    # dispatched rows (supports partial retrieval mid-run).
    status: str = Field(default="pending")
    attempts: int = Field(default=0)
    error: Optional[str] = None

    # --- outputs ---
    movie_title: Optional[str] = None
    confidence_movie_title: Optional[float] = None
    material_type: Optional[str] = None
    confidence_material_type: Optional[float] = None
    material_quantity: Optional[int] = None
    confidence_material_quantity: Optional[float] = None
    material_condition: Optional[str] = None  # good|damaged
    confidence_material_condition: Optional[float] = None
    visual_notes: Optional[str] = None  # renamed to ai_reasoning at the response boundary
    defects_json: Optional[str] = None  # JSON array of taxonomy defect values
    defect_evidence: Optional[str] = None
    # set when the model's material_condition disagreed with its own
    # defects list even after the repair retry — see extractor.py's
    # _salvage_condition_conflict.
    condition_conflict: bool = Field(default=False)

    # --- diagnostics (internal only — see class docstring) ---
    framing: Optional[str] = None  # close|wide|unknown
    model_id: Optional[str] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cost_usd: Optional[float] = None
    latency_ms: Optional[int] = None
    parse_retries: int = Field(default=0)

    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class LlmCallLog(SQLModel, table=True):
    """One row per LLM call — the atomic fact table for usage observability
    (spec §5/§6). Every field except cost_usd is captured directly at the call
    site; cost_usd is computed once at write time via
    app.observability.cost.estimate_cost_usd so no query ever has to
    recompute it.

    Cache-hit skips (the existing in-memory/Redis dedup cache in
    batch_worker.py / movie_batch_worker.py) also write a row here, with
    cache_hit=True and all token/cost fields zero — so the dedupe rate is a
    plain count query and no separate counter table is needed.

    Retention: 30 days of raw rows, pruned daily only after they have been
    rolled up into LlmUsageRollupHourly (spec §8).
    """

    __table_args__ = (
        # Composite index matching the dominant access pattern of both the
        # hourly rollup scan and the API layer's date-range+task filters.
        Index("ix_llmcalllog_ts_task_type", "ts", "task_type"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    ts: datetime = Field(default_factory=datetime.utcnow, index=True)
    task_type: str = Field(index=True)   # see app.observability.constants.TASK_TYPES
    call_path: str                       # bedrock_direct | agentic_cli
    model_id: str = Field(index=True)
    caller_type: str = Field(default="portal", index=True)  # portal | external_api
    api_key_id: Optional[str] = Field(default=None, index=True)  # set only for external_api
    job_id: Optional[str] = Field(default=None, index=True)  # soft ref, deliberately not a FK
    job_type: Optional[str] = None       # originating job table name, e.g. "MovieTitleBatchJob"
    market: Optional[str] = Field(default=None, index=True)  # domestic | international
    country: Optional[str] = None        # international mapping only
    decision: Optional[str] = None       # AUTO_ACCEPT | REVIEW | REVIEW_NON_MOVIE | ...
    input_tokens: int = Field(default=0)
    output_tokens: int = Field(default=0)
    cache_read_tokens: int = Field(default=0)
    cache_write_tokens: int = Field(default=0)
    cost_usd: float = Field(default=0.0)
    latency_ms: int = Field(default=0)
    status: str = Field(default="success")  # success | failure | timeout
    error_type: Optional[str] = None
    retry_count: int = Field(default=0)
    cache_hit: bool = Field(default=False)


class SerpApiCallLog(SQLModel, table=True):
    """One row per SerpApi search attempt against one key slot (spec §6).
    Persists SerpClient.calls_made, which the rotation pool has always
    incremented and never read. Not pruned — SerpApi volume is bounded by
    search calls, not LLM tokens (spec §6)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    ts: datetime = Field(default_factory=datetime.utcnow, index=True)
    job_id: Optional[str] = Field(default=None, index=True)  # DeletedShowtimeJob.id
    slot: int = Field(index=True)        # SerpApiKeySlot.slot the attempt used
    success: bool = Field(default=True)
    calls_made: int = Field(default=0)   # billed searches SerpApi actually served
    latency_ms: int = Field(default=0)
    error_type: Optional[str] = None     # exception class name, e.g. "SerpQuotaError"


class SerpApiCreditSnapshot(SQLModel, table=True):
    """Hourly snapshot per key from SerpApi's documented /account endpoint
    (spec §6/§7). `error` is populated instead of the counts when the endpoint
    is unreachable, so a failed poll is visible rather than silently absent."""

    id: Optional[int] = Field(default=None, primary_key=True)
    ts: datetime = Field(default_factory=datetime.utcnow, index=True)
    slot: int = Field(index=True)
    key_fingerprint: str                 # same 16-char sha256 prefix as SerpApiKeySlot
    plan_searches_left: Optional[int] = None
    extra_credits: Optional[int] = None
    total_searches_left: Optional[int] = None
    this_month_usage: Optional[int] = None
    account_email: Optional[str] = None
    error: Optional[str] = None


class SerperCallLog(SQLModel, table=True):
    """One row per Serper call made by the movieweb MCP server inside
    claude-sandbox (spec §6/§7). Written by runner.py from the `serper_calls`
    field the sandbox's /run response now carries, tagged with the originating
    job's identity so attribution is per-job (spec §3). Not pruned."""

    id: Optional[int] = Field(default=None, primary_key=True)
    ts: datetime = Field(default_factory=datetime.utcnow, index=True)
    job_id: Optional[str] = Field(default=None, index=True)
    job_type: Optional[str] = None
    task_type: Optional[str] = Field(default=None, index=True)
    market: Optional[str] = None
    call_type: str = Field(default="search")  # search | scrape
    success: bool = Field(default=True)
    latency_ms: int = Field(default=0)
    error_type: Optional[str] = None


class LlmUsageRollupHourly(SQLModel, table=True):
    """Pre-aggregated LlmCallLog sums by (hour, task_type, model_id,
    caller_type, api_key_id, market) — a real table, not a view, so aggregates
    outlive the 30-day raw retention window (spec §6/§8).

    api_key_id and market are NOT NULL with a '' sentinel rather than
    nullable: Postgres treats NULLs as distinct inside a unique index, so an
    `ON CONFLICT (…dims…) DO UPDATE` would never match a NULL-dimension row
    and the rollup would insert a duplicate on every run, breaking the
    idempotency guarantee in spec §8.
    """

    __table_args__ = (
        UniqueConstraint(
            "bucket_hour", "task_type", "model_id", "caller_type", "api_key_id", "market",
            name="uq_llm_rollup_hourly_dims",
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    bucket_hour: datetime = Field(index=True)  # UTC hour, minutes/seconds truncated to 0
    task_type: str
    model_id: str
    caller_type: str
    api_key_id: str = Field(default="")
    market: str = Field(default="")
    request_count: int = Field(default=0)
    cache_hit_count: int = Field(default=0)
    failure_count: int = Field(default=0)   # status != 'success'
    retry_count_sum: int = Field(default=0)
    input_tokens: int = Field(default=0)
    output_tokens: int = Field(default=0)
    cache_read_tokens: int = Field(default=0)
    cache_write_tokens: int = Field(default=0)
    cost_usd: float = Field(default=0.0)
    latency_ms_sum: int = Field(default=0)  # /request_count gives mean latency
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class LlmUsageRollupWatermark(SQLModel, table=True):
    """Single-row watermark for the hourly rollup (spec §8). `last_rolled_id`
    is the highest LlmCallLog.id already folded into LlmUsageRollupHourly;
    `last_rolled_hour` is the newest bucket_hour touched, which the daily
    prune uses as its safety ceiling so no un-rolled raw row is ever deleted.

    Row is upserted by name, never lazily inserted from two places at once —
    same rationale as SerpApiKeySlot's docstring above (concurrent Celery
    workers racing on the same PK)."""

    name: str = Field(default="hourly", primary_key=True)
    last_rolled_id: int = Field(default=0)
    last_rolled_hour: Optional[datetime] = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class CalendarExtractJob(SQLModel, table=True):
    """One-table-per-feature convention (matching DeletedShowtimeJob above).
    One row per uploaded calendar PDF — no per-movie-row child table (the
    generated xlsx is the entire deliverable, product decision 2026-09-04).
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    status: str = Field(default="queued")
    # queued|classifying|processing|completed|failed|rejected
    original_filename: Optional[str] = None
    file_hash: str = Field(index=True)  # sha256 of raw bytes — dedup key
    file_path: Optional[str] = None  # S3 input key
    output_path: Optional[str] = None  # S3 output key
    is_release_calendar: Optional[bool] = None
    classification_reason: Optional[str] = None
    rows_extracted: int = Field(default=0)
    model_id: Optional[str] = None
    # text | vision (vision = unreadable text layer, read from page images);
    # NULL on rows created before the vision fallback existed, i.e. text.
    extraction_mode: Optional[str] = None
    error: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    completed_at: Optional[datetime] = None
    ttl: Optional[datetime] = None


class DqscanSettings(SQLModel, table=True):
    """Singleton row (id always 1) backing the Settings page's dqscan cron
    section. `env` is shared by both the scheduled cron and the manual
    trigger button (product decision) -- there is deliberately no separate
    dev/prod selector for each. `recipients_json` mirrors the JSON-string
    convention used elsewhere in this file (see e.g. defects_json above)
    rather than a native array column; it tracks who the last Save call
    subscribed to the *current* env's SNS topic -- changing `env` does not
    retroactively move anyone between topics, see app/routers/dqscan.py.
    """

    id: int = Field(default=1, primary_key=True)
    env: str = Field(default="dev")  # "dev" | "prod"
    cron_expression: str = Field(default="0 18 * * *")  # UTC
    recipients_json: str = Field(default="[]")
    last_cron_fired_at: Optional[datetime] = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)
