"""Allow multiple project_integrations rows per (project_id, integration_type).

Revision ID: 058_project_integrations_multi_binding
Revises: 057_hosted_documents
Create Date: 2026-06-14

Background
----------

Migration ``017`` created ``project_integrations`` with a UNIQUE index on
``(project_id, integration_type)`` — enforcing exactly one binding of each
type (one GitHub repo, one Linear project, one Notion workspace, …) per
project. The "multi-binding integrations" feature (ADR 0026) replaces that
one-per-type model with **full fan-out**: a project may bind N GitHub repos,
N Linear projects/teams, N Notion workspaces, and N Slack channels, all
treated as equal peers (no "primary" binding). The ``project_integrations``
rows become the canonical source of truth; the legacy single-value columns on
``projects`` (``linear_project_id``, ``linear_team_id``, ``notion_root_page_id``,
``allowed_notion_page_ids``) are kept nullable for back-compat but are no longer
the source of truth.

What this migration does
------------------------

1. Drop the UNIQUE index ``idx_pi_project_type`` and replace it with a
   plain (non-unique) composite index of the same name + columns, so the
   common "all bindings of type X for project P" lookup stays index-backed
   while N rows per pair are now permitted.
2. Add a nullable ``label`` column (``VARCHAR(200)``) — a human-friendly,
   per-binding display name (e.g. "Frontend repo", "Backend team"). Optional;
   the UI falls back to the config's natural identifier (repo_full_name,
   workspace_name, …) when empty.

What this migration does NOT do
-------------------------------

* It does not drop the legacy single-value columns on ``projects``. They stay
  nullable for back-compat during the deprecation window (ADR 0026). A later
  migration removes them once every reader is confirmed off them.
* It does not backfill ``label`` for existing rows — they stay ``NULL``.

Postgres-only — guarded by ``_is_postgres()`` (mirrors 048/057).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "058_project_integrations_multi_binding"
down_revision = "057_hosted_documents"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    # 1. Drop the UNIQUE index and recreate it non-unique (same name/columns)
    #    so the (project_id, integration_type) lookup stays index-backed but
    #    N rows per pair are permitted.
    op.drop_index("idx_pi_project_type", table_name="project_integrations")
    op.create_index(
        "idx_pi_project_type",
        "project_integrations",
        ["project_id", "integration_type"],
        unique=False,
    )

    # 2. Add a nullable per-binding display label.
    op.add_column(
        "project_integrations",
        sa.Column("label", sa.String(200), nullable=True),
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_column("project_integrations", "label")

    # Restore the UNIQUE index. This will FAIL if duplicate
    # (project_id, integration_type) rows exist — by design: the operator
    # must collapse duplicates to one-per-type before rolling back.
    op.drop_index("idx_pi_project_type", table_name="project_integrations")
    op.create_index(
        "idx_pi_project_type",
        "project_integrations",
        ["project_id", "integration_type"],
        unique=True,
    )
