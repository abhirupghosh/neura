"""neura-review shadow seam: ingest review runs and read them back per PR.

Two routes (review-corpus ``docs/research/review-agent/DESIGN.md`` section 4.3):

* ``POST /api/reviews/runs`` takes one neura-review ``review.json`` as the
  request body, validates it against the vendored contract
  (:mod:`neura.reviews.validation`) and records it. Idempotent on
  (repo, pr, head_sha, runner, attempt): ``201`` when the run is new, ``200``
  when the same document was already recorded, ``409`` when a different
  document holds that key (send a new ``attempt``). ``attempt`` (default 1) and
  ``trigger`` are query parameters because they are not part of the contract.
* ``GET /api/prs/{owner}/{repo}/{number}/review`` returns the PR's runs (newest
  first) and its findings (most severe first), optionally with each finding's
  event history.

Shadow mode: nothing here posts to GitHub. The read route also lists the
``queued`` runs the webhook intake records (:mod:`neura.reviews.intake`); those
carry no document, so their routing fields are null.

Auth: bearer auth plus the stored admin role (:func:`neura.server.authz.require_admin`),
so callers today are an admin's personal API token or the dashboard proxy with a
signed admin user. The shared token alone is not enough.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict

from neura.db.models.review import ReviewTrigger
from neura.db.pg_text import sanitize_pg_text
from neura.db.repositories.review_repo import ReviewRepository, ReviewRunConflictError
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.reviews.ingest import prepare_ingest
from neura.reviews.validation import GITHUB_NAME_PATTERN, MAX_PG_INTEGER, review_errors
from neura.server.api_auth import rate_limit_dependency, read_rate_limit_dependency
from neura.server.authz import require_admin, user_value

log = structlog.get_logger(__name__)

reviews_router = APIRouter(tags=["reviews"])

# Ceiling on one review.json. Real runs are tens of KB; the validator also caps
# finding and coverage counts. Checked before JSON parsing.
MAX_REVIEW_BYTES = 8 * 1024 * 1024
MAX_ERRORS_REPORTED = 50
MAX_ATTEMPT = 1000

# The same pattern ingest enforces on pr.repo, so every stored run is readable.
_GITHUB_NAME = GITHUB_NAME_PATTERN


def _require_review_access(request: Request) -> Any:
    """Gate every review route.

    TODO(review-bot auth, DESIGN 4.1): replace this admin gate with a dedicated
    ``review-bot`` auth kind: a scoped, audited token per environment with
    ``review:read`` (prepare, Companion) and ``review:write`` (record runs)
    scopes, every write logged with the workflow run id. Deliberately not
    invented in this change; until it lands, CI cannot call these routes
    without an admin's personal token, which is acceptable in shadow mode.
    """
    return require_admin(request)


def _review_repo(request: Request) -> ReviewRepository:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "review_repo", None) if ctx else None
    if repo is not None:
        return repo
    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if db_pool is None:
        raise HTTPException(503, "Review storage is unavailable")
    return ReviewRepository(db_pool)


def _tenant_id(request: Request) -> str:
    return str(getattr(request.state, "tenant_id", None) or DEFAULT_TENANT_ID)


# ---------------------------------------------------------------------- models


class FindingCounts(BaseModel):
    created: int = 0
    reseen: int = 0
    moved: int = 0
    reopened: int = 0


class IngestReviewRunResponse(BaseModel):
    run_id: str
    external_run_id: str
    created: bool
    repo: str
    pr_number: int
    head_sha: str
    runner: str
    attempt: int
    status: str
    findings_count: int
    finding_counts: FindingCounts | None = None


class ReviewRunOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    repo: str
    pr_number: int
    head_sha: str
    base_sha: str
    # Null on a queued run the webhook intake recorded (migration 088): it has
    # no review document yet, so no routing or document fields.
    runner: str | None = None
    attempt: int
    external_run_id: str | None = None
    schema_version: str | None = None
    trigger: str | None = None
    model: str | None = None
    tier: str | None = None
    effort: str | None = None
    mode: str
    status: str
    status_reason: str | None = None
    confidence_score: int | None = None
    summary_md: str
    coverage: list[dict[str, Any]]
    files_total: int
    files_reviewed: int
    findings_count: int
    prompt_versions: dict[str, str] | None = None
    ingested_by: str | None = None
    superseded_by: str | None = None
    github_delivery_id: str | None = None
    github_installation_id: int | None = None
    created_at: datetime


class ReviewFindingEventOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    seq: int
    event: str
    run_id: str | None = None
    payload: dict[str, Any]
    actor: str | None = None
    created_at: datetime


class ReviewFindingOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    fingerprint: str
    first_run_id: str | None = None
    last_run_id: str | None = None
    last_seen_head_sha: str
    external_finding_id: str
    path: str
    start_line: int
    end_line: int
    side: str
    existing_code: str
    taxonomy_class: str
    mechanism_key: str
    category: str
    severity: str
    confidence: int
    blocking: bool
    title: str
    body: str
    suggestion: str | None = None
    fix_prompt: str
    evidence: list[dict[str, Any]]
    claims_to_check: list[dict[str, Any]]
    prompt_versions: dict[str, str] | None = None
    verification: str | None = None
    github_comment_id: int | None = None
    github_thread_id: str | None = None
    status: str
    status_source: str | None = None
    status_actor: str | None = None
    status_reason: str | None = None
    status_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    events: list[ReviewFindingEventOut] | None = None


class PrReviewResponse(BaseModel):
    repo: str
    pr_number: int
    shadow: bool = True
    runs: list[ReviewRunOut]
    findings: list[ReviewFindingOut]


# ---------------------------------------------------------------------- routes


async def _read_review_document(request: Request) -> Any:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_REVIEW_BYTES:
        raise HTTPException(413, f"review.json exceeds {MAX_REVIEW_BYTES} bytes")
    # Stream with a running total: a chunked upload has no Content-Length, and
    # reading it whole first would buffer an unbounded body before the check.
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_REVIEW_BYTES:
            raise HTTPException(413, f"review.json exceeds {MAX_REVIEW_BYTES} bytes")
        chunks.append(chunk)
    body = b"".join(chunks)
    try:
        return json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "request body is not valid JSON") from exc


@reviews_router.post(
    "/api/reviews/runs",
    response_model=IngestReviewRunResponse,
    status_code=201,
    dependencies=[Depends(rate_limit_dependency)],
    responses={
        200: {"description": "Replay: the same document was already recorded."},
        409: {"description": "A different document holds this run key."},
        422: {"description": "The document does not match the review contract."},
    },
)
async def ingest_review_run(
    request: Request,
    response: Response,
    attempt: Annotated[int, Query(ge=1, le=MAX_ATTEMPT)] = 1,
    trigger: ReviewTrigger | None = None,
) -> IngestReviewRunResponse:
    """Record one neura-review run (shadow mode: nothing is posted)."""
    user = _require_review_access(request)
    document = await _read_review_document(request)
    errors = review_errors(document)
    if errors:
        raise HTTPException(
            422,
            {
                "message": "review.json does not match the neura-review contract",
                "error_count": len(errors),
                # Validator messages can echo input; strip what JSON cannot encode.
                "errors": sanitize_pg_text(errors[:MAX_ERRORS_REPORTED]),
            },
        )

    actor = user_value(user, "id")
    run, findings = prepare_ingest(
        document,
        attempt=attempt,
        trigger=trigger,
        ingested_by=str(actor) if actor else None,
    )
    try:
        result = await _review_repo(request).ingest_run(
            run, findings, tenant_id=_tenant_id(request)
        )
    except ReviewRunConflictError as exc:
        raise HTTPException(
            409,
            {"message": str(exc), "run_id": exc.existing_run_id},
        ) from exc

    if not result.created:
        response.status_code = 200
    row = result.run
    log.info(
        "reviews.run_ingested",
        run_id=row["id"],
        repo=row["repo"],
        pr_number=row["pr_number"],
        runner=row["runner"],
        attempt=row["attempt"],
        created=result.created,
        findings=row["findings_count"],
    )
    return IngestReviewRunResponse(
        run_id=row["id"],
        external_run_id=row["external_run_id"],
        created=result.created,
        repo=row["repo"],
        pr_number=row["pr_number"],
        head_sha=row["head_sha"],
        runner=row["runner"],
        attempt=row["attempt"],
        status=row["status"],
        findings_count=row["findings_count"],
        finding_counts=FindingCounts(**result.finding_counts) if result.created else None,
    )


@reviews_router.get(
    "/api/prs/{owner}/{repo}/{number}/review",
    response_model=PrReviewResponse,
    dependencies=[Depends(read_rate_limit_dependency)],
)
async def get_pr_review(
    request: Request,
    owner: Annotated[str, Path(pattern=_GITHUB_NAME)],
    repo: Annotated[str, Path(pattern=_GITHUB_NAME)],
    number: Annotated[int, Path(ge=1, le=MAX_PG_INTEGER)],
    include_events: bool = False,
) -> PrReviewResponse:
    """Runs and findings recorded for one PR."""
    _require_review_access(request)
    store = _review_repo(request)
    tenant_id = _tenant_id(request)
    full_name = f"{owner}/{repo}".lower()
    runs = await store.list_runs(repo=full_name, pr_number=number, tenant_id=tenant_id)
    findings = await store.list_findings(repo=full_name, pr_number=number, tenant_id=tenant_id)
    if include_events and findings:
        events = await store.list_finding_events([f["id"] for f in findings], tenant_id=tenant_id)
        by_finding: dict[str, list[dict[str, Any]]] = {f["id"]: [] for f in findings}
        for event in events:
            by_finding.setdefault(event["finding_id"], []).append(event)
        findings = [{**f, "events": by_finding[f["id"]]} for f in findings]
    return PrReviewResponse(
        repo=full_name,
        pr_number=number,
        runs=[ReviewRunOut.model_validate(r) for r in runs],
        findings=[ReviewFindingOut.model_validate(f) for f in findings],
    )
