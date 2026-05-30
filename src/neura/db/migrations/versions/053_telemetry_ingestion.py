"""Add the laptop-telemetry ingestion tables (NEURA-644).

Revision ID: 053
Revises: 052
Create Date: 2026-05-30

Server-side foundation for the ``code-telemetry`` daemon
(github.com/abhirupghosh/code-telemetry). The daemon tails Claude Code +
Codex CLI JSONL on each employee laptop, parses events, and POSTs them
here keyed by the authenticated ``users.id``. See the NEURA-644 description
for the binding context.

Three tables, all mirroring the migration ``050_code_session`` shape
(UUID PKs via ``gen_random_uuid()``, ``TEXT + CHECK`` enums per the
project convention, append-only event log with a monotonic ``seq``):

* ``telemetry_devices`` — one row per (user, hostname) binding. Devices
  are mutable bindings; ``user_id`` is the canonical owner. A user who
  swaps MBPs registers a new device row and keeps shipping; the prior
  device's data stays attributed to them.
* ``telemetry_sessions`` — one row per (user, tool, external_session_id).
  ``external_session_id`` is the Claude/Codex session UUID surfaced by
  the tools themselves; the UNIQUE constraint lets the daemon retry
  registration and replay from byte-offset zero after a fresh install
  without creating duplicates. ``cwd`` / repo metadata are nullable —
  populated when the daemon's cwd-resolver enrichment lands them.
* ``telemetry_events`` — append-only event log per session. ``seq`` is a
  monotonic 0-based counter scoped to ``session_id`` (assigned by the
  repository inside a transaction); ``idempotency_key`` is a daemon-side
  SHA-256 over ``(external_session_id, type, occurred_at, intrinsic_id)``
  that lets the server UPSERT safely when 5-minute polls re-ship
  overlapping windows.

Interpretation notes (per "make a reasonable choice and document it"):

1. **Enum encoding.** ``tool`` and ``type`` are ``TEXT + CHECK``, matching
   the ``trigger_source`` / ``runtime`` / ``status`` columns on
   ``code_sessions`` (migration 050) and ``automations.scope`` (migration
   041). Adding a new event ``type`` (e.g. ``mcp_call`` or
   ``turn_context``) in a follow-up is a one-line CHECK swap rather than
   a transactional ``ALTER TYPE``.
2. **users.id FK.** ``users.id`` is ``VARCHAR(36)`` (migration 004), so
   ``user_id`` is ``String(36)`` to match. The FK is real here (unlike
   ``code_sessions.actor_user_id``, which intentionally has no FK
   because that column holds an *external* identity in P1 — see
   migration 050's comment) because the daemon authenticates with a
   per-user ``users.api_token`` and the ``user_id`` it stamps onto a
   row is always a Neura ``users.id``. ``ON DELETE CASCADE`` so removing
   a user takes their telemetry with them.
3. **Devices cascade vs session retention.** ``telemetry_sessions``
   uses ``ON DELETE SET NULL`` for ``device_id`` rather than ``CASCADE``.
   The user owns the data, not the device record — if a device row is
   garbage-collected, the sessions stay attributed to the user.
4. **Event types in MVP.** The CHECK list covers the 12 OTEL-mirrored
   signals already extracted by the Python pipeline at
   ``agent-skills/analysis/`` (user/assistant/system messages, tool
   call/result, subagent spawn, permission mode change, plan update,
   interruption, agent question, hook event, tool denial). Codex's
   ``turn_context`` / ``session_meta`` and ``mcp_call`` / ``attachment``
   land in a follow-up migration when the daemon parser starts emitting
   them.
5. **idempotency_key as the dedup surface.** Daemon computes the key
   client-side so the server stays stateless on the dedup path
   (no per-session cursor on the server). ``UNIQUE`` constraint is the
   backstop; the repository UPSERT clause uses ``ON CONFLICT DO NOTHING``
   so batch uploads return ``{accepted, deduped}`` cleanly.

Postgres-only — guarded by ``_is_postgres()``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "053"
down_revision = "052"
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
    op.create_foreign_key(
        "fk_telemetry_devices_user",
        "telemetry_devices",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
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
        "fk_telemetry_sessions_user",
        "telemetry_sessions",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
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
    op.drop_constraint(
        "fk_telemetry_sessions_user",
        "telemetry_sessions",
        type_="foreignkey",
    )
    op.drop_table("telemetry_sessions")

    op.drop_index(
        "ix_telemetry_devices_user",
        table_name="telemetry_devices",
    )
    op.drop_constraint(
        "fk_telemetry_devices_user",
        "telemetry_devices",
        type_="foreignkey",
    )
    op.drop_table("telemetry_devices")
