"""Record each review run's PR base branch.

Revision ID: 094_review_run_base_ref
Revises: 093_sales_mcp_audit

``review_runs.base_ref`` is ``pull_request.base.ref`` as the webhook intake saw it
(``neura.reviews.intake``). The review worker reads it to choose a review policy
(neura-review LIVE-CONTRACT A4: PRs whose base is ``staging`` get the ensemble).
Before this column the worker asked GitHub with a ``contents:read`` installation
token, which cannot read pull requests, so no staging PR ever got the policy.

Nullable with no default: existing rows stay NULL. The worker fills a NULL from
GitHub once per PR (a dedicated ``pull_requests:read`` lookup) and the next webhook
delivery for the PR fills it too, so no backfill runs here. A retarget
(``pull_request.edited`` with ``changes.base``) updates every row of the PR.

Adding a nullable column with no default is a catalog-only change in Postgres
(no table rewrite); ``lock_timeout`` bounds the wait for the brief exclusive lock.
The CHECK is added ``NOT VALID`` and validated separately, so it does not hold that
lock while it scans existing rows (all NULL).

Postgres-only.
"""

from __future__ import annotations

from alembic import op

revision = "094_review_run_base_ref"
down_revision = "093_sales_mcp_audit"
branch_labels = None
depends_on = None

TABLE = "review_runs"
CHECK = "review_runs_base_ref_length"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS base_ref TEXT")
    op.execute(
        f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '{CHECK}') "
        f"THEN ALTER TABLE {TABLE} ADD CONSTRAINT {CHECK} "
        "CHECK (base_ref IS NULL OR char_length(base_ref) BETWEEN 1 AND 255) NOT VALID; "
        "END IF; END $$"
    )
    op.execute(f"ALTER TABLE {TABLE} VALIDATE CONSTRAINT {CHECK}")


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CHECK}")
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS base_ref")
