"""Backfill ``github_pr_comments`` for every cached PR — the comment half.

This script is the **complement** to ``scripts/backfill_github_prs.py``
and the two must run **in order**. The sibling script deliberately skips
comments (see its module docstring): it walks GitHub's PR list and lands
``github_prs`` rows only, because the per-PR comment fetch triples the
request count and the org-wide Repositories page never displays comment
counts. This script picks up where it stopped — it reads the
``github_prs`` rows the first pass wrote and fills in the review-feedback
corpus (Project 031, DECISION #9) that lives in ``github_pr_comments``.

Because it drives off the local cache rather than GitHub's PR list, a
repo with no ``github_prs`` rows is a no-op here. Run the PR backfill
first.

Per PR it issues **three REST calls** (issue comments, review comments,
reviews) plus **one GraphQL call** (review-thread resolution state). The
GraphQL half needs a token scope REST does not; when it is unavailable
the REST rows still land and the resolution columns stay NULL — rerun
later to fill them.

Resume semantics
----------------

Each successfully-synced PR stamps ``github_prs.comments_synced_at``
(added by migration ``073_github_pr_comment_mining``). On the next run a
PR is skipped when ``comments_synced_at >= updated_at_remote`` — i.e. the
cache is at least as fresh as the last remote change we know about.
``--force`` ignores the marker. An aborted run is therefore cheap to
resume and a completed run is a no-op when repeated.

``--max-prs`` caps the PRs *successfully synced* per repo, counted after
the freshness filter — so chunking a large backlog across several runs
advances through it instead of re-selecting the same newest-N rows, and
a PR that fails every time (deleted, transferred, permissions) cannot sit
at the head of the queue starving everything behind it. Attempts past the
cap are bounded by ``_FAILURE_ATTEMPT_BUDGET`` so a repo where
*everything* fails still stops. ``prs_remaining`` counts every stale PR
this run did not check point — failures included, not just the
never-attempted tail.

Rate limits
-----------

``GitHubClient._request`` already sleeps on a 403 carrying ``Retry-After``
(capped at 120s), so this script does not re-implement backoff. On top of
it, it pauses ``--sleep-ms`` between PRs and, after **two consecutive**
rate-limit signals, stops cleanly: it prints the summary (including
``prs_remaining`` for the aborted repo and ``repos_remaining`` for the
ones never reached) and exits 0 so an operator can simply rerun later.
:func:`neura.github.sync.is_rate_limit_error` decides what counts — a
403 alone does not, because the rate-limit 403s are absorbed inside the
client and the ones that escape are permission errors.

**GraphQL is the binding budget, not REST.** The thread pass costs ~52 of
the 5,000 GraphQL points/hour against 1 of the 5,000 REST requests, so a
long run hits the GraphQL ceiling near 95 PRs/hour while REST is barely
touched. That throttle now propagates as a per-PR failure (so the PR is
not stamped and the two-strike stop can see it) instead of reading as
"this PR has no review threads".

Usage
-----

::

    # 1. PR rows first (the sibling script).
    infisical run -- uv run python scripts/backfill_github_prs.py

    # 2. Then the comments.
    infisical run -- uv run python scripts/backfill_github_pr_comments.py --since-days 90
    infisical run -- uv run python scripts/backfill_github_pr_comments.py \
        --repo abhirupghosh/neura --dry-run

A single-line JSON summary goes to stdout; per-repo/per-PR progress goes
to stderr. Operator runbook:
``docs/runbooks/github-review-comment-backfill.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.github.client import GitHubAPIError
from neura.github.sync import is_rate_limit_error

logger = structlog.get_logger(__name__)

# Two rate-limit signals back-to-back mean the per-request Retry-After
# sleep inside GitHubClient did not clear the limit. Stop rather than burn
# the rest of the budget on calls that will also fail.
_CONSECUTIVE_RATE_LIMITS_BEFORE_STOP = 2

# How many failing PRs one repo pass will step over before giving up, on
# top of the ``--max-prs`` successes it is trying to land. Counting the
# cap against *successes* is what stops a permanently-broken PR at the
# head of the stale ordering from starving everything behind it; this
# budget is what stops the opposite failure — a repo where every PR is
# broken re-paying three REST calls each, forever, on every run.
_FAILURE_ATTEMPT_BUDGET = 25


def _eprint(*parts: Any) -> None:
    """Stderr-only progress logger — keeps stdout clean for the summary."""
    print(*parts, file=sys.stderr, flush=True)


class _CurrentStderr:
    """A file-like that forwards to whatever ``sys.stderr`` is *right now*.

    Handing ``structlog.PrintLoggerFactory`` the ``sys.stderr`` object
    itself would capture it at configure time. That is wrong under
    pytest, whose capture fixtures swap ``sys.stderr`` per test and close
    the old object — a logger built in one test then raises
    ``ValueError: I/O operation on closed file`` in the next.
    """

    def write(self, data: str) -> int:
        return sys.stderr.write(data)

    def flush(self) -> None:
        sys.stderr.flush()


def _configure_script_logging() -> None:
    """Send structlog to stderr so stdout stays a single JSON document.

    structlog's default configuration writes to **stdout**, and this
    script's contract is that stdout parses as one JSON object. One
    ``logger.warning`` — a failed PR, an aborted run — and a consumer
    doing ``json.loads(proc.stdout)`` gets a ``JSONDecodeError`` for a
    run that otherwise worked. Only the standalone-script entry point
    calls this; importing the module configures nothing.
    """
    structlog.configure(
        logger_factory=structlog.PrintLoggerFactory(file=_CurrentStderr()),
    )


def _as_datetime(value: Any) -> datetime | None:
    """Normalize a timestamp column into an aware ``datetime``.

    asyncpg hands back ``datetime`` already; the fake pools used in tests
    (and any SQLite-shaped dialect) may hand back an ISO string. Naive
    values are assumed UTC so the resume comparison never blows up with
    "can't compare offset-naive and offset-aware".
    """
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def needs_sync(pr_row: dict[str, Any], *, force: bool) -> bool:
    """Whether this PR's comments should be (re-)fetched.

    The resume marker is only trusted when it is at least as new as the
    PR's last known remote update: a PR that gained a comment after we
    synced it has a newer ``updated_at_remote`` and gets picked up again.
    A NULL ``updated_at_remote`` (possible for rows written by an older
    sync) means we cannot prove freshness, so we re-sync.
    """
    if force:
        return True
    synced_at = _as_datetime(pr_row.get("comments_synced_at"))
    if synced_at is None:
        return True
    updated_at = _as_datetime(pr_row.get("updated_at_remote"))
    if updated_at is None:
        return True
    return synced_at < updated_at


class CommentBackfillStore:
    """The two raw-SQL statements this script needs against ``github_prs``.

    Kept here rather than on :class:`GitHubPRRepository` because they are
    backfill-only: nothing in the serving path reads or writes
    ``comments_synced_at``.
    """

    def __init__(self, db: Any) -> None:
        self._db = db

    async def list_prs(
        self,
        *,
        repo_full_name: str,
        since: datetime,
    ) -> list[dict[str, Any]]:
        """Candidate PRs for one repo, newest remote-update first.

        ``updated_at_remote IS NULL`` rows are included: they predate the
        column being populated and we would rather re-sync them than
        silently leave a hole in the corpus.

        Deliberately **unlimited**: ``--max-prs`` caps the PRs we *sync*,
        and it has to be applied after :func:`needs_sync` has dropped the
        already-current rows. A SQL ``LIMIT`` here would re-select the
        same newest-N rows on every run — once they were stamped, the run
        would report "nothing to do" forever and never reach PR N+1. The
        ``since`` window is what bounds the scan.
        """
        rows = await self._db.execute(
            "SELECT id, repo_full_name, pr_number, updated_at_remote, comments_synced_at "
            "FROM github_prs "
            "WHERE repo_full_name = %s "
            "AND (updated_at_remote IS NULL OR updated_at_remote >= %s) "
            "ORDER BY updated_at_remote DESC NULLS LAST, id DESC",
            (repo_full_name, since),
        )
        return [dict(row) for row in rows or []]

    async def mark_synced(self, pr_id: str, synced_at: datetime) -> None:
        """Stamp the resume marker for one PR.

        ``synced_at`` is captured *before* the fetch, not here. Stamping
        ``now()`` at completion time claims freshness the data does not
        have: a comment edited between the REST read and this UPDATE bumps
        the PR's remote ``updated_at`` to a moment that is still earlier
        than the marker, so :func:`needs_sync` never re-selects the PR and
        the edit is lost for good (the webhook is the only other path, and
        deliveries do get missed). Checkpointing the fetch-start instant
        makes the worst case a redundant re-sync instead.
        """
        await self._db.execute(
            "UPDATE github_prs SET comments_synced_at = %s WHERE id = %s",
            (synced_at, pr_id),
        )


@dataclass
class BackfillDeps:
    """Injected collaborators, so the run loop is testable without prod.

    ``resolve_client`` takes an ``owner/name`` and returns an open
    :class:`GitHubClient` (or ``None`` when no App installation covers
    that owner); the caller owns closing it. ``sync_for_client`` builds a
    :class:`GitHubRepoSync` bound to that client. ``discover_repos``
    enumerates every App-accessible repo when ``--repo`` was not given.
    """

    store: CommentBackfillStore
    pr_repo: Any
    resolve_client: Any
    sync_for_client: Any
    discover_repos: Any


def _new_totals() -> dict[str, Any]:
    return {
        "repos_walked": 0,
        "repos_skipped": 0,
        # Only non-zero after a rate-limit stop: repos we never listed.
        # ``prs_remaining`` covers the aborted repo's tail only, so the two
        # have to be read together.
        "repos_remaining": 0,
        "prs_seen": 0,
        "prs_skipped": 0,
        "prs_synced": 0,
        # Every stale PR this run did not check point: failures, resume-marker
        # failures, the tail past ``--max-prs``, and everything abandoned by
        # the rate-limit stop. It is "outstanding work", not "untouched work".
        "prs_remaining": 0,
        "comments": 0,
        "threads": 0,
        # PRs whose GraphQL thread pass was unavailable or truncated. The
        # REST rows landed and the PR is stamped, but its resolution
        # columns are NULL — ``threads: 0`` alone cannot say that, because
        # a PR with no review threads looks identical.
        "threads_incomplete": 0,
        "rate_limited": False,
        "dry_run": False,
        "errors": [],
    }


async def backfill_repo(
    *,
    deps: BackfillDeps,
    repo_full_name: str,
    since: datetime,
    max_prs: int | None,
    sleep_ms: int,
    dry_run: bool,
    force: bool,
    totals: dict[str, Any],
) -> bool:
    """Sync comments for every stale PR in one repo.

    Returns ``True`` when the run hit the consecutive-rate-limit stop and
    the caller should abandon the remaining repos. Per-PR failures are
    recorded on ``totals['errors']`` and never propagate.

    ``max_prs`` counts *successful* syncs, not attempts: capping attempts
    meant a PR that fails every time (deleted, transferred, or in a repo
    the installation cannot read) stayed the newest stale row forever and
    no PR behind it was ever reached, however many times the "resumable"
    backfill was rerun. Attempts are still bounded — the loop gives up
    after ``_FAILURE_ATTEMPT_BUDGET`` failures beyond the cap.
    """
    owner, _, name = repo_full_name.partition("/")
    if not owner or not name:
        totals["errors"].append(f"invalid repo: {repo_full_name!r}")
        return False

    try:
        prs = await deps.store.list_prs(repo_full_name=repo_full_name, since=since)
    except Exception as exc:  # noqa: BLE001 — one bad repo must not kill the run
        logger.warning("backfill_comments.list_failed", repo=repo_full_name, exc_info=True)
        totals["repos_skipped"] += 1
        totals["errors"].append(f"{repo_full_name}: list failed: {type(exc).__name__}: {exc}")
        return False

    totals["prs_seen"] += len(prs)
    stale = [pr for pr in prs if needs_sync(pr, force=force)]
    totals["prs_skipped"] += len(prs) - len(stale)
    if not stale:
        _eprint(f"  {repo_full_name}: nothing to do ({len(prs)} PR(s) already current)")
        totals["repos_walked"] += 1
        return False

    if dry_run:
        # Counted and returned *before* resolve_client, which mints an
        # installation token over the GitHub API. A dry run must not need
        # working App auth to tell an operator how big the job is. The
        # optimistic reading — every attempt succeeds — is the right one
        # for sizing the job.
        would_sync = len(stale) if max_prs is None else min(len(stale), max_prs)
        totals["prs_synced"] += would_sync
        totals["prs_remaining"] += len(stale) - would_sync
        totals["repos_walked"] += 1
        _eprint(f"  {repo_full_name}: would sync {would_sync} PR(s)")
        return False

    client = await deps.resolve_client(repo_full_name)
    if client is None:
        totals["repos_skipped"] += 1
        totals["prs_remaining"] += len(stale)
        totals["errors"].append(f"{repo_full_name}: no GitHub App installation")
        return False

    sync = deps.sync_for_client(client)
    consecutive_rate_limits = 0
    stop = False
    repo_synced = 0
    repo_failed = 0
    repo_comments = 0
    repo_threads = 0
    attempt_budget = None if max_prs is None else max_prs + _FAILURE_ATTEMPT_BUDGET
    try:
        for index, pr in enumerate(stale):
            if max_prs is not None and repo_synced >= max_prs:
                break
            if attempt_budget is not None and index >= attempt_budget:
                _eprint(
                    f"  {repo_full_name}: {repo_failed} failure(s) without reaching "
                    f"--max-prs {max_prs} — stopping this repo, resume later"
                )
                break

            pr_number = pr.get("pr_number")
            pr_id = pr.get("id")
            if pr_number is None or not pr_id:
                totals["errors"].append(f"{repo_full_name}: PR row missing id/number")
                repo_failed += 1
                continue

            # Captured before the fetch, stamped after it — see
            # :meth:`CommentBackfillStore.mark_synced`.
            fetched_at = datetime.now(UTC)
            try:
                comments, thread_outcome = await sync.sync_pr_comments(
                    pr_id=pr_id,
                    owner=owner,
                    repo=name,
                    pr_number=pr_number,
                )
            except Exception as exc:  # noqa: BLE001 — per-PR resilience
                repo_failed += 1
                if not isinstance(exc, GitHubAPIError):
                    logger.warning(
                        "backfill_comments.pr_failed",
                        repo=repo_full_name,
                        pr_number=pr_number,
                        exc_info=True,
                    )
                    totals["errors"].append(
                        f"{repo_full_name}#{pr_number}: {type(exc).__name__}: {exc}"
                    )
                else:
                    totals["errors"].append(f"{repo_full_name}#{pr_number}: {exc}")
                if is_rate_limit_error(exc):
                    consecutive_rate_limits += 1
                    if consecutive_rate_limits >= _CONSECUTIVE_RATE_LIMITS_BEFORE_STOP:
                        totals["rate_limited"] = True
                        _eprint(f"  {repo_full_name}: rate limited twice — stopping, resume later")
                        stop = True
                        break
                else:
                    consecutive_rate_limits = 0
                continue

            consecutive_rate_limits = 0
            # The comments landed; the bookkeeping is a separate failure
            # domain (a dropped asyncpg connection, say). Count the corpus
            # rows either way, but only claim the PR as synced once the
            # resume marker is actually stamped — otherwise a rerun would
            # skip a PR whose marker never got written.
            totals["comments"] += comments
            totals["threads"] += thread_outcome.patched
            if not thread_outcome.complete:
                totals["threads_incomplete"] += 1
            repo_comments += comments
            repo_threads += thread_outcome.patched
            try:
                await deps.pr_repo.recount(pr_id)
                await deps.store.mark_synced(pr_id, fetched_at)
            except Exception as exc:  # noqa: BLE001 — accounting, not corpus
                repo_failed += 1
                logger.warning(
                    "backfill_comments.mark_failed",
                    repo=repo_full_name,
                    pr_number=pr_number,
                    exc_info=True,
                )
                totals["errors"].append(
                    f"{repo_full_name}#{pr_number}: resume marker failed: "
                    f"{type(exc).__name__}: {exc}"
                )
                continue
            totals["prs_synced"] += 1
            repo_synced += 1

            if sleep_ms > 0 and index < len(stale) - 1:
                await asyncio.sleep(sleep_ms / 1000)
    finally:
        await client.close()

    # Everything stale that did not get a resume marker is still owed —
    # the capped-out tail, the failures, and whatever the rate-limit stop
    # abandoned. Counting only the never-attempted tail reported 0
    # remaining while an unsynced PR sat in the table.
    totals["prs_remaining"] += len(stale) - repo_synced

    # A repo we abandoned mid-way was not walked. Counting it would tell an
    # operator the repo is done when most of its PRs were never attempted.
    if not stop:
        totals["repos_walked"] += 1
    _eprint(
        f"  {repo_full_name}: synced={repo_synced} comments={repo_comments} threads={repo_threads}"
    )
    return stop


async def run_backfill(
    *,
    deps: BackfillDeps,
    repos: Sequence[str] | None,
    since_days: int,
    max_prs: int | None,
    sleep_ms: int,
    dry_run: bool,
    force: bool,
) -> dict[str, Any]:
    """Walk every requested repo. Always returns a summary, never raises.

    "Never raises" is load-bearing: :func:`main` only prints the JSON
    summary once this returns, so an escaping exception hours into an
    800-PR run would lose the whole accounting. Everything below is
    therefore inside a ``try``, with the failure recorded as an error
    entry on the partial summary.
    """
    since = datetime.now(UTC) - timedelta(days=since_days)
    totals = _new_totals()
    totals["dry_run"] = dry_run

    try:
        targets = list(repos) if repos else await deps.discover_repos()
        _eprint(f"backfilling comments for {len(targets)} repo(s) since {since.date()}")

        for index, repo_full_name in enumerate(targets):
            stopped = await backfill_repo(
                deps=deps,
                repo_full_name=repo_full_name,
                since=since,
                max_prs=max_prs,
                sleep_ms=sleep_ms,
                dry_run=dry_run,
                force=force,
                totals=totals,
            )
            if stopped:
                # ``prs_remaining`` only knows about the repo that tripped
                # the limit — the ones after it were never listed, so they
                # get their own counter rather than being silently implied.
                totals["repos_remaining"] += len(targets) - index - 1
                break
    except Exception as exc:  # noqa: BLE001 — a partial summary beats a traceback
        logger.warning("backfill_comments.run_aborted", exc_info=True)
        totals["errors"].append(f"run aborted: {type(exc).__name__}: {exc}")

    return totals


async def _build_deps() -> tuple[BackfillDeps, Any]:
    """Production wiring. Returns ``(deps, db_pool)`` — caller disconnects."""
    from neura.config import get_settings
    from neura.db.connection import DatabasePool
    from neura.db.repositories.github_app_config_repo import GitHubAppConfigRepo
    from neura.db.repositories.github_app_installations_repo import GitHubAppInstallationsRepo
    from neura.db.repositories.github_pr_comment_repo import GitHubPRCommentRepository
    from neura.db.repositories.github_pr_repo import GitHubPRRepository
    from neura.github.app_auth import (
        list_app_installations,
        list_installation_repositories,
        resolve_github_client_for_repo,
        set_config_repo_getter,
        set_installations_repo_getter,
    )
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

    # GitHub App credentials live encrypted in github_app_config, not in
    # env vars. app_auth only reads them when a config-repo getter is
    # registered (the app does this at bootstrap) — a standalone script
    # must wire it explicitly. Same dance as backfill_github_prs.py.
    app_config_repo = GitHubAppConfigRepo(db_pool)
    set_config_repo_getter(lambda: app_config_repo)
    # ...and the installations repo on top, because unlike the sibling
    # script we resolve a client per *repo owner* rather than per
    # installation id. ``resolve_github_client_for_repo`` short-circuits to
    # None when this getter is unset (app_auth.resolve_github_client_for_repo),
    # which would turn the whole run into a silent "no GitHub App
    # installation" no-op. Mirrors bootstrap.py.
    app_installations_repo = GitHubAppInstallationsRepo(db_pool)
    set_installations_repo_getter(lambda: app_installations_repo)

    pr_repo = GitHubPRRepository(db_pool)
    from neura.db.repositories.github_pr_comment_fact_repo import (
        GitHubPRCommentFactRepository,
    )
    from neura.github.comment_facts import CommentFactsDeriver

    # Classify each comment into github_pr_comment_facts as it lands
    # (Project 033), same as the app's sync/webhook path.
    comment_repo = GitHubPRCommentRepository(
        db_pool, facts=CommentFactsDeriver(GitHubPRCommentFactRepository(db_pool))
    )

    async def _discover_repos() -> list[str]:
        names: list[str] = []
        for installation in await list_app_installations():
            if not isinstance(installation, dict):
                continue
            install_id = installation.get("id")
            if not isinstance(install_id, int):
                continue
            try:
                repos = await list_installation_repositories(install_id)
            except GitHubAPIError as exc:
                _eprint(f"installation {install_id}: list repos failed ({exc})")
                continue
            for repo in repos:
                full_name = repo.get("full_name") if isinstance(repo, dict) else None
                if isinstance(full_name, str) and "/" in full_name:
                    names.append(full_name)
        return names

    async def _resolve_client(repo_full_name: str) -> Any | None:
        return await resolve_github_client_for_repo(repo_full_name.split("/", 1)[0])

    def _sync_for_client(client: Any) -> GitHubRepoSync:
        return GitHubRepoSync(
            client=client,
            pr_repo=pr_repo,
            comment_repo=comment_repo,
            # Never consulted: this script addresses repos directly rather
            # than resolving them from a project's integrations.
            project_integration_repo=None,  # type: ignore[arg-type]
        )

    deps = BackfillDeps(
        store=CommentBackfillStore(db_pool),
        pr_repo=pr_repo,
        resolve_client=_resolve_client,
        sync_for_client=_sync_for_client,
        discover_repos=_discover_repos,
    )
    return deps, db_pool


async def _run(
    *,
    repos: Sequence[str] | None,
    since_days: int,
    max_prs: int | None,
    sleep_ms: int,
    dry_run: bool,
    force: bool,
    deps: BackfillDeps | None = None,
) -> dict[str, Any]:
    db_pool = None
    if deps is None:
        deps, db_pool = await _build_deps()
    try:
        return await run_backfill(
            deps=deps,
            repos=repos,
            since_days=since_days,
            max_prs=max_prs,
            sleep_ms=sleep_ms,
            dry_run=dry_run,
            force=force,
        )
    finally:
        if db_pool is not None:
            await db_pool.disconnect()


def main(argv: Sequence[str] | None = None, *, deps: BackfillDeps | None = None) -> int:
    _configure_script_logging()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo",
        action="append",
        default=None,
        metavar="owner/name",
        help="Restrict to this repo (repeatable). Default: every App installation.",
    )
    parser.add_argument(
        "--since-days",
        type=int,
        default=90,
        help="Only PRs updated within this window (default: 90 days).",
    )
    parser.add_argument(
        "--max-prs",
        type=int,
        default=None,
        help=(
            "Cap the number of PRs successfully synced per repo. Applied after "
            "the resume filter and counted against successes, so a failing PR "
            "cannot block the ones behind it and repeated runs advance."
        ),
    )
    parser.add_argument(
        "--sleep-ms",
        type=int,
        default=250,
        help="Pause between PRs to stay under the rate limit (default: 250ms).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be synced without issuing any write.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore the comments_synced_at resume marker and re-sync everything.",
    )
    args = parser.parse_args(argv)

    totals = asyncio.run(
        _run(
            repos=args.repo,
            since_days=args.since_days,
            max_prs=args.max_prs,
            sleep_ms=args.sleep_ms,
            dry_run=args.dry_run,
            force=args.force,
            deps=deps,
        )
    )
    print(json.dumps(totals, default=str))
    # Exit 0 even after a rate-limit stop: the run is resumable and a
    # non-zero status would trip an operator's retry loop for nothing.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
