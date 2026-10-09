"""Immutable encrypted native session snapshots and access audit in the main app DB.

Dedicated SESSION_STATE_ENCRYPTION_KEY is supplied by bootstrap from Infisical.
Only scanner-approved metadata is queryable; native artifacts are ciphertext.
"""

from __future__ import annotations

from alembic import op

revision = "080_native_sessions"
down_revision = "079_comment_objective_v2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE TABLE employee_session_snapshots (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            owner_user_id VARCHAR(36) NOT NULL REFERENCES users(id),
            snapshot_id TEXT NOT NULL CHECK (snapshot_id ~ '^[a-f0-9]{64}$'),
            provider TEXT NOT NULL CHECK (provider IN ('claude', 'codex', 'grok', 'devin')),
            external_session_id TEXT NOT NULL,
            repository_identity TEXT,
            metadata JSONB NOT NULL CHECK (
                jsonb_typeof(metadata) = 'object' AND NOT metadata ? 'artifacts'
                AND metadata ? 'complete' AND metadata ? 'schema_version'
                AND metadata->'complete' = 'true'::jsonb
                AND metadata->'schema_version' = '1'::jsonb
            ),
            encrypted_snapshot BYTEA NOT NULL CHECK (
                octet_length(encrypted_snapshot) BETWEEN 1 AND 9437184
            ),
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (owner_user_id, snapshot_id)
        )
    """)
    op.execute("""
        CREATE TABLE employee_session_audit (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            action TEXT NOT NULL CHECK (action IN ('upload', 'pull', 'prepare')),
            actor_user_id VARCHAR(36) NOT NULL REFERENCES users(id),
            owner_user_id VARCHAR(36) NOT NULL REFERENCES users(id),
            session_id UUID NOT NULL REFERENCES employee_session_snapshots(id),
            snapshot_id TEXT NOT NULL CHECK (snapshot_id ~ '^[a-f0-9]{64}$'),
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    for name, columns in (
        ("page", "created_at DESC, id DESC"),
        ("repository", "repository_identity, created_at DESC, id DESC"),
        ("provider", "provider, created_at DESC, id DESC"),
        ("owner", "owner_user_id, created_at DESC, id DESC"),
        ("logical", "owner_user_id, provider, external_session_id, created_at DESC"),
    ):
        op.execute(
            f"CREATE INDEX ix_employee_sessions_{name} ON employee_session_snapshots ({columns})"
        )
    op.execute("""
        CREATE FUNCTION employee_sessions_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Employee session snapshots and audit are immutable';
        END;
        $$
    """)
    for table in ("employee_session_snapshots", "employee_session_audit"):
        op.execute(
            f"CREATE TRIGGER immutable_employee_sessions BEFORE UPDATE OR DELETE "
            f"ON {table} FOR EACH ROW EXECUTE FUNCTION employee_sessions_reject_mutation()"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE employee_session_audit")
    op.execute("DROP TABLE employee_session_snapshots")
    op.execute("DROP FUNCTION employee_sessions_reject_mutation()")
