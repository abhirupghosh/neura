"""Add the Automations primitive tables (project 014).

Revision ID: 041
Revises: 039_linear_issues_parent_id
Create Date: 2026-05-27

Wave 1 of project 014 (Automations primitive). Per the project spec
``docs/projects/014-automations/spec.md`` §Data model and the governing
ADRs ``0019-automation-run-is-a-chat`` (§1, §6) and
``0020-hybrid-automation-recipe-storage`` (§3), this migration ships:

* ``automations`` — one row per scheduled automation instance binding an
  ``AutomationKind`` (code) to user-facing config (schedule, model,
  tool grants, inputs, fan-out shape).
* ``automation_runs`` — one row per scheduled execution. ``chat_id``
  back-references the ``conversations`` row used as the run's persistent
  chat thread (per ADR-0019 §1). Natural key
  ``(automation_id, scheduled_for, fan_out_key)`` guards against
  duplicate enqueues from the cron tick. ``fan_out_key`` is the empty
  string ``''`` for leaf (non-fan-out) runs so the unique constraint
  works without a partial index — see ADR-0019 §1 / spec §Idempotency.
* Three additive nullable columns on ``conversations``:
  ``automation_run_id``, ``automation_id``, ``org_visible``. Per
  ADR-0019 §6 the back-refs let the chat agent recognize an automation
  thread and surface the run metadata pill; ``org_visible=TRUE`` opens
  read access on a chat owned by the ``org_service_user`` to any
  authenticated user via a new RLS policy on ``conversations``.
* ``org_service_user`` row in ``users`` with ``role='system'`` and a
  stable UUID literal so re-running the migration is deterministic.
  Per ADR-0019 §6 and spec §Resolution-of-open-questions item 7. The
  password hash is set to a non-empty bcrypt-shaped placeholder; the
  service user cannot log in (no API token is minted).

Interpretation notes (documented per parent agent's "make a reasonable
choice and document it" instruction):

1. **Schema naming.** The spec / ADR talks about ``chats``; the actual
   table in this codebase is ``conversations`` (created in migration
   022). Per ``src/neura/db/repositories/conversation_repo.py`` (module
   docstring: "persisted chat conversations") the two names refer to
   the same object. We apply the back-ref columns to ``conversations``
   and update the spec + ADR-0019 accordingly. The frontend uses
   ``conversations`` throughout already.
2. **RLS posture on conversations.** ``conversations`` does **not**
   currently have RLS enabled (RLS is org-brain-only in this codebase;
   see migration 029). ADR-0019 §6 calls for opening read access for
   ``org_visible=TRUE`` rows. Until conversations gains full RLS, we
   ship the column + index now and add a forward-compatible
   ``CREATE POLICY`` only if RLS is already enabled on the table at
   migration time (it is not today, so the policy block is a no-op
   guarded by a ``relrowsecurity`` check). The application-layer repo
   is the enforcement point until the wider chats RLS lands.
3. **org_service_user role.** Spec / ADR call for ``role='system'``.
   ``users.role`` is a free-form ``VARCHAR(20)`` (migration 004), so
   ``'system'`` is accepted without a schema change.

Postgres-only — guarded by ``_is_postgres()``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from neura.db.migrations.dialect_helpers import (
    drop_updated_at_trigger,
    install_updated_at_trigger,
)

revision = "041"
down_revision = "039_linear_issues_parent_id"
branch_labels = None
depends_on = None

# Stable UUID for the org service user so re-running the migration on a
# clean database always yields the same row. The literal was chosen by
# hand; do not regenerate.
ORG_SERVICE_USER_ID = "00000000-0000-4000-8000-000000000001"
ORG_SERVICE_USER_EMAIL = "org-service@neura.abhirupghosh.com"
ORG_SERVICE_USER_NAME = "Neura Org Service"
# Valid bcrypt cost-12 hash of a 64-char random hex string that was
# generated once at migration-authoring time and immediately discarded;
# the plaintext is unrecoverable. Login is therefore impossible (the row
# also has no api_token). A *valid* hash is required because the auth
# route calls `bcrypt.checkpw` directly — a structurally invalid hash
# (e.g. "$2b$12$disabled.disabled..." which is the wrong length) raises
# `ValueError` and yields a 500 instead of a 401 on enumeration attempts.
ORG_SERVICE_USER_PASSWORD_HASH = "$2b$12$BdcSfl2H8Ln4ujMmW9CzL.Rt4yspkH80zPBhNcveX3NTGQwVqizGC"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    # ------------------------------------------------------------------
    # automations
    # ------------------------------------------------------------------
    op.create_table(
        "automations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("kind_version", sa.Integer(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("schedule_cron", sa.Text(), nullable=False),
        sa.Column(
            "schedule_tz",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'UTC'"),
        ),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "paused",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "inputs",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("model_config", postgresql.JSONB(), nullable=False),
        sa.Column("tool_grants", postgresql.JSONB(), nullable=False),
        sa.Column("fan_out", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("scope IN ('org','user')", name="ck_automations_scope"),
    )
    op.create_foreign_key(
        "fk_automations_owner_user",
        "automations",
        "users",
        ["owner_user_id"],
        ["id"],
    )
    # Partial index — only un-paused, non-deleted rows are ever picked
    # by the tick endpoint.
    op.execute(
        "CREATE INDEX ix_automations_next_due ON automations (next_run_at) "
        "WHERE deleted_at IS NULL AND NOT paused"
    )
    install_updated_at_trigger("automations")

    # ------------------------------------------------------------------
    # automation_runs
    # ------------------------------------------------------------------
    op.create_table(
        "automation_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "automation_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column(
            "parent_run_id",
            postgresql.UUID(as_uuid=False),
            nullable=True,
        ),
        # Empty string '' for leaf (non-fan-out) runs — see header
        # docstring + ADR-0019 §1. Keeps UNIQUE(...) functional without
        # a partial unique index.
        sa.Column(
            "fan_out_key",
            sa.Text(),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'queued'"),
        ),
        sa.Column(
            "chat_id",
            sa.BigInteger(),
            nullable=True,
        ),
        sa.Column("langfuse_trace_id", sa.Text(), nullable=True),
        sa.Column(
            "inputs_resolved",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("fan_out_context", postgresql.JSONB(), nullable=True),
        sa.Column(
            "cost_usd",
            sa.Numeric(12, 6),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "tokens_in",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "tokens_out",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("error", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "automation_id",
            "scheduled_for",
            "fan_out_key",
            name="uq_automation_runs_natural",
        ),
    )
    op.create_foreign_key(
        "fk_automation_runs_automation",
        "automation_runs",
        "automations",
        ["automation_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_automation_runs_parent",
        "automation_runs",
        "automation_runs",
        ["parent_run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # FK to conversations (the "chats" table per interpretation note 1
    # in the header docstring). conversations.id is BIGINT autoincrement
    # — see migration 022 — hence chat_id is BIGINT above.
    op.create_foreign_key(
        "fk_automation_runs_chat",
        "automation_runs",
        "conversations",
        ["chat_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_automation_runs_recent",
        "automation_runs",
        ["automation_id", sa.text("scheduled_for DESC")],
    )

    # ------------------------------------------------------------------
    # conversations (the "chats" table) — additive nullable back-refs +
    # org_visible flag per ADR-0019 §1 / §6.
    # ------------------------------------------------------------------
    op.add_column(
        "conversations",
        sa.Column(
            "automation_run_id",
            postgresql.UUID(as_uuid=False),
            nullable=True,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "automation_id",
            postgresql.UUID(as_uuid=False),
            nullable=True,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "org_visible",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.create_foreign_key(
        "fk_conversations_automation_run",
        "conversations",
        "automation_runs",
        ["automation_run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_conversations_automation",
        "conversations",
        "automations",
        ["automation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute(
        "CREATE INDEX ix_conversations_automation_run "
        "ON conversations(automation_run_id) "
        "WHERE automation_run_id IS NOT NULL"
    )

    # ------------------------------------------------------------------
    # org_service_user row — owner of org-scope automation chats.
    # ADR-0019 §6 / spec §Resolution item 7. Stable UUID literal so the
    # migration is deterministic on re-run.
    # ------------------------------------------------------------------
    op.execute(
        sa.text(
            """
            INSERT INTO users (id, email, name, password_hash, role, is_active)
            VALUES (:id, :email, :name, :hash, 'system', true)
            ON CONFLICT (id) DO NOTHING
            """
        ).bindparams(
            id=ORG_SERVICE_USER_ID,
            email=ORG_SERVICE_USER_EMAIL,
            name=ORG_SERVICE_USER_NAME,
            hash=ORG_SERVICE_USER_PASSWORD_HASH,
        )
    )

    # ------------------------------------------------------------------
    # RLS read policy for org_visible conversations (per ADR-0019 §6).
    #
    # Forward-compatible no-op: conversations does NOT have RLS enabled
    # at migration time (see interpretation note 2 in the header). The
    # CREATE POLICY only runs if RLS is already enabled on the table —
    # that way the policy lands cleanly the moment a future migration
    # enables RLS on conversations, without breaking the per-user
    # filter that migration will install.
    # ------------------------------------------------------------------
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_class
                WHERE relname = 'conversations'
                  AND relrowsecurity = true
            ) THEN
                EXECUTE 'CREATE POLICY rls_conversations_org_visible '
                        'ON conversations FOR SELECT '
                        'USING (org_visible = TRUE)';
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    # RLS policy — guarded drop (only present if RLS was enabled above).
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_policies
                WHERE schemaname = current_schema()
                  AND tablename = 'conversations'
                  AND policyname = 'rls_conversations_org_visible'
            ) THEN
                EXECUTE 'DROP POLICY rls_conversations_org_visible ON conversations';
            END IF;
        END
        $$;
        """
    )

    # conversations back-refs.
    op.execute("DROP INDEX IF EXISTS ix_conversations_automation_run")
    op.drop_constraint(
        "fk_conversations_automation",
        "conversations",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_conversations_automation_run",
        "conversations",
        type_="foreignkey",
    )
    op.drop_column("conversations", "org_visible")
    op.drop_column("conversations", "automation_id")
    op.drop_column("conversations", "automation_run_id")

    # automation_runs (children of automations + conversations).
    op.drop_index("ix_automation_runs_recent", table_name="automation_runs")
    op.drop_constraint(
        "fk_automation_runs_chat",
        "automation_runs",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_automation_runs_parent",
        "automation_runs",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_automation_runs_automation",
        "automation_runs",
        type_="foreignkey",
    )
    op.drop_table("automation_runs")

    # automations.
    drop_updated_at_trigger("automations")
    op.execute("DROP INDEX IF EXISTS ix_automations_next_due")
    op.drop_constraint(
        "fk_automations_owner_user",
        "automations",
        type_="foreignkey",
    )
    op.drop_table("automations")

    # org_service_user row.
    op.execute(sa.text("DELETE FROM users WHERE id = :id").bindparams(id=ORG_SERVICE_USER_ID))
