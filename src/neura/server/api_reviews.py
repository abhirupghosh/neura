"""neura-review shadow seam: ingest review runs and read them back per PR.

One route so far (review-corpus ``docs/research/review-agent/DESIGN.md`` section 4.3):

* ``POST /api/reviews/runs`` takes one neura-review ``review.json`` as the
  request body, validates it against the vendored contract
  (:mod:`neura.reviews.validation`) and records it. Idempotent on
  (repo, pr, head_sha, runner, attempt): ``201`` when the run is new, ``200``
  when the same document was already recorded, ``409`` when a different
  document holds that key (send a new ``attempt``). ``attempt`` (default 1) and
  ``trigger`` are query parameters because they are not part of the contract.

Shadow mode: nothing here posts to GitHub, and no webhook or GitHub App path
calls these routes.

Auth: bearer auth plus the stored admin role (:func:`neura.server.authz.require_admin`),
so callers today are an admin's personal API token or the dashboard proxy with a
signed admin user. The shared token alone is not enough.
"""

from __future__ import annotations

import json
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel

from neura.db.models.review import ReviewTrigger
from neura.db.pg_text import sanitize_pg_text
from neura.db.repositories.review_repo import ReviewRepository, ReviewRunConflictError
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.reviews.ingest import prepare_ingest
from neura.reviews.validation import review_errors
from neura.server.api_auth import rate_limit_dependency
from neura.server.authz import require_admin, user_value

log = structlog.get_logger(__name__)

reviews_router = APIRouter(tags=["reviews"])

# Ceiling on one review.json. Real runs are tens of KB; the validator also caps
# finding and coverage counts. Checked before JSON parsing.
MAX_REVIEW_BYTES = 8 * 1024 * 1024
MAX_ERRORS_REPORTED = 50
MAX_ATTEMPT = 1000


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


# ---------------------------------------------------------------------- routes


async def _read_review_document(request: Request) -> Any:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_REVIEW_BYTES:
        raise HTTPException(413, f"review.json exceeds {MAX_REVIEW_BYTES} bytes")
    body = await request.body()
    if len(body) > MAX_REVIEW_BYTES:
        raise HTTPException(413, f"review.json exceeds {MAX_REVIEW_BYTES} bytes")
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
