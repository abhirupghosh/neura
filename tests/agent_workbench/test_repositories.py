"""Live-Postgres integration tests for ``neura.agent_workbench.repositories``.

These tests connect to whatever Postgres is configured via the
``pg_pool`` fixture (see :mod:`conftest`) and exercise each repo
end-to-end. Migrations are applied once per session; tables are
truncated between tests.

Skip behaviour
--------------
When no DSN is configured the entire module skips with a clear message.
We refuse to silently green — coverage gaps from missing infrastructure
should be loud.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import asyncpg

from neura.agent_workbench.models import (
    AgentLearningInput,
    LearningSearchQuery,
    PREvidenceInput,
    PRLinkInput,
)
from neura.agent_workbench.repositories import (
    AgentLearningRepo,
    PREvidenceRepo,
    PRLinkRepo,
)

from .conftest import requires_pg

pytestmark = requires_pg


# ---------------------------------------------------------------------------
# Factories
# ---------------------------------------------------------------------------


def _link_input(**overrides: Any) -> PRLinkInput:
    defaults: dict[str, Any] = {
        "repo": "owner/repo",
        "pr_number": 1,
        "linear_ticket_id": "NEURA-100",
        "title": "Add widget",
        "branch": "feat/widget",
        "base_branch": "main",
        "pr_url": "https://github.com/owner/repo/pull/1",
        "pr_state": "open",
        "metadata": {"qa_status": "pending"},
    }
    defaults.update(overrides)
    return PRLinkInput(**defaults)


def _evidence_input(**overrides: Any) -> PREvidenceInput:
    defaults: dict[str, Any] = {
        "repo": "owner/repo",
        "pr_number": 1,
        "agent_id": "claude-test",
        "kind": "screenshot",
        "title": "Login screen",
        "description": "Login after fix",
        "filename": "login.png",
        "content_type": "image/png",
        "tags": ["login", "after"],
        "metadata": {"viewport": "390x844"},
    }
    defaults.update(overrides)
    return PREvidenceInput(**defaults)


def _learning_input(**overrides: Any) -> AgentLearningInput:
    defaults: dict[str, Any] = {
        "repo": "owner/repo",
        "pr_number": 1,
        "agent_id": "claude-test",
        "kind": "gotcha",
        "title": "Use await before publish",
        "content": "redis token expiry path needs await before publish call",
        "tags": ["redis", "async"],
        "severity": "warn",
        "related_evidence_ids": [],
        "metadata": {},
    }
    defaults.update(overrides)
    return AgentLearningInput(**defaults)


# ===========================================================================
# PRLinkRepo
# ===========================================================================


class TestPRLinkRepo:
    """CRUD + lookup for the (repo, pr_number) → Linear linkage."""

    async def test_upsert_inserts_when_missing(self, pg_pool: asyncpg.Pool) -> None:
        repo = PRLinkRepo(pg_pool)
        link = await repo.upsert(_link_input(), created_by="alice@abhirupghosh.com")
        assert link.repo == "owner/repo"
        assert link.pr_number == 1
        assert link.linear_ticket_id == "NEURA-100"
        assert link.title == "Add widget"
        assert link.metadata == {"qa_status": "pending"}
        assert link.created_by == "alice@abhirupghosh.com"
        assert isinstance(link.id, str)
        assert link.created_at is not None
        assert link.updated_at is not None

    async def test_upsert_updates_when_existing(self, pg_pool: asyncpg.Pool) -> None:
        repo = PRLinkRepo(pg_pool)
        first = await repo.upsert(
            _link_input(linear_ticket_id="NEURA-100"), created_by="alice@abhirupghosh.com"
        )
        second = await repo.upsert(
            _link_input(
                linear_ticket_id="NEURA-200",
                title="Updated title",
                metadata={"qa_status": "passed"},
            ),
            created_by="bob@abhirupghosh.com",  # ignored on update
        )
        assert second.id == first.id, "upsert must reuse the row on conflict"
        assert second.linear_ticket_id == "NEURA-200"
        assert second.title == "Updated title"
        assert second.metadata == {"qa_status": "passed"}
        # Crucially: created_by stays the original on conflict.
        assert second.created_by == "alice@abhirupghosh.com"

    async def test_get_returns_none_for_missing(self, pg_pool: asyncpg.Pool) -> None:
        repo = PRLinkRepo(pg_pool)
        fetched = await repo.get("owner/repo", 999)
        assert fetched is None

    async def test_get_returns_row(self, pg_pool: asyncpg.Pool) -> None:
        repo = PRLinkRepo(pg_pool)
        await repo.upsert(_link_input(), created_by="agent@abhirupghosh.com")
        link = await repo.get("owner/repo", 1)
        assert link is not None
        assert link.linear_ticket_id == "NEURA-100"

    async def test_delete_returns_false_when_missing(self, pg_pool: asyncpg.Pool) -> None:
        repo = PRLinkRepo(pg_pool)
        deleted = await repo.delete("owner/repo", 999)
        assert deleted is False

    async def test_delete_returns_true_after_delete(self, pg_pool: asyncpg.Pool) -> None:
        repo = PRLinkRepo(pg_pool)
        await repo.upsert(_link_input(), created_by="agent@abhirupghosh.com")
        deleted_2 = await repo.delete("owner/repo", 1)
        assert deleted_2 is True
        # And a second delete is now a miss.
        deleted_3 = await repo.delete("owner/repo", 1)
        assert deleted_3 is False

    async def test_list_for_linear_ticket_filters_by_ticket(self, pg_pool: asyncpg.Pool) -> None:
        repo = PRLinkRepo(pg_pool)
        await repo.upsert(
            _link_input(pr_number=1, linear_ticket_id="NEURA-100"),
            created_by="alice@abhirupghosh.com",
        )
        await repo.upsert(
            _link_input(pr_number=2, linear_ticket_id="NEURA-100"),
            created_by="alice@abhirupghosh.com",
        )
        await repo.upsert(
            _link_input(pr_number=3, linear_ticket_id="NEURA-200"),
            created_by="alice@abhirupghosh.com",
        )
        results = await repo.list_for_linear_ticket("NEURA-100")
        assert {r.pr_number for r in results} == {1, 2}
        assert all(r.linear_ticket_id == "NEURA-100" for r in results)


# ===========================================================================
# PREvidenceRepo
# ===========================================================================


class TestPREvidenceRepo:
    """CRUD + paginated list for the evidence table."""

    async def test_insert_populates_row(self, pg_pool: asyncpg.Pool) -> None:
        repo = PREvidenceRepo(pg_pool)
        row = await repo.insert(
            _evidence_input(),
            r2_key="agents/owner/repo/1/claude-test/screenshot/abc123-login.png",
            public_url=None,
            size_bytes=2048,
            checksum_sha256="deadbeef" * 8,
            created_by="agent@abhirupghosh.com",
        )
        assert isinstance(row.id, str)
        assert row.size_bytes == 2048
        assert row.checksum_sha256 == "deadbeef" * 8
        assert row.r2_key.endswith("login.png")
        assert row.public_url is None
        assert row.tags == ["login", "after"]
        assert row.metadata == {"viewport": "390x844"}
        assert row.created_at is not None

    async def test_get_roundtrip(self, pg_pool: asyncpg.Pool) -> None:
        repo = PREvidenceRepo(pg_pool)
        inserted = await repo.insert(
            _evidence_input(),
            r2_key="agents/owner/repo/1/claude-test/screenshot/abc-login.png",
            public_url="https://r2.test/agents/owner/repo/1/claude-test/screenshot/abc-login.png",
            size_bytes=10,
            checksum_sha256="x" * 64,
            created_by="agent@abhirupghosh.com",
        )
        fetched = await repo.get(inserted.id)
        assert fetched is not None
        assert fetched.id == inserted.id
        assert fetched.public_url is not None

    async def test_get_returns_none_for_random_uuid(self, pg_pool: asyncpg.Pool) -> None:
        repo = PREvidenceRepo(pg_pool)
        fetched_2 = await repo.get("00000000-0000-0000-0000-000000000000")
        assert fetched_2 is None

    async def _seed_evidence(self, pg_pool: asyncpg.Pool) -> list[str]:
        """Insert 5 evidence rows, return their ids in insertion order."""
        repo = PREvidenceRepo(pg_pool)
        ids: list[str] = []
        for i in range(5):
            row = await repo.insert(
                _evidence_input(
                    filename=f"shot-{i}.png",
                    kind=("screenshot" if i % 2 == 0 else "video"),
                    agent_id=("claude-test" if i < 3 else "codex-test"),
                    tags=(["after"] if i % 2 == 0 else ["before"]),
                ),
                r2_key=f"agents/owner/repo/1/agent/screenshot/k{i}-shot.png",
                public_url=None,
                size_bytes=100 + i,
                checksum_sha256="a" * 64,
                created_by="agent@abhirupghosh.com",
            )
            ids.append(row.id)
        return ids

    async def test_list_paginates_and_returns_total(self, pg_pool: asyncpg.Pool) -> None:
        await self._seed_evidence(pg_pool)
        repo = PREvidenceRepo(pg_pool)
        page, total = await repo.list(
            repo="owner/repo",
            pr_number=1,
            kind=None,
            agent_id=None,
            tags_any=[],
            limit=2,
            offset=0,
        )
        assert len(page) == 2
        assert total == 5

        page2, total2 = await repo.list(
            repo="owner/repo",
            pr_number=1,
            kind=None,
            agent_id=None,
            tags_any=[],
            limit=2,
            offset=4,
        )
        # Last page — one row only, total unchanged.
        assert len(page2) == 1
        assert total2 == 5

    async def test_list_filters_by_kind(self, pg_pool: asyncpg.Pool) -> None:
        await self._seed_evidence(pg_pool)
        repo = PREvidenceRepo(pg_pool)
        page, total = await repo.list(
            repo="owner/repo",
            pr_number=1,
            kind="video",
            agent_id=None,
            tags_any=[],
            limit=50,
            offset=0,
        )
        # rows at i=1,3 had kind=video
        assert total == 2
        assert all(r.kind == "video" for r in page)

    async def test_list_filters_by_agent_id(self, pg_pool: asyncpg.Pool) -> None:
        await self._seed_evidence(pg_pool)
        repo = PREvidenceRepo(pg_pool)
        page, total = await repo.list(
            repo="owner/repo",
            pr_number=1,
            kind=None,
            agent_id="codex-test",
            tags_any=[],
            limit=50,
            offset=0,
        )
        # rows at i=3,4 had agent_id=codex-test
        assert total == 2
        assert all(r.agent_id == "codex-test" for r in page)

    async def test_list_filters_by_tags_any(self, pg_pool: asyncpg.Pool) -> None:
        await self._seed_evidence(pg_pool)
        repo = PREvidenceRepo(pg_pool)
        page, total = await repo.list(
            repo="owner/repo",
            pr_number=1,
            kind=None,
            agent_id=None,
            tags_any=["before"],
            limit=50,
            offset=0,
        )
        assert total == 2
        for r in page:
            assert "before" in r.tags

    async def test_list_combined_filters_intersect(self, pg_pool: asyncpg.Pool) -> None:
        await self._seed_evidence(pg_pool)
        repo = PREvidenceRepo(pg_pool)
        page, total = await repo.list(
            repo="owner/repo",
            pr_number=1,
            kind="screenshot",
            agent_id="claude-test",
            tags_any=["after"],
            limit=50,
            offset=0,
        )
        # rows at i=0,2 satisfy all three
        assert total == 2
        for r in page:
            assert r.kind == "screenshot"
            assert r.agent_id == "claude-test"
            assert "after" in r.tags

    async def test_delete_returns_row_before_deleting(self, pg_pool: asyncpg.Pool) -> None:
        repo = PREvidenceRepo(pg_pool)
        inserted = await repo.insert(
            _evidence_input(),
            r2_key="agents/owner/repo/1/claude/screenshot/k-deleteme.png",
            public_url=None,
            size_bytes=100,
            checksum_sha256="z" * 64,
            created_by="agent@abhirupghosh.com",
        )
        deleted = await repo.delete(inserted.id)
        assert deleted is not None
        assert deleted.id == inserted.id
        assert deleted.r2_key == inserted.r2_key
        # Now a re-delete is a miss.
        deleted_4 = await repo.delete(inserted.id)
        assert deleted_4 is None
        fetched_3 = await repo.get(inserted.id)
        assert fetched_3 is None


# ===========================================================================
# AgentLearningRepo
# ===========================================================================


class TestAgentLearningRepo:
    """CRUD + full-text search + tag mutation for the learning table."""

    async def test_insert_populates_search_tsv(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        row = await repo.insert(_learning_input(), created_by="agent@abhirupghosh.com")
        # The generated tsvector column is internal — verify directly.
        async with pg_pool.acquire() as conn:
            tsv = await conn.fetchval(
                "SELECT search_tsv IS NOT NULL "
                "FROM agent_workbench.agent_learning WHERE id = $1::uuid",
                row.id,
            )
        assert tsv is True

    async def test_search_with_query_ranks_by_ts_rank(self, pg_pool: asyncpg.Pool) -> None:
        """A relevant row outranks an unrelated row when query is set."""
        repo = AgentLearningRepo(pg_pool)
        # Title-A weighted hit
        relevant = await repo.insert(
            _learning_input(
                title="auth token validation gotcha",
                content=(
                    "the redis token expiry path needs to call await before publish "
                    "to avoid a race during auth failover"
                ),
                tags=["auth", "redis"],
            ),
            created_by="agent@abhirupghosh.com",
        )
        # Unrelated content — must rank below the relevant row.
        await repo.insert(
            _learning_input(
                title="webhook retry logic",
                content="unrelated webhook retry logic for fanout delivery",
                tags=["webhook"],
                pr_number=2,
            ),
            created_by="agent@abhirupghosh.com",
        )
        items, total, ranked_by = await repo.search(LearningSearchQuery(query="auth token"))
        assert ranked_by == "ts_rank"
        assert total == 1 or items[0].id == relevant.id
        # The relevant row comes first.
        assert items[0].id == relevant.id

    async def test_search_without_query_orders_by_recency(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        first = await repo.insert(
            _learning_input(title="first"), created_by="agent@abhirupghosh.com"
        )
        second = await repo.insert(
            _learning_input(title="second"), created_by="agent@abhirupghosh.com"
        )
        items, total, ranked_by = await repo.search(LearningSearchQuery())
        assert ranked_by == "recency"
        assert total == 2
        assert items[0].id == second.id  # most recent first
        assert items[1].id == first.id

    async def test_search_filters_by_tags_any(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        await repo.insert(
            _learning_input(title="auth one", tags=["webhook"]),
            created_by="agent@abhirupghosh.com",
        )
        await repo.insert(
            _learning_input(title="auth two", tags=["redis", "async"]),
            created_by="agent@abhirupghosh.com",
        )
        items, total, _ = await repo.search(LearningSearchQuery(tags_any=["webhook"]))
        assert total == 1
        assert items[0].title == "auth one"

    async def test_search_filters_by_tags_all_is_stricter(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        await repo.insert(
            _learning_input(title="A", tags=["webhook", "auth"]),
            created_by="agent@abhirupghosh.com",
        )
        await repo.insert(
            _learning_input(title="B", tags=["webhook"]),
            created_by="agent@abhirupghosh.com",
        )
        items, total, _ = await repo.search(LearningSearchQuery(tags_all=["webhook", "auth"]))
        assert total == 1
        assert items[0].title == "A"

    async def test_search_combined_query_repo_kind(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        match = await repo.insert(
            _learning_input(
                title="redis token expiry",
                content="needs await before publish",
                kind="gotcha",
            ),
            created_by="agent@abhirupghosh.com",
        )
        await repo.insert(
            _learning_input(
                title="redis token expiry decision",
                content="needs await before publish",
                kind="decision",
            ),
            created_by="agent@abhirupghosh.com",
        )
        items, total, _ = await repo.search(
            LearningSearchQuery(query="redis", kind="gotcha", repo="owner/repo")
        )
        assert total == 1
        assert items[0].id == match.id

    async def test_search_since_filters_old_rows(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        await repo.insert(_learning_input(title="old row"), created_by="agent@abhirupghosh.com")
        future = datetime.now(UTC).replace(year=2100)
        items, total, _ = await repo.search(LearningSearchQuery(since=future))
        assert total == 0
        assert items == []

    async def test_update_tags_is_idempotent(self, pg_pool: asyncpg.Pool) -> None:
        """Adding the same tag twice still results in a single entry.

        The CTE in :meth:`AgentLearningRepo.update_tags` uses
        ``array_agg(DISTINCT t)`` to dedupe the union before writing
        back, so the duplicate add is silently swallowed.
        """
        repo = AgentLearningRepo(pg_pool)
        row = await repo.insert(
            _learning_input(tags=[]),
            created_by="agent@abhirupghosh.com",
        )
        updated = await repo.update_tags(row.id, add_tags=["redis", "redis"], remove_tags=[])
        assert updated is not None
        assert updated.tags.count("redis") == 1

    async def test_update_tags_add_and_remove(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        row = await repo.insert(
            _learning_input(tags=["webhook", "auth"]),
            created_by="agent@abhirupghosh.com",
        )
        updated = await repo.update_tags(row.id, add_tags=["redis"], remove_tags=["auth"])
        assert updated is not None
        assert set(updated.tags) == {"webhook", "redis"}

    async def test_update_tags_missing_row_returns_none(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        result = await repo.update_tags(
            "00000000-0000-0000-0000-000000000000",
            add_tags=["x"],
            remove_tags=[],
        )
        assert result is None

    async def test_list_for_pr_filters_by_kind(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        for kind in ("gotcha", "gotcha", "decision"):
            await repo.insert(
                _learning_input(kind=kind),
                created_by="agent@abhirupghosh.com",
            )
        items, total = await repo.list_for_pr(
            repo="owner/repo",
            pr_number=1,
            kind="gotcha",
            limit=50,
            offset=0,
        )
        assert total == 2
        assert all(r.kind == "gotcha" for r in items)

    async def test_list_for_pr_no_kind_returns_all(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        for _ in range(3):
            await repo.insert(_learning_input(), created_by="agent@abhirupghosh.com")
        items, total = await repo.list_for_pr(
            repo="owner/repo",
            pr_number=1,
            kind=None,
            limit=50,
            offset=0,
        )
        assert total == 3
        assert len(items) == 3

    async def test_get_roundtrip_and_delete(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        row = await repo.insert(_learning_input(), created_by="agent@abhirupghosh.com")
        fetched = await repo.get(row.id)
        assert fetched is not None
        assert fetched.id == row.id

        deleted_5 = await repo.delete(row.id)
        assert deleted_5 is True
        fetched_4 = await repo.get(row.id)
        assert fetched_4 is None
        # Re-delete is a miss.
        deleted_6 = await repo.delete(row.id)
        assert deleted_6 is False

    async def test_get_returns_none_for_random_uuid(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        fetched_5 = await repo.get("00000000-0000-0000-0000-000000000000")
        assert fetched_5 is None


# ===========================================================================
# Cross-repo: empty list yields empty + total=0
# ===========================================================================


class TestEmptyState:
    async def test_evidence_list_empty(self, pg_pool: asyncpg.Pool) -> None:
        repo = PREvidenceRepo(pg_pool)
        items, total = await repo.list(
            repo="nonexistent/repo",
            pr_number=999,
            kind=None,
            agent_id=None,
            tags_any=[],
            limit=10,
            offset=0,
        )
        assert items == []
        assert total == 0

    async def test_learning_list_empty(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        items, total = await repo.list_for_pr(
            repo="nonexistent/repo",
            pr_number=999,
            kind=None,
            limit=10,
            offset=0,
        )
        assert items == []
        assert total == 0

    async def test_learning_search_empty(self, pg_pool: asyncpg.Pool) -> None:
        repo = AgentLearningRepo(pg_pool)
        items, total, ranked_by = await repo.search(
            LearningSearchQuery(query="nothing-matches-this")
        )
        assert items == []
        assert total == 0
        assert ranked_by == "ts_rank"

    async def test_pr_link_list_for_ticket_empty(self, pg_pool: asyncpg.Pool) -> None:
        repo = PRLinkRepo(pg_pool)
        rows = await repo.list_for_linear_ticket("SAI-NEVER-EXISTS")
        assert rows == []
