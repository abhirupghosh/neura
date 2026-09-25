"""GitHub repo sync service — backfill PRs + comments into the local cache.

Mirrors :mod:`neura.linear.sync` in shape and intent. One ``sync_project``
call walks the entire PR history for a project's linked repo, upserts
each PR into ``github_prs``, then fans out three comment fetches
(issue comments, review comments, reviews) into ``github_pr_comments``
and recounts the denormalized totals.

The sync is expected to run as a FastAPI background task because large
repos can take minutes to backfill — the HTTP caller returns
``{"status": "queued"}`` immediately and the actual work happens here.

After the three REST fetches a fourth, *optional* pass asks GraphQL for
``reviewThreads`` and patches thread-resolution state onto the rows REST
just wrote (see :meth:`GitHubRepoSync._sync_review_threads`). GraphQL
needs a token scope REST does not, so that pass is strictly best-effort:
when it fails the REST rows still land and the resolution columns stay
NULL until a later run fills them in.

Mind the GraphQL budget. That fourth call is priced on requested node
count. It asks for each thread's *root* comment only (~3 of the 5,000
points/hour; the old full nested list cost ~52, which capped a backfill at
~95 PRs/hour and left prod REST-only) and copies thread state onto replies
through REST ``in_reply_to_id``. A rate limit
there propagates (it is not a "this PR has no threads" answer); a missing
scope or a truncating pagination cap does not, and is reported via
``ThreadSyncOutcome.complete`` / ``SyncStats.threads_incomplete``.

Error handling: a single bad PR (e.g. a deleted user causing a 404 on
its review comments) must not abort the rest of the sync. Per-PR errors
are caught, logged with the PR number, recorded on the returned
:class:`SyncStats`, and the loop continues.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

import structlog

from neura.github.client import GitHubAPIError
from neura.github.reviewer_kind import classify_author
from neura.projects.integrations import list_github_integrations

if TYPE_CHECKING:
    from neura.db.repositories.github_pr_comment_repo import GitHubPRCommentRepository
    from neura.db.repositories.github_pr_commit_repo import GitHubPRCommitRepository
    from neura.db.repositories.github_pr_repo import GitHubPRRepository
    from neura.db.repositories.project_integration_repo import (
        ProjectIntegrationRepository,
    )
    from neura.github.client import GitHubClient
    from neura.github.pr_details import PRDetailsSync

logger = structlog.get_logger(__name__)

# Substrings that identify a genuine throttle in a GitHub error body.
# "rate limit" covers the primary ("API rate limit exceeded"), the
# secondary ("You have exceeded a secondary rate limit") and the GraphQL
# envelope alike; "abuse detection" is the older secondary-limit phrasing
# GitHub still emits.
_RATE_LIMIT_MARKERS: tuple[str, ...] = ("rate limit", "abuse detection")

# Nested comments requested per review thread by the sync's GraphQL pass.
# One (the root) keeps the query at ~3 points instead of ~52; replies inherit
# the thread state via REST ``in_reply_to_id`` (see ``update_thread_replies``).
_THREAD_ROOT_COMMENTS = 1


def is_rate_limit_error(exc: BaseException) -> bool:
    """Whether ``exc`` means "GitHub is throttling us", not "this call is bad".

    A bare ``status_code == 403`` is **not** enough, and reading it that
    way is backwards: by the time a 403 escapes
    :meth:`GitHubClient._request` it is a 403 whose body did *not* mention
    a rate limit, because the ones that do are slept on and retried
    in-client. The 403s that actually reach a caller are permission errors
    ("Resource not accessible by integration"), SAML enforcement and
    friends — per-call failures that must not abort a whole run.

    What does count:

    * a :class:`GitHubAPIError` whose message carries GitHub's rate-limit
      or abuse-detection wording — including the
      ``GitHubAPIError(403, "GraphQL rate limit: …")`` that ``_graphql``
      synthesises from an HTTP-200 ``RATE_LIMITED`` response, which never
      passes through the ``_request`` retry loop;
    * HTTP 429;
    * the bare ``TypeError`` ``_request`` raises once its rate-limit
      retries are exhausted (``raise last_exc`` with ``last_exc`` still
      ``None``). That is *exactly* the primary-rate-limit path. The root
      cause belongs in ``client.py``; matching the message keeps callers
      honest until it lands and is harmless afterwards.
    """
    if isinstance(exc, GitHubAPIError):
        if exc.status_code == 429:
            return True
        message = str(exc).lower()
        return any(marker in message for marker in _RATE_LIMIT_MARKERS)
    return isinstance(exc, TypeError) and "derive from BaseException" in str(exc)


@dataclass(frozen=True)
class ThreadSyncOutcome:
    """What the best-effort GraphQL thread pass actually achieved.

    ``patched`` counts review threads whose resolution state was written
    onto already-synced comment rows. ``complete`` is ``False`` whenever
    some thread state is missing for a reason the counter cannot show: the
    pass was unavailable (missing scope, malformed GraphQL response) or it
    was truncated by a pagination cap. A caller that stamps a resume
    marker needs that distinction — "0 threads" and "we never asked" look
    identical in the totals, which is how a rate-limited run used to stamp
    hundreds of PRs as done with every resolution column still NULL.
    """

    patched: int = 0
    complete: bool = True


@dataclass
class SyncStats:
    """Result counters for a single sync run.

    ``errors`` is a list (not a count) so the caller can surface per-PR
    failure context in logs and API responses without a second query.

    ``threads`` counts GraphQL review threads whose state was patched
    onto already-written comment rows. ``threads_incomplete`` counts PRs
    whose thread pass was unavailable or truncated — the counter that
    separates "this PR genuinely has no review threads" from "we did not
    manage to ask", which ``threads`` alone cannot express.
    """

    prs: int = 0
    comments: int = 0
    threads: int = 0
    threads_incomplete: int = 0
    # PRs whose detail + commits pass ran (only when a commit repo is wired).
    details: int = 0
    errors: list[str] = field(default_factory=list)


class GitHubRepoSync:
    """Backfill PRs + comments for a project's linked GitHub repo."""

    def __init__(
        self,
        *,
        client: GitHubClient,
        pr_repo: GitHubPRRepository,
        comment_repo: GitHubPRCommentRepository,
        project_integration_repo: ProjectIntegrationRepository,
        commit_repo: GitHubPRCommitRepository | None = None,
    ) -> None:
        self._client = client
        self._pr_repo = pr_repo
        self._comment_repo = comment_repo
        self._project_integration_repo = project_integration_repo
        # Optional: with a commit repo wired, sync_repo also runs the
        # per-PR detail pass (size, SHAs, commits) for rows whose
        # ``details_synced_at`` is older than the PR's last remote update.
        self._details: PRDetailsSync | None = None
        if commit_repo is not None:
            from neura.github.pr_details import PRDetailsSync

            self._details = PRDetailsSync(client=client, pr_repo=pr_repo, commit_repo=commit_repo)

    async def sync_project(self, project_id: str) -> SyncStats:
        """Walk every PR across ALL of the project's linked repos and cache it.

        Multi-binding (ADR 0026): a project may link N GitHub repos. This
        fans out over every binding, summing the per-repo :class:`SyncStats`.
        No-op (empty stats) when the project has no GitHub integration. The
        shared ``self._client`` is reused for every repo — callers that need
        per-owner GitHub App installations should resolve a client per repo
        and call :meth:`sync_repo` directly (see the project-create backfill).
        """
        cfgs = await list_github_integrations(self._project_integration_repo, project_id)
        if not cfgs:
            logger.info("github.sync_skipped_no_integration", project_id=project_id)
            return SyncStats()

        total = SyncStats()
        for cfg in cfgs:
            repo_stats = await self.sync_repo(project_id, cfg.repo_full_name)
            total.prs += repo_stats.prs
            total.comments += repo_stats.comments
            total.threads += repo_stats.threads
            total.threads_incomplete += repo_stats.threads_incomplete
            total.details += repo_stats.details
            total.errors.extend(repo_stats.errors)
        return total

    async def sync_repo(self, project_id: str, repo_full_name: str) -> SyncStats:
        """Walk every PR in a single repo and cache it under ``project_id``.

        The per-repo unit of work. ``sync_project`` calls this once per linked
        repo; the project-create backfill calls it directly so it can resolve
        a fresh GitHub App client per repo owner.
        """
        try:
            owner, repo = repo_full_name.split("/", 1)
        except ValueError:
            logger.warning(
                "github.sync_invalid_repo_full_name",
                project_id=project_id,
                repo_full_name=repo_full_name,
            )
            return SyncStats(errors=[f"invalid repo_full_name: {repo_full_name!r}"])

        logger.info(
            "github.sync_start",
            project_id=project_id,
            repo=repo_full_name,
        )
        stats = SyncStats()

        try:
            async for page in self._client.list_all_prs(owner, repo, state="all"):
                for pr in page:
                    pr_number = pr.get("number")
                    if pr_number is None:
                        continue
                    try:
                        pr_row = await self._pr_repo.upsert(
                            project_id=project_id,
                            repo_full_name=repo_full_name,
                            pr_number=pr_number,
                            **_map_pr_fields(pr),
                        )
                        pr_id = pr_row.get("id")
                        if not pr_id:
                            # Tests with no real DB may return a partial
                            # dict without the server-assigned UUID; skip
                            # comments + recount in that case.
                            stats.prs += 1
                            continue
                        comments_added, thread_outcome = await self._sync_comments(
                            pr_id=pr_id,
                            owner=owner,
                            repo=repo,
                            pr_number=pr_number,
                        )
                        await self._pr_repo.recount(pr_id)
                        if self._details is not None and _details_stale(pr_row):
                            await self._details.sync_pr(owner=owner, repo=repo, pr_number=pr_number)
                            stats.details += 1
                        stats.prs += 1
                        stats.comments += comments_added
                        stats.threads += thread_outcome.patched
                        if not thread_outcome.complete:
                            stats.threads_incomplete += 1
                    except Exception as exc:  # noqa: BLE001 — per-PR resilience
                        msg = f"PR #{pr_number}: {type(exc).__name__}: {exc}"
                        logger.warning(
                            "github.sync_pr_failed",
                            project_id=project_id,
                            repo=repo_full_name,
                            pr_number=pr_number,
                            error=msg,
                            exc_info=True,
                        )
                        stats.errors.append(msg)
        except Exception as exc:  # noqa: BLE001 — outer resilience
            msg = f"sync aborted: {type(exc).__name__}: {exc}"
            logger.warning(
                "github.sync_aborted",
                project_id=project_id,
                repo=repo_full_name,
                error=msg,
                exc_info=True,
            )
            stats.errors.append(msg)

        logger.info(
            "github.sync_complete",
            project_id=project_id,
            repo=repo_full_name,
            prs=stats.prs,
            comments=stats.comments,
            threads=stats.threads,
            threads_incomplete=stats.threads_incomplete,
            errors=len(stats.errors),
        )
        return stats

    async def sync_pr_comments(
        self,
        *,
        pr_id: str,
        owner: str,
        repo: str,
        pr_number: int,
    ) -> tuple[int, ThreadSyncOutcome]:
        """Public entry point for syncing one PR's comments in isolation.

        ``sync_repo`` walks PRs itself; the standalone comment backfill
        (``scripts/backfill_github_pr_comments.py``) already knows which
        ``github_prs`` rows it wants and only needs this half. Same
        contract as :meth:`_sync_comments`, including the propagated
        exceptions — the backfill does its own per-PR error accounting.
        """
        return await self._sync_comments(
            pr_id=pr_id,
            owner=owner,
            repo=repo,
            pr_number=pr_number,
        )

    async def sync_pr_review_threads(
        self,
        *,
        pr_id: str,
        owner: str,
        repo: str,
        pr_number: int,
    ) -> ThreadSyncOutcome:
        """Run only the GraphQL thread-resolution pass for one PR.

        For callers (``scripts/backfill_github_pr_details.py``) whose REST
        comment rows already exist. Same contract as
        :meth:`_sync_review_threads`: a rate limit propagates; other GraphQL
        failures come back as ``complete=False``.
        """
        return await self._sync_review_threads(
            pr_id=pr_id, owner=owner, repo=repo, pr_number=pr_number
        )

    async def _sync_comments(
        self,
        *,
        pr_id: str,
        owner: str,
        repo: str,
        pr_number: int,
    ) -> tuple[int, ThreadSyncOutcome]:
        """Fetch all three comment surfaces for a PR and upsert each.

        Returns ``(comments_persisted, thread_outcome)`` — the total
        across the three REST kinds, plus what the GraphQL thread pass
        managed afterwards. The PR row must already exist (caller upserts
        before invoking this) so the recount in ``sync_project`` sees a
        row to update.
        """
        total = 0

        # Issue comments — PR-level conversation thread.
        issue_result = await self._client.get_pr_issue_comments(owner, repo, pr_number)
        for c in issue_result.items:
            await self._comment_repo.upsert(
                github_comment_id=c.get("id", 0),
                kind="issue_comment",
                pr_id=pr_id,
                **_map_issue_comment_fields(c),
            )
            total += 1

        # Inline review comments — file/line-anchored.
        review_comment_result = await self._client.get_pr_review_comments(owner, repo, pr_number)
        for c in review_comment_result.items:
            await self._comment_repo.upsert(
                github_comment_id=c.get("id", 0),
                kind="review_comment",
                pr_id=pr_id,
                **_map_review_comment_fields(c),
            )
            total += 1

        # Reviews — APPROVED / CHANGES_REQUESTED / COMMENTED / DISMISSED.
        reviews = await self._client.list_pr_reviews(owner, repo, pr_number)
        for r in reviews:
            await self._comment_repo.upsert(
                github_comment_id=r.get("id", 0),
                kind="review",
                pr_id=pr_id,
                **_map_review_fields(r),
            )
            total += 1

        # GraphQL overlay — runs LAST so every row it patches exists.
        threads = await self._sync_review_threads(
            pr_id=pr_id,
            owner=owner,
            repo=repo,
            pr_number=pr_number,
        )

        return total, threads

    async def _sync_review_threads(
        self,
        *,
        pr_id: str,
        owner: str,
        repo: str,
        pr_number: int,
    ) -> ThreadSyncOutcome:
        """Patch GraphQL thread-resolution state onto already-synced rows.

        ``thread_id`` / ``is_resolved`` / ``is_outdated`` / ``resolved_by``
        and the per-comment ``is_minimized`` / ``minimized_reason`` exist
        only in the GraphQL ``ReviewThread`` type, so REST can never fill
        them. The join is ``comments.nodes[].databaseId`` → our
        ``github_comment_id`` natural key.

        **Best-effort, but not silent.** GraphQL needs a token scope REST
        does not, so a missing scope, a malformed response
        (``GitHubAPIError(502)``) or a pagination cap all leave resolution
        columns NULL without failing the PR — those return
        ``complete=False`` so a caller stamping a resume marker can tell
        the gap from a genuinely thread-less PR.

        A **rate limit is different and propagates**. GraphQL is priced by
        requested node count, so a per-PR loop can still exhaust the GraphQL
        budget (and the PR review page shares it). Swallowing that turned "we are
        throttled" into "this PR has no threads" for every remaining PR,
        each of them still stamped as synced. Raising lets ``sync_repo``
        record it as a per-PR error and lets the backfill count it toward
        its consecutive-rate-limit stop.
        """
        repo_full_name = f"{owner}/{repo}"
        try:
            result = await self._client.get_review_threads(
                owner, repo, pr_number, comments_per_thread=_THREAD_ROOT_COMMENTS
            )
        except Exception as exc:  # noqa: BLE001 — per-PR resilience, same as sync_repo
            if is_rate_limit_error(exc):
                logger.warning(
                    "github.sync_review_threads_rate_limited",
                    pr_id=pr_id,
                    repo=repo_full_name,
                    pr_number=pr_number,
                    error=str(exc),
                )
                raise
            logger.info(
                "github.sync_review_threads_unavailable",
                pr_id=pr_id,
                repo=repo_full_name,
                pr_number=pr_number,
                status_code=getattr(exc, "status_code", None),
                error=str(exc),
            )
            return ThreadSyncOutcome(patched=0, complete=False)

        truncated = bool(result.has_more)
        patched = 0
        for node in result.threads:
            thread_id = node.get("id")
            resolved_by = (node.get("resolvedBy") or {}).get("login")
            comments_node = node.get("comments") or {}
            nodes = comments_node.get("nodes") if isinstance(comments_node, dict) else None
            # Only the thread root is requested (``_THREAD_ROOT_COMMENTS``);
            # replies get the thread-level state through REST
            # ``in_reply_to_id`` below, so a nested ``hasNextPage`` is
            # expected and is not a gap in resolution state.
            root_id: int | None = None
            for comment in nodes or []:
                if not isinstance(comment, dict):
                    continue
                database_id = comment.get("databaseId")
                if database_id is None:
                    # A comment the viewer cannot see (deleted, or hidden
                    # by a blocked author) has no REST id to join on.
                    continue
                reply_to = comment.get("replyTo") or {}
                if root_id is None and not reply_to.get("databaseId"):
                    root_id = database_id
                await self._comment_repo.update_thread_state(
                    github_comment_id=database_id,
                    kind="review_comment",
                    thread_id=thread_id,
                    is_resolved=bool(node.get("isResolved")),
                    is_outdated=bool(node.get("isOutdated")),
                    resolved_by=resolved_by,
                    is_minimized=bool(comment.get("isMinimized")),
                    minimized_reason=comment.get("minimizedReason"),
                    in_reply_to_id=reply_to.get("databaseId"),
                )
            # ``hasNextPage`` on the root-only connection is exactly "this
            # thread has replies we did not fetch". A thread GitHub says is
            # complete has none left to patch -- skip the UPDATE. Missing
            # pageInfo (unknown) keeps the patch.
            page_info = comments_node.get("pageInfo") if isinstance(comments_node, dict) else None
            has_unfetched_replies = not (
                isinstance(page_info, dict) and page_info.get("hasNextPage") is False
            )
            if root_id is not None and has_unfetched_replies:
                await self._comment_repo.update_thread_replies(
                    root_comment_id=root_id,
                    thread_id=thread_id,
                    is_resolved=bool(node.get("isResolved")),
                    is_outdated=bool(node.get("isOutdated")),
                    resolved_by=resolved_by,
                )
            patched += 1

        # PR-level conversation comments carry minimized state but no
        # thread — GitHub does not thread the conversation tab.
        for comment in result.issue_comments:
            database_id = comment.get("databaseId")
            if database_id is None:
                continue
            await self._comment_repo.update_thread_state(
                github_comment_id=database_id,
                kind="issue_comment",
                is_minimized=bool(comment.get("isMinimized")),
                minimized_reason=comment.get("minimizedReason"),
            )

        if truncated:
            logger.warning(
                "github.sync_review_threads_truncated",
                pr_id=pr_id,
                repo=repo_full_name,
                pr_number=pr_number,
                threads=patched,
                threads_has_more=result.has_more,
            )
        return ThreadSyncOutcome(patched=patched, complete=not truncated)


