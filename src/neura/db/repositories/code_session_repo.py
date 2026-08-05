"""Repository for the ``code_sessions`` + ``code_session_events`` tables.

Project 015 (Background Coding Harness), P1 — the data layer behind the
arq ``process_coding_session`` job and the orchestrator-MCP client. See
``docs/projects/015-background-coding-harness/spec.md`` §Scope (Data row)
and ADR-0022 for the binding context.

Mirrors the raw-SQL / ``BaseRepository._execute`` pattern used by
:mod:`neura.db.repositories.automation_repo` /
:mod:`neura.db.repositories.automation_run_repo`, including the
``_encode`` / ``_decode_row`` JSON helpers and the
``_validate_column_names`` + explicit-allowlist guard on partial updates.

Test plan (Wave-style, covered in ``tests/test_code_session_repo.py``):

* ``create_session`` round-trips all columns (enum-like + JSONB) and
  returns the server-generated UUID; server defaults handle ``id``,
  ``status='pending'``, ``runtime='codex'``, ``created_at``.
* ``get`` returns ``None`` for unknown IDs and decodes ``model_config`` /
  ``error`` JSONB.
* ``set_status`` always writes ``status`` and only the supplied extra
  fields; it rejects malformed / disallowed columns via the guard and
  JSON-encodes ``model_config`` / ``error``.
* ``append_event`` assigns a contiguous 0-based ``seq`` per
  ``session_id`` inside a transaction (concurrent appends don't collide)
  and returns the assigned ``seq``.
* ``list_events`` orders by ``seq ASC`` for stable replay.
* ``get_by_linear_issue`` returns the most-recent session for an issue
  (``created_at DESC``) or ``None``.
"""

from __future__ import annotations

import contextlib
import json
from decimal import Decimal
from typing import Any, ClassVar

from neura.db.repositories.base import BaseRepository, _validate_column_names

# Columns on ``code_sessions`` whose values arrive as Python dicts and
# must be serialized to JSON before binding into a raw-SQL parameter.
_SESSION_JSON_COLUMNS = frozenset({"model_config", "error"})


def _encode(column: str, value: Any) -> Any:
    """Encode ``value`` for the given session ``column`` if it carries JSON."""
    if value is None:
        return None
    if column in _SESSION_JSON_COLUMNS and isinstance(value, dict | list):
        return json.dumps(value)
    return value


def _decode_session_row(row: dict[str, Any]) -> dict[str, Any]:
    """Decode JSON columns on a ``code_sessions`` row fetched from the DB.

    asyncpg returns JSONB columns as Python dicts already, but some
    fake-pool test doubles return raw strings. Normalize either shape.
    """
    out = dict(row)
    for col in _SESSION_JSON_COLUMNS:
        if col in out and isinstance(out[col], str):
            with contextlib.suppress(json.JSONDecodeError):
                out[col] = json.loads(out[col])
    return out


def _decode_event_row(row: dict[str, Any]) -> dict[str, Any]:
    """Decode the ``payload`` JSONB column on a ``code_session_events`` row."""
    out = dict(row)
    if isinstance(out.get("payload"), str):
        with contextlib.suppress(json.JSONDecodeError):
            out["payload"] = json.loads(out["payload"])
    return out


