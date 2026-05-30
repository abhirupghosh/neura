"""Repository for the ``telemetry_devices`` / ``telemetry_sessions`` /
``telemetry_events`` tables (NEURA-644).

Mirrors the raw-SQL / ``BaseRepository._execute`` pattern used by
:mod:`neura.db.repositories.code_session_repo` and
:mod:`neura.db.repositories.automation_repo`, including the JSON
encode/decode helpers and ``_validate_column_names`` guard on partial
updates.

Three repository classes (one file because they share helpers and are
always called together from :mod:`neura.server.api_telemetry`):

* :class:`TelemetryDeviceRepository` — UPSERT device on
  ``(user_id, hostname)``; bumps ``last_seen_at`` on every call so the
  daemon's idempotent register-on-startup acts as a heartbeat too.
* :class:`TelemetrySessionRepository` — UPSERT session on
  ``(user_id, tool, external_session_id)``; daemon retries / fresh-install
  replays from byte-0 don't create duplicates. List view paginated by
  ``(last_event_at, id)`` cursor for stable order.
* :class:`TelemetryEventRepository` — batch insert with
  ``ON CONFLICT (idempotency_key) DO NOTHING``. ``seq`` is monotonically
  assigned inside one transaction per session, holding a session row
  lock so concurrent batch uploads for the same session can't collide
  on ``seq``. Returns ``{accepted, deduped}`` per batch.
"""

from __future__ import annotations

import contextlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from neura.db.repositories.base import BaseRepository

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _decode_session_row(row: dict[str, Any]) -> dict[str, Any]:
    """Pass-through; sessions have no JSONB columns. Kept for symmetry."""
    return dict(row)


def _decode_event_row(row: dict[str, Any]) -> dict[str, Any]:
    """Decode the ``payload`` JSONB column on a ``telemetry_events`` row.

    asyncpg returns JSONB as Python dicts already, but some fake-pool
    test doubles return raw strings. Normalize either shape.
    """
    out = dict(row)
    if isinstance(out.get("payload"), str):
        with contextlib.suppress(json.JSONDecodeError):
            out["payload"] = json.loads(out["payload"])
    return out


# Match a lone UTF-16 surrogate JSON escape — either:
#   * a high surrogate (\uD800-\uDBFF) NOT followed by a low one, or
#   * a low surrogate (\uDC00-\uDFFF) NOT preceded by a high one.
# Both forms make Postgres' jsonb reject with InvalidTextRepresentation.
#
# Astral characters (e.g. emoji 😀 = U+1F600) round-trip through
# ``json.dumps`` as a paired ``😀`` surrogate pair — those
# must survive untouched, which is why both branches are guarded:
# negative lookahead on the high-surrogate branch, negative lookbehind
# on the low-surrogate branch. Python's ``re`` accepts fixed-width
# lookbehinds; both guards here are 6 chars.
_LONE_SURROGATE_RE = re.compile(
    r"\\u[dD][89aAbB][0-9a-fA-F]{2}(?!\\u[dD][c-fC-F][0-9a-fA-F]{2})"
    r"|(?<!\\u[dD][89aAbB][0-9a-fA-F]{2})\\u[dD][c-fC-F][0-9a-fA-F]{2}"
)


def _payload_for_jsonb(payload: dict[str, Any]) -> str:
    """Render ``payload`` for the ``payload jsonb`` column.

    Postgres's ``jsonb`` type rejects two categories of input that
    daemon-side payloads occasionally carry:

    1. **U+0000 (NUL)** — Postgres' text storage layer uses NUL to
       terminate the C string, so jsonb can't store it. NEURA-653.

    2. **Lone UTF-16 surrogates** — half of a surrogate pair without
       its mate. ``\\uD8xx``-``\\uDBxx`` (high) NOT followed by
       ``\\uDCxx``-``\\uDFxx`` (low), or any low surrogate without a
       preceding high. asyncpg surfaces this as
       ``InvalidTextRepresentationError: invalid input syntax for
       type json`` and 500's the whole batch (NEURA-654).

    Where these come from: shell ``tool_result`` payloads ingesting
    binary stdout, hook stderr round-tripping the broken bytes of a
    parent process, partial UTF-16 sequences from a Windows-y child
    that leaked into the daemon's read. None of it has semantic
    meaning in our transcript domain — stripping the offending
    escape sequence is safe.

    We rewrite the JSON-encoded string AFTER ``json.dumps``: NUL
    chars always escape to the 6-byte literal ``\\u0000``, so a
    literal-string replace lands the same outcome as walking the
    parsed dict. Lone surrogates are matched with a regex that
    deliberately spares paired surrogates (e.g. emoji like 😀 =
    ``\\uD83D\\uDE00``) so we don't mangle valid astral characters.
    Both transforms are idempotent on clean payloads.
    """
    encoded = json.dumps(payload).replace("\\u0000", "")
    return _LONE_SURROGATE_RE.sub("", encoded)


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------