def _details_stale(row: dict[str, Any]) -> bool:
    from neura.github.pr_details import details_stale

    return details_stale(row)


def _derive_state(pr: dict[str, Any]) -> str:
    """Translate GitHub's ``state``/``merged_at`` pair into our enum.

    GitHub's PR state is only ``open`` or ``closed``. ``merged`` is a
    derived state: a closed PR with a non-null ``merged_at`` was merged
    rather than closed-without-merge.
    """
    if pr.get("merged_at"):
        return "merged"
    if pr.get("state") == "closed":
        return "closed"
    return "open"


def _user_login(user: dict[str, Any] | None) -> str:
    return (user or {}).get("login", "") if isinstance(user, dict) else ""


def _user_avatar(user: dict[str, Any] | None) -> str:
    return (user or {}).get("avatar_url", "") if isinstance(user, dict) else ""


def _map_pr_fields(pr: dict[str, Any]) -> dict[str, Any]:
    """Project a raw PR payload into the column set of ``github_prs``.

    Skips the natural-key columns (``project_id``, ``repo_full_name``,
    ``pr_number``) — the caller passes those positionally to
    :meth:`GitHubPRRepository.upsert`.
    """
    head = pr.get("head") or {}
    base = pr.get("base") or {}
    user = pr.get("user") or {}
    labels = pr.get("labels") or []
    labels_json = json.dumps(
        [
            {"name": lb.get("name", ""), "color": lb.get("color", "")}
            for lb in labels
            if isinstance(lb, dict)
        ]
    )
    fields: dict[str, Any] = {
        "title": pr.get("title") or "",
        "body": pr.get("body") or "",
        "state": _derive_state(pr),
        "draft": bool(pr.get("draft", False)),
        "author_login": _user_login(user),
        "author_avatar_url": _user_avatar(user),
        "base_branch": (base.get("ref") or "") if isinstance(base, dict) else "",
        "head_branch": (head.get("ref") or "") if isinstance(head, dict) else "",
        "labels_json": labels_json,
        "url": pr.get("html_url") or pr.get("url") or "",
        "created_at_remote": _parse_ts(pr.get("created_at")),
        "updated_at_remote": _parse_ts(pr.get("updated_at")),
        "merged_at_remote": _parse_ts(pr.get("merged_at")),
        "closed_at_remote": _parse_ts(pr.get("closed_at")),
    }
    # Size only exists on the single-PR detail shape (GET /pulls/{n} and the
    # ``pull_request`` webhook). The list endpoint and the review/comment
    # webhooks' embedded PR omit it — writing 0 for those would clobber a
    # real size already cached, so absent keys are left out of the upsert
    # (new rows fall back to the column default of 0).
    for key in ("additions", "deletions", "changed_files"):
        if key in pr:
            fields[key] = int(pr.get(key) or 0)
    head_sha = head.get("sha") if isinstance(head, dict) else None
    if isinstance(head_sha, str) and head_sha:
        fields["head_sha"] = head_sha
    # On an open PR ``merge_commit_sha`` is GitHub's throwaway *test* merge
    # commit, which never lands on any branch; only a merged PR's value is
    # the commit SZZ can blame back to.
    merge_sha = pr.get("merge_commit_sha")
    if pr.get("merged_at") and isinstance(merge_sha, str) and merge_sha:
        fields["merge_commit_sha"] = merge_sha
    return fields


