"""Shadow intake: turn GitHub ``pull_request`` webhooks into queued review runs.

Called from ``POST /webhook/github`` (:mod:`neura.server.app`) as a background
task, and only for deliveries whose signature the HMAC middleware verified.
Nothing here posts to GitHub or starts a review: it records a ``queued``
``review_runs`` row (migration 088) and calls the dispatch seam
(:mod:`neura.reviews.dispatch`), whose only implementation is a no-op.

Which events count (neura-review D8, drafts skipped):

* ``opened`` (not draft) and ``ready_for_review``: a ``full`` review.
* ``synchronize`` (not draft): an ``incremental`` review of the new head.
  Debouncing is the dispatcher's job; the intake keeps one queued row per PR,
  superseding the older head's row. ``pull_request.updated_at`` orders heads,
  so a late or redelivered webhook for an older head is refused
  (``stale_head``) instead of superseding the newer one.
* anything else, including ``reopened``, is ignored (a reconciler for heads
  with no run is the safety net, PLAN Phase 3).

Which repos: ``REVIEW_SHADOW_REPOS`` (comma-separated ``owner/name``,
case-insensitive). Empty, the default, turns the intake off. PRs from forks are
skipped: their code is untrusted input for a sandbox that would hold a provider
credential.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog

from neura.db.models.review import QueuedReviewRun, ReviewMode, ReviewTrigger
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.reviews.dispatch import ReviewDispatcher, ReviewDispatchRequest
from neura.reviews.validation import GITHUB_NAME_PATTERN, MAX_PG_INTEGER

log = structlog.get_logger(__name__)

# action -> (trigger, mode)
INTAKE_ACTIONS: dict[str, tuple[ReviewTrigger, ReviewMode]] = {
    "opened": ("opened", "full"),
    "ready_for_review": ("ready_for_review", "full"),
    "synchronize": ("synchronize", "incremental"),
}

_SHA = re.compile(r"^[0-9a-f]{40}$")
_NAME = re.compile(GITHUB_NAME_PATTERN)


def _timestamp(value: Any) -> datetime | None:
    """An ISO-8601 ``updated_at`` as an aware datetime, or None when unusable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def parse_allowlist(raw: str | Iterable[str] | None) -> frozenset[str]:
    """``owner/name`` entries, lowercased; malformed entries are dropped."""
    if raw is None:
        return frozenset()
    items = raw.split(",") if isinstance(raw, str) else raw
    out: set[str] = set()
    for item in items:
        entry = item.strip().lower()
        halves = entry.split("/")
        if len(halves) == 2 and all(_NAME.fullmatch(h) for h in halves):
            out.add(entry)
    return frozenset(out)


@dataclass(frozen=True)
class IntakeDecision:
    """``queued`` is set when the event should be recorded; ``reason`` says why not."""

    queued: QueuedReviewRun | None
    reason: str


def _skip(reason: str) -> IntakeDecision:
    return IntakeDecision(queued=None, reason=reason)


