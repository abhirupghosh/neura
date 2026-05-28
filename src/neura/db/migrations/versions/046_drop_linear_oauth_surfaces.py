"""Drop the per-user Linear OAuth surfaces.

Neura no longer supports per-user Linear OAuth. All Linear writes are
authenticated by the org-wide ``LINEAR_API_KEY`` (injected via
Infisical). The per-user token table and the admin OAuth-config
singleton are both removed.

* ``user_linear_tokens``    -- encrypted per-user access / refresh tokens
  from the (now-deleted) ``/api/linear/oauth/*`` callback flow. No row
  is ever read at runtime anymore; the ``TokenManager`` is deleted in
  the same PR.
* ``linear_oauth_config``   -- admin singleton holding the OAuth client
  id/secret, the workspace API key fallback, and the redirect URI. The
  workspace API key is now read straight from ``settings.LINEAR_API_KEY``
  on every call; the OAuth client id/secret are unused.

The migration is intentionally **irreversible**: the dropped rows hold
stale auth material that nothing reads anymore, so re-creating empty
tables on downgrade would be misleading. Each ``DROP TABLE`` is wrapped
in ``IF EXISTS`` so the migration is idempotent across environments
where one of these tables may already have been dropped manually.

Revision ID: 046
Revises: 045
Create Date: 2026-05-28
"""

from __future__ import annotations

from alembic import op

revision = "046"
down_revision = "045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS user_linear_tokens")
    op.execute("DROP TABLE IF EXISTS linear_oauth_config")


def downgrade() -> None:
    raise NotImplementedError(
        "046 is irreversible -- per-user Linear OAuth was retired in favour of "
        "the org-wide LINEAR_API_KEY; restoring the dropped tables would not "
        "restore the auth material they held."
    )
