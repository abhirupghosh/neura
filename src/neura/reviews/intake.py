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

Live mode (``REVIEW_DISPATCHER=queue``, LIVE-CONTRACT 3.5 and 6): when
``jobs_repo`` is passed a draft PR is recorded as a ``cancelled`` run with
reason ``draft`` so the skip is visible; a delivery without an
``installation`` object (repo-level webhooks) has its installation resolved under the App JWT
(:class:`InstallationResolver`, cached); the PR's size travels on the dispatch
request as metadata; changed-line and changed-file counts do not reject a review.

Which repos: ``REVIEW_SHADOW_REPOS`` plus ``REVIEW_LIVE_REPOS`` (comma-separated ``owner/name``,
case-insensitive). Empty, the default, turns the intake off. PRs from forks are
skipped: their code is untrusted input for a sandbox that would hold a provider
credential.
"""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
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


def github_timestamp(value: Any) -> datetime | None:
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


MAX_REF_LENGTH = 255


def base_branch(pr: Mapping[str, Any]) -> str | None:
    """``pull_request.base.ref`` when it is a plausible branch name, else None."""
    base = pr.get("base") if isinstance(pr.get("base"), Mapping) else {}
    ref = base.get("ref")
    if not isinstance(ref, str) or not ref or len(ref) > MAX_REF_LENGTH or ref != ref.strip():
        return None
    return ref


def base_change(
    event_type: str, payload: Mapping[str, Any], allowlist: frozenset[str]
) -> tuple[str, int, str, datetime | None] | None:
    """``(repo, pr, new base ref, when)`` for a ``pull_request.edited`` that changed the base."""
    if event_type != "pull_request" or payload.get("action") != "edited":
        return None
    changes = payload.get("changes")
    if not isinstance(changes, Mapping) or not isinstance(changes.get("base"), Mapping):
        return None
    repository, pr = payload.get("repository"), payload.get("pull_request")
    if not isinstance(repository, Mapping) or not isinstance(pr, Mapping):
        return None
    full_name = repository.get("full_name")
    repo = full_name.lower() if isinstance(full_name, str) else ""
    number = pr.get("number", payload.get("number"))
    ref = base_branch(pr)
    if repo not in allowlist or ref is None:
        return None
    if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= MAX_PG_INTEGER:
        return None
    return repo, number, ref, github_timestamp(pr.get("updated_at"))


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
    base_ref = base_branch(pr)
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
            github_pr_updated_at=github_timestamp(pr.get("updated_at")),
            base_ref=base_ref,
            base_ref_at=github_timestamp(pr.get("updated_at")) if base_ref else None,
        ),
        reason="queued",
    )


InstallationLookup = Callable[[str], Awaitable[int | None]]


class InstallationResolver:
    """``GET /repos/{owner}/{repo}/installation`` under the App JWT, cached per repo.

    Repo-level webhooks carry no ``installation`` object (LIVE-CONTRACT 1.2).
    ``fetch`` is injectable for tests; the default uses the App credentials.
    A failed lookup is not cached.
    """

    def __init__(
        self,
        fetch: InstallationLookup | None = None,
        *,
        ttl_seconds: float = 3600.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch or _fetch_installation_id
        self._ttl = ttl_seconds
        self._clock = clock
        self._cache: dict[str, tuple[float, int]] = {}

    async def resolve(self, repo: str) -> int | None:
        key = repo.lower()
        hit = self._cache.get(key)
        if hit is not None and self._clock() - hit[0] < self._ttl:
            return hit[1]
        try:
            install_id = await self._fetch(key)
        except Exception:
            log.warning("reviews.installation_lookup_failed", repo=key, exc_info=True)
            return None
        if isinstance(install_id, int) and not isinstance(install_id, bool):
            self._cache[key] = (self._clock(), install_id)
            return install_id
        return None


async def _fetch_installation_id(repo: str) -> int | None:
    import httpx

    from neura.github.app_auth import load_app_credentials, mint_app_jwt

    app_id, private_key = await load_app_credentials()
    app_jwt = mint_app_jwt(app_id=app_id, private_key=private_key)
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.get(
            f"https://api.github.com/repos/{repo}/installation",
            headers={
                "Authorization": f"Bearer {app_jwt}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
    if response.status_code != 200:
        return None
    value = response.json().get("id")
    return value if isinstance(value, int) else None


_DEFAULT_RESOLVER: InstallationResolver | None = None


def default_installation_resolver() -> InstallationResolver:
    global _DEFAULT_RESOLVER
    if _DEFAULT_RESOLVER is None:
        _DEFAULT_RESOLVER = InstallationResolver()
    return _DEFAULT_RESOLVER


async def _record_draft_skip(
    review_repo: Any,
    jobs_repo: Any,
    event_type: str,
    payload: Mapping[str, Any],
    allowlist: frozenset[str],
    *,
    delivery_id: str | None,
    tenant_id: str,
) -> None:
    """A draft PR head becomes a ``cancelled`` run with reason ``draft`` (live mode)."""
    pr = payload.get("pull_request")
    if not isinstance(pr, Mapping):
        return
    undrafted = {**payload, "pull_request": {**pr, "draft": False}}
    decision = decide_intake(event_type, undrafted, allowlist, delivery_id=delivery_id)
    if decision.queued is None:
        return
    try:
        result = await review_repo.enqueue_queued_run(decision.queued, tenant_id=tenant_id)
        if result.created:
            await jobs_repo.set_run_status(
                result.run["id"], "cancelled", reason="draft", tenant_id=tenant_id
            )
    except Exception:
        log.warning("reviews.intake_draft_record_failed", exc_info=True)


async def process_review_intake(
    review_repo: Any,
    dispatcher: ReviewDispatcher,
    event_type: str,
    payload: Mapping[str, Any],
    allowlist: frozenset[str],
    *,
    delivery_id: str | None = None,
    tenant_id: str = DEFAULT_TENANT_ID,
    jobs_repo: Any = None,
    installation_resolver: InstallationResolver | None = None,
) -> str:
    """Record and dispatch one delivery; returns the outcome reason. Never raises.

    Dispatch happens only when this call created the queued row, so a webhook
    redelivery never dispatches the same head twice.
    """
    change = base_change(event_type, payload, allowlist)
    if change is not None:
        repo, number, ref, at = change
        try:
            updated = await review_repo.set_pr_base_ref(
                repo, number, ref, at=at, tenant_id=tenant_id
            )
        except Exception:
            log.warning(
                "reviews.intake_base_ref_update_failed", repo=repo, pr_number=number, exc_info=True
            )
            return "base_ref_update_failed"
        log.info(
            "reviews.intake_base_ref_changed",
            repo=repo,
            pr_number=number,
            base_ref=ref,
            rows=updated,
        )
        return "base_ref_updated"
    decision = decide_intake(event_type, payload, allowlist, delivery_id=delivery_id)
    queued = decision.queued
    if queued is None:
        if jobs_repo is not None and decision.reason == "draft":
            await _record_draft_skip(
                review_repo,
                jobs_repo,
                event_type,
                payload,
                allowlist,
                delivery_id=delivery_id,
                tenant_id=tenant_id,
            )
        return decision.reason
    if queued.github_installation_id is None and installation_resolver is not None:
        from dataclasses import replace

        queued = replace(
            queued, github_installation_id=await installation_resolver.resolve(queued.repo)
        )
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
        if queued.base_ref is not None:
            # Rows from before migration 094 have no base ref; any delivery for the PR fills
            # them. Only NULLs: a redelivery is an old snapshot and must not undo a retarget.
            try:
                await review_repo.set_pr_base_ref(
                    queued.repo,
                    queued.pr_number,
                    queued.base_ref,
                    at=queued.base_ref_at,
                    only_null=True,
                    tenant_id=tenant_id,
                )
            except Exception:
                log.warning(
                    "reviews.intake_base_ref_update_failed",
                    repo=queued.repo,
                    pr_number=queued.pr_number,
                    exc_info=True,
                )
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
    from neura.reviews.limits import pr_size

    pr_obj = payload.get("pull_request")
    changed_lines, changed_files = pr_size(pr_obj if isinstance(pr_obj, Mapping) else {})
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
        changed_lines=changed_lines,
        changed_files=changed_files,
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


def github_fetchers(
    resolver: InstallationResolver,
) -> tuple[
    Callable[[str, int], Awaitable[Mapping[str, Any] | None]],
    Callable[[str, int], Awaitable[Mapping[str, Any] | None]],
]:
    """``(fetch_pr, fetch_comment)`` for :class:`neura.reviews.events_router.EventsRouter`.

    Read-only installation tokens; any failure returns None (the router then
    falls back to what it already knows).
    """
    import httpx

    async def _get(repo: str, path: str) -> Mapping[str, Any] | None:
        # Pull requests and their review comments need ``pull_requests: read``; the
        # ``contents: read`` mirror token gets 403 here (the 2026-11-15 staging miss).
        from neura.reviews.runner_bridge import pr_read_installation_token

        install = await resolver.resolve(repo)
        if install is None:
            return None
        try:
            token = await pr_read_installation_token(install, repo)
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(
                    f"https://api.github.com/repos/{repo}/{path}",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28",
                    },
                )
        except Exception:
            log.warning("reviews.github_fetch_failed", repo=repo, path=path, exc_info=True)
            return None
        if response.status_code != 200:
            log.warning(
                "reviews.github_fetch_status", repo=repo, path=path, status=response.status_code
            )
            return None
        return response.json()

    async def fetch_pr(repo: str, number: int) -> Mapping[str, Any] | None:
        return await _get(repo, f"pulls/{int(number)}")

    async def fetch_comment(repo: str, comment_id: int) -> Mapping[str, Any] | None:
        return await _get(repo, f"pulls/comments/{int(comment_id)}")

    return fetch_pr, fetch_comment
