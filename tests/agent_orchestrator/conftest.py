"""Shared fixtures for the agent-orchestrator test suite (project 013 PR 1).

Tests connect to a live Postgres via the same DSN-resolution chain as
agent-workbench: ``AGENT_ORCHESTRATOR_TEST_DATABASE_URL`` →
``AGENT_WORKBENCH_TEST_DATABASE_URL`` →
``AGENT_WORKBENCH_DATABASE_URL`` → ``DESIGN_SYSTEM_DATABASE_URL``.

The fixture bootstraps the ``agent_orchestrator`` schema from the same
DDL the Alembic migration emits (kept as a single inlined SQL string so
tests stay independent of the Alembic toolchain). Tables are truncated
between tests so each test sees an empty schema.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator

import asyncpg
import pytest
import pytest_asyncio


def _resolve_test_dsn() -> str | None:
    for key in (
        "AGENT_ORCHESTRATOR_TEST_DATABASE_URL",
        "AGENT_WORKBENCH_TEST_DATABASE_URL",
        "AGENT_WORKBENCH_DATABASE_URL",
        "DESIGN_SYSTEM_DATABASE_URL",
    ):
        v = os.environ.get(key)
        if v:
            return v
    return None


_DSN = _resolve_test_dsn()


requires_pg = pytest.mark.skipif(
    _DSN is None,
    reason=(
        "Agent-orchestrator integration tests require a Postgres DSN. "
        "Set AGENT_ORCHESTRATOR_TEST_DATABASE_URL, "
        "AGENT_WORKBENCH_TEST_DATABASE_URL, AGENT_WORKBENCH_DATABASE_URL, "
        "or DESIGN_SYSTEM_DATABASE_URL to opt in."
    ),
)


_TABLES = (
    "agent_orchestrator.ticket_learning",
    "agent_orchestrator.ticket_question",
    "agent_orchestrator.ticket_progress",
    "agent_orchestrator.ticket_repos",
    "agent_orchestrator.ticket_claim",
)


# Schema bootstrap kept inline so the test fixture does not depend on
# Alembic. Mirrors the DDL emitted by migration 037_agent_orchestrator.
_BOOTSTRAP_SQL = """
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE SCHEMA IF NOT EXISTS agent_orchestrator;