def _parse_ts(value: Any) -> datetime | None:
    """Parse a GitHub ISO-8601 timestamp string into an aware datetime.

    The ``github_prs`` ``*_remote`` columns are ``timestamptz``; asyncpg
    binds them via a prepared statement and rejects raw strings with
    ``DataError``. GitHub emits ``...Z``-suffixed UTC timestamps, which
    ``datetime.fromisoformat`` only accepts once normalized to ``+00:00``.
    Returns ``None`` for null/blank/malformed input so the column nulls out.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _coerce_int(value: Any) -> int | None:
    """Return ``value`` when it is a real int, else ``None``.

    GitHub nulls ``line`` / ``start_line`` on outdated inline comments and
    ``in_reply_to_id`` on thread roots. ``bool`` is an ``int`` subclass and
    is never a valid id, so it is rejected explicitly.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _map_reactions(c: dict[str, Any]) -> dict[str, Any] | None:
    """Project the ``reactions`` sub-object into a JSONB-ready dict.

    Kept as a plain ``dict`` — the repository's ``_encode`` helper does
    the ``json.dumps`` on the way into asyncpg. ``url`` is dropped: it is
    a derivable API link rather than a count, and it bloats every row.
    """
    reactions = c.get("reactions")
    if not isinstance(reactions, dict):
        return None
    trimmed = {k: v for k, v in reactions.items() if k != "url"}
    return trimmed or None


