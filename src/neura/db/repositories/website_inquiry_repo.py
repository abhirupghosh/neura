"""Repository for the ``website_inquiries`` table (project 030).

Mirrors the raw-SQL / ``BaseRepository._execute`` pattern used by
:mod:`neura.db.repositories.automation_repo` and
:mod:`neura.db.repositories.telemetry_repo`, including the
JSON encode/decode discipline.

Four responsibilities:

* :meth:`WebsiteInquiryRepository.insert_inquiry` — idempotent insert
  keyed on ``request_id``. ``ON CONFLICT (request_id) DO NOTHING
  RETURNING id`` returns no row on replay, so the caller's
  ``deduped=True`` branch re-selects the existing row's id.
* :meth:`WebsiteInquiryRepository.list_inquiries` — the
  offset-paginated, newest-first read the dashboard table renders,
  returned alongside the unpaginated total.
* :meth:`WebsiteInquiryRepository.list_pending_for_snapshot` — the
  work queue for the deferred PostHog interaction-set pull.
* :meth:`WebsiteInquiryRepository.set_posthog_snapshot` — writes the
  pull's result back with a terminal ``processing_status``.

**JSONB discipline (regression c125530f / NEURA-653 / NEURA-654).** The
main :class:`~neura.db.connection.DatabasePool` registers **no** asyncpg
JSONB codec, so binding a bare ``dict`` to a ``jsonb`` parameter raises
``DataError: invalid input for query argument $N: ... (expected str, got
dict)``. Every JSONB value therefore goes through
:func:`_json_for_jsonb`, which sanitizes the *dict* (NUL bytes + lone
UTF-16 surrogates, via :func:`neura.db.pg_text.sanitize_pg_text`)
**before** ``json.dumps`` and returns a ``str``.

**The ``text`` columns need the same treatment.** ``name`` / ``company``
/ ``systems`` / ``topic`` / ``message`` are pasted browser text bound to
plain ``text`` parameters, and Postgres rejects a NUL there just as
firmly as in ``jsonb`` (``22021 character not in repertoire``); a lone
surrogate does not even survive asyncpg's UTF-8 encode step. Both would
surface as a 500 on the store-of-record route, so
:meth:`WebsiteInquiryRepository.insert_inquiry` sanitizes them too. The
ingest route sanitizes the whole payload earlier as well — this layer
exists because the route is not the only possible writer.
"""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from neura.db.pg_text import sanitize_pg_text
from neura.db.repositories.base import BaseRepository, _validate_column_names

# Columns on this table that carry JSONB. Values arrive as Python dicts
# and must be rendered to a JSON *string* before binding.
_JSON_COLUMNS = frozenset({"context", "posthog_snapshot"})

# Local alias: the jsonb path historically owned this name, and the
# regression tests reference it.
_sanitize_for_jsonb = sanitize_pg_text

# Columns the list view selects. Deliberately omits ``posthog_snapshot``:
# it is the one large column on this table and the table view needs only
# two facts about it, both of which the database can answer without
# shipping the blob. See ``list_inquiries``.
#
# ``has_session_recording`` is deliberately tri-state. The ``jsonb_typeof``
# guard means a NULL snapshot, a snapshot written before the job recorded
# the flag, and a non-boolean value all yield SQL NULL — "not determined
# yet" — which the API keeps distinct from a resolved ``false``. It also
# stops the cast from erroring on a shape we did not write.
_LIST_COLUMNS = (
    "id, request_id, form_type, name, work_email, company, systems, topic, message, "
    "context, submitted_at, received_at, posthog_snapshot_at, processing_status, "
    "created_at, (posthog_snapshot IS NOT NULL) AS has_snapshot, "
    "CASE jsonb_typeof(posthog_snapshot -> 'hasSessionRecording') "
    "WHEN 'boolean' THEN (posthog_snapshot ->> 'hasSessionRecording')::boolean "
    "END AS has_session_recording"
)


def _json_for_jsonb(payload: dict[str, Any] | None) -> str | None:
    """Render ``payload`` as a JSON **string** for a ``jsonb`` column.

    Returns a ``str`` (not a ``dict``) because the main app
    :class:`~neura.db.connection.DatabasePool` registers no asyncpg
    JSONB codec — see the module docstring. ``None`` passes through so
    nullable JSONB columns can be cleared.
    """
    if payload is None:
        return None
    sanitized = _sanitize_for_jsonb(payload)
    if not isinstance(sanitized, dict):
        sanitized = {}
    return json.dumps(sanitized)


def _decode_row(row: dict[str, Any]) -> dict[str, Any]:
    """Decode JSONB columns on a row fetched from the DB.

    asyncpg hands back JSONB as ``str`` on this pool (no codec
    registered) while some fake-pool test doubles hand back ``dict``.
    Tolerate both so callers always see ``dict``.
    """
    out = dict(row)
    for col in _JSON_COLUMNS:
        value = out.get(col)
        if isinstance(value, str):
            with contextlib.suppress(json.JSONDecodeError):
                out[col] = json.loads(value)
    return out


