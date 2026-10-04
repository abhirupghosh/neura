"""The digest export feed: a change stamp on every digest write, and tombstones.

Revision ID: 027_digest_export_feed
Revises: 026_session_digest_indexes

Why. ``GET /api/telemetry/export/digests`` (:mod:`neura.server.api_telemetry_export`)
hands digests to the knowledge-base collector, which keeps a cursor and asks
for what changed since. ``generated_at`` cannot be that cursor:

* the hourly job re-redacts stored digests in place after a redaction rule
  change (``session_digest_derivation.rescrub_stale``) without touching
  ``generated_at`` — keyed on it, the knowledge base would keep the copy the new rule
  exists to scrub;
* the job deletes a digest whose root has become another session's child
  (``drop_orphaned``; the new root's family is digested instead). A feed of
  rows alone cannot say so, and the knowledge base would keep both pages.

What.

* ``telemetry_session_digests.changed_at`` — the database clock at the last
  write of any kind. A ``BEFORE INSERT OR UPDATE`` trigger stamps it, so the
  generator's upsert, the re-scrub and any later writer all move the row
  forward without having to remember to. Existing rows start at their
  ``generated_at``. ``(changed_at, family_root_session_id)`` is indexed: it
  is the feed's keyset.
* ``telemetry_session_digest_tombstones`` — one row per family root whose
  digest was deleted, stamped ``deleted_at`` by an ``AFTER DELETE`` trigger
  (a cascade from the root session counts). A digest written again for the
  same root removes its tombstone (``AFTER INSERT``), so a root is in at most
  one of the two tables and ``(time, root)`` orders the feed uniquely. No
  foreign key: a tombstone outlives the session it names, which is the point.
* ``TRUNCATE`` fires no row trigger, so a ``BEFORE TRUNCATE`` statement
  trigger tombstones every digest first. Postgres fires it for a table
  truncated through ``CASCADE`` too, so the substrate purge (``TRUNCATE
  telemetry_sessions … CASCADE``) reaches the feed: the knowledge base drops
  every pre-purge page, including content purged because it leaked. The
  tombstone table is not in the purge's list and has no foreign key, so the
  tombstones survive it.

Every stamp uses ``clock_timestamp()``, not the transaction start, so a stamp
is never older than the statement that wrote it. The export only serves rows
stamped a settle window before its own clock read: a margin over how long a
digest write can stay open after its stamp (its statement and idle timeouts,
``session_text_derivation.bound_write_transaction``), so a slow write does
not land behind a cursor already handed out. The exception is the substrate
purge, whose bare ``TRUNCATE`` stamps tombstones outside those timeouts — but
it holds ``ACCESS EXCLUSIVE`` on the digest table from before its tombstones
are stamped until it commits, so no later-stamped change can commit ahead of
them. A ``COMMIT`` itself stalled past the window is the remaining risk: the
feed's ``rewind_cursor`` widens the margin by one more settle window, a
``COMMIT`` stalled longer is still missed, and a periodic re-read from an
older cursor is the backstop (``docs/telemetry-analytics.md`` §9.4).

Every statement runs in Alembic's one migration transaction under a short
``lock_timeout`` (the digest table is small — one row per human session
family — so the plain index build is quick). Downgrade drops the four
triggers, their functions, the tombstone table and the column.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "027_digest_export_feed"
down_revision = "026_session_digest_indexes"
branch_labels = None
depends_on = None

DIGESTS = "telemetry_session_digests"
TOMBSTONES = "telemetry_session_digest_tombstones"

#: Same budget as 025: the job writes this table and must not queue behind us.
_DDL_LOCK_TIMEOUT = "5s"

#: ``name -> (timing + event, level, function)`` on :data:`DIGESTS`.
TRIGGERS: dict[str, tuple[str, str, str]] = {
    "trg_telemetry_session_digests_changed": (
        "BEFORE INSERT OR UPDATE",
        "ROW",
        "telemetry_session_digest_stamp_changed",
    ),
    "trg_telemetry_session_digests_tombstone": (
        "AFTER DELETE",
        "ROW",
        "telemetry_session_digest_tombstone",
    ),
    "trg_telemetry_session_digests_untombstone": (
        "AFTER INSERT",
        "ROW",
        "telemetry_session_digest_untombstone",
    ),
    "trg_telemetry_session_digests_truncate": (
        "BEFORE TRUNCATE",
        "STATEMENT",
        "telemetry_session_digest_tombstone_all",
    ),
}

#: ``function -> body``. Each returns what its trigger timing needs.
FUNCTIONS: dict[str, str] = {
    "telemetry_session_digest_stamp_changed": (
        "BEGIN NEW.changed_at := clock_timestamp(); RETURN NEW; END"
    ),
    "telemetry_session_digest_tombstone": (
        f"BEGIN INSERT INTO {TOMBSTONES} (family_root_session_id, deleted_at) "
        "VALUES (OLD.family_root_session_id, clock_timestamp()) "
        "ON CONFLICT (family_root_session_id) DO UPDATE SET deleted_at = EXCLUDED.deleted_at; "
        "RETURN NULL; END"
    ),
    "telemetry_session_digest_untombstone": (
        f"BEGIN DELETE FROM {TOMBSTONES} "
        "WHERE family_root_session_id = NEW.family_root_session_id; RETURN NULL; END"
    ),
    "telemetry_session_digest_tombstone_all": (
        f"BEGIN INSERT INTO {TOMBSTONES} (family_root_session_id, deleted_at) "
        f"SELECT family_root_session_id, clock_timestamp() FROM {DIGESTS} "
        "ON CONFLICT (family_root_session_id) DO UPDATE SET deleted_at = EXCLUDED.deleted_at; "
        "RETURN NULL; END"
    ),
}


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    tstz = sa.DateTime(timezone=True)
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_DDL_LOCK_TIMEOUT}'"))

    op.add_column(
        DIGESTS,
        sa.Column(
            "changed_at",
            tstz,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
            comment="Last write of any kind (trigger-stamped); the export feed's cursor.",
        ),
    )
    # Before the triggers exist, so this backfill is not itself a change.
    op.execute(sa.text(f"UPDATE {DIGESTS} SET changed_at = generated_at"))
    op.create_index(
        "ix_telemetry_session_digests_changed",
        DIGESTS,
        ["changed_at", "family_root_session_id"],
    )

    op.create_table(
        TOMBSTONES,
        sa.Column(
            "family_root_session_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
            comment="Root whose digest was deleted (no FK: outlives the session).",
        ),
        sa.Column(
            "deleted_at",
            tstz,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
            comment="Database clock at the delete; the export feed's cursor.",
        ),
        sa.PrimaryKeyConstraint("family_root_session_id", name=f"pk_{TOMBSTONES}"),
    )
    op.create_index(
        f"ix_{TOMBSTONES}_deleted",
        TOMBSTONES,
        ["deleted_at", "family_root_session_id"],
    )

    for name, body in FUNCTIONS.items():
        op.execute(
            sa.text(
                f"CREATE OR REPLACE FUNCTION {name}() RETURNS trigger "
                f"LANGUAGE plpgsql AS $fn$ {body} $fn$"
            )
        )
    for name, (when, level, function) in TRIGGERS.items():
        op.execute(
            sa.text(
                f"CREATE TRIGGER {name} {when} ON {DIGESTS} "
                f"FOR EACH {level} EXECUTE FUNCTION {function}()"
            )
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_DDL_LOCK_TIMEOUT}'"))
    for name in TRIGGERS:
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS {name} ON {DIGESTS}"))
    for name in FUNCTIONS:
        op.execute(sa.text(f"DROP FUNCTION IF EXISTS {name}()"))
    op.drop_table(TOMBSTONES)
    op.drop_index("ix_telemetry_session_digests_changed", table_name=DIGESTS)
    op.drop_column(DIGESTS, "changed_at")
