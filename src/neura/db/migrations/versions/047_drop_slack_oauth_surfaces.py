"""Drop per-user Slack OAuth surfaces.

The per-user Slack OAuth flow and admin-configured workspace tokens are
being retired in favor of the org-wide ``SLACK_BOT_TOKEN`` /
``SLACK_SIGNING_SECRET`` / ``SLACK_APP_TOKEN`` env vars (sourced from
Infisical). All routes, repositories, and the frontend connect UI that
backed the per-user flow have been removed in the same PR; this
migration drops the dead storage:

* ``user_slack_tokens`` -- per-user encrypted OAuth tokens. No surviving
  caller after this PR; the static ``SLACK_USER_MAP`` env-var fallback
  remains the only way to resolve a Slack user id to a Neura email.
* ``slack_oauth_config`` -- the admin-configured workspace OAuth app +
  workspace bot token. Bolt now boots exclusively from
  ``settings.SLACK_BOT_TOKEN``; no DB read survives.

This migration is intentionally **irreversible**: the rows it drops are
encrypted auth material that nothing reads anymore, so re-creating empty
tables on downgrade would be misleading. ``DROP TABLE IF EXISTS`` makes
the upgrade idempotent across environments where one of the tables may
already have been dropped by hand.

Revision ID: 047
Revises: 046
Create Date: 2026-05-28
"""

from __future__ import annotations

from alembic import op

revision = "047"
down_revision = "046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS user_slack_tokens")
    op.execute("DROP TABLE IF EXISTS slack_oauth_config")


def downgrade() -> None:
    raise NotImplementedError(
        "047 is irreversible -- data was discarded along with the integration"
    )
