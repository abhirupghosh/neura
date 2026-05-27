"""Add ``user_identity_links`` — bridge from Neura user → external provider person.

Revision ID: 042
Revises: 041
Create Date: 2026-05-27

Phase 4a of project 014 (Automations primitive), Linear ticket
``NEURA-615``. The Phase 4 spec (``docs/projects/014-automations/spec.md``
§Resolution of open questions item 2) calls for a self-serve identity
link table that lets the fan-out resolver (lands in Phase 4b) translate
an external provider person reference — today only ``provider='notion'``
— to a Neura ``users.id`` so per-employee briefs land in the right
chat thread.

Schema:

* ``id`` — UUID PK (server default ``gen_random_uuid()``).
* ``user_id`` — Neura user id, FK to ``users(id)`` with
  ``ON DELETE CASCADE`` so unlinking a user cascades through.
  ``users.id`` is ``VARCHAR(36)`` in this codebase (see migration 003),
  so this column is ``String(36)`` to match.
* ``provider`` — opaque text, e.g. ``'notion'``. Open-ended so a future
  Slack / Linear / Google identity link doesn't need a new migration.
* ``external_id`` — the provider-side identifier (Notion person UUID).
* ``external_email`` — optional copy of the email we matched on, kept
  for audit / debugging only. The user_id is the source of truth.
* ``verified_at`` — nullable timestamp set when the user confirmed the
  match in the UI. Today the begin/verify flow is single-shot so this
  is always set on insert, but the column shape leaves room for a
  future async/email-confirmation flow.
* ``created_at`` — wall-clock timestamp.

Unique constraints:

* ``UNIQUE (provider, external_id)`` — one Notion person UUID maps to
  exactly one Neura user across the whole table.
* ``UNIQUE (user_id, provider)`` — a Neura user has at most one link
  per provider. A re-link from the UI is a delete-then-insert (or an
  upsert) on the repo side, not two rows.

Index:

* ``ix_user_identity_links_user`` — covers the common per-user lookup
  on the ``/settings/identities`` page.

Postgres-only — guarded by ``_is_postgres()`` to match the surrounding
migrations.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "042"
down_revision = "041"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        "user_identity_links",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("external_email", sa.Text(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "provider",
            "external_id",
            name="uq_user_identity_links_external",
        ),
        sa.UniqueConstraint(
            "user_id",
            "provider",
            name="uq_user_identity_links_user_provider",
        ),
    )
    op.create_foreign_key(
        "fk_user_identity_links_user",
        "user_identity_links",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_user_identity_links_user",
        "user_identity_links",
        ["user_id"],
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_index("ix_user_identity_links_user", table_name="user_identity_links")
    op.drop_constraint(
        "fk_user_identity_links_user",
        "user_identity_links",
        type_="foreignkey",
    )
    op.drop_table("user_identity_links")
