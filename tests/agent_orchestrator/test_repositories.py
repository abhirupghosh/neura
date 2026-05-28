"""Live-Postgres integration tests for ``neura.agent_orchestrator.repositories``.

Each test connects via the ``pg_pool`` fixture (see :mod:`conftest`)
which bootstraps the ``agent_orchestrator`` schema on first use and
truncates between tests. When no DSN is configured the entire module
skips with a clear message — we refuse to silently green on missing
infrastructure.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest

from neura.agent_orchestrator.errors import (
    ClaimConflictError,
    ClaimReleasedError,
    QuestionAlreadyAnsweredError,
)
from neura.agent_orchestrator.repositories import (
    TicketClaimRepository,
    TicketLearningRepository,
    TicketProgressRepository,
    TicketQuestionRepository,
    TicketRepoRepository,
)

from .conftest import requires_pg

pytestmark = requires_pg


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _new_uuid() -> str:
    return str(uuid.uuid4())


# ===========================================================================
# TicketClaimRepository
# ===========================================================================


class TestTicketClaimRepository:
    async def test_claim_succeeds_when_no_active_claim(self, pg_pool: asyncpg.Pool) -> None:
        repo = TicketClaimRepository(pg_pool)
        user_id = _new_uuid()
        claim = await repo.claim("NEURA-100", user_id)
        assert claim.linear_issue_id == "NEURA-100"
        assert claim.claimed_by_user_id == user_id
        assert claim.released_at is None
        assert claim.claim_ttl_seconds == 1800
        assert claim.metadata == {}
        assert isinstance(claim.claim_token, str)
        # Token should be a valid UUID string.
        uuid.UUID(claim.claim_token)

    async def test_claim_conflict_raises_with_active_metadata(self, pg_pool: asyncpg.Pool) -> None:
        repo = TicketClaimRepository(pg_pool)
        first_user = _new_uuid()
        second_user = _new_uuid()
        first = await repo.claim("NEURA-101", first_user)
        with pytest.raises(ClaimConflictError) as excinfo:
            await repo.claim("NEURA-101", second_user)
        err = excinfo.value
        assert err.linear_issue_id == "NEURA-101"
        assert err.claim_token == first.claim_token
        assert err.claimed_by_user_id == first_user

    async def test_release_frees_slot_for_reclaim(self, pg_pool: asyncpg.Pool) -> None:
        repo = TicketClaimRepository(pg_pool)
        first = await repo.claim("NEURA-102", _new_uuid())
        released = await repo.release(first.claim_token, "manual_release")
        assert released is not None
        assert released.released_at is not None
        assert released.released_reason == "manual_release"

        # Same ticket can be claimed again now that the previous claim
        # is released — the unique partial index only spans active rows.
        new_user = _new_uuid()
        second = await repo.claim("NEURA-102", new_user)
        assert second.claim_token != first.claim_token
        assert second.claimed_by_user_id == new_user

    async def test_release_is_idempotent(self, pg_pool: asyncpg.Pool) -> None:
        repo = TicketClaimRepository(pg_pool)
        claim = await repo.claim("NEURA-102b", _new_uuid())
        first = await repo.release(claim.claim_token, "manual_release")
        assert first is not None
        # Second release returns None — nothing to update.
        second = await repo.release(claim.claim_token, "manual_release")
        assert second is None

    async def test_heartbeat_updates_timestamp(self, pg_pool: asyncpg.Pool) -> None:
        repo = TicketClaimRepository(pg_pool)
        claim = await repo.claim("NEURA-103", _new_uuid())
        # Sleep a hair so the new heartbeat is strictly greater than the
        # initial one — Postgres timestamptz resolution is microseconds.
        await asyncio.sleep(0.01)
        updated = await repo.heartbeat(claim.claim_token)
        assert updated.last_heartbeat_at > claim.last_heartbeat_at

    async def test_heartbeat_on_released_claim_raises(self, pg_pool: asyncpg.Pool) -> None:
        repo = TicketClaimRepository(pg_pool)
        claim = await repo.claim("NEURA-104", _new_uuid())
        await repo.release(claim.claim_token, "manual_release")
        with pytest.raises(ClaimReleasedError):
            await repo.heartbeat(claim.claim_token)

    async def test_reap_stale_releases_past_ttl_claims(self, pg_pool: asyncpg.Pool) -> None:
        repo = TicketClaimRepository(pg_pool)
        fresh = await repo.claim("NEURA-105", _new_uuid(), ttl_seconds=1800)
        stale = await repo.claim("NEURA-106", _new_uuid(), ttl_seconds=60)
        # Hand-roll the stale row's heartbeat into the past so reap
        # picks it up without sleeping for a real minute.
        async with pg_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_orchestrator.ticket_claim "
                "SET last_heartbeat_at = now() - interval '1 hour' "
                "WHERE claim_token = $1::uuid",
                stale.claim_token,
            )
        reaped = await repo.reap_stale()
        assert stale.claim_token in reaped
        assert fresh.claim_token not in reaped
        # The reaped row is now released with the correct reason.
        reread = await repo.get_active_for_issue("NEURA-106")
        assert reread is None

    async def test_get_active_for_issue_returns_none_when_no_claim(
        self, pg_pool: asyncpg.Pool
    ) -> None:
        repo = TicketClaimRepository(pg_pool)
        assert await repo.get_active_for_issue("NEURA-999") is None

    async def test_reap_stale_with_explicit_now(self, pg_pool: asyncpg.Pool) -> None:
        """Passing an explicit ``now`` lets tests be fully deterministic."""
        repo = TicketClaimRepository(pg_pool)
        claim = await repo.claim("NEURA-107", _new_uuid(), ttl_seconds=60)
        # Pretend "now" is two minutes after the heartbeat.
        future = datetime.now(UTC) + timedelta(minutes=2)
        reaped = await repo.reap_stale(now=future)
        assert claim.claim_token in reaped

    async def test_list_all_for_issue_orders_newest_first(self, pg_pool: asyncpg.Pool) -> None:
        """Claim history returns every row (active + released), newest claim first.

        Re-claiming the same ticket inserts a new row because the unique
        partial index ``uq_ticket_claim_active`` only covers
        ``released_at IS NULL``. The history is therefore the natural
        chronological log of every claim attempt against the ticket.
        """
        repo = TicketClaimRepository(pg_pool)
        first = await repo.claim("NEURA-108", _new_uuid())
        await repo.release(first.claim_token, "manual_release")
        second = await repo.claim("NEURA-108", _new_uuid())
        await repo.release(second.claim_token, "workflow_terminal")
        third = await repo.claim("NEURA-108", _new_uuid())
        # third is still active; first and second are released.

        history = await repo.list_all_for_issue("NEURA-108")
        assert len(history) == 3
        # Newest first.
        tokens = [c.claim_token for c in history]
        assert tokens == [third.claim_token, second.claim_token, first.claim_token]
        # Released rows still carry their reason.
        assert history[1].released_reason == "workflow_terminal"
        assert history[2].released_reason == "manual_release"
        # Active row at index 0 has no released_at.
        assert history[0].released_at is None

    async def test_list_all_for_issue_empty_for_unknown_ticket(self, pg_pool: asyncpg.Pool) -> None:
        repo = TicketClaimRepository(pg_pool)
        assert await repo.list_all_for_issue("SAI-DOES-NOT-EXIST") == []

    async def test_list_all_for_issue_respects_limit(self, pg_pool: asyncpg.Pool) -> None:
        repo = TicketClaimRepository(pg_pool)
        for _ in range(3):
            claim = await repo.claim("NEURA-109", _new_uuid())
            await repo.release(claim.claim_token, "manual_release")
        history = await repo.list_all_for_issue("NEURA-109", limit=2)
        assert len(history) == 2


# ===========================================================================
# TicketRepoRepository
# ===========================================================================


class TestTicketRepoRepository:
    async def test_add_list_remove_roundtrip(self, pg_pool: asyncpg.Pool) -> None:
        repo = TicketRepoRepository(pg_pool)
        adder = _new_uuid()
        link_a = await repo.add_repo(
            "NEURA-200", "abhirupghosh/neura", added_by_user_id=adder
        )
        link_b = await repo.add_repo("NEURA-200", "abhirupghosh/frontend")
        assert link_a.repo_full_name == "abhirupghosh/neura"
        assert link_a.added_by_user_id == adder
        assert link_b.added_by_user_id is None

        listed = await repo.list_repos("NEURA-200")
        names = {link.repo_full_name for link in listed}
        assert names == {"abhirupghosh/neura", "abhirupghosh/frontend"}

        removed = await repo.remove_repo("NEURA-200", "abhirupghosh/frontend")
        assert removed is True
        listed_after = await repo.list_repos("NEURA-200")
        assert [link.repo_full_name for link in listed_after] == ["abhirupghosh/neura"]

    async def test_add_repo_is_idempotent(self, pg_pool: asyncpg.Pool) -> None:
        repo = TicketRepoRepository(pg_pool)
        first = await repo.add_repo("NEURA-201", "abhirupghosh/neura")
        second = await repo.add_repo("NEURA-201", "abhirupghosh/neura")
        # Same row each time — id is preserved by the no-op DO UPDATE.
        assert first.id == second.id


# ===========================================================================
# TicketProgressRepository
# ===========================================================================


class TestTicketProgressRepository:
    async def test_append_and_list_for_issue_orders_newest_first(
        self, pg_pool: asyncpg.Pool
    ) -> None:
        progress_repo = TicketProgressRepository(pg_pool)
        agent = _new_uuid()
        first = await progress_repo.append(
            linear_issue_id="NEURA-300",
            agent_user_id=agent,
            summary="Started exploring",
            details=None,
        )
        await asyncio.sleep(0.01)
        second = await progress_repo.append(
            linear_issue_id="NEURA-300",
            agent_user_id=agent,
            summary="Found the bug",
            details="It was a typo in line 42",
            evidence_refs=[{"kind": "pr_evidence", "id": "abc-123"}],
        )
        listed = await progress_repo.list_for_issue("NEURA-300")
        assert [p.id for p in listed] == [second.id, first.id]
        # evidence_refs round-trips JSON cleanly.
        assert listed[0].evidence_refs == [{"kind": "pr_evidence", "id": "abc-123"}]

    async def test_append_without_claim_token(self, pg_pool: asyncpg.Pool) -> None:
        """Progress can be posted on a released ticket (claim_token=None)."""
        progress_repo = TicketProgressRepository(pg_pool)
        row = await progress_repo.append(
            linear_issue_id="NEURA-301",
            agent_user_id=_new_uuid(),
            summary="Final summary on release",
            claim_token=None,
        )
        assert row.claim_token is None

    async def test_latest_for_issue(self, pg_pool: asyncpg.Pool) -> None:
        progress_repo = TicketProgressRepository(pg_pool)
        assert await progress_repo.latest_for_issue("NEURA-999") is None
        agent = _new_uuid()
        await progress_repo.append(
            linear_issue_id="NEURA-302",
            agent_user_id=agent,
            summary="first",
        )
        await asyncio.sleep(0.01)
        second = await progress_repo.append(
            linear_issue_id="NEURA-302",
            agent_user_id=agent,
            summary="second",
        )
        latest = await progress_repo.latest_for_issue("NEURA-302")
        assert latest is not None
        assert latest.id == second.id

    async def test_append_persists_mirror_kwargs(self, pg_pool: asyncpg.Pool) -> None:
        """NEU-4: callers that already know the mirror state can stamp it inline."""
        progress_repo = TicketProgressRepository(pg_pool)
        row = await progress_repo.append(
            linear_issue_id="NEURA-310",
            agent_user_id=_new_uuid(),
            summary="single-shot fan-out",
            slack_thread_ts="1700000000.555",
            slack_channel="D_test",
            linear_comment_id="lc_abc",
            mirrored_to_linear=True,
            mirrored_to_slack=True,
        )
        assert row.slack_thread_ts == "1700000000.555"
        assert row.slack_channel == "D_test"
        assert row.linear_comment_id == "lc_abc"
        assert row.mirrored_to_linear is True
        assert row.mirrored_to_slack is True

    async def test_update_mirror_state_partial_update(self, pg_pool: asyncpg.Pool) -> None:
        """``update_mirror_state`` with NULL kwargs leaves the column untouched."""
        progress_repo = TicketProgressRepository(pg_pool)
        row = await progress_repo.append(
            linear_issue_id="NEURA-311",
            agent_user_id=_new_uuid(),
            summary="start",
            mirrored_to_linear=True,
            linear_comment_id="lc_pre",
        )
        # Touch only the Slack side — Linear flags + comment id stay.
        updated = await progress_repo.update_mirror_state(
            row.id,
            slack_thread_ts="1700000000.777",
            slack_channel="D_partial",
            mirrored_to_slack=True,
        )
        assert updated is not None
        assert updated.slack_thread_ts == "1700000000.777"
        assert updated.slack_channel == "D_partial"
        assert updated.mirrored_to_slack is True
        # Linear side preserved (COALESCE($n, current_column)).
        assert updated.linear_comment_id == "lc_pre"
        assert updated.mirrored_to_linear is True

    async def test_update_mirror_state_unknown_id_returns_none(self, pg_pool: asyncpg.Pool) -> None:
        progress_repo = TicketProgressRepository(pg_pool)
        result = await progress_repo.update_mirror_state(
            _new_uuid(), slack_thread_ts="x", mirrored_to_slack=True
        )
        assert result is None

    async def test_find_recent_slack_thread_within_window(self, pg_pool: asyncpg.Pool) -> None:
        progress_repo = TicketProgressRepository(pg_pool)
        # Create a parent claim row so the FK on claim_token resolves.
        from neura.agent_orchestrator.repositories import TicketClaimRepository

        claim_repo = TicketClaimRepository(pg_pool)
        claim = await claim_repo.claim(
            linear_issue_id="NEURA-312",
            claimed_by_user_id=_new_uuid(),
        )
        await progress_repo.append(
            linear_issue_id="NEURA-312",
            agent_user_id=_new_uuid(),
            summary="parent",
            claim_token=claim.claim_token,
            slack_thread_ts="1700000000.999",
            slack_channel="D_x",
            mirrored_to_slack=True,
        )
        # Same (issue, claim_token) inside window -> found.
        found = await progress_repo.find_recent_slack_thread(
            linear_issue_id="NEURA-312",
            claim_token=claim.claim_token,
            within_seconds=60,
        )
        assert found is not None
        assert found.slack_thread_ts == "1700000000.999"

        # Different claim_token -> not found.
        miss = await progress_repo.find_recent_slack_thread(
            linear_issue_id="NEURA-312",
            claim_token=_new_uuid(),
            within_seconds=60,
        )
        assert miss is None

        # Zero-second window -> not found (row is older than 0s).
        await asyncio.sleep(0.01)
        miss_window = await progress_repo.find_recent_slack_thread(
            linear_issue_id="NEURA-312",
            claim_token=claim.claim_token,
            within_seconds=0,
        )
        assert miss_window is None

        # Free-floating (claim_token=None) lookup is independent.
        await progress_repo.append(
            linear_issue_id="NEURA-313",
            agent_user_id=_new_uuid(),
            summary="ff",
            claim_token=None,
            slack_thread_ts="1700000000.000",
            mirrored_to_slack=True,
        )
        ff = await progress_repo.find_recent_slack_thread(
            linear_issue_id="NEURA-313",
            claim_token=None,
            within_seconds=60,
        )
        assert ff is not None
        assert ff.slack_thread_ts == "1700000000.000"


# ===========================================================================
# TicketQuestionRepository
# ===========================================================================


class TestTicketQuestionRepository:
    async def test_create_then_answer_roundtrip(self, pg_pool: asyncpg.Pool) -> None:
        questions = TicketQuestionRepository(pg_pool)
        question_id = _new_uuid()
        asker = _new_uuid()
        answerer = _new_uuid()
        created = await questions.create(
            question_id=question_id,
            linear_issue_id="NEURA-400",
            asker_user_id=asker,
            prompt="Use shadcn or radix raw?",
            options=[{"value": "shadcn"}, {"value": "radix"}],
        )
        assert created.question_id == question_id
        assert created.answered_at is None

        await questions.set_slack_message_ts(question_id, "1700000000.123456")
        answered = await questions.answer(
            question_id, answer="shadcn", answered_by_user_id=answerer
        )
        assert answered.answer == "shadcn"
        assert answered.answered_at is not None
        assert answered.answered_by_user_id == answerer
        assert answered.slack_message_ts == "1700000000.123456"

    async def test_double_answer_raises(self, pg_pool: asyncpg.Pool) -> None:
        questions = TicketQuestionRepository(pg_pool)
        question_id = _new_uuid()
        await questions.create(
            question_id=question_id,
            linear_issue_id="NEURA-401",
            asker_user_id=_new_uuid(),
            prompt="?",
        )
        await questions.answer(question_id, answer="yes", answered_by_user_id=_new_uuid())
        with pytest.raises(QuestionAlreadyAnsweredError):
            await questions.answer(question_id, answer="no", answered_by_user_id=_new_uuid())

    async def test_list_open_excludes_answered_and_released(self, pg_pool: asyncpg.Pool) -> None:
        questions = TicketQuestionRepository(pg_pool)
        asker = _new_uuid()
        open_q = await questions.create(
            question_id=_new_uuid(),
            linear_issue_id="NEURA-402",
            asker_user_id=asker,
            prompt="Still open",
        )
        answered_q = await questions.create(
            question_id=_new_uuid(),
            linear_issue_id="NEURA-402",
            asker_user_id=asker,
            prompt="Will be answered",
        )
        released_q = await questions.create(
            question_id=_new_uuid(),
            linear_issue_id="NEURA-402",
            asker_user_id=asker,
            prompt="Will be released",
        )
        await questions.answer(answered_q.question_id, answer="x", answered_by_user_id=_new_uuid())
        await questions.release(released_q.question_id, "cancelled")

        listed = await questions.list_open_for_issue("NEURA-402")
        ids = {q.question_id for q in listed}
        assert open_q.question_id in ids
        assert answered_q.question_id not in ids
        assert released_q.question_id not in ids


# ===========================================================================
# TicketLearningRepository
# ===========================================================================


class TestTicketLearningRepository:
    async def test_record_and_recency_search(self, pg_pool: asyncpg.Pool) -> None:
        learnings = TicketLearningRepository(pg_pool)
        agent = _new_uuid()
        await learnings.record(
            linear_issue_id="NEURA-500",
            agent_user_id=agent,
            kind="gotcha",
            body="redis token expiry path needs await before publish call",
            title="Use await before publish",
            tags=["redis", "async"],
            severity="warn",
        )
        await asyncio.sleep(0.01)
        await learnings.record(
            linear_issue_id="NEURA-500",
            agent_user_id=agent,
            kind="decision",
            body="Picked Postgres over Redis for claim ownership",
            title="Postgres for claims",
            tags=["postgres", "claim"],
        )
        rows, ranked_by = await learnings.search(linear_issue_id="NEURA-500")
        assert ranked_by == "recency"
        assert [r.title for r in rows] == ["Postgres for claims", "Use await before publish"]

    async def test_full_text_ranks_relevance_first(self, pg_pool: asyncpg.Pool) -> None:
        learnings = TicketLearningRepository(pg_pool)
        agent = _new_uuid()
        await learnings.record(
            linear_issue_id="NEURA-501",
            agent_user_id=agent,
            kind="reference",
            title="Unrelated note",
            body="Long body that mentions postgres only once.",
        )
        await learnings.record(
            linear_issue_id="NEURA-501",
            agent_user_id=agent,
            kind="decision",
            title="Postgres choice",
            body="postgres postgres postgres atomic claim guarantee",
        )
        rows, ranked_by = await learnings.search(query="postgres", linear_issue_id="NEURA-501")
        assert ranked_by == "ts_rank"
        # The denser-postgres row should rank first.
        assert rows[0].title == "Postgres choice"

    async def test_search_with_tag_filters(self, pg_pool: asyncpg.Pool) -> None:
        learnings = TicketLearningRepository(pg_pool)
        agent = _new_uuid()
        await learnings.record(
            linear_issue_id="NEURA-502",
            agent_user_id=agent,
            kind="pattern",
            body="A",
            tags=["redis"],
        )
        await learnings.record(
            linear_issue_id="NEURA-502",
            agent_user_id=agent,
            kind="pattern",
            body="B",
            tags=["postgres", "ops"],
        )
        await learnings.record(
            linear_issue_id="NEURA-502",
            agent_user_id=agent,
            kind="pattern",
            body="C",
            tags=["postgres", "redis", "ops"],
        )
        # tags_any → row 1 (redis), row 3 (redis).
        any_rows, _ = await learnings.search(linear_issue_id="NEURA-502", tags_any=["redis"])
        assert {r.body for r in any_rows} == {"A", "C"}
        # tags_all → only row 3 has both postgres AND redis.
        all_rows, _ = await learnings.search(
            linear_issue_id="NEURA-502", tags_all=["postgres", "redis"]
        )
        assert {r.body for r in all_rows} == {"C"}
