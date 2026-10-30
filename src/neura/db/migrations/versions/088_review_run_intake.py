"""Queued review runs: rows the webhook intake records before any review exists.

Revision ID: 088_review_run_intake
Revises: 087_review_findings

Shadow intake (neura-review PLAN, Phase 3): when Neura's GitHub App webhook
sees ``pull_request`` opened, ready_for_review or synchronize for an
allowlisted repo, it records a ``review_runs`` row with status ``queued`` and
hands it to a dispatch seam. Such a row has no review document yet, so the
columns that come from ``review.json`` become nullable, with one constraint
tying them together:

* ``ck_review_runs_document``: either every document column is set (an
  ingested run, as in 087), or none is and the status is a pre-review one
  (``queued``, ``running``, ``failed``, ``cancelled``, ``superseded``,
  ``skipped_budget``). A ``completed`` or ``degraded`` run always has its
  document.
* ``uq_review_runs_pending_head``: at most one pending (``queued`` or
  ``running``) document-less row per (tenant, repo, pr, head_sha), so webhook
  redeliveries and repeated events for the same head collapse to one row.
  Ingested runs keep the 087 identity key; a NULL ``runner`` never collides
  with it.

Three new nullable columns record where the request came from:
``github_delivery_id`` (``X-GitHub-Delivery``), ``github_installation_id``
(the App installation a runner would mint a token for) and
``github_pr_updated_at`` (the payload's ``pull_request.updated_at``). The last
one orders a PR's heads: webhooks can arrive late or be redelivered, and a
stale head must not supersede the newer head's queued row.

Downgrade deletes document-less rows (they cannot satisfy 087's NOT NULLs)
and restores the 087 shape.
"""

from __future__ import annotations

from alembic import op

revision = "088_review_run_intake"
down_revision = "087_review_findings"
branch_labels = None
depends_on = None

RUNS = "review_runs"

DOCUMENT_COLUMNS = (
    "runner",
    "external_run_id",
    "schema_version",
    "review_sha256",
    "model",
    "tier",
    "effort",
    "review_doc",
)
PENDING_STATUSES = ("queued", "running")
DOCUMENTLESS_STATUSES = (
    "queued",
    "running",
    "failed",
    "cancelled",
    "superseded",
    "skipped_budget",
)


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    for column in DOCUMENT_COLUMNS:
        op.execute(f"ALTER TABLE {RUNS} ALTER COLUMN {column} DROP NOT NULL")
    op.execute(f"ALTER TABLE {RUNS} ADD COLUMN github_delivery_id TEXT")
    op.execute(f"ALTER TABLE {RUNS} ADD COLUMN github_installation_id BIGINT")
    op.execute(f"ALTER TABLE {RUNS} ADD COLUMN github_pr_updated_at TIMESTAMPTZ")

    all_null = " AND ".join(f"{c} IS NULL" for c in DOCUMENT_COLUMNS)
    all_set = " AND ".join(f"{c} IS NOT NULL" for c in DOCUMENT_COLUMNS)
    op.execute(
        f"ALTER TABLE {RUNS} ADD CONSTRAINT ck_review_runs_document CHECK ("
        f"({all_set}) OR ({all_null} AND status IN ({_quoted(DOCUMENTLESS_STATUSES)}))"
        ")"
    )
    op.execute(
        f"CREATE UNIQUE INDEX uq_review_runs_pending_head ON {RUNS} "
        "(tenant_id, repo, pr_number, head_sha) "
        f"WHERE review_doc IS NULL AND status IN ({_quoted(PENDING_STATUSES)})"
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP INDEX IF EXISTS uq_review_runs_pending_head")
    op.execute(f"ALTER TABLE {RUNS} DROP CONSTRAINT IF EXISTS ck_review_runs_document")
    # superseded_by on an ingested run may point at a document-less row.
    op.execute(f"DELETE FROM {RUNS} WHERE review_doc IS NULL")
    op.execute(f"ALTER TABLE {RUNS} DROP COLUMN IF EXISTS github_pr_updated_at")
    op.execute(f"ALTER TABLE {RUNS} DROP COLUMN IF EXISTS github_installation_id")
    op.execute(f"ALTER TABLE {RUNS} DROP COLUMN IF EXISTS github_delivery_id")
    for column in DOCUMENT_COLUMNS:
        op.execute(f"ALTER TABLE {RUNS} ALTER COLUMN {column} SET NOT NULL")
