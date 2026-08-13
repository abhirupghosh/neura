"""Schema + backfill sanity checks for Alembic 044_workbench_consolidation.

Approach: rather than spinning up the Alembic CLI inside a unit test
(which requires a clean DB and DBURL plumbing), the live-Postgres
conftest already bootstraps the same DDL the migration emits. These
tests verify:

1. **Schema shape** -- the new tables exist with the expected columns
   and constraints (CHECK + partial unique indexes).
2. **Backfill semantics on a representative dataset** -- we hand-seed
   rows in the four legacy tables, then run the SAME backfill INSERTs
   the migration emits, then count rows in the new tables. This proves
   the SQL is well-formed and the dropped-NULL-linear-ticket-id row
   accounting matches expectations.

The full Alembic upgrade / downgrade round-trip is covered by the live
``alembic upgrade head`` job in CI; the SQL pulled out below is the
exact text the migration uses.
"""

from __future__ import annotations

from typing import Any

import asyncpg
import pytest

from .conftest import requires_pg

pytestmark = requires_pg


# ---------------------------------------------------------------------------
# Schema shape
# ---------------------------------------------------------------------------


class TestSchemaShape:
    async def test_learning_table_columns(self, pg_pool: asyncpg.Pool) -> None:
        async with pg_pool.acquire() as conn:
            cols = await conn.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'agent_workbench' AND table_name = 'learning' "
                "ORDER BY ordinal_position"
            )
        names = [c["column_name"] for c in cols]
        for required in (
            "id",
            "linear_issue_id",
            "repo",
            "pr_number",
            "agent_id",
            "kind",
            "severity",
            "title",
            "body",
            "tags",
            "related_evidence_ids",
            "metadata",
            "created_by",
            "created_at",
            "updated_at",
            "search_tsv",
        ):
            assert required in names, f"missing {required}; got {names}"

    async def test_link_table_columns(self, pg_pool: asyncpg.Pool) -> None:
        async with pg_pool.acquire() as conn:
            cols = await conn.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'agent_workbench' AND table_name = 'link' "
                "ORDER BY ordinal_position"
            )
        names = [c["column_name"] for c in cols]
        for required in (
            "id",
            "linear_issue_id",
            "repo",
            "pr_number",
            "title",
            "branch",
            "base_branch",
            "pr_url",
            "pr_state",
            "metadata",
            "created_by",
            "created_at",
            "updated_at",
        ):
            assert required in names

    async def test_learning_scope_check_enforced(self, pg_pool: asyncpg.Pool) -> None:
        async with pg_pool.acquire() as conn:
            with pytest.raises(asyncpg.PostgresError):
                # Neither linear_issue_id nor repo set -- CHECK should reject.
                await conn.execute(
                    "INSERT INTO agent_workbench.learning "
                    "(agent_id, kind, body) VALUES ('a', 'reference', 'b')"
                )

    async def test_link_uniqueness_partials(self, pg_pool: asyncpg.Pool) -> None:
        async with pg_pool.acquire() as conn:
            # First ticket↔repo link -- OK.
            await conn.execute(
                "INSERT INTO agent_workbench.link (linear_issue_id, repo) VALUES ('NEURA-1', 'o/r')"
            )
            # Duplicate ticket↔repo -- partial unique index rejects.
            with pytest.raises(asyncpg.PostgresError):
                await conn.execute(
                    "INSERT INTO agent_workbench.link "
                    "(linear_issue_id, repo) VALUES ('NEURA-1', 'o/r')"
                )
            # PR link with same (linear_issue_id, repo) but a pr_number -- OK
            # (the partial index only covers pr_number IS NULL).
            await conn.execute(
                "INSERT INTO agent_workbench.link "
                "(linear_issue_id, repo, pr_number) VALUES ('NEURA-1', 'o/r', 42)"
            )
            # Duplicate PR -- the OTHER partial unique index rejects.
            with pytest.raises(asyncpg.PostgresError):
                await conn.execute(
                    "INSERT INTO agent_workbench.link "
                    "(linear_issue_id, repo, pr_number) VALUES ('NEURA-2', 'o/r', 42)"
                )


