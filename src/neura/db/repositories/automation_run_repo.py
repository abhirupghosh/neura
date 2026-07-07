"""Repository for the ``automation_runs`` table (project 014, wave 1).

Mirrors :mod:`neura.db.repositories.automation_repo` and follows the
raw-SQL / ``BaseRepository._execute`` pattern. See
``docs/projects/014-automations/spec.md`` §Data model + §Idempotency
and ADR-0019 §1 for the canonical column definitions and the
``UNIQUE(automation_id, scheduled_for, fan_out_key)`` semantics.

Test plan for Wave 4 (covered in
``tests/test_automation_run_repo.py``):

* ``create`` round-trips all columns and returns the new row.
* ``create`` is idempotent — calling twice with the same
  ``(automation_id, scheduled_for, fan_out_key)`` triple returns
  ``None`` on the second call thanks to ``ON CONFLICT DO NOTHING``.
* ``create`` defaults ``fan_out_key`` to ``''`` so leaf runs work
  against the unique constraint without a partial index.
* ``get`` returns ``None`` for unknown IDs.
* ``list_for_automation`` orders by ``scheduled_for DESC`` and honours
  ``limit``.
* ``update_status`` accepts the full set of status transitions in the
  ``AutomationStatus`` literal (``queued`` → ``running`` →
  ``succeeded`` / ``failed`` / ``succeeded_with_truncation`` /
  ``succeeded_with_fallback``).
* ``update_status`` writes ``error`` as JSON and ``cost_usd`` as a
  Decimal-safe numeric.
* ``link_chat`` sets ``chat_id`` exactly once and is a no-op
  thereafter (caller's responsibility to not double-link).
"""

from __future__ import annotations

import contextlib
import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from neura.db.repositories.base import BaseRepository

_JSON_COLUMNS = frozenset({"inputs_resolved", "fan_out_context", "error"})


def _encode(column: str, value: Any) -> Any:
    if value is None:
        return None
    if column in _JSON_COLUMNS and isinstance(value, dict | list):
        return json.dumps(value)
    return value


def _decode_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for col in _JSON_COLUMNS:
        if col in out and isinstance(out[col], str):
            with contextlib.suppress(json.JSONDecodeError):
                out[col] = json.loads(out[col])
    return out