class TelemetryDeviceRepository(BaseRepository):
    """UPSERT-on-``(user_id, hostname)`` device registry."""

    TABLE = "telemetry_devices"

    async def register(
        self,
        *,
        user_id: str,
        hostname: str,
        os: str | None = None,
        daemon_version: str | None = None,
    ) -> dict:
        """Idempotent register / heartbeat.

        First call inserts a fresh row; subsequent calls bump
        ``last_seen_at`` and refresh ``os`` / ``daemon_version`` so the
        daemon's start-up registration doubles as a heartbeat.
        """
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} (user_id, hostname, os, daemon_version) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (user_id, hostname) DO UPDATE SET "
            "  last_seen_at = CURRENT_TIMESTAMP, "
            "  os = COALESCE(EXCLUDED.os, telemetry_devices.os), "
            "  daemon_version = COALESCE("
            "EXCLUDED.daemon_version, telemetry_devices.daemon_version"
            ") "
            "RETURNING *",
            (user_id, hostname, os, daemon_version),
        )
        return dict(rows[0]) if rows else {}

    async def get(self, device_id: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (device_id,),
        )
        return dict(rows[0]) if rows else None

    async def get_for_user(self, *, user_id: str, hostname: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE user_id = %s AND hostname = %s",
            (user_id, hostname),
        )
        return dict(rows[0]) if rows else None


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


