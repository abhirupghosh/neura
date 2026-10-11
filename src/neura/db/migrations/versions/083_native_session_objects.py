"""Version-two native session snapshots stored as encrypted objects.

Revision ID: 083_native_session_objects
Revises: 082_merge_sessions_plane

Snapshots larger than the inline (version-one) Postgres ciphertext move to object
storage. Rows record ``transport`` (1 = inline Fernet ciphertext, 2 = objects), the
Fernet-wrapped per-snapshot data key, and the artifact manifest (paths, hashes,
sizes; no native bytes). Pending multi-request uploads live in a separate mutable
table so the snapshot and audit tables stay append-only.
"""

from __future__ import annotations

from alembic import op

revision = "083_native_session_objects"
down_revision = "082_merge_sessions_plane"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Adding columns with constant defaults does not rewrite rows or fire the
    # BEFORE UPDATE immutability trigger.
    op.execute("""
        ALTER TABLE employee_session_snapshots
            ALTER COLUMN encrypted_snapshot DROP NOT NULL,
            ADD COLUMN transport SMALLINT NOT NULL DEFAULT 1,
            ADD COLUMN upload_id UUID,
            ADD COLUMN wrapped_data_key BYTEA,
            ADD COLUMN artifact_manifest JSONB,
            ADD CONSTRAINT employee_session_snapshots_transport CHECK (
                (transport = 1 AND encrypted_snapshot IS NOT NULL AND upload_id IS NULL
                    AND wrapped_data_key IS NULL AND artifact_manifest IS NULL)
                OR (transport = 2 AND encrypted_snapshot IS NULL AND upload_id IS NOT NULL
                    AND octet_length(wrapped_data_key) BETWEEN 1 AND 1024
                    AND jsonb_typeof(artifact_manifest) = 'array')
            )
    """)
    op.execute("""
        CREATE TABLE employee_session_uploads (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            owner_user_id VARCHAR(36) NOT NULL REFERENCES users(id),
            snapshot_id TEXT NOT NULL CHECK (snapshot_id ~ '^[a-f0-9]{64}$'),
            repository_identity TEXT,
            metadata JSONB NOT NULL CHECK (
                jsonb_typeof(metadata) = 'object' AND NOT metadata ? 'artifacts'
            ),
            artifact_manifest JSONB NOT NULL CHECK (
                jsonb_typeof(artifact_manifest) = 'array'
                AND jsonb_array_length(artifact_manifest) BETWEEN 1 AND 2048
            ),
            wrapped_data_key BYTEA NOT NULL CHECK (
                octet_length(wrapped_data_key) BETWEEN 1 AND 1024
            ),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'finalized')),
            session_id UUID REFERENCES employee_session_snapshots(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMPTZ NOT NULL
        )
    """)
    op.execute(
        "CREATE INDEX ix_employee_session_uploads_owner "
        "ON employee_session_uploads (owner_user_id, created_at DESC)"
    )
    op.execute("""
        CREATE TABLE employee_session_upload_artifacts (
            upload_id UUID NOT NULL REFERENCES employee_session_uploads(id) ON DELETE CASCADE,
            artifact_index INTEGER NOT NULL CHECK (artifact_index BETWEEN 0 AND 2047),
            verified_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (upload_id, artifact_index)
        )
    """)


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE employee_session_upload_artifacts")
    op.execute("DROP TABLE employee_session_uploads")
    # Object-transport rows cannot be represented by the version-one schema.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM employee_session_snapshots WHERE transport = 2) THEN
                RAISE EXCEPTION 'Object-stored native snapshots exist; downgrade refused';
            END IF;
        END
        $$
    """)
    op.execute("""
        ALTER TABLE employee_session_snapshots
            DROP CONSTRAINT employee_session_snapshots_transport,
            DROP COLUMN artifact_manifest,
            DROP COLUMN wrapped_data_key,
            DROP COLUMN upload_id,
            DROP COLUMN transport,
            ALTER COLUMN encrypted_snapshot SET NOT NULL
    """)