def decide_intake(
    event_type: str,
    payload: Mapping[str, Any],
    allowlist: frozenset[str],
    *,
    delivery_id: str | None = None,
) -> IntakeDecision:
    """Pure: whether one webhook delivery becomes a queued review run."""
    if event_type != "pull_request":
        return _skip("not_pull_request")
    if not allowlist:
        return _skip("intake_disabled")
    action = payload.get("action")
    if action not in INTAKE_ACTIONS:
        return _skip("action_ignored")
    repository = payload.get("repository")
    pr = payload.get("pull_request")
    if not isinstance(repository, Mapping) or not isinstance(pr, Mapping):
        return _skip("bad_payload")
    full_name = repository.get("full_name")
    repo = full_name.lower() if isinstance(full_name, str) else ""
    if repo not in allowlist:
        return _skip("repo_not_allowlisted")
    if pr.get("draft") is True:
        return _skip("draft")
    if pr.get("state") != "open":
        return _skip("not_open")
    head = pr.get("head") if isinstance(pr.get("head"), Mapping) else {}
    base = pr.get("base") if isinstance(pr.get("base"), Mapping) else {}
    head_repo = head.get("repo") if isinstance(head.get("repo"), Mapping) else {}
    head_full_name = head_repo.get("full_name")
    if not isinstance(head_full_name, str) or head_full_name.lower() != repo:
        return _skip("fork")
    number = pr.get("number", payload.get("number"))
    if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= MAX_PG_INTEGER:
        return _skip("bad_payload")
    head_sha, base_sha = head.get("sha"), base.get("sha")
    if not (isinstance(head_sha, str) and _SHA.match(head_sha)):
        return _skip("bad_payload")
    if not (isinstance(base_sha, str) and _SHA.match(base_sha)):
        return _skip("bad_payload")
    installation = payload.get("installation")
    install_id = installation.get("id") if isinstance(installation, Mapping) else None
    if not isinstance(install_id, int) or isinstance(install_id, bool):
        install_id = None
    trigger, mode = INTAKE_ACTIONS[action]
    return IntakeDecision(
        queued=QueuedReviewRun(
            repo=repo,
            pr_number=number,
            head_sha=head_sha,
            base_sha=base_sha,
            trigger=trigger,
            mode=mode,
            github_delivery_id=delivery_id or None,
            github_installation_id=install_id,
            github_pr_updated_at=_timestamp(pr.get("updated_at")),
        ),
        reason="queued",
    )


async def process_review_intake(
    review_repo: Any,
    dispatcher: ReviewDispatcher,
    event_type: str,
    payload: Mapping[str, Any],
    allowlist: frozenset[str],
    *,
    delivery_id: str | None = None,
    tenant_id: str = DEFAULT_TENANT_ID,
) -> str:
    """Record and dispatch one delivery; returns the outcome reason. Never raises.

    Dispatch happens only when this call created the queued row, so a webhook
    redelivery never dispatches the same head twice.
    """
    decision = decide_intake(event_type, payload, allowlist, delivery_id=delivery_id)
    queued = decision.queued
    if queued is None:
        return decision.reason
    try:
        result = await review_repo.enqueue_queued_run(queued, tenant_id=tenant_id)
    except Exception:
        log.warning(
            "reviews.intake_enqueue_failed",
            repo=queued.repo,
            pr_number=queued.pr_number,
            head_sha=queued.head_sha,
            exc_info=True,
        )
        return "enqueue_failed"
    if not result.created:
        log.info(
            "reviews.intake_deduplicated",
            reason=result.reason,
            repo=queued.repo,
            pr_number=queued.pr_number,
            head_sha=queued.head_sha,
        )
        return result.reason or "deduplicated"
    run_id = result.run["id"]
    log.info(
        "reviews.intake_queued",
        run_id=run_id,
        repo=queued.repo,
        pr_number=queued.pr_number,
        head_sha=queued.head_sha,
        trigger=queued.trigger,
        superseded=result.superseded,
    )
    request = ReviewDispatchRequest(
        run_id=run_id,
        tenant_id=tenant_id,
        repo=queued.repo,
        pr_number=queued.pr_number,
        head_sha=queued.head_sha,
        base_sha=queued.base_sha,
        trigger=queued.trigger,
        mode=queued.mode,
        installation_id=queued.github_installation_id,
        delivery_id=queued.github_delivery_id,
    )
    try:
        outcome = await dispatcher.dispatch(request)
        reason = outcome.reason
    except Exception:
        log.warning("reviews.dispatch_failed", run_id=run_id, exc_info=True)
        reason = "dispatch_error"
    try:
        await review_repo.record_dispatch_outcome(run_id, reason, tenant_id=tenant_id)
    except Exception:
        log.warning("reviews.dispatch_outcome_unrecorded", run_id=run_id, exc_info=True)
    return reason
