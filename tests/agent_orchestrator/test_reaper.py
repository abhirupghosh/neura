"""Tests for ``neura.agent_orchestrator.reaper.run_reaper`` + repo sweep."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest

from neura.agent_orchestrator.reaper import run_reaper
from neura.agent_orchestrator.repositories import TicketClaimRepository

from .conftest import requires_pg

pytestmark = [pytest.mark.asyncio, requires_pg]


_USER = str(uuid.UUID("33333333-3333-3333-3333-333333333333"))


async def _seed_claim(
    pool: asyncpg.Pool, *, linear_issue_id: str, heartbeat_age_seconds: int, ttl_seconds: int
) -> str:
    """Insert a claim with a backdated ``last_heartbeat_at``."""
    aged = datetime.now(UTC) - timedelta(seconds=heartbeat_age_seconds)
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "INSERT INTO agent_orchestrator.ticket_claim "
            "(linear_issue_id, claimed_by_user_id, claim_ttl_seconds, last_heartbeat_at) "
            "VALUES ($1, $2::uuid, $3, $4) "
            "RETURNING claim_token",
            linear_issue_id,
            _USER,
            ttl_seconds,
            aged,
        )
    return str(row["claim_token"])


class TestReapStaleRepo:
    async def test_reaps_past_ttl(self, pg_pool: asyncpg.Pool) -> None:
        """Claim whose heartbeat is older than ``claim_ttl_seconds`` is reaped."""
        token = await _seed_claim(
            pg_pool,
            linear_issue_id="NEU-REAP-1",
            heartbeat_age_seconds=2000,
            ttl_seconds=1800,
        )
        repo = TicketClaimRepository(pg_pool)
        released = await repo.reap_stale()
        assert token in released
        async with pg_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT released_at, released_reason FROM agent_orchestrator.ticket_claim "
                "WHERE claim_token = $1::uuid",
                token,
            )
        assert row["released_at"] is not None
        assert row["released_reason"] == "heartbeat_timeout"

    async def test_fresh_claim_not_reaped(self, pg_pool: asyncpg.Pool) -> None:
        token = await _seed_claim(
            pg_pool,
            linear_issue_id="NEU-REAP-2",
            heartbeat_age_seconds=10,
            ttl_seconds=1800,
        )
        repo = TicketClaimRepository(pg_pool)
        released = await repo.reap_stale()
        assert token not in released


class TestRunReaperLoop:
    async def test_loop_invokes_repo(self, pg_pool: asyncpg.Pool) -> None:
        """``run_reaper`` ticks at least once and releases stale claims."""
        token = await _seed_claim(
            pg_pool,
            linear_issue_id="NEU-REAP-LOOP-1",
            heartbeat_age_seconds=3600,
            ttl_seconds=1800,
        )
        task = asyncio.create_task(run_reaper(pg_pool, interval_seconds=1))
        # Give the loop time for at least one sweep.
        await asyncio.sleep(0.05)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        async with pg_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT released_reason FROM agent_orchestrator.ticket_claim "
                "WHERE claim_token = $1::uuid",
                token,
            )
        assert row["released_reason"] == "heartbeat_timeout"

    async def test_invalid_interval_rejected(self, pg_pool: asyncpg.Pool) -> None:
        with pytest.raises(ValueError):
            await run_reaper(pg_pool, interval_seconds=0)
