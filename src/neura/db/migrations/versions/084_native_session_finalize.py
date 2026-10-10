"""Asynchronous finalize state for version-two native session uploads.

Revision ID: 084_native_session_finalize
Revises: 083_native_session_objects

Finalize re-downloads, decrypts and fully re-validates up to 512 MiB, which outlives
an HTTP request. ``POST .../finalize`` now claims the upload (``finalizing`` with a
lease timestamp) and enqueues a worker job; the client polls a status route. A
deterministic content failure is recorded as ``failed`` with a constant error code
(never input bytes or exception text). Only the mutable uploads table changes; the
immutable snapshot and audit tables are untouched.
"""

from __future__ import annotations

from alembic import op

revision = "084_native_session_finalize"
down_revision = "083_native_session_objects"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE employee_session_uploads
            DROP CONSTRAINT employee_session_uploads_status_check,
            ADD CONSTRAINT employee_session_uploads_status_check
                CHECK (status IN ('pending', 'finalizing', 'finalized', 'failed')),
            ADD COLUMN finalize_requested_at TIMESTAMPTZ,
            ADD COLUMN finalize_error TEXT
                CHECK (finalize_error IS NULL OR finalize_error ~ '^[a-z_]{1,64}$')
    """)


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Version-one-of-the-table semantics: in-flight or failed uploads become expired
    # pending uploads, which abandoned-upload cleanup reclaims.
    op.execute("""
        UPDATE employee_session_uploads
        SET status = 'pending', expires_at = LEAST(expires_at, CURRENT_TIMESTAMP)
        WHERE status IN ('finalizing', 'failed')
    """)
    op.execute("""
        ALTER TABLE employee_session_uploads
            DROP CONSTRAINT employee_session_uploads_status_check,
            ADD CONSTRAINT employee_session_uploads_status_check
                CHECK (status IN ('pending', 'finalized')),
            DROP COLUMN finalize_error,
            DROP COLUMN finalize_requested_at
    """)