def _map_edited_at(c: dict[str, Any]) -> datetime | None:
    """Best-effort edit timestamp for a comment.

    REST carries no explicit "edited" flag on comments — the only signal
    is ``updated_at`` diverging from ``created_at``. When the two match
    (or either is missing) we leave the column NULL rather than claim
    every comment was edited at creation time.
    """
    created = c.get("created_at")
    updated = c.get("updated_at")
    if not created or not updated or created == updated:
        return None
    return _parse_ts(updated)


def _map_author_fields(user: dict[str, Any]) -> dict[str, Any]:
    """Authorship columns shared by all three comment surfaces.

    ``reviewer_kind`` is stamped at ingest (see
    :mod:`neura.github.reviewer_kind`) so the mined corpus can separate
    human review feedback from AI reviewers and CI chatter without a
    query-time login LIKE-list.
    """
    login = _user_login(user)
    raw_type = user.get("type") if isinstance(user, dict) else None
    user_type = raw_type if isinstance(raw_type, str) else None
    reviewer_kind, is_bot = classify_author(login, user_type)
    return {
        "author_login": login,
        "author_avatar_url": _user_avatar(user),
        "author_type": user_type,
        "is_bot": is_bot,
        "reviewer_kind": reviewer_kind,
    }


def _map_issue_comment_fields(c: dict[str, Any]) -> dict[str, Any]:
    """Project a raw issue-comment payload into ``github_pr_comments`` columns."""
    user = c.get("user") or {}
    return {
        **_map_author_fields(user),
        "body": c.get("body") or "",
        "url": c.get("html_url") or "",
        # timestamptz columns — asyncpg rejects the raw GitHub ISO strings.
        "created_at_remote": _parse_ts(c.get("created_at")),
        "updated_at_remote": _parse_ts(c.get("updated_at")),
        "edited_at": _map_edited_at(c),
        "reactions_json": _map_reactions(c),
    }