class TelemetrySessionRepository(BaseRepository):
    """UPSERT-on-``(user_id, tool, external_session_id)`` session registry."""

    TABLE = "telemetry_sessions"

    async def upsert(
        self,
        *,
        user_id: str,
        tool: str,
        external_session_id: str,
        device_id: str | None = None,
        started_at: datetime | None = None,
        last_event_at: datetime | None = None,
    ) -> dict:
        """Insert-or-refresh the session row for this (user, tool, ext_id).

        ``started_at`` is only set on first insert (``COALESCE`` keeps
        the original value); ``last_event_at`` advances to the latest
        ``GREATEST(existing, incoming)`` so out-of-order batches don't
        regress the timestamp.
        """
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(user_id, tool, external_session_id, device_id, started_at, last_event_at) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (user_id, tool, external_session_id) DO UPDATE SET "
            "  device_id = COALESCE(EXCLUDED.device_id, telemetry_sessions.device_id), "
            "  started_at = COALESCE(telemetry_sessions.started_at, EXCLUDED.started_at), "
            "  last_event_at = GREATEST("
            "    telemetry_sessions.last_event_at, "
            "    EXCLUDED.last_event_at"
            "  ) "
            "RETURNING *",
            (user_id, tool, external_session_id, device_id, started_at, last_event_at),
        )
        return _decode_session_row(rows[0]) if rows else {}

    async def get(self, session_id: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (session_id,),
        )
        return _decode_session_row(rows[0]) if rows else None

    async def get_for_user(self, *, session_id: str, user_id: str) -> dict | None:
        """Authorization-scoped fetch — only returns the row if it belongs to *user_id*."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s AND user_id = %s",
            (session_id, user_id),
        )
        return _decode_session_row(rows[0]) if rows else None

    async def list_for_user(
        self,
        *,
        user_id: str,
        tool: str | None = None,
        before_last_event_at: datetime | None = None,
        before_id: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """List a user's sessions, newest first by ``last_event_at``.

        Pagination uses a keyset cursor on ``(last_event_at, id)`` — the
        caller passes the last row's ``last_event_at`` + ``id`` to get
        the next page. Stable across inserts (unlike OFFSET) and cheap
        thanks to the ``ix_telemetry_sessions_user_last_event`` index.

        Sessions with no events yet (``last_event_at IS NULL``) sort
        last; the cursor predicate is paired so they paginate stably.
        """
        clauses = ["user_id = %s"]
        args: list[Any] = [user_id]
        if tool is not None:
            clauses.append("tool = %s")
            args.append(tool)
        if before_last_event_at is not None and before_id is not None:
            # Keyset: rows strictly older than the cursor.
            clauses.append("(last_event_at, id) < (%s, %s)")
            args.extend([before_last_event_at, before_id])
        where = " AND ".join(clauses)
        args.append(limit)
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE {where} "
            "ORDER BY last_event_at DESC NULLS LAST, id DESC "
            "LIMIT %s",
            tuple(args),
        )
        return [_decode_session_row(r) for r in rows]


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


@dataclass
class EventInput:
    """One event from a batch upload, pre-parsed by the daemon."""

    session_id: str  # internal telemetry_sessions.id
    type: str
    payload: dict[str, Any]
    occurred_at: datetime
    idempotency_key: str


@dataclass
class BatchResult:
    """Outcome of a batch insert."""

    accepted: int
    deduped: int


class TelemetryEventRepository(BaseRepository):
    """Batch-insert event log keyed on ``idempotency_key``."""

    TABLE = "telemetry_events"

    async def insert_batch(self, events: list[EventInput]) -> BatchResult:
        """Insert a batch and return ``BatchResult(accepted, deduped)``.

        Events are grouped by ``session_id`` and inserted under a
        per-session ``SELECT ... FOR UPDATE`` lock so concurrent batch
        uploads for the same session can't race on ``seq`` assignment.
        Cross-session locking is avoided — different sessions for the
        same user are inserted in parallel (each in its own tx round).

        Within a session group:

        1. Pre-fetch existing ``idempotency_key`` values for the batch's
           keys (one query) — these are duped, subtracted from the work.
        2. Acquire the session row lock.
        3. ``SELECT COALESCE(MAX(seq) + 1, 0)`` to get the next seq.
        4. Single multi-VALUES ``INSERT`` with computed monotonic seqs.

        ``ON CONFLICT (idempotency_key) DO NOTHING`` is the backstop —
        if a concurrent batch slipped in a duplicate between step 1 and
        step 4, the INSERT silently drops it and we recount.
        """
        if not events:
            return BatchResult(accepted=0, deduped=0)

        # Group by session.
        by_session: dict[str, list[EventInput]] = {}
        for ev in events:
            by_session.setdefault(ev.session_id, []).append(ev)

        total_accepted = 0
        total_deduped = 0
        for session_id, group in by_session.items():
            accepted, deduped = await self._insert_session_batch(session_id, group)
            total_accepted += accepted
            total_deduped += deduped
        return BatchResult(accepted=total_accepted, deduped=total_deduped)

    async def _insert_session_batch(
        self,
        session_id: str,
        events: list[EventInput],
    ) -> tuple[int, int]:
        """Insert one session's worth of events, returning (accepted, deduped)."""
        keys = [ev.idempotency_key for ev in events]

        async with self._transaction() as (_conn, cur):
            # 1. Lock the session row so concurrent uploads for the same
            #    session serialize on seq assignment.
            await cur.execute(
                "SELECT id FROM telemetry_sessions WHERE id = %s FOR UPDATE",
                (session_id,),
            )
            locked = await cur.fetchone()
            if not locked:
                # Session was deleted between upsert and event-insert.
                # Treat the whole batch as deduped — the caller can decide
                # whether to retry-with-upsert or surface a 404.
                return (0, len(events))

            # 2. Pre-fetch existing idempotency_keys so we know which
            #    events are new before we burn seq numbers on them.
            await cur.execute(
                f"SELECT idempotency_key FROM {self.TABLE} WHERE idempotency_key = ANY(%s)",
                (keys,),
            )
            existing_rows = await cur.fetchall()
            existing_keys = {r["idempotency_key"] for r in existing_rows}

            new_events = [ev for ev in events if ev.idempotency_key not in existing_keys]
            deduped = len(events) - len(new_events)
            if not new_events:
                return (0, deduped)

            # 3. Next monotonic seq for this session.
            await cur.execute(
                f"SELECT COALESCE(MAX(seq) + 1, 0) AS next_seq "
                f"FROM {self.TABLE} WHERE session_id = %s",
                (session_id,),
            )
            row = await cur.fetchone()
            next_seq = int(row["next_seq"]) if row else 0

            # 4. Bulk INSERT with computed seqs. ON CONFLICT keys catches
            #    the (rare) race where another batch slipped in between
            #    step 2 and now.
            placeholders = []
            args: list[Any] = []
            for offset, ev in enumerate(new_events):
                placeholders.append("(%s, %s, %s, %s, %s, %s)")
                args.extend(
                    [
                        session_id,
                        next_seq + offset,
                        ev.idempotency_key,
                        ev.type,
                        _payload_for_jsonb(ev.payload),
                        ev.occurred_at,
                    ]
                )
            await cur.execute(
                f"INSERT INTO {self.TABLE} "
                "(session_id, seq, idempotency_key, type, payload, occurred_at) "
                f"VALUES {', '.join(placeholders)} "
                "ON CONFLICT (idempotency_key) DO NOTHING",
                tuple(args),
            )
            accepted_now = cur.rowcount
            race_deduped = len(new_events) - accepted_now
            return (accepted_now, deduped + race_deduped)

    async def list_for_session(
        self,
        *,
        session_id: str,
        after_seq: int = -1,
        limit: int = 200,
    ) -> list[dict]:
        """Return a session's events ordered by ``seq ASC``.

        ``after_seq`` is the keyset cursor — pass the last row's ``seq``
        to get the next page. Default ``-1`` returns from seq 0.
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE session_id = %s AND seq > %s "
            "ORDER BY seq ASC "
            "LIMIT %s",
            (session_id, after_seq, limit),
        )
        return [_decode_event_row(r) for r in rows]
