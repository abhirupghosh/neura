"""Per-user GitHub App user access tokens and the audit log of actions taken with them.

Revision ID: 097_user_github_tokens
Revises: 096_review_launcher_presence

Neura's PR review screens act on GitHub *as the signed-in user* (approve, request
changes, comment, reply, resolve, merge, ...) so approvals count as that user's
real reviews. The token is a GitHub App user access token (``ghu_``), limited to
the App's installation permissions and the user's own access, with an 8 hour
expiry and a rotating refresh token (``ghr_``).

``user_github_tokens``: one row per Neura user.

* ``user_id``: PK, FK ``users.id`` ``ON DELETE CASCADE``.
* ``github_user_id`` / ``github_login``: the GitHub account the token acts as.
  ``github_user_id`` is unique, so one GitHub account cannot be bound to two
  Neura users.
* ``client_id``: the App client id that issued the token. A token issued to a
  different (re-registered) App is treated as needing a reconnect.
* ``access_token_encrypted`` / ``refresh_token_encrypted``: Fernet ciphertext
  (``GITHUB_TOKEN_ENCRYPTION_KEY``, the key that already protects the App's own
  secrets in ``github_app_config``). Plaintext never reaches this table.
* ``*_expires_at``: NULL when GitHub issued a non-expiring token.
* ``status``: ``active`` or ``reconnect_required`` (refresh failed or GitHub
  answered 401); ``status_reason`` is a fixed code, never a GitHub message.

Disconnect revokes the grant on GitHub and deletes the row, so nothing is kept
at rest after a disconnect.

``github_user_action_audit``: one row per attempted write action, success or
failure. ``detail`` holds non-sensitive facts (merge method, SHAs, GitHub ids,
body length). It never stores tokens or comment bodies.

Postgres-only.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "097_user_github_tokens"
down_revision = "096_review_launcher_presence"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "user_github_tokens",
        sa.Column("user_id", sa.String(36), primary_key=True),
        sa.Column("github_user_id", sa.BigInteger(), nullable=False),
        sa.Column("github_login", sa.Text(), nullable=False),
        sa.Column("client_id", sa.Text(), nullable=False),
        sa.Column("access_token_encrypted", sa.Text(), nullable=False),
        sa.Column("access_token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refresh_token_encrypted", sa.Text(), nullable=True),
        sa.Column("refresh_token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'active'")),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("last_refreshed_at", sa.DateTime(timezone=True), nullable=True),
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
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'reconnect_required')",
            name="ck_user_github_tokens_status",
        ),
        sa.UniqueConstraint("github_user_id", name="uq_user_github_tokens_github_user"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_user_github_tokens_user",
            ondelete="CASCADE",
        ),
    )
    op.create_table(
        "github_user_action_audit",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("github_login", sa.Text(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("repo", sa.Text(), nullable=True),
        sa.Column("pr_number", sa.Integer(), nullable=True),
        sa.Column("target", sa.Text(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column(
            "detail",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "outcome IN ('ok', 'rejected', 'error')",
            name="ck_github_user_action_audit_outcome",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_github_user_action_audit_user",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_github_user_action_audit_user_time",
        "github_user_action_audit",
        ["user_id", "created_at"],
    )
    op.create_index(
        "ix_github_user_action_audit_pr_time",
        "github_user_action_audit",
        ["repo", "pr_number", "created_at"],
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    op.drop_index("ix_github_user_action_audit_pr_time", table_name="github_user_action_audit")
    op.drop_index("ix_github_user_action_audit_user_time", table_name="github_user_action_audit")
    op.drop_table("github_user_action_audit")
    op.drop_table("user_github_tokens")