def _map_review_comment_fields(c: dict[str, Any]) -> dict[str, Any]:
    """Project a raw inline-review-comment payload into ``github_pr_comments``.

    Inline comments are the corpus rows that carry a diff anchor: the
    ``line`` / ``side`` / ``commit_id`` family lets a mined comment be
    joined back to the hunk it criticised, and
    ``pull_request_review_id`` / ``in_reply_to_id`` reconstruct the
    thread it belongs to.
    """
    user = c.get("user") or {}
    return {
        **_map_author_fields(user),
        "body": c.get("body") or "",
        "path": c.get("path") or "",
        "diff_hunk": c.get("diff_hunk") or "",
        "url": c.get("html_url") or "",
        "line": _coerce_int(c.get("line")),
        "original_line": _coerce_int(c.get("original_line")),
        "start_line": _coerce_int(c.get("start_line")),
        "original_start_line": _coerce_int(c.get("original_start_line")),
        "side": c.get("side") or None,
        "start_side": c.get("start_side") or None,
        "commit_id": c.get("commit_id") or None,
        "original_commit_id": c.get("original_commit_id") or None,
        "pull_request_review_id": _coerce_int(c.get("pull_request_review_id")),
        "in_reply_to_id": _coerce_int(c.get("in_reply_to_id")),
        "created_at_remote": _parse_ts(c.get("created_at")),
        "updated_at_remote": _parse_ts(c.get("updated_at")),
        "edited_at": _map_edited_at(c),
        "reactions_json": _map_reactions(c),
    }


def _map_review_fields(r: dict[str, Any]) -> dict[str, Any]:
    """Project a raw review payload into ``github_pr_comments``.

    Reviews use ``submitted_at`` instead of ``created_at`` / ``updated_at``
    and their ``state`` is upper-cased (``APPROVED``,
    ``CHANGES_REQUESTED``, …) — we lowercase to match the cached enum.

    ``pull_request_review_id`` is set to the review's *own* id so a review
    row self-identifies the thread group its inline comments point at.
    """
    user = r.get("user") or {}
    submitted_at = _parse_ts(r.get("submitted_at"))
    state = (r.get("state") or "").lower() or None
    # GitHub uses CHANGES_REQUESTED; the cache schema uses
    # changes_requested. Same shape after .lower().
    return {
        **_map_author_fields(user),
        "body": r.get("body") or "",
        "state": state,
        "url": r.get("html_url") or "",
        "commit_id": r.get("commit_id") or None,
        "pull_request_review_id": _coerce_int(r.get("id")),
        "created_at_remote": submitted_at,
        "updated_at_remote": submitted_at,
        # Reviews have no edit timestamp in REST; a re-submitted review is
        # a new row with a new id.
        "edited_at": None,
    }
