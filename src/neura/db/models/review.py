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
from datetime import datetime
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
# statuses). The webhook intake (migration 088) writes ``queued`` rows with no
# document; ``superseded`` closes one when a newer head arrives or when an
# ingested run fulfils it. The rest are reserved for the dispatcher.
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
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: float | None = None
    duration_ms: int | None = None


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


# Statuses of a document-less row the intake still considers open (migration
# 088's ``uq_review_runs_pending_head`` covers exactly these).
PENDING_RUN_STATUSES: frozenset[str] = frozenset({"queued", "running"})


@dataclass(frozen=True)
class QueuedReviewRun:
    """One document-less ``review_runs`` insert from the webhook intake (088).

    Everything a runner needs to start a review of one PR head; the routing
    columns (runner, model, tier, effort) stay NULL until a review document is
    ingested for this head.
    """

    repo: str
    pr_number: int
    head_sha: str
    base_sha: str
    trigger: ReviewTrigger
    mode: ReviewMode
    github_delivery_id: str | None = None
    github_installation_id: int | None = None
    # ``pull_request.updated_at`` of the delivery: orders a PR's heads.
    github_pr_updated_at: datetime | None = None
    # ``pull_request.base.ref``: the base branch name (migration 094), which selects a
    # review policy (neura-review LIVE-CONTRACT A4, ``neura.reviews.staging``).
    base_ref: str | None = None
    # When GitHub reported that base (``pull_request.updated_at``): orders base refs.
    base_ref_at: datetime | None = None


# --- Live review (migration ``089_review_live``, LIVE-CONTRACT section 3.1) ---

ReviewJobKind = Literal["review", "reply", "recheck", "narrate"]
NARRATE_KIND = "narrate"
"""neura-review LIVE-CONTRACT A7.1: the job kind, launcher request kind and launcher cap."""
ReviewJobStatus = Literal[
    "pending",
    "claimed",
    "running",
    "succeeded",
    "failed",
    "cancelled",
    "skipped",
    "superseded",
]
# A job in one of these holds its dedupe key (``review_jobs_live_dedupe``).
LIVE_JOB_STATUSES: frozenset[str] = frozenset({"pending", "claimed", "running"})
TERMINAL_JOB_STATUSES: frozenset[str] = frozenset(
    {"succeeded", "failed", "cancelled", "skipped", "superseded"}
)
InboxKind = Literal[
    "push",
    "command",
    "thread_reply",
    "mention",
    "thread_resolved",
    "thread_unresolved",
    "review_submitted",
    "pr_closed",
    "comment",
]
InboxConsumer = Literal["reply", "recheck", "status", "review", "ignored"]
SessionReviewer = Literal["claude", "codex"]
SessionStatus = Literal["active", "rolled_over", "broken"]
ApiTokenKind = Literal["user", "review_bot"]
# Finding event kinds added by 089 (the 087 kinds stay valid).
LiveFindingEventKind = Literal[
    "explanation", "replied", "suggested", "resolved", "unresolved", "recheck_failed"
]
# Finding event kinds added by 098 for the review MCP (``neura.reviews_mcp``).
ReviewMcpFindingEventKind = Literal["fix_claimed", "rereview_requested", "reaction"]
# Run skip reasons recorded on ``review_runs.status_reason`` with status ``cancelled``.
RunSkipReason = Literal["draft", "oversized", "repo_disabled", "fork"]

REVIEW_BOT_SCOPES: tuple[str, ...] = ("reviews:ingest", "reviews:jobs")


@dataclass(frozen=True)
class ReviewRepoSettings:
    """``review_repo_settings``; an absent row is :meth:`defaults`."""

    repo: str
    posting_enabled: bool = True
    check_enabled: bool = True
    conversation_enabled: bool = True
    max_changed_lines: int = 3000
    max_changed_files: int = 150
    debounce_seconds: int = 600

    @classmethod
    def defaults(cls, repo: str) -> ReviewRepoSettings:
        return cls(repo=repo.lower())

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> ReviewRepoSettings:
        return cls(
            repo=row["repo"],
            posting_enabled=bool(row["posting_enabled"]),
            check_enabled=bool(row["check_enabled"]),
            conversation_enabled=bool(row["conversation_enabled"]),
            max_changed_lines=int(row["max_changed_lines"]),
            max_changed_files=int(row["max_changed_files"]),
            debounce_seconds=int(row["debounce_seconds"]),
        )


@dataclass(frozen=True)
class NewReviewJob:
    """One ``review_jobs`` insert."""

    kind: ReviewJobKind
    repo: str
    pr_number: int
    head_sha: str
    dedupe_key: str
    run_id: str | None = None
    inbox_id: str | None = None
    not_before: datetime | None = None  # None = now()
    max_attempts: int = 2


@dataclass(frozen=True)
class NewInboxEvent:
    """One ``review_inbox`` insert (normalized GitHub event, contract 3.4)."""

    delivery_id: str
    kind: InboxKind
    repo: str
    pr_number: int
    actor_login: str
    actor_is_bot: bool
    actor_is_pr_author: bool
    payload: dict[str, Any]
    head_sha: str | None = None
    finding_id: str | None = None
    github_comment_id: int | None = None
    github_thread_id: str | None = None
    in_reply_to_id: int | None = None
    actor_association: str | None = None
    body: str | None = None
    command: dict[str, Any] | None = None
    consumed_by: InboxConsumer | None = None


@dataclass(frozen=True)
class NewReviewSession:
    """One ``review_sessions`` insert (turn 0 of a CLI session)."""

    repo: str
    pr_number: int
    reviewer: SessionReviewer
    cli_session_id: str
    head_sha: str
    archive_path: str
    archive_sha256: str
    origin_run_id: str | None = None
    turn: int = 0
    context_tokens: int | None = None
