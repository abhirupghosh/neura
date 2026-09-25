"""Live-Postgres proof for migration 075's SQL (commit repo, fan-out update, store).

Opt-in like ``tests/test_github_pr_comment_mining_repo.py``: set
``GITHUB_CACHE_TEST_DATABASE_URL`` to a Postgres DSN at Alembic head.
Unset (the CI default) and the module skips.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import pytest
import pytest_asyncio

from neura.db.connection import DatabasePool
from neura.db.repositories.github_pr_comment_repo import GitHubPRCommentRepository
from neura.db.repositories.github_pr_commit_repo import GitHubPRCommitRepository
from neura.db.repositories.github_pr_repo import GitHubPRRepository

_DSN = os.environ.get("GITHUB_CACHE_TEST_DATABASE_URL") or None

pytestmark = [
    pytest.mark.skipif(_DSN is None, reason="set GITHUB_CACHE_TEST_DATABASE_URL to opt in"),
    pytest.mark.asyncio,
]


def _load_script() -> Any:
    path = Path(__file__).resolve().parents[1] / "scripts" / "backfill_github_pr_details.py"
    spec = importlib.util.spec_from_file_location("backfill_github_pr_details_live", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest_asyncio.fixture
async def db() -> AsyncIterator[DatabasePool]:
    parsed = urlparse(_DSN or "")
    pool = DatabasePool(
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        user=unquote(parsed.username or "postgres"),
        password=unquote(parsed.password or ""),
        db=(parsed.path or "/postgres").lstrip("/"),
        minsize=1,
        maxsize=2,
    )
    await pool.connect()
    try:
        yield pool
    finally:
        await pool.disconnect()


@pytest_asyncio.fixture
async def repo_name(db: DatabasePool) -> AsyncIterator[str]:
    """Two fan-out ``github_prs`` rows for one PR (a project row + an unlinked row)."""
    suffix = uuid.uuid4().hex[:12]
    name = f"abhirupghosh/details-{suffix}"
    project_id = f"proj-{suffix}"
    await db.execute(
        "INSERT INTO projects (project_id, project_slug, linear_project_id, "
        "notion_root_page_id) VALUES (%s, %s, %s, %s)",
        (project_id, project_id, "", ""),
    )
    pr_repo = GitHubPRRepository(db)
    for pid in (project_id, None):
        await pr_repo.upsert(
            project_id=pid,
            repo_full_name=name,
            pr_number=7,
            title="t",
            state="closed",
            updated_at_remote=datetime(2026, 6, 2, tzinfo=UTC),
            comments_synced_at=datetime(2026, 6, 3, tzinfo=UTC),
            review_comment_count=2,
        )
    try:
        yield name
    finally:
        await db.execute("DELETE FROM github_pr_commits WHERE repo_full_name = %s", (name,))
        await db.execute("DELETE FROM github_prs WHERE repo_full_name = %s", (name,))
        await db.execute("DELETE FROM projects WHERE project_id = %s", (project_id,))


def _commit(sha: str) -> dict[str, Any]:
    return {
        "sha": sha,
        "author_login": "octocat",
        "author_email": "m@x",
        "authored_at": datetime(2026, 6, 1, tzinfo=UTC),
        "committed_at": datetime(2026, 6, 1, tzinfo=UTC),
        "message_headline": "feat: x",
        "parent_count": 1,
        "is_merge": False,
    }


async def test_commit_upsert_is_idempotent_and_prunes(db: DatabasePool, repo_name: str) -> None:
    repo = GitHubPRCommitRepository(db)
    commits = [_commit("a" * 40), _commit("b" * 40)]
    await repo.replace_for_pr(repo_full_name=repo_name, pr_number=7, commits=commits, prune=True)
    await repo.replace_for_pr(repo_full_name=repo_name, pr_number=7, commits=commits, prune=True)
    assert len(await repo.list_for_pr(repo_name, 7)) == 2

    # Truncated lists never prune.
    await repo.replace_for_pr(
        repo_full_name=repo_name, pr_number=7, commits=[_commit("c" * 40)], prune=False
    )
    assert len(await repo.list_for_pr(repo_name, 7)) == 3

    await repo.replace_for_pr(
        repo_full_name=repo_name, pr_number=7, commits=[_commit("c" * 40)], prune=True
    )
    rows = await repo.list_for_pr(repo_name, 7)
    assert [r["sha"] for r in rows] == ["c" * 40]
    assert await repo.list_prs_for_sha("c" * 40) == [{"repo_full_name": repo_name, "pr_number": 7}]


async def test_update_by_number_hits_every_fan_out_row(db: DatabasePool, repo_name: str) -> None:
    await GitHubPRRepository(db).update_by_number(
        repo_full_name=repo_name,
        pr_number=7,
        additions=12,
        head_sha="h" * 40,
        merge_commit_sha="m" * 40,
        commit_count=2,
        commits_truncated=False,
        details_synced_at=datetime(2026, 9, 25, tzinfo=UTC),
    )
    rows = await db.execute(
        "SELECT additions, head_sha, commit_count FROM github_prs WHERE repo_full_name = %s",
        (repo_name,),
    )
    assert len(rows) == 2
    assert all(r["additions"] == 12 and r["commit_count"] == 2 for r in rows)


async def test_store_collapses_fan_out_and_stamps_threads(db: DatabasePool, repo_name: str) -> None:
    script = _load_script()
    store = script.DetailsBackfillStore(db)
    assert repo_name in await store.list_repos()

    (pr,) = await store.list_prs(repo_full_name=repo_name, since=None)
    assert pr["pr_number"] == 7
    assert pr["details_synced_at"] is None
    assert pr["review_comment_count"] == 2
    assert script.needs_threads(pr, force=False) is True

    await store.mark_threads_synced(
        repo_full_name=repo_name, pr_number=7, synced_at=datetime(2026, 9, 25, tzinfo=UTC)
    )
    (pr,) = await store.list_prs(repo_full_name=repo_name, since=datetime(2026, 1, 1, tzinfo=UTC))
    assert pr["threads_synced_at"] is not None
    assert script.needs_threads(pr, force=False) is False


async def test_thread_replies_patch_by_in_reply_to(db: DatabasePool, repo_name: str) -> None:
    rows = await db.execute("SELECT id FROM github_prs WHERE repo_full_name = %s", (repo_name,))
    comments = GitHubPRCommentRepository(db)
    base = int(uuid.uuid4().int % 10**12)
    for row in rows:
        await comments.upsert(github_comment_id=base, kind="review_comment", pr_id=row["id"])
        await comments.upsert(
            github_comment_id=base + 1,
            kind="review_comment",
            pr_id=row["id"],
            in_reply_to_id=base,
        )
    await comments.update_thread_replies(
        root_comment_id=base, thread_id="PRRT_x", is_resolved=True, resolved_by="alice"
    )
    patched = await db.execute(
        "SELECT github_comment_id, is_resolved, resolved_by FROM github_pr_comments "
        "WHERE github_comment_id IN (%s, %s)",
        (base, base + 1),
    )
    replies = [r for r in patched if r["github_comment_id"] == base + 1]
    roots = [r for r in patched if r["github_comment_id"] == base]
    assert len(replies) == 2 and all(
        r["is_resolved"] and r["resolved_by"] == "alice" for r in replies
    )
    assert all(r["is_resolved"] is None for r in roots)
