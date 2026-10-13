"""Admission identity of the worker that failed a native-session finalize.

Revision ID: 086_native_finalize_admission
Revises: 085_native_session_lineage

A finalize verdict is reached by the worker, not by the API that later reports it
to the client, and the two can run different builds during a deploy (API first,
then worker). A client remembers a permanent refusal only under the admission
identity of the build that reached it (neura.sessions.wire.admission_identity), so
the worker records its own identity next to the failure. NULL (failures recorded
before this revision, or by an older worker) is never remembered by the client.
"""

from __future__ import annotations

from alembic import op

revision = "086_native_finalize_admission"
down_revision = "085_native_session_lineage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE employee_session_uploads
            ADD COLUMN finalize_admission TEXT
                CHECK (finalize_admission IS NULL OR finalize_admission ~ '^[0-9a-f]{32}$')
    """)


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE employee_session_uploads DROP COLUMN finalize_admission")
