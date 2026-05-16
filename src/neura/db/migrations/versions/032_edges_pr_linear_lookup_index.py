"""Add edges (tenant_id, edge_type, to_entity_id) index for find_prs_for_linear_issue.

Revision ID: 032_edges_pr_linear_lookup_index
Revises: 031_api_token_issued_at
Create Date: 2026-05-16

Supports the reverse-link query introduced for the PR <-> Linear companion
endpoint (``GET /api/proxy/linear/{identifier}/prs`` and the underlying
``find_prs_for_linear_issue`` helper). The hot path is::

    SELECT ...
      FROM edges edge
      JOIN entities linear_entity ON linear_entity.id = edge.to_entity_id
     WHERE edge.tenant_id = %s
       AND edge.edge_type = 'PR_COMPANION_LINEAR_COMMENT_WRITEBACK'
       AND <linear identifier match on linear_entity>

Without this index Postgres must scan every edge in the tenant (the existing
``idx_edges_tenant_type`` is keyed on ``(tenant_id, edge_type, created_at)``
so it cannot probe by ``to_entity_id``, and ``idx_edges_from_to_type`` leads
with ``from_entity_id`` which the reverse lookup does not filter on). The new
index makes the lookup cost proportional to the number of matching edges,
which is also the desirable shape for any future ``edge_type``-keyed reverse
lookups (ticket -> discussions, ticket -> artifacts, etc.).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "032_edges_pr_linear_lookup_index"
down_revision = "031_api_token_issued_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # MySQL doesn't support CREATE INDEX IF NOT EXISTS (Postgres-only); the
    # original migration shipped that flag and failed in prod with error 1064.
    # Reflect first and only create if missing — dialect-portable.
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = {ix["name"] for ix in inspector.get_indexes("edges")}
    if "ix_edges_pr_linear_lookup" not in existing:
        op.create_index(
            "ix_edges_pr_linear_lookup",
            "edges",
            ["tenant_id", "edge_type", "to_entity_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = {ix["name"] for ix in inspector.get_indexes("edges")}
    if "ix_edges_pr_linear_lookup" in existing:
        op.drop_index("ix_edges_pr_linear_lookup", table_name="edges")
