"""Route GitHub review-related webhooks into ``review_inbox`` rows and jobs (LIVE-CONTRACT 3.4).

Called from ``POST /webhook/github`` as a background task, for signed
deliveries of allowlisted repos only. Never posts to GitHub and never raises.

Inbox kind, source, job:

* ``push``: ``pull_request.synchronize``; a ``recheck`` job (debounced 60 s)
  when the PR has open findings.
* ``pr_closed``: ``pull_request.closed``; cancels pending jobs, rolls the
  session over. The payload keeps the head and base branch names, so a
  stacked child can find its merged parent (``neura.reviews.cross_layer``).
* no inbox row: ``pull_request.edited`` with ``changes.base`` (a retarget,
  ``neura.reviews.rebase``); the head's runs move to the new base and a
  reviewed head gets a debounced retarget review job.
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
from enum import Enum
from typing import Any

import structlog

from neura.db.models.review import NewInboxEvent, NewReviewJob, QueuedReviewRun
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.reviews.limits import RECHECK_DEBOUNCE_S, rate_caps, review_cap_hit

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


@dataclass(frozen=True)
class CommandReview:
    """What ``@platform review`` did: the reply's outcome, the head it acted on, the mode run."""

    outcome: str
    head: str | None = None
    mode: str | None = None


def _known_bots() -> frozenset[str]:
    try:
        from neura.github import reviewer_kind

        return frozenset(
            getattr(reviewer_kind, "_AI_REVIEWER_LOGINS", frozenset())
            | getattr(reviewer_kind, "_CI_BOT_LOGINS", frozenset())
        )
    except Exception:  # pragma: no cover - defensive
        return frozenset()


def default_command_parser() -> CommandParser | None:
    """``neura_review.feedback.commands.first_command`` when the package is installed."""
    try:
        from neura_review.feedback.commands import first_command
    except ImportError:
        return None
    return first_command


def _parse_marker_fingerprint(body: str | None) -> str | None:
    try:
        from neura_review.render.markers import parse_finding_marker
    except ImportError:
        match = re.search(
            r'<!-- neura-review:finding \{[^<>]*"fingerprint":"([0-9a-f]{16})"', body or ""
        )
        return match.group(1) if match else None
    marker = parse_finding_marker(body or "")
    return marker.fingerprint if marker else None


def command_to_json(result: Any) -> dict[str, Any] | None:
    """A parsed ``Command`` (or ``CommandError``) as plain JSON."""
    if result is None:
        return None
    out: dict[str, Any] = {"type": "error" if hasattr(result, "code") else "command"}
    for name in ("verb", "mode", "fingerprint", "reason", "code", "message", "line", "raw"):
        if hasattr(result, name):
            value = getattr(result, name)
            out[name] = value.value if isinstance(value, Enum) else value
    return out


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
            changes = payload.get("changes")
            if action == "edited" and isinstance(changes, Mapping) and "base" in changes:
                return await ctx.retarget()
            return RouteOutcome("action_ignored")
        if event_type == "issue_comment" and action == "created":
            issue = payload.get("issue")
            if not isinstance(issue, Mapping) or not issue.get("pull_request"):
                return RouteOutcome("not_a_pr")
            return await ctx.comment(
                payload.get("comment"),
                pr_number=issue.get("number"),
                pr_author=_login(issue.get("user")),
                review_thread=False,
                check_fork=True,
            )
        if event_type == "pull_request_review_comment" and action == "created":
            pr = payload.get("pull_request")
            if not isinstance(pr, Mapping):
                return RouteOutcome("bad_payload")
            if _is_fork(pr, repo):
                return RouteOutcome("fork")
            return await ctx.comment(
                payload.get("comment"),
                pr_number=pr.get("number"),
                pr_author=_login(pr.get("user")),
                review_thread=True,
                head_sha=_head(pr),
            )
        if event_type == "pull_request_review_comment" and action in ("edited", "deleted"):
            # Conversations read the stored body: keep it in step with GitHub.
            return await ctx.comment_changed(
                payload.get("comment"),
                pr=payload.get("pull_request"),
                deleted=action == "deleted",
            )
        if event_type == "pull_request_review" and action == "submitted":
            return await ctx.review_submitted()
        if event_type == "pull_request_review_thread" and action in ("resolved", "unresolved"):
            return await ctx.thread_state(action)
        return RouteOutcome("event_ignored")


