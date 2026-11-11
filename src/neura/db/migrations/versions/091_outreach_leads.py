"""Company-level outreach leads, shared across the Neura team.

Revision ID: 091_outreach_leads
Revises: 090_review_launcher

A lead is a company the team is working, not a private row. Any signed-in
active @abhirupghosh.com user can read and edit every lead; this migration does
not add an owner-scoped policy, RLS, or seed rows.

* ``outreach_leads`` — one company. ``domain`` is the dedupe key when present
  (unique, already normalized by the writer). A missing domain is allowed so
  a company we cannot yet identify is not dropped.
* ``outreach_lead_contacts`` — name, role, LinkedIn on the lead.
* ``outreach_lead_touches`` — append-only outreach log.
* ``outreach_lead_links`` — citation-style links (Notion minutes, docs).
* ``outreach_lead_lists`` / ``outreach_lead_list_members`` — named lists.
  A lead can sit on several lists.

Postgres-only. No seed data.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from neura.db.migrations.dialect_helpers import install_updated_at_trigger

revision = "091_outreach_leads"
down_revision = "090_review_launcher"
branch_labels = None
depends_on = None

_STATUSES = (
    "new",
    "researching",
    "contacted",
    "replied",
    "meeting_booked",
    "pilot",
    "won",
    "lost",
    "parked",
)
_CHANNELS = ("email", "linkedin", "call", "warm_intro", "event", "other")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        "outreach_leads",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("company_name", sa.Text(), nullable=False),
        sa.Column("domain", sa.Text(), nullable=True),
        sa.Column("owner_user_id", sa.String(36), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default="new"),
        sa.Column("fit_notes", sa.Text(), nullable=True),
        sa.Column("source_signal", sa.Text(), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("next_step", sa.Text(), nullable=True),
        sa.Column("next_step_on", sa.Date(), nullable=True),
        sa.Column("notion_org_url", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            f"status IN ({_in_list(_STATUSES)})",
            name="ck_outreach_leads_status",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_outreach_leads_owner",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_outreach_leads_created_by",
            ondelete="SET NULL",
        ),
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_outreach_leads_domain ON outreach_leads (domain) "
        "WHERE domain IS NOT NULL"
    )
    op.create_index("ix_outreach_leads_owner", "outreach_leads", ["owner_user_id"])
    op.create_index("ix_outreach_leads_status", "outreach_leads", ["status"])
    op.create_index(
        "ix_outreach_leads_next_step_on",
        "outreach_leads",
        ["next_step_on"],
        postgresql_where=sa.text("next_step_on IS NOT NULL"),
    )
    op.create_index(
        "ix_outreach_leads_updated_at",
        "outreach_leads",
        [sa.text("updated_at DESC")],
    )
    install_updated_at_trigger("outreach_leads")

    op.create_table(
        "outreach_lead_contacts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("lead_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=True),
        sa.Column("linkedin_url", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["lead_id"],
            ["outreach_leads.id"],
            name="fk_outreach_lead_contacts_lead",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_outreach_lead_contacts_lead",
        "outreach_lead_contacts",
        ["lead_id", "position"],
    )

    op.create_table(
        "outreach_lead_touches",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("lead_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("actor_user_id", sa.String(36), nullable=True),
        sa.Column(
            "touched_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("outcome_notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            f"channel IN ({_in_list(_CHANNELS)})",
            name="ck_outreach_lead_touches_channel",
        ),
        sa.ForeignKeyConstraint(
            ["lead_id"],
            ["outreach_leads.id"],
            name="fk_outreach_lead_touches_lead",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_outreach_lead_touches_actor",
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "ix_outreach_lead_touches_lead",
        "outreach_lead_touches",
        ["lead_id", sa.text("touched_at DESC")],
    )

    op.create_table(
        "outreach_lead_links",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("lead_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["lead_id"],
            ["outreach_leads.id"],
            name="fk_outreach_lead_links_lead",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_outreach_lead_links_created_by",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_outreach_lead_links_lead", "outreach_lead_links", ["lead_id"])

    op.create_table(
        "outreach_lead_lists",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_outreach_lead_lists_created_by",
            ondelete="SET NULL",
        ),
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_outreach_lead_lists_name ON outreach_lead_lists (lower(name))"
    )

    op.create_table(
        "outreach_lead_list_members",
        sa.Column("list_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("lead_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("list_id", "lead_id", name="pk_outreach_lead_list_members"),
        sa.ForeignKeyConstraint(
            ["list_id"],
            ["outreach_lead_lists.id"],
            name="fk_outreach_lead_list_members_list",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["lead_id"],
            ["outreach_leads.id"],
            name="fk_outreach_lead_list_members_lead",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_outreach_lead_list_members_lead",
        "outreach_lead_list_members",
        ["lead_id"],
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    op.drop_index("ix_outreach_lead_list_members_lead", table_name="outreach_lead_list_members")
    op.drop_table("outreach_lead_list_members")
    op.execute("DROP INDEX IF EXISTS uq_outreach_lead_lists_name")
    op.drop_table("outreach_lead_lists")
    op.drop_index("ix_outreach_lead_links_lead", table_name="outreach_lead_links")
    op.drop_table("outreach_lead_links")
    op.drop_index("ix_outreach_lead_touches_lead", table_name="outreach_lead_touches")
    op.drop_table("outreach_lead_touches")
    op.drop_index("ix_outreach_lead_contacts_lead", table_name="outreach_lead_contacts")
    op.drop_table("outreach_lead_contacts")
    op.execute("DROP TRIGGER IF EXISTS trg_outreach_leads_updated_at ON outreach_leads")
    op.drop_index("ix_outreach_leads_updated_at", table_name="outreach_leads")
    op.drop_index("ix_outreach_leads_next_step_on", table_name="outreach_leads")
    op.drop_index("ix_outreach_leads_status", table_name="outreach_leads")
    op.drop_index("ix_outreach_leads_owner", table_name="outreach_leads")
    op.execute("DROP INDEX IF EXISTS uq_outreach_leads_domain")
    op.drop_table("outreach_leads")
