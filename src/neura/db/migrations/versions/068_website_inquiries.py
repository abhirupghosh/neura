"""Add the ``website_inquiries`` marketing-form lead table.

Revision ID: 068_website_inquiries
Revises: 067_ticket_id_github
Create Date: 2026-08-09

Project 030 (website inquiry ingest, ADR-0028):

* ``website_inquiries`` — one row per demo / contact form submission
  posted by the marketing site to ``POST /webhook/website-inquiry``.
  Neura is the store of record: the website only treats a submission as
  durable once this row is committed.
* ``request_id`` is the website-generated idempotency key. The unique
  constraint is what makes the endpoint's
  ``INSERT ... ON CONFLICT (request_id) DO NOTHING`` replay-safe — a
  rescue retry after a network blip lands on the existing row instead of
  duplicating the lead.
* ``context`` is client-controlled JSON (page path, referrer, UTM
  attribution, PostHog ids). The router allowlists keys and the
  repository sanitizes + ``json.dumps`` it before binding.
* ``posthog_snapshot`` / ``processing_status`` back the deferred
  interaction-set pull (arq cron, 30-minute lag so session recordings
  have landed).

Table is pre-tenant: v1 is org-global with no ``tenant_id`` and no RLS
(ADR-0028 §Open questions). Main app DB, ``public`` schema — NOT the
telemetry substrate.

Postgres-only.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "068_website_inquiries"
down_revision = "067_ticket_id_github"
branch_labels = None
depends_on = None

_FORM_TYPES = ("demo", "contact")
_PROCESSING_STATUSES = (
    "pending",
    "snapshot_done",
    "snapshot_skipped",
    "snapshot_failed",
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        "website_inquiries",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("request_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("form_type", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("work_email", sa.Text(), nullable=False),
        sa.Column("company", sa.Text(), nullable=False),
        sa.Column("systems", sa.Text(), nullable=True),
        sa.Column("topic", sa.Text(), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column(
            "context",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("posthog_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("posthog_snapshot_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "processing_status",
            sa.Text(),
            nullable=False,
            server_default="pending",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("request_id", name="uq_website_inquiries_request_id"),
        sa.CheckConstraint(
            f"form_type IN ({_in_list(_FORM_TYPES)})",
            name="ck_website_inquiries_form_type",
        ),
        sa.CheckConstraint(
            f"processing_status IN ({_in_list(_PROCESSING_STATUSES)})",
            name="ck_website_inquiries_processing_status",
        ),
    )
    op.create_index(
        "ix_website_inquiries_created_at",
        "website_inquiries",
        [sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_website_inquiries_processing_status",
        "website_inquiries",
        ["processing_status"],
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_index("ix_website_inquiries_processing_status", table_name="website_inquiries")
    op.drop_index("ix_website_inquiries_created_at", table_name="website_inquiries")
    op.drop_table("website_inquiries")