RETARGET_DEBOUNCE_S = 60
"""A retarget is usually followed by a rebase push within a minute; that push's review wins."""


def _refs(pr: Mapping[str, Any]) -> dict[str, str]:
    out = {}
    for side in ("head", "base"):
        part = pr.get(side)
        ref = part.get("ref") if isinstance(part, Mapping) else None
        if isinstance(ref, str) and 1 <= len(ref) <= 255:
            out[f"{side}_ref"] = ref
    head = pr.get("head") if isinstance(pr.get("head"), Mapping) else {}
    head_repo = head.get("repo") if isinstance(head.get("repo"), Mapping) else {}
    name = head_repo.get("full_name")
    if isinstance(name, str) and name:
        out["head_repo"] = name.lower()  # a fork's PR can reuse one of our branch names
    return out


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


def _github_time(value: Any) -> datetime | None:
    """A GitHub ISO-8601 timestamp (``2026-11-19T01:02:03Z``), or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _trim_comment(comment: Mapping[str, Any]) -> dict[str, Any]:
    keep = (
        "id",
        "node_id",
        "in_reply_to_id",
        "path",
        "line",
        "start_line",
        "side",
        "commit_id",
        "html_url",
        "pull_request_review_id",
        "created_at",
        "updated_at",
    )
    return {k: comment.get(k) for k in keep if k in comment}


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

    async def _latest_head(self, pr_number: int) -> str | None:
        head = await self.r.jobs_repo.latest_head(self.repo, pr_number, tenant_id=self.tenant)
        if head is None and self.r.fetch_pr is not None:
            pr = await self.r.fetch_pr(self.repo, pr_number)
            head = _head(pr) if isinstance(pr, Mapping) else None
        return head

    async def _fork_or_unknown(self, pr_number: int) -> bool:
        """True when the PR's head lives in a fork, or we cannot tell."""
        if self.r.fetch_pr is not None:
            pr = await self.r.fetch_pr(self.repo, pr_number)
            if isinstance(pr, Mapping) and _head(pr):
                return _is_fork(pr, self.repo)
        # Intake never records a head for a fork PR, so a stored head is a
        # same-repo PR; nothing stored and nothing fetched is unknown.
        stored = await self.r.jobs_repo.latest_head(self.repo, pr_number, tenant_id=self.tenant)
        return stored is None

    async def _reply_job(
        self, row: dict[str, Any], head_sha: str | None, out: RouteOutcome
    ) -> None:
        settings = await self.r.jobs_repo.get_settings(self.repo, tenant_id=self.tenant)
        if not settings.conversation_enabled:
            out.reason = "conversation_disabled"
            return
        head = head_sha or row.get("head_sha") or await self._latest_head(row["pr_number"])
        if head is None:
            out.reason = "no_head"
            return
        caps = rate_caps()
        since = self.r.now() - timedelta(days=1)
        replies = await self.r.jobs_repo.count_jobs_since(
            since,
            kind="reply",
            repo=self.repo,
            pr_number=row["pr_number"],
            started_only=False,
            tenant_id=self.tenant,
        )
        if replies >= caps.per_pr_day_replies:
            out.reason = "reply_cap"
            log.info("reviews.reply_cap", repo=self.repo, pr_number=row["pr_number"])
            return
        result = await self.r.jobs_repo.enqueue(
            NewReviewJob(
                kind="reply",
                repo=self.repo,
                pr_number=row["pr_number"],
                head_sha=head,
                inbox_id=row["id"],
                dedupe_key=f"reply:{row['id']}",
            ),
            tenant_id=self.tenant,
        )
        if result.created and result.job:
            out.jobs.append(result.job)
            await self.r.jobs_repo.set_inbox_consumed(row["id"], "reply", tenant_id=self.tenant)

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
                # head_ref lets a stacked child find its merged parent (owner decision 4).
                payload={"merged": bool(pr.get("merged")), **_refs(pr)},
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

    async def retarget(self) -> RouteOutcome:
        """``pull_request.edited`` with ``changes.base``: the PR now targets another branch.

        Owner decision 3 of 2026-11-16 (``neura.reviews.rebase``): every run of the current head
        points at the new base, so rechecks and replies diff against it, and when the PR was
        reviewed a debounced retarget review job decides with git which files changed against
        that review (none, when only the merged parent came in; the job then ends skipped).
        """
        from neura.reviews import rebase

        if not rebase.enabled():
            return RouteOutcome("retarget_disabled")
        pr = self.payload.get("pull_request")
        if not isinstance(pr, Mapping) or _is_fork(pr, self.repo):
            return RouteOutcome("fork_or_bad_payload")
        number, head = _pr_number(pr.get("number")), _head(pr)
        base = pr.get("base") if isinstance(pr.get("base"), Mapping) else {}
        base_sha, base_ref = base.get("sha"), base.get("ref")
        valid_base = isinstance(base_sha, str) and bool(_SHA.match(base_sha))
        if number is None or head is None or not valid_base:
            return RouteOutcome("bad_payload")
        if not (isinstance(base_ref, str) and 1 <= len(base_ref) <= 255):
            base_ref = None
        if pr.get("state") != "open":
            return RouteOutcome("not_open")
        latest = await self.r.jobs_repo.latest_head(self.repo, number, tenant_id=self.tenant)
        if latest is not None and latest != head:
            # A push already moved the PR on; its own review sees the new base.
            log.info("reviews.retarget_stale_head", repo=self.repo, pr=number, head=head)
            return RouteOutcome("stale_head")
        moved = await self.r.jobs_repo.retarget_runs(
            self.repo, number, head, base_sha, tenant_id=self.tenant
        )
        changes = self.payload.get("changes") or {}
        old = changes.get("base") if isinstance(changes.get("base"), Mapping) else {}
        old_ref = old.get("ref").get("from") if isinstance(old.get("ref"), Mapping) else None
        log.info(
            "reviews.retargeted",
            repo=self.repo,
            pr=number,
            head=head,
            base_ref=base_ref,
            from_ref=old_ref if isinstance(old_ref, str) else None,
            runs_updated=moved,
        )
        out = RouteOutcome("retargeted")
        if pr.get("draft") is True:
            return out
        reviewed = await self.r.jobs_repo.head_reviewed(
            self.repo, number, head, tenant_id=self.tenant
        )
        if not reviewed and not await self.r.jobs_repo.has_live_job(
            self.repo, number, kinds=("review",), tenant_id=self.tenant
        ):
            return out  # nothing reviewed or running at this head; a queued review uses the base
        # A review running now read the old base at claim time: the retarget job runs after it
        # (one live job per PR) and rescopes against what it produced.
        result = await self.r.jobs_repo.enqueue(
            NewReviewJob(
                kind="review",
                repo=self.repo,
                pr_number=number,
                head_sha=head,
                dedupe_key=rebase.retarget_dedupe_key(self.repo, number, head, base_sha),
                not_before=self.r.now() + timedelta(seconds=RETARGET_DEBOUNCE_S),
            ),
            tenant_id=self.tenant,
        )
        if result.created and result.job:
            out.jobs.append(result.job)
        return out

    async def comment_changed(self, comment: Any, *, pr: Any, deleted: bool) -> RouteOutcome:
        """An edited or deleted review comment: update its stored rows, never act on it.

        Deliveries can arrive out of order, so the change carries the comment's
        ``updated_at``; one that arrives before the created event is kept until it lands.
        """
        comment_id = comment.get("id") if isinstance(comment, Mapping) else None
        number = _pr_number(pr.get("number")) if isinstance(pr, Mapping) else None
        if not isinstance(comment_id, int) or number is None:
            return RouteOutcome("bad_payload")
        body = None if deleted else str(comment.get("body") or "")[:MAX_BODY_CHARS]
        user = comment.get("user") if isinstance(comment.get("user"), Mapping) else {}
        login = _login(user)
        pending = NewInboxEvent(
            delivery_id=self.delivery_id,
            kind="comment",
            repo=self.repo,
            pr_number=number,
            github_comment_id=comment_id,
            actor_login=login or "unknown",
            actor_is_bot=is_bot(user) or is_ours(login, body or ""),
            actor_is_pr_author=bool(login) and login == _login(pr.get("user")),
            payload={},
        )
        result = await self.r.jobs_repo.update_inbox_comment(
            self.repo,
            comment_id,
            body,
            updated_at=_github_time(comment.get("updated_at")),
            pending=pending,
            tenant_id=self.tenant,
        )
        if result == "changed":
            return RouteOutcome("comment_deleted" if deleted else "comment_edited")
        return RouteOutcome(
            "comment_change_stale" if result == "stale" else "comment_change_pending"
        )

    async def comment(
        self,
        comment: Any,
        *,
        pr_number: Any,
        pr_author: str,
        review_thread: bool,
        head_sha: str | None = None,
        check_fork: bool = False,
    ) -> RouteOutcome:
        number = _pr_number(pr_number)
        if not isinstance(comment, Mapping) or number is None:
            return RouteOutcome("bad_payload")
        user = comment.get("user") if isinstance(comment.get("user"), Mapping) else {}
        login = _login(user)
        body = str(comment.get("body") or "")[:MAX_BODY_CHARS]
        comment_id = comment.get("id") if isinstance(comment.get("id"), int) else None
        in_reply_to = comment.get("in_reply_to_id")
        in_reply_to = in_reply_to if isinstance(in_reply_to, int) else None
        association = comment.get("author_association")
        base = dict(
            delivery_id=self.delivery_id,
            repo=self.repo,
            pr_number=number,
            head_sha=head_sha,
            github_comment_id=comment_id,
            in_reply_to_id=in_reply_to,
            actor_login=login or "unknown",
            actor_association=association if isinstance(association, str) else None,
            actor_is_bot=is_bot(user) or is_ours(login, body),
            actor_is_pr_author=bool(login) and login == pr_author,
            body=body,
            payload={"comment": _trim_comment(comment), "review_thread": review_thread},
        )
        if is_ours(login, body) or is_bot(user):
            row, _ = await self._insert(
                NewInboxEvent(kind="comment", consumed_by="ignored", **base)
            )
            return RouteOutcome("ignored_bot", inbox=[row] if row else [])

        finding = None
        if review_thread and in_reply_to is not None:
            finding = await self.r.jobs_repo.finding_for_thread(
                self.repo, number, comment_ids=[in_reply_to], tenant_id=self.tenant
            )
            if finding is None and self.r.fetch_comment is not None:
                root = await self.r.fetch_comment(self.repo, in_reply_to)
                fp = _parse_marker_fingerprint(root.get("body") if root else None)
                if fp:
                    finding = await self.r.jobs_repo.finding_for_thread(
                        self.repo, number, fingerprint=fp, tenant_id=self.tenant
                    )
        parser = self.r.parse_command or default_command_parser()
        parsed = parser(body) if parser else None
        command_json = command_to_json(parsed)
        is_command = command_json is not None and command_json["type"] == "command"
        if is_command:
            kind = "command"
        elif finding is not None:
            kind = "thread_reply"
        elif _MENTION.search(body) or (command_json is not None) or _SUMMARY_MARKER.search(body):
            kind = "mention"
        else:
            kind = "comment"
        row, created = await self._insert(
            NewInboxEvent(
                kind=kind,
                finding_id=finding["id"] if finding else None,
                github_thread_id=finding.get("github_thread_id") if finding else None,
                command=command_json,
                **base,
            )
        )
        out = RouteOutcome(kind, inbox=[row] if row else [])
        if not created or row is None:
            out.reason = "duplicate"
            return out
        if kind == "comment":
            return out
        if check_fork and await self._fork_or_unknown(number):
            # issue_comment payloads carry no head repo: never run an agent
            # (with a CLI credential) on a fork's code (LIVE-CONTRACT 1.2).
            out.reason = "fork"
            return out
        trusted = (base["actor_association"] or "").upper() in TRUSTED_ASSOCIATIONS
        if is_command and trusted:
            verb = command_json.get("verb")
            if verb == "rest":
                cancelled = await self.r.jobs_repo.cancel_pr_jobs(
                    self.repo, number, "rest", kinds=["review"], tenant_id=self.tenant
                )
                out.cancelled = len(cancelled)
            elif verb == "review":
                command = await self._command_review(number, command_json.get("mode"), out)
                await self._note_command(row, command)
                head_sha = command.head or head_sha
        elif is_command and command_json.get("verb") == "review":
            await self._note_command(row, CommandReview("not_allowed"))
        await self._reply_job(row, head_sha, out)
        return out

    async def _note_command(self, row: dict[str, Any], command: CommandReview) -> None:
        """Record what a ``review`` command did, so the static reply says it truthfully."""
        note: dict[str, Any] = {"review_command": command.outcome}
        if command.mode is not None:
            note["review_mode"] = command.mode
        await self.r.jobs_repo.annotate_inbox(row["id"], note, tenant_id=self.tenant)
        row["payload"] = {**(row.get("payload") or {}), **note}

    async def _command_review(
        self, number: int, mode: str | None, out: RouteOutcome
    ) -> CommandReview:
        """``@platform review [full|incremental]``: review the current head again now, whatever
        its earlier runs did (a failed run must not block a retry).

        Never a second job on a run another live job is working on (that job's outcome would
        decide this one's, and two workers would review one head): the command then answers
        ``already_queued``. A queued row nobody works on is taken over. The per-PR and per-repo
        caps are checked with the job's own count (:func:`review_cap_hit`).
        """
        from neura.reviews.dispatch import review_dedupe_key
        from neura.reviews.intake import github_timestamp

        head = await self._latest_head(number)
        pr = await self.r.fetch_pr(self.repo, number) if self.r.fetch_pr else None
        head_from_pr = isinstance(pr, Mapping) and bool(_head(pr))
        if head_from_pr:
            head = _head(pr)
        if head is None:
            return CommandReview("no_head")
        asked = mode if mode in ("full", "incremental") else None
        mode = asked or "full"
        dedupe_key = review_dedupe_key(self.repo, number, head, command=True)
        live = await self.r.jobs_repo.live_job_for_key(dedupe_key, tenant_id=self.tenant)
        if live is not None:
            # An earlier command (here or via the review MCP) is live on this head: join it, and
            # let a full ask upgrade its run as the paths below do.
            run = (
                await self.r.jobs_repo.get_run(live["run_id"], tenant_id=self.tenant)
                if live.get("run_id")
                else None
            )
            if asked == "full" and run is not None and run.get("mode") != "full":
                return await self._upgrade_to_full(run, head)
            return CommandReview("already_queued", head)
        cap = await review_cap_hit(
            self.r.jobs_repo, self.repo, number, self.r.now(), tenant_id=self.tenant
        )
        if cap is not None:
            log.info("reviews.command_review_budget", repo=self.repo, pr_number=number, cap=cap)
            return CommandReview(f"budget_{cap}", head)
        base_sha = None
        if isinstance(pr, Mapping) and isinstance(pr.get("base"), Mapping):
            base_sha = pr["base"].get("sha")
        base_ok = isinstance(base_sha, str) and bool(_SHA.match(base_sha))
        if self.r.review_repo is not None and not base_ok:
            # Without the PR's base there is no run row to carry the mode and base: say so
            # rather than queue a job that would review something else than was asked.
            return CommandReview("pr_unreadable", head)
        run_id = None
        if self.r.review_repo is not None:
            result = await self.r.review_repo.enqueue_queued_run(
                QueuedReviewRun(
                    repo=self.repo,
                    pr_number=number,
                    head_sha=head,
                    base_sha=base_sha,
                    trigger="comment_command",
                    mode=mode,
                    github_delivery_id=self.delivery_id,
                    # GitHub's updated_at orders the head only when the head came from that
                    # same PR payload, not from Neura's own rows.
                    github_pr_updated_at=github_timestamp(pr.get("updated_at"))
                    if head_from_pr and isinstance(pr, Mapping)
                    else None,
                ),
                rerun=True,
                tenant_id=self.tenant,
            )
            run = result.run
            if not result.created:
                if result.reason == "stale_head":
                    return CommandReview("stale_head", head)
                if run is None:
                    return CommandReview("already_queued", head)
                if await self.r.jobs_repo.has_live_run_job(run["id"], tenant_id=self.tenant):
                    # Another job works on this row and the worker runs the row's mode: a full
                    # ask upgrades a row no worker has started yet, and is reported, not
                    # silently dropped, once one has.
                    if asked == "full" and run.get("mode") != "full":
                        return await self._upgrade_to_full(run, head)
                    return CommandReview("already_queued", head)
                # An orphaned queued row (its job gone): run it. An explicit mode wins over the
                # row's; with none given the row keeps its own.
                if (
                    asked is not None
                    and run.get("mode") != asked
                    and not await self.r.jobs_repo.set_run_mode(
                        run["id"], asked, tenant_id=self.tenant
                    )
                ):
                    return CommandReview("already_queued", head)  # the row moved on meanwhile
                mode = asked or run.get("mode") or mode
            run_id = run["id"] if run else None
        job = await self.r.jobs_repo.enqueue(
            NewReviewJob(
                kind="review",
                repo=self.repo,
                pr_number=number,
                head_sha=head,
                run_id=run_id,
                dedupe_key=dedupe_key,
            ),
            tenant_id=self.tenant,
        )
        if job.created and job.job:
            out.jobs.append(job.job)
            return CommandReview("queued", head, mode)
        return CommandReview("already_queued", head)

    async def _upgrade_to_full(self, run: Mapping[str, Any], head: str) -> CommandReview:
        """A full ask joining another job's incremental run: upgrade it while it is queued (the
        worker reads the mode as it starts the run), else say the incremental one is running."""
        if await self.r.jobs_repo.set_run_mode(
            run["id"], "full", only_queued=True, tenant_id=self.tenant
        ):
            return CommandReview("upgraded_full", head, "full")
        return CommandReview("incremental_in_progress", head, "incremental")

    async def review_submitted(self) -> RouteOutcome:
        review = self.payload.get("review")
        pr = self.payload.get("pull_request")
        if not isinstance(review, Mapping) or not isinstance(pr, Mapping):
            return RouteOutcome("bad_payload")
        user = review.get("user") if isinstance(review.get("user"), Mapping) else {}
        body = str(review.get("body") or "")[:MAX_BODY_CHARS]
        if is_ours(_login(user), body) or is_bot(user) or not _MENTION.search(body):
            return RouteOutcome("review_ignored")
        number = _pr_number(pr.get("number"))
        if number is None or _is_fork(pr, self.repo):
            return RouteOutcome("bad_payload")
        association = review.get("author_association")
        row, created = await self._insert(
            NewInboxEvent(
                delivery_id=self.delivery_id,
                kind="review_submitted",
                repo=self.repo,
                pr_number=number,
                head_sha=_head(pr),
                actor_login=_login(user) or "unknown",
                actor_association=association if isinstance(association, str) else None,
                actor_is_bot=False,
                actor_is_pr_author=_login(user) == _login(pr.get("user")),
                body=body,
                payload={"review_id": review.get("id"), "state": review.get("state")},
            )
        )
        out = RouteOutcome("review_submitted", inbox=[row] if row else [])
        if created and row is not None:
            await self._reply_job(row, _head(pr), out)
        else:
            out.reason = "duplicate"
        return out

    async def thread_state(self, action: str) -> RouteOutcome:
        thread = self.payload.get("thread")
        pr = self.payload.get("pull_request")
        if not isinstance(thread, Mapping) or not isinstance(pr, Mapping):
            return RouteOutcome("bad_payload")
        number = _pr_number(pr.get("number"))
        if number is None:
            return RouteOutcome("bad_payload")
        comments = thread.get("comments") if isinstance(thread.get("comments"), list) else []
        ids = [c.get("id") for c in comments if isinstance(c, Mapping)]
        node_id = thread.get("node_id") if isinstance(thread.get("node_id"), str) else None
        finding = await self.r.jobs_repo.finding_for_thread(
            self.repo,
            number,
            comment_ids=[i for i in ids if isinstance(i, int)],
            thread_id=node_id,
            tenant_id=self.tenant,
        )
        sender = self.payload.get("sender")
        row, created = await self._insert(
            NewInboxEvent(
                delivery_id=self.delivery_id,
                kind=f"thread_{action}",
                repo=self.repo,
                pr_number=number,
                head_sha=_head(pr),
                finding_id=finding["id"] if finding else None,
                github_thread_id=node_id,
                actor_login=_login(sender) or "unknown",
                actor_is_bot=is_bot(sender if isinstance(sender, Mapping) else None),
                actor_is_pr_author=_login(sender) == _login(pr.get("user")),
                payload={"thread_node_id": node_id, "comment_ids": ids[:50]},
            )
        )
        return RouteOutcome(
            f"thread_{action}" if created else "duplicate", inbox=[row] if row else []
        )


ROUTED_EVENTS = frozenset(
    {
        "pull_request",
        "issue_comment",
        "pull_request_review_comment",
        "pull_request_review",
        "pull_request_review_thread",
    }
)
