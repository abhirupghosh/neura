"""Create Better Auth tables and migrate existing users.

Better Auth requires four core tables: user, session, account, verification.
The existing `users` table (plural) is kept intact for backward compatibility
with the FastAPI backend auth layer.  This migration copies seed users into
the Better Auth `user` + `account` tables so they can sign in immediately.

Revision ID: 010
Revises: 009
Create Date: 2026-03-29
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from alembic import op

revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── Better Auth: user table ──────────────────────────────────────────
    op.create_table(
        "user",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("email", sa.String(255), nullable=False, unique=True),
        sa.Column("emailVerified", sa.Boolean, nullable=False, server_default=sa.text("0")),
        sa.Column("image", sa.Text, nullable=True),
        # Custom fields
        sa.Column("role", sa.String(20), nullable=False, server_default="viewer"),
        sa.Column("agentSlot", sa.String(100), nullable=True),
        sa.Column("isActive", sa.Boolean, nullable=False, server_default=sa.text("1")),
        sa.Column("createdAt", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updatedAt", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )

    # ── Better Auth: session table ───────────────────────────────────────
    op.create_table(
        "session",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("expiresAt", sa.DateTime, nullable=False),
        sa.Column("token", sa.String(255), nullable=False, unique=True),
        sa.Column("ipAddress", sa.String(255), nullable=True),
        sa.Column("userAgent", sa.Text, nullable=True),
        sa.Column(
            "userId",
            sa.String(36),
            sa.ForeignKey("user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("createdAt", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updatedAt", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )

    # ── Better Auth: account table ───────────────────────────────────────
    op.create_table(
        "account",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("accountId", sa.String(255), nullable=False),
        sa.Column("providerId", sa.String(255), nullable=False),
        sa.Column(
            "userId",
            sa.String(36),
            sa.ForeignKey("user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("accessToken", sa.Text, nullable=True),
        sa.Column("refreshToken", sa.Text, nullable=True),
        sa.Column("idToken", sa.Text, nullable=True),
        sa.Column("accessTokenExpiresAt", sa.DateTime, nullable=True),
        sa.Column("refreshTokenExpiresAt", sa.DateTime, nullable=True),
        sa.Column("scope", sa.Text, nullable=True),
        sa.Column("password", sa.Text, nullable=True),
        sa.Column("createdAt", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updatedAt", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )

    # ── Better Auth: verification table ──────────────────────────────────
    op.create_table(
        "verification",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identifier", sa.String(255), nullable=False),
        sa.Column("value", sa.Text, nullable=False),
        sa.Column("expiresAt", sa.DateTime, nullable=False),
        sa.Column("createdAt", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updatedAt", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )

    # ── Migrate existing seed users ──────────────────────────────────────
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT id, email, name, password_hash, role, agent_slot, is_active, "
            "created_at, updated_at FROM users WHERE is_active = 1"
        )
    ).fetchall()

    for row in rows:
        user_id = row[0]
        conn.execute(
            sa.text(
                "INSERT INTO `user` (id, name, email, emailVerified, image, role, "
                "agentSlot, isActive, createdAt, updatedAt) "
                "VALUES (:id, :name, :email, 1, NULL, :role, :slot, :active, :cat, :uat)"
            ),
            {
                "id": user_id,
                "name": row[2],
                "email": row[1],
                "role": row[4],
                "slot": row[5],
                "active": row[6],
                "cat": row[7],
                "uat": row[8],
            },
        )
        # Create a credential account with the existing bcrypt password hash
        conn.execute(
            sa.text(
                "INSERT INTO account (id, accountId, providerId, userId, password, "
                "createdAt, updatedAt) "
                "VALUES (:id, :acct_id, 'credential', :uid, :pw, :cat, :uat)"
            ),
            {
                "id": str(uuid.uuid4()),
                "acct_id": user_id,
                "uid": user_id,
                "pw": row[3],  # bcrypt hash
                "cat": row[7],
                "uat": row[8],
            },
        )


def downgrade() -> None:
    op.drop_table("verification")
    op.drop_table("account")
    op.drop_table("session")
    op.drop_table("user")