class TestEvidenceGithubCommentSchema:
    async def test_partial_unique_indexes_and_checks(self, pg_pool: asyncpg.Pool) -> None:
        async with pg_pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO agent_workbench.evidence_github_comment "
                "(repo, target_kind, pr_number, github_comment_id) "
                "VALUES ('o/r', 'github_pr', 1, '10')"
            )
            with pytest.raises(asyncpg.PostgresError):
                await conn.execute(
                    "INSERT INTO agent_workbench.evidence_github_comment "
                    "(repo, target_kind, pr_number, github_comment_id) "
                    "VALUES ('o/r', 'github_pr', 1, '11')"
                )
            await conn.execute(
                "INSERT INTO agent_workbench.evidence_github_comment "
                "(repo, target_kind, issue_number, github_comment_id) "
                "VALUES ('o/r', 'github_issue', 1, '20')"
            )
            with pytest.raises(asyncpg.PostgresError):
                await conn.execute(
                    "INSERT INTO agent_workbench.evidence_github_comment "
                    "(repo, target_kind, issue_number) "
                    "VALUES ('o/r', 'github_issue', 1)"
                )
            with pytest.raises(asyncpg.PostgresError):
                await conn.execute(
                    "INSERT INTO agent_workbench.evidence_github_comment "
                    "(repo, target_kind, pr_number, issue_number) "
                    "VALUES ('o/r', 'github_pr', 2, 9)"
                )


# ---------------------------------------------------------------------------
# Backfill row-count parity
# ---------------------------------------------------------------------------


# Mirror of the migration's backfill blocks, run against an already-seeded
# legacy dataset. Same SQL the migration emits.
_BACKFILL_LEARNING_FROM_ORCH = """
INSERT INTO agent_workbench.learning (
    id, linear_issue_id, repo, pr_number, agent_id,
    kind, severity, title, body, tags,
    related_evidence_ids, metadata, created_by,
    created_at, updated_at
)
SELECT
    id, linear_issue_id, NULL::text, NULL::integer,
    agent_user_id::text, kind, severity, title, body, tags,
    '{}'::uuid[], '{}'::jsonb, NULL::text, created_at, created_at
FROM agent_orchestrator.ticket_learning
ON CONFLICT (id) DO NOTHING;
"""

_BACKFILL_LEARNING_FROM_WB = """
INSERT INTO agent_workbench.learning (
    id, linear_issue_id, repo, pr_number, agent_id,
    kind, severity, title, body, tags,
    related_evidence_ids, metadata, created_by,
    created_at, updated_at
)
SELECT
    id, NULL::text, repo, pr_number, agent_id, kind,
    COALESCE(severity, 'info'), title, content, tags,
    related_evidence_ids, metadata, created_by, created_at, updated_at
FROM agent_workbench.agent_learning
ON CONFLICT (id) DO NOTHING;
"""

_BACKFILL_LINK_FROM_TICKETREPOS = """
INSERT INTO agent_workbench.link (
    id, linear_issue_id, repo, pr_number, title, branch,
    base_branch, pr_url, pr_state, metadata, created_by, created_at, updated_at
)
SELECT
    id, linear_issue_id, repo_full_name, NULL::integer, NULL::text, NULL::text,
    'main', NULL::text, NULL::text, '{}'::jsonb,
    added_by_user_id::text, added_at, added_at
FROM agent_orchestrator.ticket_repos
ON CONFLICT DO NOTHING;
"""

_BACKFILL_LINK_FROM_PRLINK = """
INSERT INTO agent_workbench.link (
    id, linear_issue_id, repo, pr_number, title, branch,
    base_branch, pr_url, pr_state, metadata, created_by, created_at, updated_at
)
SELECT
    id, linear_ticket_id, repo, pr_number, title, branch,
    COALESCE(base_branch, 'main'), pr_url, pr_state, metadata,
    created_by, created_at, updated_at
FROM agent_workbench.pr_link
WHERE linear_ticket_id IS NOT NULL
ON CONFLICT DO NOTHING;
"""


