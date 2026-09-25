"""Backfill PR size, SHAs, commit lists and review-thread resolution.

Project 033 (prompt quality and rework), step 1b. Drives off the local
``github_prs`` cache — run ``scripts/backfill_github_prs.py`` (PR rows) and
``scripts/backfill_github_pr_comments.py`` (comment rows) first — and fills
what the list-based sync never had:

1. **Details** — ``GET /pulls/{n}``: real ``additions`` / ``deletions`` /
   ``changed_files`` (the list endpoint omits them, so list-synced rows hold
   0), ``head_sha``, ``merge_commit_sha`` (merged PRs only) and GitHub's
   ``commits`` total.
2. **Commits** — ``GET /pulls/{n}/commits`` into ``github_pr_commits``.
   GitHub stops that endpoint at 250 commits; such PRs get
   ``commits_truncated = true``.
3. **Thread resolution** — one GraphQL ``reviewThreads`` call (~3 points,
   thread roots only) patching ``is_resolved`` / ``resolved_by`` /
   ``is_outdated`` / ``thread_id`` onto the REST comment rows, replies
   included via ``in_reply_to_id``. Only for PRs whose comments are synced
   and that have at least one inline review comment — a PR without one has
   no threads, so asking would waste budget.

Dedupe: ``github_prs`` holds one row per ``(project_id, repo, pr_number)``.
This script works per GitHub PR — each is fetched once and every copy is
updated in one statement.

Resume: ``details_synced_at`` and ``threads_synced_at`` (migration ``075``)
are stamped with the instant each fetch *started*; a PR is re-selected when
its marker is NULL or older than ``updated_at_remote``. ``--force`` ignores
both markers. A thread pass that GraphQL could not complete (missing scope,
truncated pages) is not stamped, so a rerun retries it.

Rate limits: ``GitHubClient`` retries throttled responses whose reset is
within ~2 minutes and otherwise raises straight away with GitHub's reset
deadline. This script then waits until that deadline (``--rate-limit-wait``
seconds when GitHub gave none) and retries the PR, up to
``--max-rate-limit-waits`` times per run; after that — or when the deadline
is implausibly far out — it stops cleanly (exit 0, JSON summary with
``prs_remaining``) so a rerun resumes.

Stale snapshots: a detail fetch that races a newer ``pull_request`` webhook
is rejected wholesale (``details_stale_snapshots``) rather than rolling the
row back; its marker stays stale, so a rerun refetches it.

Cost (GitHub App installation: 5,000 REST requests/hour and 5,000 GraphQL
points/hour on a small org): 2 REST calls per PR (3 for PRs with >100
commits) + ~3 GraphQL points for PRs with inline review comments. ~3,000 PRs
is ~6,100 REST requests — about 75 minutes wall-clock with one rate-limit
wait — while GraphQL stays well under its budget.

Usage::

    infisical run -- uv run python scripts/backfill_github_pr_details.py --dry-run
    infisical run -- uv run python scripts/backfill_github_pr_details.py
    infisical run -- uv run python scripts/backfill_github_pr_details.py \\
        --repo abhirupghosh/neura --since 2026-05-28 --limit 200

One JSON summary line goes to stdout; progress goes to stderr.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import structlog

from neura.github.pr_details import details_stale
from neura.github.sync import is_rate_limit_error

logger = structlog.get_logger(__name__)

_PROGRESS_EVERY = 25


def _eprint(*parts: Any) -> None:
    print(*parts, file=sys.stderr, flush=True)


class _CurrentStderr:
    """Forward to whatever ``sys.stderr`` is now (pytest swaps it per test)."""

    def write(self, data: str) -> int:
        return sys.stderr.write(data)

    def flush(self) -> None:
        sys.stderr.flush()


def _configure_script_logging() -> None:
    """Keep stdout a single JSON document: structlog goes to stderr."""
    structlog.configure(logger_factory=structlog.PrintLoggerFactory(file=_CurrentStderr()))


def _as_aware(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def needs_details(pr: dict[str, Any], *, force: bool) -> bool:
    return force or details_stale(pr)


def needs_threads(pr: dict[str, Any], *, force: bool) -> bool:
    """Whether the GraphQL thread pass should run for this PR.

    Requires synced comment rows (the pass only patches existing rows) and at
    least one inline review comment (no inline comment, no thread).
    """
    if _as_aware(pr.get("comments_synced_at")) is None:
        return False
    if not pr.get("review_comment_count"):
        return False
    if force:
        return True
    synced = _as_aware(pr.get("threads_synced_at"))
    updated = _as_aware(pr.get("updated_at_remote"))
    if synced is None or updated is None:
        return True
    return synced < updated


class DetailsBackfillStore:
    """Raw SQL over ``github_prs`` for this script (backfill-only reads)."""

    def __init__(self, db: Any) -> None:
        self._db = db

    async def list_repos(self) -> list[str]:
        rows = await self._db.execute(
            "SELECT DISTINCT repo_full_name FROM github_prs ORDER BY repo_full_name"
        )
        return [r["repo_full_name"] for r in rows or []]

    async def list_prs(
        self, *, repo_full_name: str, since: datetime | None
    ) -> list[dict[str, Any]]:
        """One row per GitHub PR (fan-out rows collapsed), newest update first.

        Markers take the *oldest* copy so a partially-updated fan-out still
        reads as stale; ``pr_id`` is any one copy (used for logging only —
        thread patches address comments by GitHub id across every copy).
        """
        args: list[Any] = [repo_full_name]
        since_sql = ""
        if since is not None:
            since_sql = " AND (updated_at_remote IS NULL OR updated_at_remote >= %s)"
            args.append(since)
        rows = await self._db.execute(
            "SELECT pr_number, MIN(id::text) AS pr_id, "
            "MAX(updated_at_remote) AS updated_at_remote, "
            "MIN(details_synced_at) AS details_synced_at, "
            "BOOL_OR(details_synced_at IS NULL) AS details_missing, "
            "MIN(threads_synced_at) AS threads_synced_at, "
            "BOOL_OR(threads_synced_at IS NULL) AS threads_missing, "
            "MAX(comments_synced_at) AS comments_synced_at, "
            "MAX(review_comment_count) AS review_comment_count "
            "FROM github_prs WHERE repo_full_name = %s" + since_sql + " "
            "GROUP BY pr_number "
            "ORDER BY MAX(updated_at_remote) DESC NULLS LAST, pr_number DESC",
            tuple(args),
        )
        out = []
        for row in rows or []:
            pr = dict(row)
            # MIN() skips NULLs; a copy with no marker makes the PR stale.
            if pr.pop("details_missing", False):
                pr["details_synced_at"] = None
            if pr.pop("threads_missing", False):
                pr["threads_synced_at"] = None
            out.append(pr)
        return out

    async def mark_threads_synced(
        self, *, repo_full_name: str, pr_number: int, synced_at: datetime
    ) -> None:
        await self._db.execute(
            "UPDATE github_prs SET threads_synced_at = %s "
            "WHERE repo_full_name = %s AND pr_number = %s",
            (synced_at, repo_full_name, pr_number),
        )


@dataclass
class BackfillDeps:
    """Injected collaborators (tests swap in fakes + respx-backed clients).

    ``resolve_client(repo_full_name)`` returns an open ``GitHubClient`` or
    ``None``; the caller closes it. ``details_for_client(client)`` returns a
    ``PRDetailsSync``; ``threads_for_client(client)`` returns a
    ``GitHubRepoSync`` (for its ``sync_pr_review_threads``).
    """

    store: Any
    resolve_client: Callable[[str], Awaitable[Any]]
    details_for_client: Callable[[Any], Any]
    threads_for_client: Callable[[Any], Any]
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep


@dataclass
class Totals:
    repos_walked: int = 0
    repos_skipped: int = 0
    repos_remaining: int = 0
    prs_seen: int = 0
    prs_current: int = 0
    prs_processed: int = 0
    prs_failed: int = 0
    prs_remaining: int = 0
    details_synced: int = 0
    details_stale_snapshots: int = 0
    commits_written: int = 0
    commits_truncated_prs: int = 0
    threads_synced_prs: int = 0
    threads_patched: int = 0
    threads_incomplete: int = 0
    rate_limit_waits: int = 0
    rate_limited: bool = False
    dry_run: bool = False
    errors: list[str] = field(default_factory=list)


@dataclass
class RunOptions:
    since: datetime | None
    limit: int | None
    force: bool
    dry_run: bool
    sleep_ms: int
    rate_limit_wait: float
    max_rate_limit_waits: int


class _RateLimitBudgetError(Exception):
    """Rate-limit budget for this run is spent; unwind and summarize."""


# GitHub's primary window is one hour; a deadline further out than this is
# not one we trust enough to sleep on — stop resumably instead.
_MAX_DEADLINE_WAIT = 3900.0


def _rate_limit_wait(exc: BaseException, opts: RunOptions) -> float:
    """Seconds to wait before retrying a rate-limited PR.

    GitHub's own deadline (``GitHubRateLimitError.reset_at``, from
    ``x-ratelimit-reset`` / ``Retry-After``) when it is still ahead of us;
    otherwise the ``--rate-limit-wait`` fallback.
    """
    until_reset = getattr(exc, "seconds_until_reset", None)
    if callable(until_reset):
        seconds = until_reset()
        if seconds is not None and seconds > 0:
            return float(seconds)
    return opts.rate_limit_wait


async def _process_pr(
    *,
    deps: BackfillDeps,
    details: Any,
    threads: Any,
    owner: str,
    name: str,
    pr: dict[str, Any],
    opts: RunOptions,
    totals: Totals,
) -> None:
    """Run the needed passes for one PR, waiting out rate limits. Raises on failure."""
    repo_full_name = f"{owner}/{name}"
    pr_number = int(pr["pr_number"])
    # Evaluated once: a retry after a rate-limit wait must not redo a pass
    # that already landed.
    details_todo = needs_details(pr, force=opts.force)
    threads_todo = needs_threads(pr, force=opts.force)
    while True:
        try:
            if details_todo:
                outcome = await details.sync_pr(
                    owner=owner,
                    repo=name,
                    pr_number=pr_number,
                    fetched_at=datetime.now(UTC),
                )
                if outcome.applied:
                    totals.details_synced += 1
                    totals.commits_written += outcome.commits
                    if outcome.commits_truncated:
                        totals.commits_truncated_prs += 1
                else:
                    # A newer snapshot landed mid-fetch (webhook); nothing
                    # was written and the marker stays stale for a rerun.
                    totals.details_stale_snapshots += 1
                details_todo = False
            if threads_todo:
                started = datetime.now(UTC)
                result = await threads.sync_pr_review_threads(
                    pr_id=str(pr.get("pr_id") or ""),
                    owner=owner,
                    repo=name,
                    pr_number=pr_number,
                )
                totals.threads_patched += result.patched
                if result.complete:
                    await deps.store.mark_threads_synced(
                        repo_full_name=repo_full_name, pr_number=pr_number, synced_at=started
                    )
                    totals.threads_synced_prs += 1
                else:
                    totals.threads_incomplete += 1
                threads_todo = False
            return
        except Exception as exc:
            if not is_rate_limit_error(exc):
                raise
            wait = _rate_limit_wait(exc, opts)
            if totals.rate_limit_waits >= opts.max_rate_limit_waits or wait > _MAX_DEADLINE_WAIT:
                totals.rate_limited = True
                raise _RateLimitBudgetError from exc
            totals.rate_limit_waits += 1
            _eprint(
                f"  {repo_full_name}#{pr_number}: rate limited — waiting "
                f"{wait:.0f}s ({totals.rate_limit_waits}/"
                f"{opts.max_rate_limit_waits})"
            )
            await deps.sleep(wait)


async def backfill_repo(
    *, deps: BackfillDeps, repo_full_name: str, opts: RunOptions, totals: Totals
) -> bool:
    """Process one repo. Returns ``True`` when the run must stop."""
    owner, _, name = repo_full_name.partition("/")
    if not owner or not name:
        totals.errors.append(f"invalid repo: {repo_full_name!r}")
        totals.repos_skipped += 1
        return False

    prs = await deps.store.list_prs(repo_full_name=repo_full_name, since=opts.since)
    totals.prs_seen += len(prs)
    todo = [
        pr
        for pr in prs
        if needs_details(pr, force=opts.force) or needs_threads(pr, force=opts.force)
    ]
    totals.prs_current += len(prs) - len(todo)
    if not todo:
        totals.repos_walked += 1
        _eprint(f"  {repo_full_name}: nothing to do ({len(prs)} PR(s) current)")
        return False

    budget = None if opts.limit is None else max(opts.limit - totals.prs_processed, 0)
    if opts.dry_run:
        would = len(todo) if budget is None else min(len(todo), budget)
        totals.prs_processed += would
        totals.prs_remaining += len(todo) - would
        totals.repos_walked += 1
        _eprint(f"  {repo_full_name}: would process {would} of {len(todo)} stale PR(s)")
        return budget is not None and would >= budget

    client = await deps.resolve_client(repo_full_name)
    if client is None:
        totals.repos_skipped += 1
        totals.prs_remaining += len(todo)
        totals.errors.append(f"{repo_full_name}: no GitHub App installation")
        return False

    details = deps.details_for_client(client)
    threads = deps.threads_for_client(client)
    done = 0
    stop = False
    try:
        for index, pr in enumerate(todo):
            if opts.limit is not None and totals.prs_processed >= opts.limit:
                stop = True
                break
            try:
                await _process_pr(
                    deps=deps,
                    details=details,
                    threads=threads,
                    owner=owner,
                    name=name,
                    pr=pr,
                    opts=opts,
                    totals=totals,
                )
            except _RateLimitBudgetError:
                _eprint(f"  {repo_full_name}: rate-limit waits exhausted — stopping, rerun later")
                stop = True
                break
            except Exception as exc:  # noqa: BLE001 — one bad PR must not end the run
                totals.prs_failed += 1
                totals.errors.append(
                    f"{repo_full_name}#{pr.get('pr_number')}: {type(exc).__name__}: {exc}"
                )
                logger.warning(
                    "backfill_pr_details.pr_failed",
                    repo=repo_full_name,
                    pr_number=pr.get("pr_number"),
                    error=str(exc),
                )
                continue
            done += 1
            totals.prs_processed += 1
            if done % _PROGRESS_EVERY == 0:
                _eprint(f"  {repo_full_name}: {done}/{len(todo)} PR(s) processed")
            if opts.sleep_ms > 0 and index < len(todo) - 1:
                await deps.sleep(opts.sleep_ms / 1000)
    finally:
        await client.close()

    totals.prs_remaining += len(todo) - done
    if not stop:
        totals.repos_walked += 1
    _eprint(f"  {repo_full_name}: processed={done} stale={len(todo)}")
    return stop


async def run_backfill(
    *, deps: BackfillDeps, repos: Sequence[str] | None, opts: RunOptions
) -> dict[str, Any]:
    """Walk every requested repo. Never raises — always returns a summary."""
    totals = Totals(dry_run=opts.dry_run)
    try:
        targets = list(repos) if repos else await deps.store.list_repos()
        since_label = opts.since.date() if opts.since else "the beginning"
        _eprint(f"backfilling PR details for {len(targets)} repo(s) since {since_label}")
        for index, repo_full_name in enumerate(targets):
            if await backfill_repo(
                deps=deps, repo_full_name=repo_full_name, opts=opts, totals=totals
            ):
                totals.repos_remaining += len(targets) - index - 1
                break
    except Exception as exc:  # noqa: BLE001 — a partial summary beats a traceback
        logger.warning("backfill_pr_details.run_aborted", error=str(exc))
        totals.errors.append(f"run aborted: {type(exc).__name__}: {exc}")
    return totals.__dict__


async def _build_deps() -> tuple[BackfillDeps, Any]:
    """Production wiring. Returns ``(deps, db_pool)`` — caller disconnects."""
    from neura.config import get_settings
    from neura.db.connection import DatabasePool
    from neura.db.repositories.github_app_config_repo import GitHubAppConfigRepo
    from neura.db.repositories.github_app_installations_repo import GitHubAppInstallationsRepo
    from neura.db.repositories.github_pr_comment_repo import GitHubPRCommentRepository
    from neura.db.repositories.github_pr_commit_repo import GitHubPRCommitRepository
    from neura.db.repositories.github_pr_repo import GitHubPRRepository
    from neura.github.app_auth import (
        resolve_github_client_for_repo,
        set_config_repo_getter,
        set_installations_repo_getter,
    )
    from neura.github.pr_details import PRDetailsSync
    from neura.github.sync import GitHubRepoSync

    settings = get_settings()
    db_pool = DatabasePool(
        host=settings.POSTGRES_HOST,
        port=settings.POSTGRES_PORT,
        user=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        db=settings.POSTGRES_DATABASE,
        dialect="postgres",
        ssl=settings.postgres_ssl_mode,
    )
    await db_pool.connect()
    # App credentials + installations live in the DB; a standalone script
    # must register the getters bootstrap.py normally does.
    app_config_repo = GitHubAppConfigRepo(db_pool)
    set_config_repo_getter(lambda: app_config_repo)
    installations_repo = GitHubAppInstallationsRepo(db_pool)
    set_installations_repo_getter(lambda: installations_repo)

    pr_repo = GitHubPRRepository(db_pool)
    comment_repo = GitHubPRCommentRepository(db_pool)
    commit_repo = GitHubPRCommitRepository(db_pool)

    async def _resolve_client(repo_full_name: str) -> Any | None:
        return await resolve_github_client_for_repo(repo_full_name.split("/", 1)[0])

    deps = BackfillDeps(
        store=DetailsBackfillStore(db_pool),
        resolve_client=_resolve_client,
        details_for_client=lambda client: PRDetailsSync(
            client=client, pr_repo=pr_repo, commit_repo=commit_repo
        ),
        threads_for_client=lambda client: GitHubRepoSync(
            client=client,
            pr_repo=pr_repo,
            comment_repo=comment_repo,
            project_integration_repo=None,  # type: ignore[arg-type]
        ),
    )
    return deps, db_pool


async def _run(
    *, repos: Sequence[str] | None, opts: RunOptions, deps: BackfillDeps | None
) -> dict[str, Any]:
    db_pool = None
    if deps is None:
        deps, db_pool = await _build_deps()
    try:
        return await run_backfill(deps=deps, repos=repos, opts=opts)
    finally:
        if db_pool is not None:
            await db_pool.disconnect()


def _parse_since(value: str) -> datetime:
    parsed = date.fromisoformat(value)
    return datetime(parsed.year, parsed.month, parsed.day, tzinfo=UTC)


def main(argv: Sequence[str] | None = None, *, deps: BackfillDeps | None = None) -> int:
    _configure_script_logging()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument(
        "--repo",
        action="append",
        default=None,
        metavar="owner/name",
        help="Restrict to this repo (repeatable). Default: every repo in github_prs.",
    )
    parser.add_argument(
        "--since",
        type=_parse_since,
        default=None,
        metavar="YYYY-MM-DD",
        help="Only PRs updated on/after this date (default: all).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Stop after this many PRs processed across the run (after the resume filter).",
    )
    parser.add_argument("--force", action="store_true", help="Ignore the resume markers.")
    parser.add_argument("--dry-run", action="store_true", help="Count only; no GitHub calls.")
    parser.add_argument(
        "--sleep-ms", type=int, default=250, help="Pause between PRs (default 250ms)."
    )
    parser.add_argument(
        "--rate-limit-wait",
        type=float,
        default=600.0,
        help="Fallback wait when a rate-limited response has no reset deadline (default 600).",
    )
    parser.add_argument(
        "--max-rate-limit-waits",
        type=int,
        default=6,
        help="Rate-limit waits allowed per run before stopping cleanly (default 6).",
    )
    args = parser.parse_args(argv)
    opts = RunOptions(
        since=args.since,
        limit=args.limit,
        force=args.force,
        dry_run=args.dry_run,
        sleep_ms=args.sleep_ms,
        rate_limit_wait=args.rate_limit_wait,
        max_rate_limit_waits=args.max_rate_limit_waits,
    )
    totals = asyncio.run(_run(repos=args.repo, opts=opts, deps=deps))
    print(json.dumps(totals, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
