"""Initial telemetry schema on the dedicated Timescale instance (NEURA-646).

Ports the schema first landed in ``053_telemetry_ingestion`` on the main
Neura Postgres into the dedicated Timescale instance
(``neura-telemetry-db.railway.internal:5432``) so subsequent phases of
the analytics substrate (NEURA-645 / Phases 2-7) can layer fact tables,
continuous aggregates, and per-tenant retention on top without
contending with the main app's connection budget or load profile.

Cross-DB delta vs. migration 053:

* **users FK removed.** ``telemetry_devices.user_id`` and
  ``telemetry_sessions.user_id`` keep their column type / shape but no
  longer carry a foreign key constraint — the canonical ``users`` table
  lives in the main Neura Postgres and Postgres has no cross-database
  FK. ``user_id`` becomes a logical reference; on user delete, the
  ingestion layer is responsible for cascading. The trade-off was
  weighed in ADR 0023: the alternative (logical replication of
  ``users`` into the telemetry DB) doubles ops complexity for a clean-up
  edge case that's currently a manual action.
* **Schema-identical otherwise.** All CHECK constraints, indexes,
  UNIQUE constraints, defaults, and column types are byte-for-byte
  identical to migration 053. The repository SQL doesn't need to know
  it's talking to a different DB instance.
* **Timescale extension assumed available** (pre-loaded via the
  ``timescale/timescaledb:latest-pg17`` image). We do **not** convert
  ``telemetry_events`` into a hypertable in this migration — Phase 1
  is a pure relocate. Hypertable conversion + compression policy land
  in a follow-up Phase 2 migration so we can roll back the move
  cleanly if anything regresses post-cutover.

PGDATA gotcha documented in ADR 0023: Railway's volume mount has a
``lost+found`` directory by default, so ``initdb`` refuses to populate
the mount root. The Timescale container is configured with
``PGDATA=/var/lib/postgresql/data/pgdata`` (a sub-directory of the
mount) — that workaround belongs to the infra layer; this migration
just runs against the prepared instance.

Postgres-only — guarded by ``_is_postgres()`` so a sqlite test harness
silently skips the structural DDL.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "001"
down_revision = None
branch_labels = None
depends_on = None

_TOOLS = ("claude", "codex")
_EVENT_TYPES = (
    "user_message",
    "assistant_message",
    "system_message",
    "tool_call",
    "tool_result",
    "subagent_spawn",
    "permission_mode_change",
    "plan_update",
    "interruption",
    "agent_question",
    "hook_event",
    "tool_denial",
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    if not _is_postgres():
        return

    # pgcrypto powers ``gen_random_uuid()`` for the UUID PK defaults.
    # Idempotent so re-running against a partially-migrated DB is safe.
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")

    # ------------------------------------------------------------------
    # telemetry_devices
    # ------------------------------------------------------------------
    op.create_table(
        "telemetry_devices",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("hostname", sa.Text(), nullable=False),
        sa.Column("os", sa.Text(), nullable=True),
        sa.Column("daemon_version", sa.Text(), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "user_id",
            "hostname",
            name="uq_telemetry_devices_user_hostname",
        ),
    )
    op.create_index(
        "ix_telemetry_devices_user",
        "telemetry_devices",
        ["user_id"],
    )

    # ------------------------------------------------------------------
    # telemetry_sessions
    # ------------------------------------------------------------------
    op.create_table(
        "telemetry_sessions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column(
            "device_id",
            postgresql.UUID(as_uuid=False),
            nullable=True,
        ),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("external_session_id", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cwd", sa.Text(), nullable=True),
        sa.Column("repo_owner", sa.Text(), nullable=True),
        sa.Column("repo_name", sa.Text(), nullable=True),
        sa.Column("branch", sa.Text(), nullable=True),
        sa.Column("base_commit", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            _in_list("tool", _TOOLS),
            name="ck_telemetry_sessions_tool",
        ),
        sa.UniqueConstraint(
            "user_id",
            "tool",
            "external_session_id",
            name="uq_telemetry_sessions_user_tool_external",
        ),
    )
    op.create_foreign_key(
        "fk_telemetry_sessions_device",
        "telemetry_sessions",
        "telemetry_devices",
        ["device_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # Sessions-list view: latest-first per user.
    op.create_index(
        "ix_telemetry_sessions_user_last_event",
        "telemetry_sessions",
        ["user_id", sa.text("last_event_at DESC")],
    )

    # ------------------------------------------------------------------
    # telemetry_events
    # ------------------------------------------------------------------
    op.create_table(
        "telemetry_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            _in_list("type", _EVENT_TYPES),
            name="ck_telemetry_events_type",
        ),
        sa.UniqueConstraint(
            "session_id",
            "seq",
            name="uq_telemetry_events_seq",
        ),
        sa.UniqueConstraint(
            "idempotency_key",
            name="uq_telemetry_events_idempotency",
        ),
    )
    op.create_foreign_key(
        "fk_telemetry_events_session",
        "telemetry_events",
        "telemetry_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )
    # Replay order — list_events orders by seq within a session.
    op.create_index(
        "ix_telemetry_events_session_seq",
        "telemetry_events",
        ["session_id", "seq"],
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_index(
        "ix_telemetry_events_session_seq",
        table_name="telemetry_events",
    )
    op.drop_constraint(
        "fk_telemetry_events_session",
        "telemetry_events",
        type_="foreignkey",
    )
    op.drop_table("telemetry_events")

    op.drop_index(
        "ix_telemetry_sessions_user_last_event",
        table_name="telemetry_sessions",
    )
    op.drop_constraint(
        "fk_telemetry_sessions_device",
        "telemetry_sessions",
        type_="foreignkey",
    )
    op.drop_table("telemetry_sessions")

    op.drop_index(
        "ix_telemetry_devices_user",
        table_name="telemetry_devices",
    )
    op.drop_table("telemetry_devices")