async def _seed_legacy_data(conn: Any) -> None:
    """Seed every legacy table with a representative row mix."""
    # ticket_learning -- two rows.
    await conn.execute(
        "INSERT INTO agent_orchestrator.ticket_learning "
        "(linear_issue_id, agent_user_id, kind, body, severity) "
        "VALUES "
        "('NEURA-100', '11111111-1111-1111-1111-111111111111', 'gotcha', 'b1', 'warn'),"
        "('NEURA-101', '11111111-1111-1111-1111-111111111111', 'pattern', 'b2', 'info')"
    )
    # agent_learning -- two rows (one ties to a PR, one is repo-wide).
    await conn.execute(
        "INSERT INTO agent_workbench.agent_learning "
        "(repo, pr_number, agent_id, kind, title, content) VALUES "
        "('abhirupghosh/neura', 42, 'agent-1', 'gotcha', 't1', 'c1'),"
        "('abhirupghosh/neura', NULL, 'agent-1', 'pattern', 't2', 'c2')"
    )
    # ticket_repos -- two rows.
    await conn.execute(
        "INSERT INTO agent_orchestrator.ticket_repos "
        "(linear_issue_id, repo_full_name) VALUES "
        "('NEURA-100', 'abhirupghosh/neura'),"
        "('NEURA-101', 'abhirupghosh/neura')"
    )
    # pr_link -- two rows. One with linear_ticket_id, one without.
    await conn.execute(
        "INSERT INTO agent_workbench.pr_link "
        "(repo, pr_number, linear_ticket_id, title) VALUES "
        "('abhirupghosh/neura', 42, 'NEURA-100', 'feat: x'),"
        "('abhirupghosh/neura', 99, NULL, 'orphan PR')"
    )


class TestBackfill:
    async def test_learning_backfill_count_parity(self, pg_pool: asyncpg.Pool) -> None:
        async with pg_pool.acquire() as conn:
            await _seed_legacy_data(conn)
            await conn.execute(_BACKFILL_LEARNING_FROM_ORCH)
            await conn.execute(_BACKFILL_LEARNING_FROM_WB)
            new_count = await conn.fetchval("SELECT COUNT(*) FROM agent_workbench.learning")
            ticket_count = await conn.fetchval(
                "SELECT COUNT(*) FROM agent_orchestrator.ticket_learning"
            )
            pr_count = await conn.fetchval("SELECT COUNT(*) FROM agent_workbench.agent_learning")
            assert new_count == ticket_count + pr_count == 4

    async def test_learning_backfill_preserves_scope(self, pg_pool: asyncpg.Pool) -> None:
        async with pg_pool.acquire() as conn:
            await _seed_legacy_data(conn)
            await conn.execute(_BACKFILL_LEARNING_FROM_ORCH)
            await conn.execute(_BACKFILL_LEARNING_FROM_WB)
            ticket_scoped = await conn.fetchval(
                "SELECT COUNT(*) FROM agent_workbench.learning "
                "WHERE linear_issue_id IS NOT NULL AND repo IS NULL"
            )
            pr_scoped = await conn.fetchval(
                "SELECT COUNT(*) FROM agent_workbench.learning "
                "WHERE repo IS NOT NULL AND linear_issue_id IS NULL"
            )
            assert ticket_scoped == 2
            assert pr_scoped == 2

    async def test_link_backfill_drops_orphan_pr_link(self, pg_pool: asyncpg.Pool) -> None:
        async with pg_pool.acquire() as conn:
            await _seed_legacy_data(conn)
            await conn.execute(_BACKFILL_LINK_FROM_TICKETREPOS)
            await conn.execute(_BACKFILL_LINK_FROM_PRLINK)
            new_count = await conn.fetchval("SELECT COUNT(*) FROM agent_workbench.link")
            # 2 ticket_repos + 1 PR link (the orphan with NULL ticket id is
            # intentionally dropped by the migration).
            assert new_count == 3
            # The orphan PR (pr_number=99) must NOT be in the new table.
            orphan = await conn.fetchval(
                "SELECT COUNT(*) FROM agent_workbench.link WHERE pr_number = 99"
            )
            assert orphan == 0

    async def test_link_backfill_is_idempotent(self, pg_pool: asyncpg.Pool) -> None:
        """Running the backfill twice should not duplicate rows -- the
        unique partial indexes (uq_link_ticket_repo + uq_link_pr)
        guarantee ON CONFLICT DO NOTHING is a no-op on re-runs.
        """
        async with pg_pool.acquire() as conn:
            await _seed_legacy_data(conn)
            await conn.execute(_BACKFILL_LINK_FROM_TICKETREPOS)
            await conn.execute(_BACKFILL_LINK_FROM_PRLINK)
            after_first = await conn.fetchval("SELECT COUNT(*) FROM agent_workbench.link")
            await conn.execute(_BACKFILL_LINK_FROM_TICKETREPOS)
            await conn.execute(_BACKFILL_LINK_FROM_PRLINK)
            after_second = await conn.fetchval("SELECT COUNT(*) FROM agent_workbench.link")
            assert after_first == after_second
