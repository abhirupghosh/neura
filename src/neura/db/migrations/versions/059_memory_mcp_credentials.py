"""Add encrypted Neura memory MCP credential storage.

Revision ID: 059_memory_mcp_credentials
Revises: 058_multi_binding_integrations
Create Date: 2026-06-15

Stores the internal memory MCP OAuth client credential as ciphertext while
keeping runtime use default-off. The table is tenant-keyed even though the
current deployment is internal-only, so the secret store does not become a
future tenant-isolation exception.

Postgres-only — guarded by ``_is_postgres()``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "059_memory_mcp_credentials"
down_revision = "058_multi_binding_integrations"
branch_labels = None
depends_on = None

TENANT_DEFAULT = "platform"
TENANT_SETTING = "app.current_tenant_id"
TABLE_NAME = "memory_mcp_credentials"
POLICY_NAME = "rls_memory_mcp_credentials_tenant_isolation"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        TABLE_NAME,
        sa.Column("tenant_id", sa.String(64), nullable=False, server_default=TENANT_DEFAULT),
        sa.Column("credential_key", sa.String(80), nullable=False),
        sa.Column("token_url", sa.Text(), nullable=False),
        sa.Column("client_id", sa.Text(), nullable=False),
        sa.Column("client_secret_encrypted", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False, server_default="read"),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("updated_by_user_id", sa.String(36), nullable=True),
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
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("tenant_id", "credential_key", name="pk_memory_mcp_credentials"),
    )
    op.create_index(
        "idx_memory_mcp_credentials_updated_at",
        TABLE_NAME,
        ["tenant_id", "updated_at"],
    )
    op.create_foreign_key(
        "fk_memory_mcp_credentials_created_by_user",
        TABLE_NAME,
        "users",
        ["created_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_memory_mcp_credentials_updated_by_user",
        TABLE_NAME,
        "users",
        ["updated_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute(f"ALTER TABLE {TABLE_NAME} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE_NAME} FORCE ROW LEVEL SECURITY")
    clause = f"tenant_id = current_setting('{TENANT_SETTING}', true)"
    op.execute(
        f"CREATE POLICY {POLICY_NAME} ON {TABLE_NAME} "
        f"USING ({clause}) WITH CHECK ({clause})"
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.execute(f"DROP POLICY IF EXISTS {POLICY_NAME} ON {TABLE_NAME}")
    op.execute(f"ALTER TABLE {TABLE_NAME} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE_NAME} DISABLE ROW LEVEL SECURITY")
    op.drop_constraint(
        "fk_memory_mcp_credentials_updated_by_user",
        TABLE_NAME,
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_memory_mcp_credentials_created_by_user",
        TABLE_NAME,
        type_="foreignkey",
    )
    op.drop_index("idx_memory_mcp_credentials_updated_at", table_name=TABLE_NAME)
    op.drop_table(TABLE_NAME)
