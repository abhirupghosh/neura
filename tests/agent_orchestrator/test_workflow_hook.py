"""Tests for :mod:`neura.agent_orchestrator.workflow_hook`.

Live-Postgres tests for ADR-0017 §Decision 5: terminal workflow
transitions auto-release any active claim with
``released_reason='workflow_terminal'``. Non-terminal transitions and
no-active-claim paths are validated as silent no-ops.
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg

from neura.agent_orchestrator.repositories import TicketClaimRepository
from neura.agent_orchestrator.workflow_hook import (
    TERMINAL_STATES,
    on_workflow_state_transition,
)

from .conftest import requires_pg

pytestmark = requires_pg


_USER_ID = str(uuid.UUID("44444444-4444-4444-4444-444444444444"))


class TestTerminalStates:
    def test_terminal_set_matches_adr(self) -> None:
        assert frozenset({"completed", "canceled"}) == TERMINAL_STATES


class TestTransitions:
    async def test_completed_releases_active_claim(self, pg_pool: asyncpg.Pool) -> None:
        issue = "NEU-WF-completed"
        claim_repo = TicketClaimRepository(pg_pool)
        await claim_repo.claim(linear_issue_id=issue, claimed_by_user_id=_USER_ID)

        released = await on_workflow_state_transition(
            linear_issue_id=issue,
            new_state_type="completed",
            old_state_type="started",
            pool=pg_pool,
        )
        assert released is True

        # The claim row should now be soft-released with workflow_terminal.
        async with pg_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT released_at, released_reason "
                "FROM agent_orchestrator.ticket_claim "
                "WHERE linear_issue_id = $1",
                issue,
            )
        assert row is not None
        assert row["released_at"] is not None
        assert row["released_reason"] == "workflow_terminal"

    async def test_canceled_releases_active_claim(self, pg_pool: asyncpg.Pool) -> None:
        issue = "NEU-WF-canceled"
        claim_repo = TicketClaimRepository(pg_pool)
        await claim_repo.claim(linear_issue_id=issue, claimed_by_user_id=_USER_ID)

        released = await on_workflow_state_transition(
            linear_issue_id=issue,
            new_state_type="canceled",
            pool=pg_pool,
        )
        assert released is True

    async def test_non_terminal_is_noop(self, pg_pool: asyncpg.Pool) -> None:
        issue = "NEU-WF-noop"
        claim_repo = TicketClaimRepository(pg_pool)
        await claim_repo.claim(linear_issue_id=issue, claimed_by_user_id=_USER_ID)

        for new_state in ("triage", "backlog", "unstarted", "started", "in_review"):
            released = await on_workflow_state_transition(
                linear_issue_id=issue,
                new_state_type=new_state,
                pool=pg_pool,
            )
            assert released is False, f"state {new_state} should not release"

        # Claim still active.
        active = await claim_repo.get_active_for_issue(issue)
        assert active is not None
        assert active.released_at is None

    async def test_no_active_claim_is_noop(self, pg_pool: asyncpg.Pool) -> None:
        released = await on_workflow_state_transition(
            linear_issue_id="NEU-WF-nobody",
            new_state_type="completed",
            pool=pg_pool,
        )
        assert released is False

    async def test_already_released_is_noop(self, pg_pool: asyncpg.Pool) -> None:
        issue = "NEU-WF-already-released"
        claim_repo = TicketClaimRepository(pg_pool)
        claim = await claim_repo.claim(linear_issue_id=issue, claimed_by_user_id=_USER_ID)
        await claim_repo.release(claim.claim_token, "manual_release")

        released = await on_workflow_state_transition(
            linear_issue_id=issue,
            new_state_type="completed",
            pool=pg_pool,
        )
        assert released is False


class TestPoolResolution:
    async def test_pool_arg_takes_precedence(self, pg_pool: asyncpg.Pool) -> None:
        # Even when the module-level get_pool would fail, an explicit
        # pool kwarg should be used directly. We don't have a way to
        # break the module-level pool inline here, so this just asserts
        # the explicit-pool path returns the correct sentinel for a
        # missing claim.
        released = await on_workflow_state_transition(
            linear_issue_id="NEU-WF-pool",
            new_state_type="completed",
            pool=pg_pool,
        )
        assert released is False


# Used to make sure imports are exercised even when no test calls them
# directly (defensive against import-time regressions).
_ = TERMINAL_STATES
_unused: Any = None
