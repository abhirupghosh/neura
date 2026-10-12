"""Event speaker ``task_notification``: widen the fact-event speaker CHECK. EXPAND only.

Revision ID: 030_task_notification_speaker
Revises: 029_workflow_run_kind

Why. Claude Code writes a background task's completion notice (a background
command, a monitor event, a subagent finishing) into the transcript as a
``type: "user"`` line whose text opens with ``<task-notification>`` and whose
``userType`` is ``external``, exactly like a person's. Codex has the same
thing as ``<subagent_notification``. :func:`neura.telemetry.chat_network.
classify_speaker` called them ``human``, so the transcript view rendered the
harness talking as if the user had typed it. Ingest now classifies them as
``task_notification``; this revision lets ``telemetry_fact_events.speaker``
store that value.

What. One CHECK, ``ck_telemetry_fact_events_speaker`` (010), widened to
:data:`SPEAKERS` (010's list plus ``task_notification``). Nothing else:

* ``telemetry_sessions.first_speaker`` (``ck_telemetry_sessions_first_speaker``,
  008) is deliberately left narrow, as 010 left it. Ingest only ever writes
  ``human`` or ``parent_agent`` there (:func:`~neura.telemetry.chat_network.
  session_identity_from_payloads`), so a ``task_notification`` never reaches
  it. A session whose stored subject is a notification is hidden at read time
  by :func:`~neura.telemetry.chat_network.looks_like_noise_prompt`.
* ``telemetry_session_text.speaker`` (024) is a different vocabulary (the
  natural-language unit's author) and already drops ``<task-notification``.
* ``telemetry_events`` stores no speaker: the event API classifies it from the
  payload on every read, so the transcript is right as soon as the code ships.

Data. This revision rewrites no rows. Re-stamping the fact rows already
written as ``human`` / ``unknown`` / ``injected`` needs the payload of every
candidate user message and the same Python classifier ingest runs, on a
hypertable this boot-time migration must not scan (``timeout 90``). That is
``scripts/restamp_task_notification_speaker.py`` (dry run by default). Old rows
keep their old stamp, which only the fact table holds and no shipped reader
filters on, and every UPDATE invalidates the continuous aggregates over its
time range, so the script is NOT to be run in production unless a reader
appears (docs/telemetry-analytics.md section 9.10).

Bounded like 017 / 028: the swap runs under a short ``lock_timeout`` (live
ingest writes this table continuously) and goes ``NOT VALID`` inside the
migration transaction, so no row is scanned while the lock is held.
``VALIDATE`` runs after that transaction commits, in an ``autocommit_block``,
holding only SHARE UPDATE EXCLUSIVE; a validation that does not fit its budget
is logged, not raised. The wider CHECK is implied by the narrower one it
replaces, so every existing row satisfies it, and a ``NOT VALID`` CHECK is
still enforced for every new or updated row. Re-runnable: ``DROP CONSTRAINT
IF EXISTS`` then ``ADD``.

Locks on a hypertable. Timescale applies the DROP / ADD to the parent and to
every chunk (verified: each chunk gets its own ``NOT VALID`` copy), taking
ACCESS EXCLUSIVE on each in turn and holding them to commit. A continuous
aggregate refresh or a long read holding one chunk makes that acquisition wait,
and ingest queues behind the parent lock meanwhile, for at most
``lock_timeout`` per lock. Past it the revision fails, the container refuses to
start (the previous one keeps serving) and the next deploy retries: the same
fail-fast trade 017 / 028 make. If it keeps losing to a refresh, apply it out
of band in a quiet minute (``alembic -c alembic_telemetry.ini upgrade head``).

Deploy order. The API container runs this before uvicorn starts and refuses to
start when it fails, so the code that writes ``task_notification`` never runs
against the narrow CHECK. The previous release only writes values both CHECKs
accept.

Downgrade swaps the narrow CHECK back in first (``NOT VALID``, under the same
ACCESS EXCLUSIVE locks), so from that statement on no writer can add a
``task_notification`` row; then, in the same transaction, it clears the rows
that hold it back to NULL (an unstamped user message, which is what every
pre-010 row is; the previous release's readers classify a NULL from the
payload). Every row then satisfies the narrow CHECK, which is validated after
commit like the upgrade's. NULL rather than ``human``: the previous classifier
would have said ``human``, ``injected`` or ``unknown`` depending on the line,
and guessing one would write a wrong value. The clearing ``UPDATE`` can use the
partial ``ix_fact_events_speaker`` index (``event_type, speaker``).

Rollback order (docs/telemetry-analytics.md section 9.10): the previous image
cannot boot against a database at 030, so this downgrade runs while this
release still serves, and from then until the previous image is live every
ingest batch holding a notification loses ALL its fact rows (one multi-row
insert behind a savepoint). Downgrade, redeploy the previous image at once,
then re-derive the gap with ``scripts/backfill_fact_events.py --since/--until``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from alembic import op

revision = "030_task_notification_speaker"
down_revision = "029_workflow_run_kind"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

TABLE = "telemetry_fact_events"
CONSTRAINT = "ck_telemetry_fact_events_speaker"
NEW_SPEAKER = "task_notification"

#: 010's vocabulary, frozen here: a migration must not move when the code does.
PREVIOUS_SPEAKERS = (
    "human",
    "parent_agent",
    "teammate",
    "injected",
    "system",
    "tool_result",
    "unknown",
)
#: ``tests/test_telemetry_migration_030.py`` pins this to
#: :data:`neura.telemetry.chat_network.EVENT_SPEAKERS`.
SPEAKERS = (*PREVIOUS_SPEAKERS, NEW_SPEAKER)

# Same budgets and reasoning as 017 / 028.
_DDL_LOCK_TIMEOUT = "5s"
_DDL_STATEMENT_TIMEOUT = "60s"
_VALIDATE_STATEMENT_TIMEOUT = "25s"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _predicate(values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"speaker IS NULL OR speaker IN ({rendered})"


def _replace_check(values: tuple[str, ...]) -> None:
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CONSTRAINT}")
    op.execute(
        f"ALTER TABLE {TABLE} ADD CONSTRAINT {CONSTRAINT} CHECK ({_predicate(values)}) NOT VALID"
    )


def _bounded(apply: Callable[[], None]) -> None:
    """Run ``apply`` under the budgets, then reset them (see 028 / 029).

    ``SET`` + reset rather than ``SET LOCAL``: every revision of one
    ``alembic upgrade`` shares a transaction, and a later revision must not
    inherit this one's statement timeout.
    """
    op.execute(f"SET lock_timeout = '{_DDL_LOCK_TIMEOUT}'")
    op.execute(f"SET statement_timeout = '{_DDL_STATEMENT_TIMEOUT}'")
    # Reset only on success. After a failure the transaction is aborted, so a
    # reset would raise InFailedSQLTransactionError and hide the real error
    # (a LockNotAvailable, say); the rollback reverts these non-LOCAL SETs.
    apply()
    op.execute("SET lock_timeout = DEFAULT")
    op.execute("SET statement_timeout = DEFAULT")


def _validate_after_commit() -> None:
    """``VALIDATE`` the swapped CHECK once the DDL transaction has committed (see 017)."""
    with op.get_context().autocommit_block():
        op.execute(f"SET lock_timeout = '{_DDL_LOCK_TIMEOUT}'")
        op.execute(f"SET statement_timeout = '{_VALIDATE_STATEMENT_TIMEOUT}'")
        try:
            op.execute(f"ALTER TABLE {TABLE} VALIDATE CONSTRAINT {CONSTRAINT}")
        except Exception as exc:  # noqa: BLE001 - deliberately non-fatal
            log.warning(
                "telemetry migration 030: %s.%s left NOT VALID (%s). It is still enforced "
                "for new rows; finish with `ALTER TABLE %s VALIDATE CONSTRAINT %s` out of band.",
                TABLE,
                CONSTRAINT,
                exc,
                TABLE,
                CONSTRAINT,
            )
        finally:
            op.execute("SET lock_timeout = DEFAULT")
            op.execute("SET statement_timeout = DEFAULT")


def upgrade() -> None:
    if not _is_postgres():
        return
    _bounded(lambda: _replace_check(SPEAKERS))
    _validate_after_commit()


def downgrade() -> None:
    if not _is_postgres():
        return

    def _apply() -> None:
        # Narrow first: from here to commit the swap's locks keep every writer
        # out, so no ``task_notification`` row can land after the clear below.
        _replace_check(PREVIOUS_SPEAKERS)
        # Every event type, not only ``user_message``: a row the narrower
        # CHECK rejects anywhere would fail its validation.
        op.execute(f"UPDATE {TABLE} SET speaker = NULL WHERE speaker = '{NEW_SPEAKER}'")

    _bounded(_apply)
    _validate_after_commit()
