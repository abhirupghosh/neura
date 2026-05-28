"""One-time backfill of ``github_prs`` for every GitHub-App-accessible repo.

Run this once after migration ``048_github_prs_project_id_nullable``
lands on prod. Without it, the Repositories page renders every
App-accessible repo (the NEURA-620 enumeration fix) but each row has
``open_pr_count=0`` until enough webhook traffic accumulates to repopulate
the cache.

Approach
--------

1. Walk every installation the App can see via
   :func:`neura.github.app_auth.list_app_installations`.
2. For each installation, walk every accessible repo via
   :func:`neura.github.app_auth.list_installation_repositories`.
3. For each repo, fetch every open PR and every closed PR updated in
   the last 90 days via ``GitHubClient.list_all_prs``. The 90-day cap
   keeps the backfill bounded for repos with thousands of historical
   PRs — the most recent activity is what the UI surfaces anyway.
4. Upsert each PR into ``github_prs`` with ``project_id=NULL``. The
   partial unique index ``uq_github_prs_unlinked_repo_number`` added in
   migration ``048`` makes the upsert idempotent: re-running the script
   collapses every repeat to the same row.

The script is intentionally **read-mostly + idempotent**. It is safe to
abort mid-run and re-execute. It does NOT touch the
``github_pr_comments`` cache — comment counts stay at zero until a
webhook event arrives. Comment backfill is intentionally out of scope:
the per-PR comment fetch would multiply the request count by ~3x and
the org-wide page does not display comment counts.

Usage
-----

::

    infisical run -- uv run python scripts/backfill_github_prs.py
    infisical run -- uv run python scripts/backfill_github_prs.py --dry-run
    infisical run -- uv run python scripts/backfill_github_prs.py --since-days 30

The script writes a single-line JSON summary to stdout at the end so
the operator can pipe it into a log aggregator. Per-installation +
per-repo progress lines are emitted to stderr.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.config import get_settings
from neura.db.connection import DatabasePool
from neura.db.repositories.github_pr_repo import GitHubPRRepository
from neura.github.app_auth import (
    list_app_installations,
    list_installation_repositories,
)
from neura.github.client import GitHubAPIError, GitHubClient
from neura.github.sync import _map_pr_fields

logger = structlog.get_logger(__name__)


def _eprint(*parts: Any) -> None:
    """Stderr-only progress logger — keeps stdout clean for the summary."""
    print(*parts, file=sys.stderr, flush=True)


async def _backfill_repo(
    *,
    client: GitHubClient,
    pr_repo: GitHubPRRepository,
    owner: str,
    repo: str,
    since: datetime,
    dry_run: bool,
) -> tuple[int, int]:
    """Upsert PRs for a single repo. Returns ``(prs_seen, prs_upserted)``."""
    repo_full_name = f"{owner}/{repo}"
    seen = 0
    upserted = 0
    try:
        async for page in client.list_all_prs(owner, repo, state="all"):
            for pr in page:
                pr_number = pr.get("number")
                if pr_number is None:
                    continue
                seen += 1

                # Stop as soon as we drift past the ``since`` window —
                # GitHub returns PRs sorted by ``updated DESC`` so the
                # rest of the pages are older than the cutoff. The open
                # PR check stays because GitHub's ``state=all`` interleaves
                # open + closed, and an open PR may still be older than
                # the cutoff (rare but possible for long-lived branches).
                pr_state = pr.get("state")
                updated_at_raw = pr.get("updated_at")
                if pr_state == "closed" and isinstance(updated_at_raw, str):
                    try:
                        updated_at = datetime.fromisoformat(updated_at_raw.replace("Z", "+00:00"))
                    except ValueError:
                        updated_at = None
                    if updated_at is not None and updated_at < since:
                        return seen, upserted

                if dry_run:
                    upserted += 1
                    continue

                try:
                    await pr_repo.upsert(
                        project_id=None,
                        repo_full_name=repo_full_name,
                        pr_number=pr_number,
                        **_map_pr_fields(pr),
                    )
                    upserted += 1
                except Exception:  # noqa: BLE001 — per-PR resilience
                    logger.warning(
                        "backfill.pr_upsert_failed",
                        repo=repo_full_name,
                        pr_number=pr_number,
                        exc_info=True,
                    )
    except GitHubAPIError:
        logger.warning(
            "backfill.repo_walk_failed",
            repo=repo_full_name,
            exc_info=True,
        )
    return seen, upserted


async def _run(
    *,
    since_days: int,
    dry_run: bool,
    only_repo: str | None,
) -> dict[str, Any]:
    settings = get_settings()
    since = datetime.now(UTC) - timedelta(days=since_days)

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
    pr_repo = GitHubPRRepository(db_pool)

    # GitHub App credentials live encrypted in github_app_config, not in
    # env vars. app_auth.load_app_credentials only reads them when a
    # config-repo getter is registered (the app does this during
    # bootstrap). A standalone script must wire it explicitly or every
    # installation call falls through to the empty GITHUB_APP_* env vars.
    from neura.db.repositories.github_app_config_repo import GitHubAppConfigRepo
    from neura.github.app_auth import set_config_repo_getter

    app_config_repo = GitHubAppConfigRepo(db_pool)
    set_config_repo_getter(lambda: app_config_repo)

    installations = await list_app_installations()
    _eprint(f"discovered {len(installations)} installation(s)")

    totals = {
        "installations": len(installations),
        "repos_walked": 0,
        "repos_skipped": 0,
        "prs_seen": 0,
        "prs_upserted": 0,
        "errors": [],
    }

    for installation in installations:
        if not isinstance(installation, dict):
            continue
        install_id = installation.get("id")
        if not isinstance(install_id, int):
            continue
        account = (installation.get("account") or {}).get("login", "?")
        _eprint(f"installation {install_id} ({account})")

        try:
            repos = await list_installation_repositories(install_id)
        except GitHubAPIError as exc:
            totals["errors"].append(f"install {install_id}: list repos failed ({exc})")
            continue

        client = GitHubClient.from_installation(install_id)
        try:
            for repo in repos:
                if not isinstance(repo, dict):
                    continue
                full_name = repo.get("full_name")
                if not isinstance(full_name, str) or "/" not in full_name:
                    continue
                if only_repo and full_name != only_repo:
                    totals["repos_skipped"] += 1
                    continue
                owner, _, name = full_name.partition("/")
                seen, upserted = await _backfill_repo(
                    client=client,
                    pr_repo=pr_repo,
                    owner=owner,
                    repo=name,
                    since=since,
                    dry_run=dry_run,
                )
                totals["repos_walked"] += 1
                totals["prs_seen"] += seen
                totals["prs_upserted"] += upserted
                _eprint(f"  {full_name}: seen={seen} upserted={upserted}")
        finally:
            await client.close()

    return totals


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--since-days",
        type=int,
        default=90,
        help="How far back to walk closed PRs (default: 90 days).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Count rows that would be upserted without writing them.",
    )
    parser.add_argument(
        "--only-repo",
        default=None,
        help="Restrict the backfill to a single owner/name (e.g. for retries).",
    )
    args = parser.parse_args(argv)

    totals = asyncio.run(
        _run(
            since_days=args.since_days,
            dry_run=args.dry_run,
            only_repo=args.only_repo,
        )
    )
    print(json.dumps(totals, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
