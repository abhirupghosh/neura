"""Dispatch seam: hand a queued review run to the neura-review runner.

The intake (:mod:`neura.reviews.intake`) records a ``queued`` ``review_runs``
row and then calls a :class:`ReviewDispatcher` with a
:class:`ReviewDispatchRequest`. A real dispatcher would build the
neura-review ``ReviewJob`` (route the reviewer per D2, pack the context,
run ``DaytonaRunner``) and the runner would ``POST /api/reviews/runs`` with the
resulting ``review.json``; that ingest closes the queued row.

Two dispatchers (``REVIEW_DISPATCHER``):

* ``noop`` (shadow default): records the request, sends nothing.
* ``queue`` (live, LIVE-CONTRACT 3.5): inserts a ``review_jobs`` row for the
  worker (:mod:`neura.reviews.worker`). ``synchronize`` is debounced
  (``not_before = now() + debounce_seconds``) and supersedes the PR's pending
  review jobs for older heads; ``opened``, ``ready_for_review`` and commands
  start now. An oversized PR still gets a job (its run is ``cancelled`` /
  ``oversized`` and the handler posts the one "too large" summary).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol, runtime_checkable

import structlog

from neura.db.models.review import ReviewMode, ReviewTrigger

log = structlog.get_logger(__name__)

ReviewDispatcherName = Literal["noop", "queue"]


@dataclass(frozen=True)
class ReviewDispatchRequest:
    """What a runner needs to review one PR head; maps onto neura-review's ReviewJob.

    ``run_id`` is the Neura ``review_runs`` id of the queued row. The runner
    chooses ``reviewer``, ``model``, ``effort`` and ``tier`` (they are routing
    outputs, not intake inputs) and fetches the code with an installation token
    for ``installation_id``.
    """

    run_id: str
    tenant_id: str
    repo: str
    pr_number: int
    head_sha: str
    base_sha: str
    trigger: ReviewTrigger
    mode: ReviewMode
    installation_id: int | None = None
    delivery_id: str | None = None
    changed_lines: int | None = None
    changed_files: int | None = None


@dataclass(frozen=True)
class DispatchOutcome:
    """Whether the request left Neura. ``reason`` is stored on the queued row."""

    dispatched: bool
    reason: str


@runtime_checkable
class ReviewDispatcher(Protocol):
    """Hands one queued run to a runner. Must not raise for an expected refusal."""

    async def dispatch(self, request: ReviewDispatchRequest) -> DispatchOutcome: ...


class NoopReviewDispatcher:
    """Shadow default: records the request and sends nothing anywhere."""

    REASON = "dispatch_disabled"

    async def dispatch(self, request: ReviewDispatchRequest) -> DispatchOutcome:
        log.info(
            "reviews.dispatch_skipped",
            reason=self.REASON,
            run_id=request.run_id,
            repo=request.repo,
            pr_number=request.pr_number,
            head_sha=request.head_sha,
            trigger=request.trigger,
        )
        return DispatchOutcome(dispatched=False, reason=self.REASON)


def review_dedupe_key(repo: str, pr_number: int, head_sha: str, *, command: bool = False) -> str:
    """``review:<repo>#<pr>@<head>``; an explicit ``@platform review`` gets its own key."""
    key = f"review:{repo.lower()}#{pr_number}@{head_sha}"
    return f"{key}:command" if command else key


class QueueReviewDispatcher:
    """Live: queue a ``review`` job for the worker. Never raises for expected refusals."""

    REASON = "queued_for_worker"

    def __init__(self, jobs_repo: Any, *, now: Callable[[], datetime] | None = None) -> None:
        self._jobs = jobs_repo
        self._now = now or (lambda: datetime.now(UTC))

    async def dispatch(self, request: ReviewDispatchRequest) -> DispatchOutcome:
        from neura.db.models.review import NewReviewJob

        tenant = request.tenant_id
        settings = await self._jobs.get_settings(request.repo, tenant_id=tenant)
        oversized = (
            request.changed_lines is not None and request.changed_lines > settings.max_changed_lines
        ) or (
            request.changed_files is not None and request.changed_files > settings.max_changed_files
        )
        if oversized:
            await self._jobs.set_run_status(
                request.run_id, "cancelled", reason="oversized", tenant_id=tenant
            )
        debounce = request.trigger == "synchronize" and not oversized
        not_before = self._now() + timedelta(seconds=settings.debounce_seconds if debounce else 0)
        await self._jobs.supersede_pending(
            request.repo,
            request.pr_number,
            "review",
            keep_head=request.head_sha,
            tenant_id=tenant,
        )
        result = await self._jobs.enqueue(
            NewReviewJob(
                kind="review",
                repo=request.repo,
                pr_number=request.pr_number,
                head_sha=request.head_sha,
                run_id=request.run_id,
                dedupe_key=review_dedupe_key(
                    request.repo,
                    request.pr_number,
                    request.head_sha,
                    command=request.trigger == "comment_command",
                ),
                not_before=not_before,
            ),
            tenant_id=tenant,
        )
        log.info(
            "reviews.dispatch_queued",
            run_id=request.run_id,
            repo=request.repo,
            pr_number=request.pr_number,
            head_sha=request.head_sha,
            created=result.created,
            oversized=oversized,
            not_before=not_before.isoformat(),
        )
        if not result.created:
            return DispatchOutcome(dispatched=False, reason="job_deduplicated")
        return DispatchOutcome(dispatched=True, reason="oversized" if oversized else self.REASON)


def build_review_dispatcher(
    name: ReviewDispatcherName, *, jobs_repo: Any = None
) -> ReviewDispatcher:
    """The dispatcher for ``REVIEW_DISPATCHER``; unknown names are refused."""
    if name == "noop":
        return NoopReviewDispatcher()
    if name == "queue":
        if jobs_repo is None:
            raise ValueError("the queue dispatcher needs a jobs repository")
        return QueueReviewDispatcher(jobs_repo)
    raise ValueError(f"unknown review dispatcher {name!r}")