class WebsiteInquiryRepository(BaseRepository):
    """CRUD operations for the ``website_inquiries`` table."""

    TABLE = "website_inquiries"

    async def insert_inquiry(
        self,
        *,
        request_id: str,
        form_type: str,
        name: str,
        work_email: str,
        company: str,
        context: dict[str, Any] | None = None,
        systems: str | None = None,
        topic: str | None = None,
        message: str | None = None,
        submitted_at: datetime | None = None,
    ) -> str | None:
        """Insert one inquiry; return its id, or ``None`` on replay.

        ``ON CONFLICT (request_id) DO NOTHING RETURNING id`` returns an
        empty row set when the ``request_id`` already exists. The caller
        treats that as the dedup branch and looks the existing row up
        with :meth:`get_id_by_request_id`.

        The free-text columns are sanitized here as well as at the
        route: a NUL or lone surrogate in ``systems`` / ``message`` is a
        500 on the store-of-record path, and this is the last place to
        catch one before it reaches asyncpg.
        """
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(request_id, form_type, name, work_email, company, systems, topic, message, "
            " context, submitted_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s) "
            "ON CONFLICT (request_id) DO NOTHING "
            "RETURNING id",
            (
                request_id,
                form_type,
                sanitize_pg_text(name),
                sanitize_pg_text(work_email),
                sanitize_pg_text(company),
                sanitize_pg_text(systems),
                sanitize_pg_text(topic),
                sanitize_pg_text(message),
                _json_for_jsonb(context or {}),
                submitted_at,
            ),
        )
        return str(rows[0]["id"]) if rows else None

    async def get_id_by_request_id(self, request_id: str) -> str | None:
        """Return the row id for ``request_id``, or ``None`` if absent."""
        rows = await self._execute(
            f"SELECT id FROM {self.TABLE} WHERE request_id = %s",
            (request_id,),
        )
        return str(rows[0]["id"]) if rows else None

    async def list_inquiries(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        processing_status: str | None = None,
        form_type: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return one newest-first page plus the unpaginated total.

        Ordered ``received_at DESC, id DESC`` and served by
        ``ix_website_inquiries_received_at`` (migration
        ``069_website_inquiries_received_at``), which is declared on
        exactly that key pair. The tiebreak matters: two inquiries can
        share a ``received_at`` to the microsecond under a burst, and
        without a total ordering an offset page can repeat or skip one
        of them.

        **Explicit column list, not ``SELECT *``.** ``posthog_snapshot``
        is a bounded-but-large JSONB blob (hundreds of events; ~150-250
        KB is ordinary), and at ``limit=200`` selecting it would pull
        tens of megabytes over the wire and ``json.loads`` every one —
        to compute two scalars. The page query therefore asks the
        database for ``(posthog_snapshot IS NOT NULL) AS has_snapshot``
        and the tri-state ``has_session_recording`` and leaves the blob
        where it is. :meth:`get` still uses ``SELECT *``; the detail
        view is the one place the snapshot is actually rendered.

        The total comes from a second ``COUNT(*)`` with the same
        filters — the dashboard shows "N inquiries" and needs a real
        number, and a marketing form's row count makes the count
        negligible.
        """
        clauses: list[str] = []
        args: list[Any] = []
        if processing_status is not None:
            clauses.append("processing_status = %s")
            args.append(processing_status)
        if form_type is not None:
            clauses.append("form_type = %s")
            args.append(form_type)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""

        count_rows = await self._execute(
            f"SELECT COUNT(*) AS total FROM {self.TABLE}{where}",
            tuple(args),
        )
        total = int(count_rows[0]["total"]) if count_rows else 0

        rows = await self._execute(
            f"SELECT {_LIST_COLUMNS} FROM {self.TABLE}{where} "
            "ORDER BY received_at DESC, id DESC "
            "LIMIT %s OFFSET %s",
            (*args, limit, offset),
        )
        return [_decode_row(row) for row in rows], total

    async def get(self, inquiry_id: str) -> dict[str, Any] | None:
        """Return one decoded row by primary key."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (inquiry_id,),
        )
        return _decode_row(rows[0]) if rows else None

    async def list_pending_for_snapshot(
        self,
        *,
        older_than: timedelta,
        now: datetime | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Return inquiries still awaiting a PostHog snapshot.

        ``older_than`` is the settling delay supplied by the caller —
        PostHog session recordings and the tail of a visit's events
        need time to land, so the sweep deliberately ignores fresh
        rows. The cutoff is computed here (``now - older_than``) and
        bound as a parameter rather than inlined as a SQL ``interval``,
        matching :meth:`neura.db.repositories.todo_repo.TodoRepository.sweep_stale_suggestions`.
        """
        when = now if now is not None else datetime.now(tz=UTC)
        cutoff = when - older_than
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE posthog_snapshot IS NULL "
            "  AND processing_status = 'pending' "
            "  AND received_at < %s "
            "ORDER BY received_at ASC "
            "LIMIT %s",
            (cutoff, limit),
        )
        return [_decode_row(row) for row in rows]

    async def set_posthog_snapshot(
        self,
        inquiry_id: str,
        *,
        processing_status: str,
        snapshot: dict[str, Any] | None = None,
        snapshot_at: datetime | None = None,
    ) -> dict[str, Any] | None:
        """Write the snapshot result and terminal ``processing_status``.

        ``snapshot`` is optional: the ``snapshot_skipped`` /
        ``snapshot_failed`` outcomes have no payload and leave
        ``posthog_snapshot`` NULL, which is exactly what keeps them out
        of :meth:`list_pending_for_snapshot` (that query also filters on
        ``processing_status = 'pending'``).
        """
        columns = ["processing_status", "posthog_snapshot_at"]
        values: list[Any] = [processing_status, snapshot_at]
        if snapshot is not None:
            columns.append("posthog_snapshot")
            values.append(_json_for_jsonb(snapshot))
        _validate_column_names(columns)
        assignments = ", ".join(
            f"{col} = %s::jsonb" if col in _JSON_COLUMNS else f"{col} = %s" for col in columns
        )
        rows = await self._execute(
            f"UPDATE {self.TABLE} SET {assignments} WHERE id = %s RETURNING *",
            (*values, inquiry_id),
        )
        return _decode_row(rows[0]) if rows else None
