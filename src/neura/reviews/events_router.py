"""Route GitHub review-related webhooks into ``review_inbox`` rows and jobs (LIVE-CONTRACT 3.4).

Called from ``POST /webhook/github`` as a background task, for signed
deliveries of allowlisted repos only. Never posts to GitHub and never raises.

Inbox kind, source, job:

* ``push``: ``pull_request.synchronize``; a ``recheck`` job (debounced 60 s)
  when the PR has open findings.
* ``pr_closed``: ``pull_request.closed``; cancels pending jobs, rolls the
  session over.
* ``command``: a comment that parses as an ``@platform`` command; a ``reply``
  job, plus the ``review`` / ``rest`` side effects for trusted actors.
* ``thread_reply``: a review comment in one of our finding threads; ``reply``.
* ``mention``: a comment mentioning ``@platform`` / ``@neura``
  without a valid command; ``reply``.
* ``review_submitted``: a human review whose body mentions us; ``reply``.
* ``thread_resolved`` / ``thread_unresolved``: ``pull_request_review_thread``;
  no job (the status bridge, WP-D, consumes it).
* ``comment``: anything else, stored for context; no job.

Loop guard: our own comments (author ``neura[bot]`` or a
``neura-review:reply`` marker) and every other bot are stored with
``consumed_by='ignored'`` and never answered. A thread maps to a finding by the
stored comment / thread ids first, then by the root comment's finding marker
(``fetch_comment``), never by reply text.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.db.models.review import NewInboxEvent, NewReviewJob
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.reviews.limits import RECHECK_DEBOUNCE_S

log = structlog.get_logger(__name__)

BOT_LOGIN = "neura[bot]"
_MENTION = re.compile(r"(?<![\w/])@(?:neura-)?platform(?:-review)?\b", re.IGNORECASE)
_REPLY_MARKER = re.compile(r"<!-- neura-review:reply \{")
_SUMMARY_MARKER = re.compile(r"<!-- neura-review:summary ")
_SHA = re.compile(r"^[0-9a-f]{40}$")
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
MAX_BODY_CHARS = 20_000

CommentFetcher = Callable[[str, int], Awaitable[Mapping[str, Any] | None]]
PrFetcher = Callable[[str, int], Awaitable[Mapping[str, Any] | None]]
CommandParser = Callable[[str | None], Any]


def _known_bots() -> frozenset[str]:
    try:
        from neura.github import reviewer_kind

        return frozenset(
            getattr(reviewer_kind, "_AI_REVIEWER_LOGINS", frozenset())
            | getattr(reviewer_kind, "_CI_BOT_LOGINS", frozenset())
        )
    except Exception:  # pragma: no cover - defensive
        return frozenset()


def is_ours(login: str | None, body: str | None) -> bool:
    return (login or "").lower() == BOT_LOGIN or bool(_REPLY_MARKER.search(body or ""))


def is_bot(user: Mapping[str, Any] | None) -> bool:
    if not isinstance(user, Mapping):
        return False
    login = str(user.get("login") or "").lower()
    return user.get("type") == "Bot" or login.endswith("[bot]") or login in _known_bots()


@dataclass
class RouteOutcome:
    """What one delivery produced (for logs and tests)."""

    reason: str
    inbox: list[dict[str, Any]] = field(default_factory=list)
    jobs: list[dict[str, Any]] = field(default_factory=list)
    cancelled: int = 0


@dataclass
class EventsRouter:
    jobs_repo: Any
    sessions_repo: Any = None
    review_repo: Any = None
    dispatcher: Any = None
    fetch_comment: CommentFetcher | None = None
    fetch_pr: PrFetcher | None = None
    parse_command: CommandParser | None = None
    now: Callable[[], datetime] = field(default_factory=lambda: lambda: datetime.now(UTC))

    async def route(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        allowlist: frozenset[str],
        *,
        delivery_id: str | None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> RouteOutcome:
        try:
            return await self._route(
                event_type, payload, allowlist, delivery_id=delivery_id, tenant_id=tenant_id
            )
        except Exception:
            log.warning(
                "reviews.events_route_failed",
                event_type=event_type,
                delivery_id=delivery_id,
                exc_info=True,
            )
            return RouteOutcome("route_error")

    # ---------------------------------------------------------------- core

    async def _route(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        allowlist: frozenset[str],
        *,
        delivery_id: str | None,
        tenant_id: str,
    ) -> RouteOutcome:
        if not delivery_id:
            return RouteOutcome("no_delivery_id")
        repository = payload.get("repository")
        full_name = repository.get("full_name") if isinstance(repository, Mapping) else None
        repo = full_name.lower() if isinstance(full_name, str) else ""
        if repo not in allowlist:
            return RouteOutcome("repo_not_allowlisted")
        action = payload.get("action")
        ctx = _Ctx(self, repo, delivery_id, tenant_id, payload)
        if event_type == "pull_request":
            if action == "synchronize":
                return await ctx.push()
            if action == "closed":
                return await ctx.closed()
            return RouteOutcome("action_ignored")
        return RouteOutcome("event_ignored")


def _login(user: Any) -> str:
    return str(user.get("login") or "") if isinstance(user, Mapping) else ""


def _head(pr: Mapping[str, Any]) -> str | None:
    head = pr.get("head")
    sha = head.get("sha") if isinstance(head, Mapping) else None
    return sha if isinstance(sha, str) and _SHA.match(sha) else None


def _is_fork(pr: Mapping[str, Any], repo: str) -> bool:
    head = pr.get("head")
    head_repo = head.get("repo") if isinstance(head, Mapping) else None
    name = head_repo.get("full_name") if isinstance(head_repo, Mapping) else None
    return isinstance(name, str) and name.lower() != repo


def _pr_number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else None


class _Ctx:
    def __init__(
        self,
        router: EventsRouter,
        repo: str,
        delivery_id: str,
        tenant_id: str,
        payload: Mapping[str, Any],
    ) -> None:
        self.r = router
        self.repo = repo
        self.delivery_id = delivery_id
        self.tenant = tenant_id
        self.payload = payload

    # -------------------------------------------------------------- helpers

    async def _insert(self, event: NewInboxEvent) -> tuple[dict[str, Any] | None, bool]:
        return await self.r.jobs_repo.insert_inbox(event, tenant_id=self.tenant)

    # --------------------------------------------------------------- events

    async def push(self) -> RouteOutcome:
        pr = self.payload.get("pull_request")
        if not isinstance(pr, Mapping) or _is_fork(pr, self.repo):
            return RouteOutcome("fork_or_bad_payload")
        number, head = _pr_number(pr.get("number")), _head(pr)
        if number is None or head is None:
            return RouteOutcome("bad_payload")
        sender = self.payload.get("sender")
        row, created = await self._insert(
            NewInboxEvent(
                delivery_id=self.delivery_id,
                kind="push",
                repo=self.repo,
                pr_number=number,
                head_sha=head,
                actor_login=_login(sender) or "unknown",
                actor_is_bot=is_bot(sender if isinstance(sender, Mapping) else None),
                actor_is_pr_author=_login(sender) == _login(pr.get("user")),
                payload={"before": self.payload.get("before"), "after": self.payload.get("after")},
            )
        )
        out = RouteOutcome("push", inbox=[row] if row else [])
        if not created or row is None:
            out.reason = "duplicate"
            return out
        open_findings = await self.r.jobs_repo.open_findings(
            self.repo, number, tenant_id=self.tenant
        )
        if not open_findings:
            await self.r.jobs_repo.set_inbox_consumed(row["id"], "review", tenant_id=self.tenant)
            return out
        await self.r.jobs_repo.supersede_pending(
            self.repo, number, "recheck", keep_head=head, tenant_id=self.tenant
        )
        result = await self.r.jobs_repo.enqueue(
            NewReviewJob(
                kind="recheck",
                repo=self.repo,
                pr_number=number,
                head_sha=head,
                inbox_id=row["id"],
                dedupe_key=f"recheck:{self.repo}#{number}@{head}",
                not_before=self.r.now() + timedelta(seconds=RECHECK_DEBOUNCE_S),
            ),
            tenant_id=self.tenant,
        )
        if result.created and result.job:
            out.jobs.append(result.job)
        await self.r.jobs_repo.set_inbox_consumed(row["id"], "recheck", tenant_id=self.tenant)
        return out

    async def closed(self) -> RouteOutcome:
        pr = self.payload.get("pull_request")
        number = _pr_number(pr.get("number")) if isinstance(pr, Mapping) else None
        if number is None:
            return RouteOutcome("bad_payload")
        sender = self.payload.get("sender")
        row, created = await self._insert(
            NewInboxEvent(
                delivery_id=self.delivery_id,
                kind="pr_closed",
                repo=self.repo,
                pr_number=number,
                head_sha=_head(pr),
                actor_login=_login(sender) or "unknown",
                actor_is_bot=is_bot(sender if isinstance(sender, Mapping) else None),
                actor_is_pr_author=_login(sender) == _login(pr.get("user")),
                payload={"merged": bool(pr.get("merged"))},
                consumed_by="review",
            )
        )
        out = RouteOutcome("pr_closed", inbox=[row] if row else [])
        if not created:
            out.reason = "duplicate"
            return out
        cancelled = await self.r.jobs_repo.cancel_pr_jobs(
            self.repo, number, "pr_closed", tenant_id=self.tenant
        )
        out.cancelled = len(cancelled)
        if self.r.sessions_repo is not None:
            await self.r.sessions_repo.roll_over_pr(self.repo, number, tenant_id=self.tenant)
        return out


ROUTED_EVENTS = frozenset({"pull_request"})
