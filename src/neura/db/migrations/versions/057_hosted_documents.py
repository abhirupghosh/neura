"""Add hosted documents (project-scoped markdown / HTML hosting).

Revision ID: 057_hosted_documents
Revises: 056_db_view_layout_board
Create Date: 2026-06-14

Project: "Hosted Documents". A user (via the dashboard) or an agent (via the
``/mcp/docs`` MCP server) uploads a markdown or HTML document, ties it to a
Neura **project**, names it, and gets a **shareable link**. Documents are
rendered + served back as HTML — markdown is rendered, uploaded HTML is
sanitized — at a stable link.

Two visibility modes (per the locked product decisions):

* ``project`` (default) — auth-gated: only authenticated members of the
  owning project can view, served same-origin by the main app behind a
  strict CSP.
* ``public`` — anyone with the link can view, no login. Served by the
  separate origin-isolated **share service** (``share.neura.abhirupghosh.com``) so
  user-uploaded HTML can never reach the main app's cookies/session.

The raw document bytes live in the existing S3/MinIO bucket (reusing
``ctx.s3_storage``); this table is the metadata + access-control spine.

Interpretation notes (per "make a reasonable choice and document it"):

1. **Enum encoding.** ``doc_type`` / ``visibility`` are ``TEXT`` + ``CHECK``
   constraints, not native Postgres ``ENUM`` types — mirroring
   ``todos.status`` (051) and ``code_sessions.status`` (050). Adding a value
   is a one-line constraint swap, not a transactional ``ALTER TYPE``. (The
   older ``files`` table from 035 used native enums; new tables follow the
   TEXT+CHECK convention established since.)
2. **UUID PK.** ``documents.id`` is a real ``UUID`` with a
   ``gen_random_uuid()`` server default, like ``todos`` (051). The
   repository nonetheless inserts an explicit id so it can read the row back
   without a RETURNING round-trip through ``BaseRepository``.
3. **project_id type / FK.** ``projects.project_id`` is ``VARCHAR(36)``
   (migration 002), so ``project_id`` is ``String(36)`` with a real FK to
   ``projects.project_id`` ``ON DELETE CASCADE`` — exactly the linkage
   ``files`` (035) uses. A document cannot outlive its project.
4. **owner_user_id FK.** The creator must be a real Neura user;
   ``String(36)`` FK to ``users.id`` (no cascade — keep the document if the
   user row is later soft-handled, matching ``files``).
5. **share_token.** A high-entropy URL-safe token (``secrets.token_urlsafe``)
   minted by the repository, ``UNIQUE`` so the public share route can resolve
   a single row. Carried for ``project`` docs too so flipping a doc to
   ``public`` needs no new identifier.

Postgres-only — guarded by ``_is_postgres()``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from neura.db.migrations.dialect_helpers import (
    drop_updated_at_trigger,
    install_updated_at_trigger,
    updated_at_default,
)

revision = "057_hosted_documents"
down_revision = "056_db_view_layout_board"
branch_labels = None
depends_on = None

_DOC_TYPES = ("markdown", "html")
_VISIBILITIES = ("project", "public")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        "documents",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        # The repo (owner/name) the uploader / agent associated; informational
        # + a filter dimension. Nullable: a manual upload may not name a repo.
        sa.Column("repo_full_name", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "doc_type",
            sa.Text(),
            nullable=False,
        ),
        sa.Column(
            "visibility",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'project'"),
        ),
        sa.Column("share_token", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column(
            "content_type",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'text/markdown'"),
        ),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("checksum_sha256", sa.String(64), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=updated_at_default(),
        ),
        sa.CheckConstraint(
            _in_list("doc_type", _DOC_TYPES),
            name="ck_documents_doc_type",
        ),
        sa.CheckConstraint(
            _in_list("visibility", _VISIBILITIES),
            name="ck_documents_visibility",
        ),
        sa.UniqueConstraint("share_token", name="uq_documents_share_token"),
        sa.UniqueConstraint("storage_key", name="uq_documents_storage_key"),
    )
    install_updated_at_trigger("documents")
    op.create_foreign_key(
        "fk_documents_project",
        "documents",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_documents_owner",
        "documents",
        "users",
        ["owner_user_id"],
        ["id"],
    )
    # Project listing (the default read): project + freshest first.
    op.create_index(
        "ix_documents_project",
        "documents",
        ["project_id", "created_at"],
    )
    # Public share resolution rides the unique constraint; repo lookups by
    # repo_full_name get a partial index (only rows that name a repo).
    op.execute(
        "CREATE INDEX ix_documents_repo ON documents (repo_full_name) "
        "WHERE repo_full_name IS NOT NULL"
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.execute("DROP INDEX IF EXISTS ix_documents_repo")
    op.drop_index("ix_documents_project", table_name="documents")
    op.drop_constraint("fk_documents_owner", "documents", type_="foreignkey")
    op.drop_constraint("fk_documents_project", "documents", type_="foreignkey")
    drop_updated_at_trigger("documents")
    op.drop_table("documents")
