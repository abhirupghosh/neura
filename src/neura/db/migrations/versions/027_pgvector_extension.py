"""Install pgvector + pg_trgm extensions on Postgres (Phase 0a cutover).

Phase 0b adds the entity-graph schema, which uses pgvector for embeddings and
pg_trgm for trigram similarity on entity titles. Installing the extensions
here keeps the schema migration in 0b focused on tables/policies — the
extensions are a database-level prerequisite that has to land first.

This migration is a no-op on MySQL: the extensions only exist on Postgres.

Revision ID: 027_pgvector_extension
Revises: 026_llm_usage_events
Create Date: 2026-05-09
"""

from __future__ import annotations

from alembic import op

revision = "027_pgvector_extension"
down_revision = "026_llm_usage_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # ``vector`` is the extension name shipped by the pgvector project (the
    # PyPI/NPM package is "pgvector" but the SQL extension is just "vector").
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
    op.execute("DROP EXTENSION IF EXISTS vector")
