"""users.auth_user_id — operator-verified link to a Better Auth identity.

Legacy ``users`` rows (e.g. the seed admin ``a0000000-…-001``) predate Better
Auth, whose primary keys differ. The proxy resolves such a caller by the
signed Better Auth id first and falls back to the unsigned ``X-User-Email``;
because that email is unverified, ``api_auth._drop_admin_on_unverified_email_link``
strips ``admin`` from a row adopted that way. That locked the real admin out of
every admin gate.

This column lets an operator state the link explicitly: when the signed id
equals ``users.auth_user_id`` the adopted row keeps its stored role. It is set
by hand (never by the proxy or any request path) and is unique so one Better
Auth identity can speak for at most one row.

Nullable, no default, no backfill: every existing row keeps today's behaviour.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "074_users_auth_user_id"
down_revision = "073_github_pr_comment_mining"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("auth_user_id", sa.Text(), nullable=True))
    op.create_index(
        "uq_users_auth_user_id",
        "users",
        ["auth_user_id"],
        unique=True,
        postgresql_where=sa.text("auth_user_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_users_auth_user_id", table_name="users")
    op.drop_column("users", "auth_user_id")
