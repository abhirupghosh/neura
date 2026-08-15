"""Add ``user_api_tokens`` and backfill from ``users.api_token``.

Revision ID: 071_user_api_tokens
Revises: 070_generic_evidence
Create Date: 2026-08-14

One hashed bearer row per minted personal API token. ``users.api_token``
stays as a legacy fallback so existing MCP configs keep working; new
mints write only this table.

Backfill hashes each non-null ``users.api_token`` with SHA-256 (same
function as application code) and names the row ``Migrated``.

The revision id is ``071_user_api_tokens`` (19 chars) so it fits in
``alembic_version.version_num`` (varchar(32)).

Postgres-only.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "071_user_api_tokens"
down_revision = "070_generic_evidence"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        "user_api_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(12), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint("token_hash", name="uq_user_api_tokens_token_hash"),
    )
    op.create_index(
        "ix_user_api_tokens_user_issued",
        "user_api_tokens",
        ["user_id", sa.text("issued_at DESC")],
    )
    op.create_foreign_key(
        "fk_user_api_tokens_user",
        "user_api_tokens",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )

    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT id, api_token, api_token_issued_at, created_at "
            "FROM users WHERE api_token IS NOT NULL AND api_token <> ''"
        )
    ).fetchall()
    now = datetime.now(UTC)
    insert = sa.text(
        "INSERT INTO user_api_tokens "
        "(id, user_id, name, token_hash, fingerprint, issued_at, "
        "last_used_at, revoked_at, created_at) "
        "VALUES (:id, :user_id, :name, :token_hash, :fingerprint, "
        ":issued_at, NULL, NULL, :created_at)"
    )
    for row in rows:
        mapping = row._mapping
        raw = mapping["api_token"]
        digest = hashlib.sha256(raw.encode()).hexdigest()
        issued = mapping["api_token_issued_at"] or mapping["created_at"] or now
        bind.execute(
            insert,
            {
                "id": str(uuid.uuid4()),
                "user_id": mapping["id"],
                "name": "Migrated",
                "token_hash": digest,
                "fingerprint": digest[:12],
                "issued_at": issued,
                "created_at": now,
            },
        )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_constraint("fk_user_api_tokens_user", "user_api_tokens", type_="foreignkey")
    op.drop_index("ix_user_api_tokens_user_issued", table_name="user_api_tokens")
    op.drop_table("user_api_tokens")
