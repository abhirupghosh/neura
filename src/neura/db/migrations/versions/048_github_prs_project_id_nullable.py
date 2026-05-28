"""Make ``github_prs.project_id`` nullable and decouple webhook cache from project links.

Revision ID: 048
Revises: 047
Create Date: 2026-05-28

Background
----------

The ``github_prs`` cache table was introduced in migration ``040`` with
``project_id`` declared ``NOT NULL`` and a ``CASCADE`` FK to
``projects.project_id``. The webhook processor used that hard linkage as
a write-gate: any GitHub event arriving for a repo that was not
explicitly linked to a Neura project via ``project_integrations`` was
silently dropped.

That gate diverged from the user's mental model — the Repositories tab
should reflect every repo the Neura GitHub App can see, not just the
handful that have a manual project link. To let the webhook processor
upsert PRs for *every* accessible repo (so the org-wide
``/repos`` page is non-empty by default), we need ``project_id`` to be
nullable.

What this migration does
------------------------

1. Drop the existing ``fk_github_prs_project`` FK constraint (it was
   ``ON DELETE CASCADE``).
2. Recreate the FK with ``ON DELETE SET NULL`` so deleting a project
   no longer evaporates its cached PRs — the rows persist as
   "unlinked" cache entries that still surface on the org-wide page.
3. Set ``project_id`` to ``NULL``-able.

What this migration does NOT do
--------------------------------

* It does not touch the ``(project_id, repo_full_name, pr_number)``
  unique constraint. Postgres treats ``NULL`` as distinct from every
  other ``NULL`` in a multi-column unique index, so two
  webhook-driven upserts for the same repo + PR number with
  ``project_id IS NULL`` would each succeed and create two rows. The
  application code (``GitHubPRRepository.upsert``) routes
  null-project writes through a separate ``ON CONFLICT (repo_full_name,
  pr_number) WHERE project_id IS NULL`` path — paired with the partial
  unique index added below to enforce idempotency for the unlinked case.
* It does not backfill or rewrite any existing rows. The two rows in
  production (per pre-migration audit) keep their existing ``project_id``.

Reversibility
-------------

``downgrade()`` restores the ``NOT NULL`` constraint and reverts the FK
back to ``ON DELETE CASCADE``. The downgrade refuses to run if any row
has ``project_id IS NULL`` to avoid a silent ``NOT NULL`` violation; if
the rollback is required, the operator must first either delete or
backfill those rows.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "048"
down_revision = "047"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    # Drop the cascading FK first — we replace it with SET NULL below.
    # The constraint name comes from migration ``040``.
    op.drop_constraint("fk_github_prs_project", "github_prs", type_="foreignkey")

    # Make ``project_id`` nullable. ``ALTER TABLE … ALTER COLUMN … DROP NOT NULL``
    # is metadata-only on Postgres so no full-table rewrite.
    op.alter_column("github_prs", "project_id", existing_type=sa.String(36), nullable=True)

    # Recreate the FK with ON DELETE SET NULL so cached PRs survive
    # project deletion as "unlinked" entries.
    op.create_foreign_key(
        "fk_github_prs_project",
        "github_prs",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="SET NULL",
    )

    # Partial unique index for the unlinked (project_id IS NULL) case.
    # The existing multi-column unique constraint
    # ``uq_github_prs_project_repo_number`` does not enforce uniqueness
    # when ``project_id`` is NULL (Postgres treats NULLs as distinct in
    # multi-column unique indexes), so the webhook upsert path needs a
    # separate idempotency anchor for the null-project rows.
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_github_prs_unlinked_repo_number
        ON github_prs (repo_full_name, pr_number)
        WHERE project_id IS NULL
        """
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    # Safety check: refuse to downgrade if any row would violate the
    # restored NOT NULL constraint. Surfacing the row count helps the
    # operator decide whether to backfill or delete the offending rows.
    bind = op.get_bind()
    result = bind.execute(sa.text("SELECT COUNT(*) FROM github_prs WHERE project_id IS NULL"))
    null_count = int(result.scalar() or 0)
    if null_count > 0:
        raise RuntimeError(
            f"Cannot downgrade 045: {null_count} row(s) in github_prs have "
            "project_id IS NULL. Backfill or delete them first."
        )

    op.execute("DROP INDEX IF EXISTS uq_github_prs_unlinked_repo_number")

    op.drop_constraint("fk_github_prs_project", "github_prs", type_="foreignkey")

    op.alter_column("github_prs", "project_id", existing_type=sa.String(36), nullable=False)

    op.create_foreign_key(
        "fk_github_prs_project",
        "github_prs",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="CASCADE",
    )
