"""Drop vestigial per-user ChatGPT and Devin token tables.

Both integrations were removed from the codebase: there is no UI, no
runtime caller, and (in production) no user has ever connected an
account through them. The two repository classes and their API routers
were deleted in the same PR; this migration drops the dead storage.

* ``user_chatgpt_tokens`` -- backed the (now-removed) Codex OAuth wizard
  and per-user ChatGPT subscription token storage. ``CodexProvider``
  remains in the codebase but operates exclusively in API-key mode.
* ``user_devin_tokens`` -- backed the (now-removed) ``/api/devin``
  surface. The frontend ``devin/connect-button`` component is orphaned
  and will be cleaned up alongside the API surface in a follow-up PR.

This migration is intentionally **irreversible**: the rows it drops are
stale auth material that nothing reads anymore, so re-creating empty
tables on downgrade would be misleading. Each ``DROP TABLE`` is wrapped
in ``IF EXISTS`` so the migration is idempotent across environments
where one of these tables may already have been dropped manually.

Revision ID: 045
Revises: 044_workbench_consolidation
Create Date: 2026-05-28
"""

from __future__ import annotations

from alembic import op

revision = "045"
down_revision = "044_workbench_consolidation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS user_chatgpt_tokens")
    op.execute("DROP TABLE IF EXISTS user_devin_tokens")


def downgrade() -> None:
    raise NotImplementedError(
        "045 is irreversible -- data was discarded along with the integrations"
    )
