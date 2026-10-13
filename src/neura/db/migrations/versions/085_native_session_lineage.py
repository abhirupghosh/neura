"""Server-derived parent linkage of native Codex session snapshots.

Revision ID: 085_native_session_lineage
Revises: 084_native_session_finalize

A Codex sub-agent thread (its rollout's ``session_meta.source`` is a ``SubAgent``)
is its own snapshot, uploaded like any other, but listed only inside its parent
session (founder decision, 2026-10-12). The parent is derived by the server from the
snapshot's own native bytes when the row is stored (never from client-claimed
metadata), and recorded here; a row with a NULL parent records that the snapshot
was checked and is a root, so the lineage backfill of older rows never reads it
again. Snapshot rows are immutable, so the linkage lives in its own insert-only
table, which a backfill can fill for rows stored before this revision.
Parent and child are matched by (owner, parent external session ID): a child may
be stored before its parent.
"""

from __future__ import annotations

from alembic import op

revision = "085_native_session_lineage"
down_revision = "084_native_session_finalize"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE TABLE employee_session_lineage (
            session_id UUID PRIMARY KEY REFERENCES employee_session_snapshots(id),
            owner_user_id VARCHAR(36) NOT NULL REFERENCES users(id),
            parent_external_session_id TEXT CHECK (
                parent_external_session_id IS NULL
                OR parent_external_session_id
                    ~ '^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
            ),
            kind TEXT CHECK (
                kind IS NULL OR kind IN ('spawned_subagent', 'workflow_run', 'workflow_agent')
            ),
            role TEXT CHECK (role IS NULL OR char_length(role) BETWEEN 1 AND 128),
            depth INTEGER CHECK (depth IS NULL OR depth >= 0),
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK ((parent_external_session_id IS NULL) = (kind IS NULL))
        )
    """)
    # Children of one parent, per owner (the parent detail); partial, roots excluded.
    op.execute(
        "CREATE INDEX ix_employee_session_lineage_parent ON employee_session_lineage "
        "(owner_user_id, parent_external_session_id) "
        "WHERE parent_external_session_id IS NOT NULL"
    )
    op.execute(
        "CREATE TRIGGER immutable_employee_session_lineage BEFORE UPDATE OR DELETE "
        "ON employee_session_lineage FOR EACH ROW "
        "EXECUTE FUNCTION employee_sessions_reject_mutation()"
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE employee_session_lineage")
