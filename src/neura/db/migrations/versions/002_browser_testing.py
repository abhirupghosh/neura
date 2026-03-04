"""Browser testing tables.

Revision ID: 002b
Create Date: 2026-02-28
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "002b"
down_revision = "002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # browser_test_credentials
    op.create_table(
        "browser_test_credentials",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("domain", sa.String(500), nullable=False),
        sa.Column("username_encrypted", sa.Text, nullable=False),
        sa.Column("password_encrypted", sa.Text, nullable=False),
        sa.Column("extra_fields_encrypted", sa.Text, nullable=True),
        sa.Column("created_by", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, server_default=sa.func.now(), onupdate=sa.func.now()),
    )

    # browser_tests
    op.create_table(
        "browser_tests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("target_url", sa.String(1000), nullable=False),
        sa.Column("instructions", sa.Text, nullable=False),
        sa.Column("assertions_json", sa.Text, nullable=True),
        sa.Column(
            "credential_id",
            sa.String(36),
            sa.ForeignKey("browser_test_credentials.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("timeout_seconds", sa.Integer, server_default=sa.text("120")),
        sa.Column("viewport_width", sa.Integer, server_default=sa.text("1280")),
        sa.Column("viewport_height", sa.Integer, server_default=sa.text("720")),
        sa.Column("tags_json", sa.Text, nullable=True),
        sa.Column("created_by", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, server_default=sa.func.now(), onupdate=sa.func.now()),
    )

    # browser_test_runs
    op.create_table(
        "browser_test_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "test_id",
            sa.String(36),
            sa.ForeignKey("browser_tests.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("status", sa.String(20), server_default="pending"),
        sa.Column("trigger", sa.String(20), server_default="manual"),
        sa.Column("trigger_source", sa.String(500), nullable=True),
        sa.Column("video_path", sa.String(500), nullable=True),
        sa.Column("screenshots_json", sa.Text, nullable=True),
        sa.Column("report_json", sa.Text, nullable=True),
        sa.Column("error_message", sa.Text, nullable=True),
        sa.Column("duration_ms", sa.Integer, nullable=True),
        sa.Column("session_id", sa.String(36), nullable=True),
        sa.Column("started_at", sa.DateTime, nullable=True),
        sa.Column("completed_at", sa.DateTime, nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("browser_test_runs")
    op.drop_table("browser_tests")
    op.drop_table("browser_test_credentials")
