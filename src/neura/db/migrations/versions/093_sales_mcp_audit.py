"""Audit log for /mcp/neura write tools.

Revision ID: 093_sales_mcp_audit
Revises: 092_launcher_prune_payload

One row per successful write-tool call: the calling user, the tool name,
the lead id when the call names one lead, and the time. ``detail`` holds
non-sensitive counts (import summary, list name). It does not store CSV
text, notes, or contact addresses.

Draft PRs #492 and #493 also branch a ``093_*`` revision off
``092_launcher_prune_payload``. Merging those first means this revision
needs a new down_revision so Alembic keeps a single head.

Postgres-only.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "093_sales_mcp_audit"
down_revision = "092_launcher_prune_payload"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.create_table(
        "sales_mcp_audit_log",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("lead_id", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column(
            "detail",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_sales_mcp_audit_user",
        ),
        sa.ForeignKeyConstraint(
            ["lead_id"],
            ["outreach_leads.id"],
            name="fk_sales_mcp_audit_lead",
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "ix_sales_mcp_audit_user_time",
        "sales_mcp_audit_log",
        ["user_id", "created_at"],
    )
    op.create_index(
        "ix_sales_mcp_audit_lead",
        "sales_mcp_audit_log",
        ["lead_id"],
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    op.drop_index("ix_sales_mcp_audit_lead", table_name="sales_mcp_audit_log")
    op.drop_index("ix_sales_mcp_audit_user_time", table_name="sales_mcp_audit_log")
    op.drop_table("sales_mcp_audit_log")
