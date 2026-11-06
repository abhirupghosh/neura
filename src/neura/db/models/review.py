"""Review shadow-seam models (migration ``087_review_findings``).

Enum-like columns surface as :class:`typing.Literal` aliases and the database
enforces them with ``CHECK`` constraints; ``tests/db/test_review_models.py``
keeps both in sync. ``NewReviewRun`` and ``NewReviewFinding`` are the insert
shapes the ingest path builds from a validated neura-review ``review.json``
(:mod:`neura.reviews.ingest`); reads come back from
:class:`neura.db.repositories.review_repo.ReviewRepository` as decoded dicts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ReviewRunner = Literal["claude", "codex", "grok"]
ReviewTrigger = Literal[
    "opened",
    "ready_for_review",
    "synchronize",
    "comment_command",
    "manual",
    "local",
    "replay",
]
ReviewTier = Literal["low", "medium", "high"]
ReviewEffort = Literal["minimal", "low", "medium", "high", "xhigh", "max"]
ReviewMode = Literal["full", "incremental"]
# The ingest only ever writes completed, degraded or failed (the review.json
# statuses); the rest are reserved for the dispatcher of later phases.
ReviewRunStatus = Literal[
    "queued",
    "running",
    "completed",
    "degraded",
    "failed",
    "cancelled",
    "superseded",
    "skipped_budget",
]
FindingSeverity = Literal["P0", "P1", "P2", "P3"]
FindingSide = Literal["LEFT", "RIGHT"]
FindingVerification = Literal["verified", "unverified", "refuted_by_verifier"]
FindingStatus = Literal[
    "open",
    "fixed",
    "dismissed",
    "disputed",
    "defended",
    "withdrawn",
    "deferred",
    "resolved_unchanged",
    "stale",
    "superseded",
]
# ``review_run`` is the ingest itself (a reopen when a finding reappears).
FindingStatusSource = Literal[
    "review_run",
    "verifier_recheck",
    "defend_withdraw",
    "maintainer_dismiss",
    "outdated",
    "resolved",
    "reply",
    "companion_ui",
]
FindingEventKind = Literal[
    "created",
    "reseen",
    "moved",
    "reopened",
    "posted",
    "fixed",
    "dismissed",
    "disputed",
    "defended",
    "withdrawn",
    "deferred",
    "resolved_unchanged",
    "stale",
    "superseded",
    "sibling_recheck",
]

# A finding in one of these states that shows up again in a later run is
# reopened. Human or adjudicated outcomes (dismissed, disputed, defended,
# deferred) are left alone: a re-sighting is recorded, the decision stands.
REOPENABLE_STATUSES: frozenset[str] = frozenset(
    {"fixed", "withdrawn", "resolved_unchanged", "stale", "superseded"}
)


@dataclass(frozen=True)
class NewReviewRun:
    """One ``review_runs`` insert, derived from a validated review document."""

    repo: str
    pr_number: int
    head_sha: str
    base_sha: str
    runner: ReviewRunner
    attempt: int
    external_run_id: str
    schema_version: str
    review_sha256: str
    model: str
    tier: ReviewTier
    effort: ReviewEffort
    mode: ReviewMode
    status: ReviewRunStatus
    summary_md: str
    coverage: list[dict[str, Any]]
    files_total: int
    files_reviewed: int
    findings_count: int
    review_doc: dict[str, Any]
    status_reason: str | None = None
    confidence_score: int | None = None
    prompt_versions: dict[str, str] | None = None
    trigger: ReviewTrigger | None = None
    ingested_by: str | None = None


@dataclass(frozen=True)
class NewReviewFinding:
    """One finding as reported by a run; upserted by fingerprint."""

    fingerprint: str
    external_finding_id: str
    path: str
    start_line: int
    end_line: int
    side: FindingSide
    existing_code: str
    taxonomy_class: str
    mechanism_key: str
    category: str
    severity: FindingSeverity
    confidence: int
    blocking: bool
    title: str
    body: str
    fix_prompt: str
    suggestion: str | None = None
    evidence: list[dict[str, Any]] = field(default_factory=list)
    claims_to_check: list[dict[str, Any]] = field(default_factory=list)
    prompt_versions: dict[str, str] | None = None
