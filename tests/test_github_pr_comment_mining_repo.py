"""Live-Postgres proof for the widened ``github_pr_comments`` corpus.

Every other GitHub comment test in this suite runs against an in-memory
fake repo or an ``AsyncMock``. That is exactly why the NEURA-621-shaped
timestamp bug survived for months: a ``str`` bound to a ``timestamptz``
only blows up inside asyncpg, and nothing in the suite ever reached
asyncpg. These tests do, through the real
:class:`GitHubPRCommentRepository` against a real database, so a
regression in the bind types fails loudly.

Opt-in, exactly like ``tests/workbench/conftest.py``: set
``GITHUB_CACHE_TEST_DATABASE_URL`` to a Postgres DSN whose schema is at
Alembic head. Unset (the CI default) and the whole module skips.

    docker exec <pg> psql -U postgres -c 'create database neura_main'
    DATABASE_URL=postgresql+asyncpg://postgres:test@127.0.0.1:55443/neura_main \\
        uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head
    GITHUB_CACHE_TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55443/neura_main \\
        uv run pytest tests/test_github_pr_comment_mining_repo.py
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote, urlparse

import asyncpg
import pytest
import pytest_asyncio

from neura.db.connection import DatabasePool
from neura.db.repositories.github_pr_comment_repo import GitHubPRCommentRepository
from neura.db.repositories.github_pr_repo import GitHubPRRepository


def _resolve_test_dsn() -> str | None:
    # No DATABASE_URL fallback on purpose — CI exports it for the app
    # suites and writing GitHub cache rows there would pollute the
    # database the Alembic verification step needs pristine.
    return os.environ.get("GITHUB_CACHE_TEST_DATABASE_URL") or None


_DSN = _resolve_test_dsn()

requires_pg = pytest.mark.skipif(
    _DSN is None,
    reason=(
        "GitHub comment-corpus integration tests require a Postgres DSN at "
        "Alembic head. Set GITHUB_CACHE_TEST_DATABASE_URL to opt in."
    ),
)

pytestmark = [requires_pg, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def db() -> AsyncIterator[DatabasePool]:
    """A connected :class:`DatabasePool` pointed at the test database."""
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
async def pr_id(db: DatabasePool) -> AsyncIterator[str]:
    """A ``github_prs`` row (plus its parent project) to hang comments off.

    The repo name is per-test-unique: ``github_prs`` carries a partial
    unique index on ``(repo_full_name, pr_number)`` for project-less
    rows, and the project FK is ``ON DELETE SET NULL`` (not CASCADE), so
    a shared name would collide the moment a previous test's project went
    away. Comments cascade off the PR row, which we delete explicitly.
    """
    suffix = uuid.uuid4().hex[:12]
    project_id = f"proj-{suffix}"
    await db.execute(
        "INSERT INTO projects (project_id, project_slug, linear_project_id, "
        "notion_root_page_id) VALUES (%s, %s, %s, %s)",
        (project_id, project_id, "", ""),
    )
    pr_repo = GitHubPRRepository(db)
    row = await pr_repo.upsert(
        project_id=project_id,
        repo_full_name=f"abhirupghosh/corpus-{suffix}",
        pr_number=1,
        title="corpus fixture",
        state="open",
        created_at_remote=datetime(2026, 1, 1, tzinfo=UTC),
    )
    try:
        yield str(row["id"])
    finally:
        await db.execute("DELETE FROM github_prs WHERE id = %s", (row["id"],))
        await db.execute("DELETE FROM projects WHERE project_id = %s", (project_id,))


class TestCommentCorpusRoundTrip:
    async def test_datetime_round_trips_into_timestamptz(
        self, db: DatabasePool, pr_id: str
    ) -> None:
        """The bug this module exists for: a ``str`` here raises DataError."""
        repo = GitHubPRCommentRepository(db)
        created = datetime(2026, 2, 26, 10, 0, tzinfo=UTC)
        row = await repo.upsert(
            github_comment_id=1001,
            kind="issue_comment",
            pr_id=pr_id,
            author_login="abhirup",
            body="lgtm",
            reviewer_kind="human",
            created_at_remote=created,
            updated_at_remote=created,
        )
        assert isinstance(row["created_at_remote"], datetime)
        assert row["created_at_remote"] == created

    async def test_raw_iso_string_still_rejected_by_asyncpg(
        self, db: DatabasePool, pr_id: str
    ) -> None:
        """Pins the failure mode so nobody 'fixes' the mappers backwards."""
        repo = GitHubPRCommentRepository(db)
        with pytest.raises(asyncpg.DataError):
            await repo.upsert(
                github_comment_id=1002,
                kind="issue_comment",
                pr_id=pr_id,
                created_at_remote="2026-02-26T10:00:00Z",
            )

    async def test_reactions_json_round_trips_as_dict(self, db: DatabasePool, pr_id: str) -> None:
        repo = GitHubPRCommentRepository(db)
        row = await repo.upsert(
            github_comment_id=1003,
            kind="review_comment",
            pr_id=pr_id,
            reviewer_kind="ai_reviewer",
            is_bot=True,
            reactions_json={"total_count": 2, "+1": 2},
        )
        assert row["reactions_json"] == {"total_count": 2, "+1": 2}

        listed = await repo.list_by_pr(pr_id, kind="review_comment")
        assert listed[0]["reactions_json"] == {"total_count": 2, "+1": 2}

    async def test_one_row_per_kind_shares_a_comment_id(self, db: DatabasePool, pr_id: str) -> None:
        """Natural key is ``(github_comment_id, kind)``, not the id alone."""
        repo = GitHubPRCommentRepository(db)
        for kind in ("issue_comment", "review_comment", "review"):
            await repo.upsert(
                github_comment_id=1004,
                kind=kind,
                pr_id=pr_id,
                reviewer_kind="human",
            )
        rows = await repo.list_by_pr(pr_id)
        assert sorted(r["kind"] for r in rows) == [
            "issue_comment",
            "review",
            "review_comment",
        ]

    async def test_reupsert_updates_rather_than_duplicating(
        self, db: DatabasePool, pr_id: str
    ) -> None:
        repo = GitHubPRCommentRepository(db)
        for body in ("first", "second"):
            await repo.upsert(
                github_comment_id=1005,
                kind="issue_comment",
                pr_id=pr_id,
                body=body,
                reviewer_kind="human",
            )
        rows = await repo.list_by_pr(pr_id, kind="issue_comment")
        assert len(rows) == 1
        assert rows[0]["body"] == "second"

    async def test_reviewer_kind_outside_the_check_list_raises(
        self, db: DatabasePool, pr_id: str
    ) -> None:
        repo = GitHubPRCommentRepository(db)
        with pytest.raises(asyncpg.CheckViolationError):
            await repo.upsert(
                github_comment_id=1006,
                kind="issue_comment",
                pr_id=pr_id,
                reviewer_kind="robot_overlord",
            )

    async def test_side_check_list_is_enforced(self, db: DatabasePool, pr_id: str) -> None:
        repo = GitHubPRCommentRepository(db)
        with pytest.raises(asyncpg.CheckViolationError):
            await repo.upsert(
                github_comment_id=1007,
                kind="review_comment",
                pr_id=pr_id,
                side="MIDDLE",
            )

    async def test_update_thread_state_patches_graphql_columns(
        self, db: DatabasePool, pr_id: str
    ) -> None:
        """The REST row lands first; the GraphQL pass patches it in place."""
        repo = GitHubPRCommentRepository(db)
        await repo.upsert(
            github_comment_id=1008,
            kind="review_comment",
            pr_id=pr_id,
            reviewer_kind="ai_reviewer",
            line=42,
            side="RIGHT",
        )
        await repo.update_thread_state(
            github_comment_id=1008,
            kind="review_comment",
            thread_id="PRRT_kwDO",
            is_resolved=True,
            resolved_by="abhirup",
            is_outdated=False,
        )
        rows = await repo.list_by_pr(pr_id, kind="review_comment")
        assert rows[0]["thread_id"] == "PRRT_kwDO"
        assert rows[0]["is_resolved"] is True
        assert rows[0]["resolved_by"] == "abhirup"
        assert rows[0]["is_outdated"] is False
        # The REST-written columns survive the patch.
        assert rows[0]["line"] == 42

    async def test_defaults_apply_when_columns_are_omitted(
        self, db: DatabasePool, pr_id: str
    ) -> None:
        repo = GitHubPRCommentRepository(db)
        row = await repo.upsert(
            github_comment_id=1009,
            kind="issue_comment",
            pr_id=pr_id,
            body="no authorship fields supplied",
        )
        assert row["reviewer_kind"] == "unknown"
        assert row["is_bot"] is False
        assert row["thread_id"] is None
        assert row["is_resolved"] is None


class TestKeysetCursorPagination:
    """The read half of the same str-vs-timestamptz trap as the write half.

    ``list_by_pr`` binds the cursor's timestamp against
    ``created_at_remote``. While the table was structurally empty (every
    upsert died on the bind) page 1 was always short, no ``next_cursor``
    was ever emitted, and this path never ran. Now that comments persist,
    "load more" reaches it on the first PR with more than one page.
    """

    async def _seed(self, db: DatabasePool, pr_id: str, count: int) -> None:
        repo = GitHubPRCommentRepository(db)
        base = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
        for offset in range(count):
            await repo.upsert(
                github_comment_id=2000 + offset,
                kind="issue_comment",
                pr_id=pr_id,
                body=f"comment {offset}",
                reviewer_kind="human",
                created_at_remote=base + timedelta(minutes=offset),
            )

    async def test_iso_cursor_round_trips_through_asyncpg(
        self, db: DatabasePool, pr_id: str
    ) -> None:
        """The API hands the ISO half of an opaque cursor straight in."""
        await self._seed(db, pr_id, 3)
        repo = GitHubPRCommentRepository(db)

        page1 = await repo.list_by_pr(pr_id, limit=2)
        assert [r["body"] for r in page1] == ["comment 0", "comment 1"]

        last = page1[-1]
        page2 = await repo.list_by_pr(
            pr_id,
            after_created_at=last["created_at_remote"].isoformat(),
            after_id=str(last["id"]),
            limit=2,
        )
        assert [r["body"] for r in page2] == ["comment 2"]

    async def test_datetime_cursor_round_trips_through_asyncpg(
        self, db: DatabasePool, pr_id: str
    ) -> None:
        """...and the parsed form the API layer actually sends today."""
        await self._seed(db, pr_id, 3)
        repo = GitHubPRCommentRepository(db)

        page1 = await repo.list_by_pr(pr_id, limit=1)
        last = page1[-1]
        page2 = await repo.list_by_pr(
            pr_id,
            after_created_at=last["created_at_remote"],
            after_id=str(last["id"]),
            limit=5,
        )
        assert [r["body"] for r in page2] == ["comment 1", "comment 2"]