class CodeSessionRepository(BaseRepository):
    """CRUD + event-log operations for the background coding harness."""

    TABLE = "code_sessions"
    EVENTS_TABLE = "code_session_events"

    async def create_session(
        self,
        *,
        actor_user_id: str,
        trigger_source: str,
        repo_full_name: str,
        ticket_id: str | None = None,
        branch: str | None = None,
        runtime: str = "codex",
        status: str = "pending",
        sandbox_id: str | None = None,
        snapshot_id: str | None = None,
        claim_token: str | None = None,
        pr_url: str | None = None,
        model_config: dict[str, Any] | None = None,
        cost_usd: Decimal | float | int | None = None,
        linear_issue_id: str | None = None,
    ) -> dict:
        """Insert a single coding-session row and return the materialized row.

        Server defaults handle ``id`` (``gen_random_uuid()``) and
        ``created_at``; ``status`` and ``runtime`` also carry DB-side
        defaults but are passed explicitly so the row mirrors the in-Python
        intent. ``model_config`` is JSON-encoded.
        """
        if ticket_id is None and linear_issue_id is not None:
            ticket_id = linear_issue_id
        cols = [
            "actor_user_id",
            "trigger_source",
            "ticket_id",
            "repo_full_name",
            "branch",
            "runtime",
            "status",
            "sandbox_id",
            "snapshot_id",
            "claim_token",
            "pr_url",
            "model_config",
            "cost_usd",
        ]
        values = [
            actor_user_id,
            trigger_source,
            ticket_id,
            repo_full_name,
            branch,
            runtime,
            status,
            sandbox_id,
            snapshot_id,
            claim_token,
            pr_url,
            _encode("model_config", model_config),
            cost_usd,
        ]
        placeholders = ", ".join(["%s"] * len(cols))
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} ({', '.join(cols)}) VALUES ({placeholders}) RETURNING *",
            tuple(values),
        )
        return _decode_session_row(rows[0]) if rows else {}

    async def get(self, session_id: str) -> dict | None:
        """Fetch a single coding session by ID; ``None`` when missing."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (session_id,),
        )
        return _decode_session_row(rows[0]) if rows else None

    _ALLOWED_STATUS_COLUMNS: ClassVar[frozenset[str]] = frozenset(
        {
            "branch",
            "runtime",
            "sandbox_id",
            "snapshot_id",
            "claim_token",
            "pr_url",
            "model_config",
            "cost_usd",
            "error",
            "started_at",
            "finished_at",
        }
    )

    async def set_status(
        self,
        session_id: str,
        status: str,
        **fields: Any,
    ) -> dict | None:
        """Transition a session to *status*, optionally patching extra fields.

        ``status`` is always written. ``**fields`` is an additional
        partial update of lifecycle columns (e.g. ``sandbox_id`` on
        dispatch, ``pr_url`` on push, ``error`` on failure,
        ``started_at`` / ``finished_at`` timestamps).

        Two layers of protection mirror
        :meth:`AutomationRepository.update`:

        1. :func:`_validate_column_names` enforces snake-case identifiers
           so callers can't smuggle SQL through ``**fields``.
        2. ``_ALLOWED_STATUS_COLUMNS`` is an explicit allowlist so
           immutable columns (``actor_user_id``, ``trigger_source``,
           ``repo_full_name``, ``created_at``) can never be mutated here.

        ``model_config`` / ``error`` are auto-serialized to JSON. Returns
        the refreshed row.
        """
        _validate_column_names(fields.keys())
        unknown = set(fields) - self._ALLOWED_STATUS_COLUMNS
        if unknown:
            raise ValueError(
                f"Columns not allowed in CodeSessionRepository.set_status: {sorted(unknown)}"
            )
        set_clauses = ["status = %s"]
        values: list[Any] = [status]
        for column, value in fields.items():
            set_clauses.append(f"{column} = %s")
            values.append(_encode(column, value))
        values.append(session_id)
        await self._execute(
            f"UPDATE {self.TABLE} SET {', '.join(set_clauses)} WHERE id = %s",
            tuple(values),
        )
        return await self.get(session_id)

    async def append_event(
        self,
        session_id: str,
        type: str,  # noqa: A002 - mirrors the column name `type`
        payload: dict[str, Any] | None = None,
    ) -> int:
        """Append an event to a session's log and return its ``seq``.

        Assigns a contiguous, 0-based ``seq`` scoped to ``session_id``
        inside a single transaction: the ``SELECT COALESCE(MAX(seq)+1, 0)``
        and the ``INSERT`` share one row-locked transaction so concurrent
        appends for the same session can't collide on ``seq``. The
        ``uq_code_session_events_seq`` unique constraint is the DB-side
        backstop. ``payload`` defaults to ``{}``.
        """
        encoded_payload = json.dumps(payload if payload is not None else {})
        async with self._transaction() as (_conn, cur):
            await cur.execute(
                f"SELECT COALESCE(MAX(seq) + 1, 0) AS next_seq "
                f"FROM {self.EVENTS_TABLE} WHERE session_id = %s",
                (session_id,),
            )
            row = await cur.fetchone()
            next_seq = int(row["next_seq"]) if row else 0
            await cur.execute(
                f"INSERT INTO {self.EVENTS_TABLE} (session_id, seq, type, payload) "
                f"VALUES (%s, %s, %s, %s)",
                (session_id, next_seq, type, encoded_payload),
            )
        return next_seq

    async def list_events(self, session_id: str) -> list[dict]:
        """Return a session's events in replay order (``seq ASC``)."""
        rows = await self._execute(
            f"SELECT * FROM {self.EVENTS_TABLE} WHERE session_id = %s ORDER BY seq ASC",
            (session_id,),
        )
        return [_decode_event_row(r) for r in rows]

    async def get_by_ticket(
        self,
        ticket_id: str | None = None,
        *,
        linear_issue_id: str | None = None,
    ) -> dict | None:
        """Return the most-recent session for *ticket_id*, or ``None``.

        Ordered ``created_at DESC`` so the freshest session for an issue
        wins (a single issue may be re-dispatched after a failed run).
        Legacy alias: :meth:`get_by_linear_issue`.
        """
        tid = (ticket_id if ticket_id is not None else linear_issue_id) or ""
        tid = str(tid).strip()
        if not tid:
            return None
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE ticket_id = %s "
            "ORDER BY created_at DESC "
            "LIMIT 1",
            (tid,),
        )
        return _decode_session_row(rows[0]) if rows else None

    async def get_by_linear_issue(self, linear_issue_id: str) -> dict | None:
        """Deprecated alias for :meth:`get_by_ticket` (Phase C compat)."""
        return await self.get_by_ticket(ticket_id=linear_issue_id)