class AutomationRunRepository(BaseRepository):
    """CRUD operations for the ``automation_runs`` table."""

    TABLE = "automation_runs"

    async def create(
        self,
        *,
        automation_id: str,
        scheduled_for: datetime,
        fan_out_key: str = "",
        parent_run_id: str | None = None,
        fan_out_context: dict[str, Any] | None = None,
        inputs_resolved: dict[str, Any] | None = None,
    ) -> dict | None:
        """Insert a queued run row. Idempotent on the natural key.

        Returns the new row on insert, or ``None`` if the
        ``(automation_id, scheduled_for, fan_out_key)`` triple already
        exists (i.e., we lost the race against another tick endpoint
        instance). ``ON CONFLICT DO NOTHING`` is the safety net for
        spec §Idempotency / ADR-0019 §1.

        ``fan_out_key`` defaults to ``''`` for leaf (non-fan-out) runs;
        see migration ``041_automations`` header docstring for why.
        """
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(automation_id, parent_run_id, fan_out_key, scheduled_for, "
            " inputs_resolved, fan_out_context) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (automation_id, scheduled_for, fan_out_key) "
            "DO NOTHING "
            "RETURNING *",
            (
                automation_id,
                parent_run_id,
                fan_out_key,
                scheduled_for,
                _encode("inputs_resolved", inputs_resolved or {}),
                _encode("fan_out_context", fan_out_context),
            ),
        )
        return _decode_row(rows[0]) if rows else None

    async def get(self, run_id: str) -> dict | None:
        """Fetch a single run by ID; ``None`` when missing."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (run_id,),
        )
        return _decode_row(rows[0]) if rows else None

    async def list_for_automation(
        self,
        automation_id: str,
        limit: int = 50,
    ) -> list[dict]:
        """List runs for *automation_id*, newest scheduled first.

        Backed by ``ix_automation_runs_recent`` for cheap pagination on
        a busy automation's history page.
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE automation_id = %s "
            "ORDER BY scheduled_for DESC "
            "LIMIT %s",
            (automation_id, limit),
        )
        return [_decode_row(r) for r in rows]

    async def list_recent_activity(
        self,
        *,
        owner_user_id: str | None = None,
        limit: int = 10,
    ) -> list[dict]:
        """List recent run lifecycle metadata for the Neura activity feed."""

        if limit <= 0:
            return []
        limit = min(limit, 50)
        if owner_user_id:
            visibility_sql = "WHERE a.scope = 'org' OR (a.scope = 'user' AND a.owner_user_id = %s)"
            args = (owner_user_id, limit)
        else:
            visibility_sql = "WHERE a.scope = 'org'"
            args = (limit,)
        rows = await self._execute(
            f"""
            SELECT
                r.id,
                r.automation_id,
                r.scheduled_for,
                r.started_at,
                r.finished_at,
                r.status,
                r.created_at,
                a.name AS automation_name,
                a.kind,
                a.scope
            FROM {self.TABLE} r
            JOIN automations a ON a.id = r.automation_id
            {visibility_sql}
            ORDER BY
                COALESCE(r.finished_at, r.started_at, r.scheduled_for, r.created_at) DESC,
                r.id DESC
            LIMIT %s
            """,
            args,
        )
        return [_decode_row(r) for r in rows]

    async def update_status(
        self,
        run_id: str,
        *,
        status: str,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        error: dict[str, Any] | None = None,
        cost_usd: Decimal | float | int | None = None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        langfuse_trace_id: str | None = None,
        chat_id: int | None = None,
    ) -> None:
        """Apply a partial-update of run-lifecycle fields.

        ``status`` is always updated; the other fields are written
        only when the caller supplied a non-``None`` value. ``error``
        is encoded as JSON. Use :meth:`link_chat` rather than passing
        ``chat_id`` here unless you're stamping it as part of a
        terminal transition.
        """
        updates: list[str] = ["status = %s"]
        values: list[Any] = [status]
        for column, value in (
            ("started_at", started_at),
            ("finished_at", finished_at),
            ("error", _encode("error", error) if error is not None else None),
            ("cost_usd", cost_usd),
            ("tokens_in", tokens_in),
            ("tokens_out", tokens_out),
            ("langfuse_trace_id", langfuse_trace_id),
            ("chat_id", chat_id),
        ):
            if value is not None:
                updates.append(f"{column} = %s")
                values.append(value)
        values.append(run_id)
        await self._execute(
            f"UPDATE {self.TABLE} SET {', '.join(updates)} WHERE id = %s",
            tuple(values),
        )

    async def list_siblings(self, run_id: str) -> list[dict]:
        """Return the parent + every sibling for a fan-out run.

        Powers ``GET /api/automations/runs/{run_id}/siblings`` (project
        014, Phase 4b — NEURA-615). The semantics intentionally cover
        both directions:

        * If ``run_id`` *is* the parent (``parent_run_id IS NULL`` and
          ``fan_out_key = '__parent__'``), return the parent row plus
          every child whose ``parent_run_id`` matches.
        * If ``run_id`` *is* a child, walk up to the parent via
          ``parent_run_id`` and return the same set.
        * If ``run_id`` is a leaf (non-fan-out) run, return ``[]`` —
          the SiblingSwitcher is hidden for those.

        Results are sorted parent-first, then siblings by
        ``scheduled_for ASC, id ASC`` for a stable selector order.
        """
        rows = await self._execute(
            "WITH anchor AS ("
            f"  SELECT id, parent_run_id, fan_out_key FROM {self.TABLE} WHERE id = %s"
            "), parent_id AS ("
            "  SELECT CASE "
            "    WHEN (SELECT parent_run_id FROM anchor) IS NULL "
            "         AND (SELECT fan_out_key FROM anchor) = '__parent__' "
            "      THEN (SELECT id FROM anchor) "
            "    ELSE (SELECT parent_run_id FROM anchor) "
            "  END AS id"
            ") "
            f"SELECT r.* FROM {self.TABLE} r "
            "WHERE (SELECT id FROM parent_id) IS NOT NULL "
            "  AND ("
            "    r.id = (SELECT id FROM parent_id) "
            "    OR r.parent_run_id = (SELECT id FROM parent_id)"
            "  ) "
            "ORDER BY "
            "  CASE WHEN r.parent_run_id IS NULL THEN 0 ELSE 1 END, "
            "  r.scheduled_for ASC, "
            "  r.id ASC",
            (run_id,),
        )
        return [_decode_row(r) for r in rows]

    async def link_chat(self, run_id: str, chat_id: int) -> None:
        """Stamp ``chat_id`` on the run.

        Called by the worker on pickup immediately after creating the
        conversations row that will hold the run's tool calls and
        final brief. Per ADR-0019 §1 the link is bi-directional —
        ``conversations.automation_run_id`` is set by the worker on
        the same transaction.
        """
        await self._execute(
            f"UPDATE {self.TABLE} SET chat_id = %s WHERE id = %s",
            (chat_id, run_id),
        )
