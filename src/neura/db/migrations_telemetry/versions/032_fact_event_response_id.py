"""Usage-record identity on fact events, for token de-duplication. EXPAND only.

Revision ID: 032_fact_event_response_id
Revises: 031_session_lineage

Why. Claude Code writes one transcript line per content block of a reply and
repeats the reply's full ``usage`` on each, so session token totals counted a
reply up to N times (cache reads above all). Codex re-emits identical
``token_count`` records. ``gen_ai_response_id`` (OTEL ``gen_ai.response.id``)
names the usage record so ingest counts it once, at its per-field maximum
(``neura.telemetry.derivation.dedupe_usage``). Project 035.

What. ``ADD COLUMN gen_ai_response_id TEXT`` on ``telemetry_fact_events``:
nullable, no default, so a catalog-only change on every chunk. No index: the
ingest lookup is per session and rides the existing ``(session_id,
occurred_at)`` index. Existing rows stay NULL until
``scripts/rederive_token_usage.py`` runs (see the project 035 spec).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "032_fact_event_response_id"
down_revision = "031_session_lineage"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT = "5s"
_STATEMENT_TIMEOUT = "60s"


def _bounded(statements: list[str]) -> None:
    op.execute(f"SET lock_timeout = '{_LOCK_TIMEOUT}'")
    op.execute(f"SET statement_timeout = '{_STATEMENT_TIMEOUT}'")
    for statement in statements:
        op.execute(sa.text(statement))
    op.execute("SET lock_timeout = DEFAULT")
    op.execute("SET statement_timeout = DEFAULT")


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    _bounded(["ALTER TABLE telemetry_fact_events ADD COLUMN IF NOT EXISTS gen_ai_response_id TEXT"])


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    _bounded(["ALTER TABLE telemetry_fact_events DROP COLUMN IF EXISTS gen_ai_response_id"])
