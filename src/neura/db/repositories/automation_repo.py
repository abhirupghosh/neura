"""Repository for the ``automations`` table (project 014, wave 1).

Mirrors the raw-SQL / ``BaseRepository._execute`` pattern used by
:mod:`neura.db.repositories.github_pr_repo` and the JSON-encoding
helpers from :mod:`neura.db.repositories.conversation_repo`.

See ``docs/projects/014-automations/spec.md`` §Data model and ADR-0020
§3 for the canonical column definitions.

Test plan for Wave 4 (covered in ``tests/test_automation_repo.py``):

* ``create`` round-trips all columns (scope, kind, JSONB fields) and
  returns the server-generated UUID.
* ``get`` returns ``None`` for unknown IDs.
* ``list`` filters work independently and in combination
  (``scope``, ``owner_user_id``, ``paused``).
* ``update`` rejects malformed column names via the
  ``_validate_column_names`` guard.
* ``update`` encodes ``dict``-valued fields (``inputs``,
  ``model_config``, ``tool_grants``, ``fan_out``) into JSON.
* ``select_due`` honours the ``next_run_at <= now`` predicate,
  excludes paused / soft-deleted rows, and orders by ``next_run_at``.
* ``select_due`` issues ``FOR UPDATE SKIP LOCKED`` so concurrent tick
  endpoints don't double-enqueue (assert SQL text contains the
  clause).
* ``advance_next_run_at`` only mutates the named row.
* ``soft_delete`` sets ``deleted_at`` to ``now()`` and the row is then
  invisible to ``select_due``.
"""

from __future__ import annotations

import contextlib
import json
from datetime import datetime
from typing import Any, ClassVar

from neura.db.repositories.base import BaseRepository, _validate_column_names

# Columns whose values arrive as Python dicts and must be serialized to
# JSON before binding into a raw-SQL parameter. Anything not in this
# set is passed through as-is.
_JSON_COLUMNS = frozenset({"inputs", "model_config", "tool_grants", "fan_out"})


def _encode(column: str, value: Any) -> Any:
    """Encode ``value`` for the given ``column`` if it carries JSON."""
    if value is None:
        return None
    if column in _JSON_COLUMNS and isinstance(value, dict | list):
        return json.dumps(value)
    return value


def _decode_row(row: dict[str, Any]) -> dict[str, Any]:
    """Decode JSON columns on a row fetched from the DB.

    asyncpg returns JSONB columns as Python dicts already, but some
    fake-pool test doubles return raw strings. Normalize either shape
    so callers see ``dict`` for JSONB and pass-through for everything
    else.
    """
    out = dict(row)
    for col in _JSON_COLUMNS:
        if col in out and isinstance(out[col], str):
            with contextlib.suppress(json.JSONDecodeError):
                out[col] = json.loads(out[col])
    return out


