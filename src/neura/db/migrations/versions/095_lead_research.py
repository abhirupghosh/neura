"""Structured research fields on outreach leads.

Revision ID: 095_lead_research
Revises: 094_review_run_base_ref

The hiring import kept rank, tier, score, the helpdesk tool, why-now, and
extra evidence URLs inside ``fit_notes``, and it left the contact email and
LinkedIn blank. This migration adds the columns the outreach screen reads.

Already present, so not added again:

* ``outreach_lead_contacts.linkedin_url`` — the profile link.
* ``last_touch_at`` — computed from ``outreach_lead_touches`` at read time.
* ``source_signal`` — the short signal summary.
* ``source_url`` — the primary citation. Further URLs are
  ``outreach_lead_links`` rows with ``kind = 'evidence'``.

``tier`` is text (``A``, ``B``, ``C``), not a number. ``score`` and ``rank``
are integers and may stay null when the notes disagree; ``score_review``,
``tier_review``, and ``rank_review`` hold the raw mentions for a person.
``helpdesk_confirmed`` null means the notes never said. ``employee_count``
is a whole number; a range stays in the notes.

Postgres-only. No seed rows. Existing notes are not rewritten here.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "095_lead_research"
down_revision = "094_review_run_base_ref"
branch_labels = None
depends_on = None


def _postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _postgres():
        return
    op.add_column("outreach_leads", sa.Column("country", sa.Text(), nullable=True))
    op.add_column("outreach_leads", sa.Column("employee_count", sa.Integer(), nullable=True))
    op.add_column("outreach_leads", sa.Column("segment", sa.Text(), nullable=True))
    op.add_column("outreach_leads", sa.Column("helpdesk_tool", sa.Text(), nullable=True))
    op.add_column("outreach_leads", sa.Column("helpdesk_confirmed", sa.Boolean(), nullable=True))
    op.add_column("outreach_leads", sa.Column("signal_type", sa.Text(), nullable=True))
    op.add_column("outreach_leads", sa.Column("why_now", sa.Text(), nullable=True))
    op.add_column("outreach_leads", sa.Column("rank", sa.Integer(), nullable=True))
    op.add_column("outreach_leads", sa.Column("tier", sa.Text(), nullable=True))
    op.add_column("outreach_leads", sa.Column("score", sa.Integer(), nullable=True))
    op.add_column("outreach_leads", sa.Column("score_review", sa.Text(), nullable=True))
    op.add_column("outreach_leads", sa.Column("tier_review", sa.Text(), nullable=True))
    op.add_column("outreach_leads", sa.Column("rank_review", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_outreach_leads_rank",
        "outreach_leads",
        "rank IS NULL OR (rank >= 0 AND rank <= 100000)",
    )
    op.create_check_constraint(
        "ck_outreach_leads_score",
        "outreach_leads",
        "score IS NULL OR (score >= 0 AND score <= 100000)",
    )
    op.create_check_constraint(
        "ck_outreach_leads_employee_count",
        "outreach_leads",
        "employee_count IS NULL OR (employee_count >= 0 AND employee_count <= 10000000)",
    )
    op.create_check_constraint(
        "ck_outreach_leads_tier",
        "outreach_leads",
        "tier IS NULL OR tier ~ '^[A-Za-z][A-Za-z0-9+-]{0,15}$'",
    )
    op.create_index(
        "ix_outreach_leads_rank",
        "outreach_leads",
        ["rank"],
        postgresql_where=sa.text("rank IS NOT NULL"),
    )
    op.create_index(
        "ix_outreach_leads_score",
        "outreach_leads",
        ["score"],
        postgresql_where=sa.text("score IS NOT NULL"),
    )
    op.create_index(
        "ix_outreach_leads_tier",
        "outreach_leads",
        ["tier"],
        postgresql_where=sa.text("tier IS NOT NULL"),
    )
    op.create_index(
        "ix_outreach_leads_helpdesk_tool",
        "outreach_leads",
        ["helpdesk_tool"],
        postgresql_where=sa.text("helpdesk_tool IS NOT NULL"),
    )
    op.add_column("outreach_lead_contacts", sa.Column("email", sa.Text(), nullable=True))
    op.add_column(
        "outreach_lead_links",
        sa.Column("kind", sa.Text(), nullable=False, server_default="link"),
    )
    op.create_check_constraint(
        "ck_outreach_lead_links_kind",
        "outreach_lead_links",
        "kind IN ('link', 'evidence')",
    )


def downgrade() -> None:
    if not _postgres():
        return
    op.drop_constraint("ck_outreach_lead_links_kind", "outreach_lead_links", type_="check")
    op.drop_column("outreach_lead_links", "kind")
    op.drop_column("outreach_lead_contacts", "email")
    op.drop_index("ix_outreach_leads_helpdesk_tool", table_name="outreach_leads")
    op.drop_index("ix_outreach_leads_tier", table_name="outreach_leads")
    op.drop_index("ix_outreach_leads_score", table_name="outreach_leads")
    op.drop_index("ix_outreach_leads_rank", table_name="outreach_leads")
    op.drop_constraint("ck_outreach_leads_tier", "outreach_leads", type_="check")
    op.drop_constraint("ck_outreach_leads_employee_count", "outreach_leads", type_="check")
    op.drop_constraint("ck_outreach_leads_score", "outreach_leads", type_="check")
    op.drop_constraint("ck_outreach_leads_rank", "outreach_leads", type_="check")
    for column in (
        "rank_review",
        "tier_review",
        "score_review",
        "score",
        "tier",
        "rank",
        "why_now",
        "signal_type",
        "helpdesk_confirmed",
        "helpdesk_tool",
        "segment",
        "employee_count",
        "country",
    ):
        op.drop_column("outreach_leads", column)
