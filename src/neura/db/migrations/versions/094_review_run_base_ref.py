"""Record each review run's PR base branch.

Revision ID: 094_review_run_base_ref
Revises: 093_sales_mcp_audit

``review_runs.base_ref`` is ``pull_request.base.ref`` as the webhook intake saw it
(``neura.reviews.intake``), and ``base_ref_at`` is when GitHub said so (the delivery's
``pull_request.updated_at``; the lookup time for a worker backfill). Readers take the base
with the latest ``base_ref_at``, and writes never move a row back in time, so a late or
redelivered webhook can never undo a newer retarget. The review worker reads the base to
choose a review policy (neura-review LIVE-CONTRACT A4: PRs whose base is ``staging``
get the ensemble).
Before this column the worker asked GitHub with a ``contents:read`` installation
token, which cannot read pull requests, so no staging PR ever got the policy.

Nullable with no default: existing rows stay NULL. The worker fills a NULL from
GitHub once per PR (a dedicated ``pull_requests:read`` lookup) and the next webhook
delivery for the PR fills it too, so no backfill runs here. A retarget
(``pull_request.edited`` with ``changes.base``) updates every row of the PR.

Adding a nullable column with no default is a catalog-only change in Postgres
(no table rewrite); ``lock_timeout`` bounds the wait for the brief exclusive lock.
The length CHECK is added ``NOT VALID`` and deliberately not validated: Alembic runs
the whole migration in one transaction, so a VALIDATE would scan ``review_runs`` while
that lock is still held. A ``NOT VALID`` check is still enforced on every insert and
update, and every existing row is NULL, so it already holds for the whole table.

Deploy order: ``neura-api`` applies this at startup, the review worker does not. The
worker tolerates the column being absent (its base-ref read fails soft and is noted),
but deploy the API first so intake starts recording base refs.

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
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS base_ref_at TIMESTAMPTZ")
    op.execute(
        f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '{CHECK}') "
        f"THEN ALTER TABLE {TABLE} ADD CONSTRAINT {CHECK} "
        "CHECK (base_ref IS NULL OR char_length(base_ref) BETWEEN 1 AND 255) NOT VALID; "
        "END IF; END $$"
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CHECK}")
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS base_ref_at")
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS base_ref")