CREATE TABLE IF NOT EXISTS agent_orchestrator.ticket_claim (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID,
    ticket_id     TEXT NOT NULL,
    claim_token         UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    claimed_by_user_id  UUID NOT NULL,
    claimed_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_heartbeat_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    released_at         TIMESTAMPTZ,
    released_reason     TEXT,
    claim_ttl_seconds   INTEGER NOT NULL DEFAULT 1800,
    metadata            JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT ck_ticket_claim_released_reason CHECK (
        released_reason IS NULL OR released_reason IN (
            'manual_release','heartbeat_timeout','workflow_terminal','client_disconnect'
        )
    )
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ticket_claim_active
    ON agent_orchestrator.ticket_claim (ticket_id)
    WHERE released_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_ticket_claim_issue
    ON agent_orchestrator.ticket_claim (ticket_id);
CREATE INDEX IF NOT EXISTS idx_ticket_claim_heartbeat
    ON agent_orchestrator.ticket_claim (last_heartbeat_at)
    WHERE released_at IS NULL;

CREATE TABLE IF NOT EXISTS agent_orchestrator.ticket_repos (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id   TEXT NOT NULL,
    repo_full_name    TEXT NOT NULL,
    added_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    added_by_user_id  UUID,
    CONSTRAINT uq_ticket_repos_issue_repo UNIQUE (ticket_id, repo_full_name)
);
CREATE INDEX IF NOT EXISTS idx_ticket_repos_issue
    ON agent_orchestrator.ticket_repos (ticket_id);

CREATE TABLE IF NOT EXISTS agent_orchestrator.ticket_progress (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_token         UUID REFERENCES agent_orchestrator.ticket_claim(claim_token)
                          ON DELETE SET NULL,
    ticket_id     TEXT NOT NULL,
    agent_user_id       UUID NOT NULL,
    summary             TEXT NOT NULL,
    details             TEXT,
    evidence_refs       JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Migration 038: mirror state for Linear comment + Slack DM fan-out
    slack_thread_ts     TEXT,
    slack_channel       TEXT,
    linear_comment_id   TEXT,
    mirrored_to_linear  BOOLEAN NOT NULL DEFAULT false,
    mirrored_to_slack   BOOLEAN NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS idx_ticket_progress_issue_recent
    ON agent_orchestrator.ticket_progress (ticket_id, created_at DESC);

CREATE TABLE IF NOT EXISTS agent_orchestrator.ticket_question (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    question_id           UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    claim_token           UUID REFERENCES agent_orchestrator.ticket_claim(claim_token)
                            ON DELETE SET NULL,
    ticket_id       TEXT NOT NULL,
    asker_user_id         UUID NOT NULL,
    prompt                TEXT NOT NULL,
    options               JSONB,
    slack_message_ts      TEXT,
    answered_at           TIMESTAMPTZ,
    answer                TEXT,
    answered_by_user_id   UUID,
    released_at           TIMESTAMPTZ,
    released_reason       TEXT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_ticket_question_issue
    ON agent_orchestrator.ticket_question (ticket_id);
CREATE INDEX IF NOT EXISTS idx_ticket_question_open
    ON agent_orchestrator.ticket_question (created_at)
    WHERE answered_at IS NULL;

CREATE TABLE IF NOT EXISTS agent_orchestrator.ticket_learning (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id   TEXT NOT NULL,
    agent_user_id     UUID NOT NULL,
    kind              TEXT NOT NULL,
    severity          TEXT NOT NULL DEFAULT 'info',
    title             TEXT,
    body              TEXT NOT NULL,
    tags              TEXT[] NOT NULL DEFAULT '{}'::text[],
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    tsv               TSVECTOR
                      GENERATED ALWAYS AS (
                        setweight(to_tsvector('english', coalesce(title,'')), 'A') ||
                        setweight(to_tsvector('english', coalesce(body,'')),  'B')
                      ) STORED,
    CONSTRAINT ck_ticket_learning_kind CHECK (
        kind IN ('root_cause','pattern','surprise','gotcha','decision','reference')
    ),
    CONSTRAINT ck_ticket_learning_severity CHECK (
        severity IN ('info','warn','blocker')
    )
);
CREATE INDEX IF NOT EXISTS idx_ticket_learning_tsv
    ON agent_orchestrator.ticket_learning USING GIN (tsv);
CREATE INDEX IF NOT EXISTS idx_ticket_learning_issue_recent
    ON agent_orchestrator.ticket_learning (ticket_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ticket_learning_tags
    ON agent_orchestrator.ticket_learning USING GIN (tags);

# Phase C: rename linear_issue_id → ticket_id when bootstrapping against
# a DB that still has the pre-067 column name (CREATE IF NOT EXISTS is a no-op).
DO $upgrade$
BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'agent_orchestrator'
      AND table_name = 'ticket_claim'
      AND column_name = 'linear_issue_id'
  ) THEN
    ALTER TABLE agent_orchestrator.ticket_claim RENAME COLUMN linear_issue_id TO ticket_id;
  END IF;
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'agent_orchestrator'
      AND table_name = 'ticket_repos'
      AND column_name = 'linear_issue_id'
  ) THEN
    ALTER TABLE agent_orchestrator.ticket_repos RENAME COLUMN linear_issue_id TO ticket_id;
  END IF;
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'agent_orchestrator'
      AND table_name = 'ticket_progress'
      AND column_name = 'linear_issue_id'
  ) THEN
    ALTER TABLE agent_orchestrator.ticket_progress RENAME COLUMN linear_issue_id TO ticket_id;
  END IF;
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'agent_orchestrator'
      AND table_name = 'ticket_question'
      AND column_name = 'linear_issue_id'
  ) THEN
    ALTER TABLE agent_orchestrator.ticket_question RENAME COLUMN linear_issue_id TO ticket_id;
  END IF;
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'agent_orchestrator'
      AND table_name = 'ticket_learning'
      AND column_name = 'linear_issue_id'
  ) THEN
    ALTER TABLE agent_orchestrator.ticket_learning RENAME COLUMN linear_issue_id TO ticket_id;
  END IF;
END
$upgrade$;
"""


async def _register_codecs(conn: asyncpg.Connection) -> None:
    """Match the production pool's JSON codec registration."""
    await conn.set_type_codec(
        "jsonb",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )
    await conn.set_type_codec(
        "json",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )


_SCHEMA_INSTALLED = False


@pytest_asyncio.fixture()
async def pg_pool() -> AsyncIterator[asyncpg.Pool]:
    """A per-test asyncpg pool against the configured test Postgres.

    Bootstraps the ``agent_orchestrator`` schema on first use; truncates
    its tables before and after each test so a crashed test cannot leak
    state into the next.
    """
    global _SCHEMA_INSTALLED
    if _DSN is None:
        pytest.skip("no Postgres DSN configured for agent-orchestrator tests")

    pool = await asyncpg.create_pool(dsn=_DSN, min_size=1, max_size=4, init=_register_codecs)
    try:
        if not _SCHEMA_INSTALLED:
            async with pool.acquire() as conn:
                await conn.execute(_BOOTSTRAP_SQL)
            _SCHEMA_INSTALLED = True
        async with pool.acquire() as conn:
            await conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
        yield pool
    finally:
        try:
            async with pool.acquire() as conn:
                await conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
        finally:
            await pool.close()