class AutomationRepository(BaseRepository):
    """CRUD operations for the ``automations`` table."""

    TABLE = "automations"

    async def create(
        self,
        *,
        kind: str,
        kind_version: int,
        scope: str,
        owner_user_id: str,
        name: str,
        schedule_cron: str,
        next_run_at: datetime,
        model_config: dict[str, Any],
        tool_grants: dict[str, Any],
        inputs: dict[str, Any] | None = None,
        schedule_tz: str = "UTC",
        description: str | None = None,
        fan_out: dict[str, Any] | None = None,
        paused: bool = False,
    ) -> dict:
        """Insert a single automation row and return the materialized row.

        Server defaults handle ``id`` (``gen_random_uuid()``) and the
        ``created_at`` / ``updated_at`` timestamps. ``inputs`` defaults
        to ``{}`` on the DB side if omitted.
        """
        cols = [
            "kind",
            "kind_version",
            "scope",
            "owner_user_id",
            "name",
            "description",
            "schedule_cron",
            "schedule_tz",
            "next_run_at",
            "paused",
            "inputs",
            "model_config",
            "tool_grants",
            "fan_out",
        ]
        values = [
            kind,
            kind_version,
            scope,
            owner_user_id,
            name,
            description,
            schedule_cron,
            schedule_tz,
            next_run_at,
            paused,
            _encode("inputs", inputs or {}),
            _encode("model_config", model_config),
            _encode("tool_grants", tool_grants),
            _encode("fan_out", fan_out),
        ]
        placeholders = ", ".join(["%s"] * len(cols))
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} ({', '.join(cols)}) VALUES ({placeholders}) RETURNING *",
            tuple(values),
        )
        return _decode_row(rows[0]) if rows else {}

    async def get(self, automation_id: str) -> dict | None:
        """Fetch a single automation by ID; return ``None`` if missing."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (automation_id,),
        )
        return _decode_row(rows[0]) if rows else None

    async def list(
        self,
        *,
        scope: str | None = None,
        owner_user_id: str | None = None,
        paused: bool | None = None,
    ) -> list[dict]:
        """List automations with optional filters.

        Soft-deleted rows (``deleted_at IS NOT NULL``) are excluded
        unconditionally. Ordering is by ``created_at DESC`` so the
        list view leads with the freshest definitions.
        """
        clauses = ["deleted_at IS NULL"]
        args: list[Any] = []
        if scope is not None:
            clauses.append("scope = %s")
            args.append(scope)
        if owner_user_id is not None:
            clauses.append("owner_user_id = %s")
            args.append(owner_user_id)
        if paused is not None:
            clauses.append("paused = %s")
            args.append(paused)
        where = " AND ".join(clauses)
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE {where} ORDER BY created_at DESC",
            tuple(args),
        )
        return [_decode_row(r) for r in rows]

    _ALLOWED_UPDATE_COLUMNS: ClassVar[frozenset[str]] = frozenset(
        {
            "name",
            "description",
            "paused",
            "schedule_cron",
            "schedule_tz",
            "next_run_at",
            "inputs",
            "model_config",
            "tool_grants",
            "fan_out",
            "deleted_at",
        }
    )

    async def update(self, automation_id: str, **fields: Any) -> dict | None:
        """PATCH-style update of a subset of mutable columns.

        Two layers of protection:

        1. :func:`_validate_column_names` enforces snake-case identifiers
           so callers can't smuggle SQL through ``**fields``.
        2. ``_ALLOWED_UPDATE_COLUMNS`` is an explicit allowlist so a future
           route layer can't mutate immutable columns like
           ``owner_user_id`` or ``created_at`` even if it tries.

        JSON-typed columns are auto-serialized.
        """
        if not fields:
            return await self.get(automation_id)
        _validate_column_names(fields.keys())
        unknown = set(fields) - self._ALLOWED_UPDATE_COLUMNS
        if unknown:
            raise ValueError(
                f"Columns not allowed in AutomationRepository.update: {sorted(unknown)}"
            )
        set_clause = ", ".join(f"{c} = %s" for c in fields)
        values = [_encode(c, v) for c, v in fields.items()]
        await self._execute(
            f"UPDATE {self.TABLE} SET {set_clause} WHERE id = %s",
            (*values, automation_id),
        )
        return await self.get(automation_id)

    async def select_due(
        self,
        now: datetime,
        limit: int = 100,
    ) -> list[dict]:
        """Return the next batch of automations whose ``next_run_at`` has passed.

        Plain SELECT — does **not** hold a row lock. Use
        :meth:`claim_due_and_advance` for the concurrency-safe tick path.
        This method is retained for read-only inspection (admin tooling,
        tests) where partitioning isn't required.
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE next_run_at <= %s "
            "  AND NOT paused "
            "  AND deleted_at IS NULL "
            "ORDER BY next_run_at "
            "LIMIT %s",
            (now, limit),
        )
        return [_decode_row(r) for r in rows]

    async def claim_due_and_advance(
        self,
        now: datetime,
        advance_fn: Any,
        limit: int = 100,
    ) -> list[dict]:
        """Atomically claim due automations and advance their ``next_run_at``.

        Runs ``SELECT ... FOR UPDATE SKIP LOCKED`` and the follow-up
        ``UPDATE`` of ``next_run_at`` inside ONE transaction so the
        row-level lock is held across the read+write. Concurrent tick
        endpoint instances therefore partition the due set instead of
        racing to enqueue the same rows.

        ``advance_fn`` receives the decoded row and must return the new
        ``next_run_at`` (a :class:`datetime`). If it raises or returns
        ``None``, the row is skipped (its ``next_run_at`` stays put and
        the row is excluded from the return value) — useful for
        per-row cron-string failures that shouldn't abort the batch.

        Returns the rows whose advance succeeded, as they were BEFORE
        the advance — callers use ``row['next_run_at']`` as the
        ``scheduled_for`` value for the ``automation_runs`` row.
        """
        async with self._transaction() as (_conn, cur):
            await cur.execute(
                f"SELECT * FROM {self.TABLE} "
                "WHERE next_run_at <= %s "
                "  AND NOT paused "
                "  AND deleted_at IS NULL "
                "ORDER BY next_run_at "
                "LIMIT %s "
                "FOR UPDATE SKIP LOCKED",
                (now, limit),
            )
            raw_rows = await cur.fetchall()
            decoded = [_decode_row(r) for r in raw_rows]
            claimed: list[dict] = []
            for row in decoded:
                try:
                    new_next = advance_fn(row)
                except Exception:  # noqa: BLE001 - per-row boundary
                    continue
                if new_next is None:
                    continue
                await cur.execute(
                    f"UPDATE {self.TABLE} SET next_run_at = %s WHERE id = %s",
                    (new_next, row["id"]),
                )
                claimed.append(row)
            return claimed

    async def advance_next_run_at(
        self,
        automation_id: str,
        next_run_at: datetime,
    ) -> None:
        """Advance the row's ``next_run_at`` to the next scheduled instant.

        Called by the tick endpoint after a row has been picked from
        :meth:`select_due` and an ``automation_runs`` row has been
        enqueued.
        """
        await self._execute(
            f"UPDATE {self.TABLE} SET next_run_at = %s WHERE id = %s",
            (next_run_at, automation_id),
        )

    async def soft_delete(self, automation_id: str) -> None:
        """Soft-delete by stamping ``deleted_at`` with ``now()``.

        Idempotent — re-deleting an already-deleted row updates the
        timestamp but is otherwise a no-op. The row is then invisible
        to :meth:`list` and :meth:`select_due`.
        """
        await self._execute(
            f"UPDATE {self.TABLE} SET deleted_at = CURRENT_TIMESTAMP WHERE id = %s",
            (automation_id,),
        )
