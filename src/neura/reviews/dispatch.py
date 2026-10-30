"""Dispatch seam: hand a queued review run to the neura-review runner.

The intake (:mod:`neura.reviews.intake`) records a ``queued`` ``review_runs``
row and then calls a :class:`ReviewDispatcher` with a
:class:`ReviewDispatchRequest`. A real dispatcher would build the
neura-review ``ReviewJob`` (route the reviewer per D2, pack the context,
run ``DaytonaRunner``) and the runner would ``POST /api/reviews/runs`` with the
resulting ``review.json``; that ingest closes the queued row.

Only :class:`NoopReviewDispatcher` exists. Running reviews from Neura needs a
decision on whose provider subscription runs inside Daytona (neura-review
PLAN, open decision 0 and D14), a review-bot credential for the ingest route,
and a deploy target, so nothing here starts a sandbox, calls a model, or
touches GitHub. ``REVIEW_DISPATCHER`` only accepts ``noop`` until then.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

import structlog

from neura.db.models.review import ReviewMode, ReviewTrigger

log = structlog.get_logger(__name__)

ReviewDispatcherName = Literal["noop"]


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


def build_review_dispatcher(name: ReviewDispatcherName) -> ReviewDispatcher:
    """The dispatcher for ``REVIEW_DISPATCHER``; unknown names are refused."""
    if name == "noop":
        return NoopReviewDispatcher()
    raise ValueError(f"unknown review dispatcher {name!r}")
