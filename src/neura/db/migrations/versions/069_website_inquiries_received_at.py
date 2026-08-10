"""Index ``website_inquiries`` on the order the dashboard actually reads.

Revision ID: 069_inquiries_received_at
Revises: 068_website_inquiries
Create Date: 2026-08-10

Migration ``068`` indexed ``created_at DESC``, but nothing sorts by
``created_at``. Both real readers use ``received_at``:

* ``GET /api/website-inquiries`` orders ``received_at DESC, id DESC``.
* ``WebsiteInquiryRepository.list_pending_for_snapshot`` filters
  ``received_at < cutoff``.

So every list request was a sequential scan plus a sort, and the
``created_at`` index was dead weight that nobody queried. This adds
``ix_website_inquiries_received_at`` on ``(received_at DESC, id DESC)``
— the exact key pair the ORDER BY names, so it can be walked rather
than sorted, and it also serves the snapshot sweep's range filter on
its leading column.

``ix_website_inquiries_created_at`` is left in place: ``created_at`` and
``received_at`` are both ``now()`` at insert, so it is redundant rather
than wrong, and dropping an index is the kind of thing that wants its
own decision rather than a drive-by in an index-adding migration.

The revision id is shortened to ``069_inquiries_received_at``:
``alembic_version.version_num`` is ``varchar(32)`` and the full
filename-length id is 33 characters, so the stamp UPDATE fails with
``StringDataRightTruncationError`` at the end of an otherwise-successful
upgrade. Migration ``064`` has the same file-vs-id split for the same
reason.

Postgres-only.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "069_inquiries_received_at"
down_revision = "068_website_inquiries"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_index(
        "ix_website_inquiries_received_at",
        "website_inquiries",
        [sa.text("received_at DESC"), sa.text("id DESC")],
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_index("ix_website_inquiries_received_at", table_name="website_inquiries")
