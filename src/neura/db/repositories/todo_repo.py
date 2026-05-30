"""Repository for the Neura To-Do Layer tables (project 016, v1).

Backs the four tables added by migration ``051_todo_layer``: ``todos``
(current-state projection), ``todo_events`` (append-only log = source of
truth), ``todo_sources`` (multi-source provenance), and
``todo_priority_factors`` (recomputable urgency × importance inputs). See
``docs/projects/016-neura-todo-layer/spec.md`` §The schema (the "aha").

Mirrors the raw-SQL / ``BaseRepository._execute`` pattern of
:mod:`neura.db.repositories.code_session_repo` and
:mod:`neura.db.repositories.automation_repo`, including the ``_encode`` /
``_decode_*`` JSON helpers and the ``_validate_column_names`` +
explicit-allowlist guard on partial updates.

Five behaviors are load-bearing (spec §The schema, §Tests):

(a) **Single-transaction event + projection.** Every mutation
    (:meth:`create_todo`, :meth:`apply_event`) writes the ``todo_events``
    row AND updates the ``todos`` projection inside ONE asyncpg
    transaction so the log and the projection can never drift.
(b) **Read-time priority.** ``priority_score`` is never stored. Reads fold
    over ``todo_priority_factors`` (Σ ``value * weight``) so the
    time-dependent deadline-proximity factor is never stale.
(c) **Derived completion.** ``completed_by`` / ``completed_at`` are
    derived from the terminal ``completed`` / ``dismissed`` event's
    ``actor_user_id`` / ``occurred_at`` — written on the projection by
    :meth:`apply_event` in the same transaction as the event row.
(d) **Snooze-elapsed-as-active.** A ``snoozed`` row whose ``defer_until``
    has elapsed reads as ``active`` (the stored status is left untouched;
    the transition surfaces only at read time).
(e) **Owner scoping.** Every read and write is gated by
    ``owner_user_id`` — there is no un-scoped path to a row.
"""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from neura.db.repositories.base import BaseRepository

# Terminal event kinds that derive ``completed_at`` / ``completed_by`` and
# move the projection to a terminal status.
_TERMINAL_STATUS = {"completed": "done", "dismissed": "dismissed"}

# Event kinds whose handler sets a specific projection status.
_STATUS_FROM_KIND = {
    "captured": "suggested",
    "inferred": "suggested",
    "confirmed": "active",
    "snoozed": "snoozed",
    "completed": "done",
    "dismissed": "dismissed",
}


def _decode_event_row(row: dict[str, Any]) -> dict[str, Any]:
    """Decode the ``payload`` JSONB column on a ``todo_events`` row.

    asyncpg returns JSONB as a Python dict already; some fake-pool test
    doubles return raw strings. Normalize either shape.
    """
    out = dict(row)
    if isinstance(out.get("payload"), str):
        with contextlib.suppress(json.JSONDecodeError):
            out["payload"] = json.loads(out["payload"])
    return out


def _now() -> datetime:
    return datetime.now(UTC)


def _as_aware(value: datetime) -> datetime:
    """Coerce a naive datetime to UTC-aware for safe comparison."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _effective_status(row: dict[str, Any], *, now: datetime) -> str:
    """Apply the snooze-elapsed-as-active rule (spec behavior (d)).

    A ``snoozed`` row whose ``defer_until`` has passed reads as ``active``.
    The stored status is left untouched — the transition surfaces only at
    read time, so the log/projection stay honest and a later re-snooze is a
    real event, not an implicit overwrite.
    """
    status = row.get("status")
    if status != "snoozed":
        return status
    defer_until = row.get("defer_until")
    if defer_until is not None and _as_aware(defer_until) <= now:
        return "active"
    return status


class TodoRepository(BaseRepository):
    """Event-sourced CRUD for the Neura To-Do Layer.

    All public reads and writes take an ``owner_user_id`` and scope to it;
    a row owned by another user is invisible (reads return ``None`` / are
    filtered out) and unwritable (mutations no-op and return ``None``).
    """

    TABLE = "todos"
    EVENTS_TABLE = "todo_events"
    SOURCES_TABLE = "todo_sources"
    FACTORS_TABLE = "todo_priority_factors"

    # ------------------------------------------------------------------
    # Create (projection + first event in one transaction)
    # ------------------------------------------------------------------

    async def create_todo(
        self,
        *,
        owner_user_id: str,
        title: str,
        event_kind: str = "captured",
        actor: str = "user",
        actor_user_id: str | None = None,
        notes: str | None = None,
        status: str | None = None,
        due_at: datetime | None = None,
        due_is_inferred: bool = False,
        confidence: Decimal | float | int | None = None,
        event_payload: dict[str, Any] | None = None,
        source: dict[str, Any] | None = None,
    ) -> dict:
        """Create a to-do and its genesis event in ONE transaction.

        The genesis ``event_kind`` (``captured`` for manual entry,
        ``inferred`` for an extracted/suggested item) determines the
        initial projection ``status`` unless ``status`` is given
        explicitly. ``source`` — when provided — is inserted as the first
        ``todo_sources`` row in the same transaction so a captured item's
        provenance lands atomically with the projection.

        Returns the materialized projection row with ``priority_score``
        folded in (``None`` at creation — no factors yet).
        """
        initial_status = status or _STATUS_FROM_KIND.get(event_kind, "suggested")
        payload = json.dumps(event_payload if event_payload is not None else {})
        async with self._transaction() as (_conn, cur):
            await cur.execute(
                f"INSERT INTO {self.TABLE} "
                "(owner_user_id, title, notes, status, due_at, due_is_inferred, confidence) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
                (
                    owner_user_id,
                    title,
                    notes,
                    initial_status,
                    due_at,
                    due_is_inferred,
                    confidence,
                ),
            )
            todo = await cur.fetchone()
            todo_id = todo["id"]
            await cur.execute(
                f"INSERT INTO {self.EVENTS_TABLE} "
                "(todo_id, seq, kind, actor, actor_user_id, payload) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (todo_id, 0, event_kind, actor, actor_user_id, payload),
            )
            if source is not None:
                await cur.execute(
                    f"INSERT INTO {self.SOURCES_TABLE} "
                    "(todo_id, source_type, source_ref, raw_excerpt, captured_via) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (
                        todo_id,
                        source.get("source_type", "manual"),
                        source.get("source_ref"),
                        source.get("raw_excerpt"),
                        source.get("captured_via"),
                    ),
                )
        # Re-read through the owner-scoped, priority-folded read path.
        return await self.get(todo_id, owner_user_id=owner_user_id) or {}

    # ------------------------------------------------------------------
    # Mutate (event + projection in one transaction, owner-scoped)
    # ------------------------------------------------------------------

    async def apply_event(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        kind: str,
        actor: str,
        actor_user_id: str | None = None,
        payload: dict[str, Any] | None = None,
        title: str | None = None,
        notes: str | None = None,
        due_at: datetime | None = None,
        due_is_inferred: bool | None = None,
        defer_until: datetime | None = None,
        status: str | None = None,
    ) -> dict | None:
        """Append an event AND fold its effect into the projection atomically.

        Behavior (a) + (c) + (e): the ``todo_events`` insert and the
        ``todos`` UPDATE share ONE transaction, the update is gated on
        ``owner_user_id`` (a non-owner mutation no-ops and returns
        ``None``), and the terminal ``completed`` / ``dismissed`` kinds
        derive ``completed_at`` (from the event's ``occurred_at``) +
        ``completed_by`` (from ``actor_user_id``) onto the projection.

        Projection field changes (title/notes/due/defer/status) are applied
        per-kind:

        * ``confirmed`` → status ``active``
        * ``snoozed`` → status ``snoozed`` (caller passes ``defer_until``)
        * ``edited`` / ``due_set`` → patch the named fields, status untouched
        * ``completed`` → status ``done`` + completion derivation
        * ``dismissed`` → status ``dismissed`` + completion derivation

        ``status`` may be passed explicitly to override the per-kind
        default. ``updated_at`` is always bumped.

        The owner check, the ``seq`` assignment, the event INSERT, and the
        projection UPDATE all run inside ONE transaction with a
        ``FOR UPDATE`` row lock on the todo, so concurrent mutations on the
        same row serialize: ``seq`` is always contiguous, the owner gate
        can't be raced, and the log + projection commit or roll back
        together (behavior (a) + (e)). A non-owner (or unknown id) mutation
        finds no locked row and returns ``None`` without writing.
        """
        derived_status = status if status is not None else _STATUS_FROM_KIND.get(kind)

        set_clauses: list[str] = ["updated_at = CURRENT_TIMESTAMP"]
        values: list[Any] = []
        if title is not None:
            set_clauses.append("title = %s")
            values.append(title)
        if notes is not None:
            set_clauses.append("notes = %s")
            values.append(notes)
        if due_at is not None:
            set_clauses.append("due_at = %s")
            values.append(due_at)
        if due_is_inferred is not None:
            set_clauses.append("due_is_inferred = %s")
            values.append(due_is_inferred)
        if defer_until is not None:
            set_clauses.append("defer_until = %s")
            values.append(defer_until)
        if derived_status is not None:
            set_clauses.append("status = %s")
            values.append(derived_status)

        # Completion derivation (c): completed_by/at come from the terminal
        # event, never written directly by callers.
        occurred_at = _now()
        if kind in _TERMINAL_STATUS:
            set_clauses.append("completed_at = %s")
            values.append(occurred_at)
            set_clauses.append("completed_by = %s")
            values.append(actor_user_id)

        encoded_payload = json.dumps(payload if payload is not None else {})
        async with self._transaction() as (_conn, cur):
            # Owner gate (e) + row lock: serialize concurrent mutations on
            # this todo and reject a non-owner before any write.
            await cur.execute(
                f"SELECT 1 FROM {self.TABLE} WHERE id = %s AND owner_user_id = %s FOR UPDATE",
                (todo_id, owner_user_id),
            )
            if await cur.fetchone() is None:
                return None
            # Contiguous 0-based seq, read under the same lock.
            await cur.execute(
                f"SELECT COALESCE(MAX(seq) + 1, 0) AS next_seq "
                f"FROM {self.EVENTS_TABLE} WHERE todo_id = %s",
                (todo_id,),
            )
            seq_row = await cur.fetchone()
            seq = int(seq_row["next_seq"]) if seq_row else 0
            await cur.execute(
                f"INSERT INTO {self.EVENTS_TABLE} "
                "(todo_id, seq, kind, actor, actor_user_id, payload, occurred_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (todo_id, seq, kind, actor, actor_user_id, encoded_payload, occurred_at),
            )
            await cur.execute(
                f"UPDATE {self.TABLE} SET {', '.join(set_clauses)} "
                "WHERE id = %s AND owner_user_id = %s",
                (*values, todo_id, owner_user_id),
            )
        return await self.get(todo_id, owner_user_id=owner_user_id)

    # Convenience wrappers around apply_event for the common transitions.

    async def confirm(self, todo_id: str, *, owner_user_id: str, actor_user_id: str) -> dict | None:
        """Confirm a suggested to-do → ``active`` (``confirmed`` event)."""
        return await self.apply_event(
            todo_id,
            owner_user_id=owner_user_id,
            kind="confirmed",
            actor="user",
            actor_user_id=actor_user_id,
        )

    async def edit_due(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        actor_user_id: str,
        due_at: datetime,
    ) -> dict | None:
        """Set a to-do's due date (``edited`` event), leaving status untouched.

        Confirm-loop "Edit due" action (spec §Capture flow step 6): the owner
        gives the suggestion a concrete deadline. This is deliberately NOT a
        confirm — ``edited`` carries no entry in ``_STATUS_FROM_KIND`` so the
        projection ``status`` is left as-is (a ``suggested`` row that gets a
        due date stays ``suggested`` until separately confirmed). ``due_at`` is
        marked authoritative (``due_is_inferred=False``) because the owner
        supplied it. The ``edited`` event payload records the new value for the
        replayable audit trail.
        """
        return await self.apply_event(
            todo_id,
            owner_user_id=owner_user_id,
            kind="edited",
            actor="user",
            actor_user_id=actor_user_id,
            due_at=due_at,
            due_is_inferred=False,
            payload={"due_at": due_at.isoformat()},
        )

    async def snooze(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        actor_user_id: str,
        defer_until: datetime,
    ) -> dict | None:
        """Snooze a to-do until ``defer_until`` (``snoozed`` event)."""
        return await self.apply_event(
            todo_id,
            owner_user_id=owner_user_id,
            kind="snoozed",
            actor="user",
            actor_user_id=actor_user_id,
            defer_until=defer_until,
            payload={"defer_until": defer_until.isoformat()},
        )

    async def complete(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        actor: str = "user",
        actor_user_id: str | None = None,
    ) -> dict | None:
        """Complete a to-do → ``done`` (``completed`` event).

        ``actor`` may be ``neura`` when the agent finishes the task on the
        owner's behalf (the PA endgame).
        """
        return await self.apply_event(
            todo_id,
            owner_user_id=owner_user_id,
            kind="completed",
            actor=actor,
            actor_user_id=actor_user_id,
        )

    async def dismiss(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        actor: str = "user",
        actor_user_id: str | None = None,
    ) -> dict | None:
        """Dismiss a to-do → ``dismissed`` (``dismissed`` event).

        ``actor='system'`` covers the 7-day auto-dismiss of unconfirmed
        suggestions.
        """
        return await self.apply_event(
            todo_id,
            owner_user_id=owner_user_id,
            kind="dismissed",
            actor=actor,
            actor_user_id=actor_user_id,
        )

    # ------------------------------------------------------------------
    # System sweep: 7-day auto-dismiss of unconfirmed suggestions
    # ------------------------------------------------------------------

    async def sweep_stale_suggestions(
        self,
        *,
        older_than: timedelta = timedelta(days=7),
        now: datetime | None = None,
        limit: int = 500,
    ) -> list[str]:
        """Auto-dismiss ``suggested`` to-dos with no response past ``older_than``.

        Spec §Capture flow step 6: a ``suggested`` row with no response in 7
        days auto-dismisses as ``todo_events(dismissed, actor='system')``. This
        is the system bookkeeping sweep the existing worker/cron path calls — it
        is **owner-agnostic** (it scans every owner's stale suggestions) but each
        individual dismiss still runs through the SAME atomic event+projection
        path as a user action, stamped with that row's own ``owner_user_id`` and
        ``actor='system'`` / ``actor_user_id=NULL``.

        "No response" = the row never left ``suggested`` (so a confirm / edit /
        dismiss already moved it out of scope) AND its genesis is older than the
        cutoff. Staleness is measured against ``created_at`` (the projection's
        capture instant), which equals the genesis ``inferred`` event's
        ``occurred_at`` since both default to ``CURRENT_TIMESTAMP`` in the same
        creating transaction.

        Each dismiss runs in its own transaction with a ``FOR UPDATE`` re-check
        of the ``suggested`` status under the lock, so a confirm landing
        concurrently with the sweep wins the race (the row is no longer
        ``suggested`` and is skipped). Returns the ids actually dismissed.
        """
        when = now if now is not None else _now()
        cutoff = when - older_than
        # Candidate scan is unscoped by owner (system sweep) but only ever
        # touches ``suggested`` rows; the per-row dismiss re-asserts status
        # under a lock so nothing else can have moved it in the meantime.
        candidates = await self._execute(
            f"SELECT id, owner_user_id FROM {self.TABLE} "
            "WHERE status = 'suggested' AND created_at <= %s "
            "ORDER BY created_at ASC LIMIT %s",
            (cutoff, limit),
        )
        dismissed: list[str] = []
        for row in candidates:
            todo_id = row["id"]
            owner_user_id = row["owner_user_id"]
            if await self._dismiss_if_still_suggested(
                todo_id,
                owner_user_id=owner_user_id,
                occurred_at=when,
            ):
                dismissed.append(str(todo_id))
        return dismissed

    async def _dismiss_if_still_suggested(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        occurred_at: datetime,
    ) -> bool:
        """Atomically dismiss a row IFF it is still ``suggested`` under a lock.

        The status re-check happens inside the same transaction (and under the
        same ``FOR UPDATE`` lock) as the event insert + projection update, so a
        user confirm/edit/dismiss that lands first leaves the row non-``suggested``
        and this is a no-op (returns ``False``). The dismiss is stamped
        ``actor='system'`` / ``actor_user_id=NULL`` and derives ``completed_at``
        / ``completed_by`` exactly like :meth:`apply_event`'s terminal path.
        """
        async with self._transaction() as (_conn, cur):
            await cur.execute(
                f"SELECT status FROM {self.TABLE} "
                "WHERE id = %s AND owner_user_id = %s AND status = 'suggested' FOR UPDATE",
                (todo_id, owner_user_id),
            )
            if await cur.fetchone() is None:
                return False
            await cur.execute(
                f"SELECT COALESCE(MAX(seq) + 1, 0) AS next_seq "
                f"FROM {self.EVENTS_TABLE} WHERE todo_id = %s",
                (todo_id,),
            )
            seq_row = await cur.fetchone()
            seq = int(seq_row["next_seq"]) if seq_row else 0
            await cur.execute(
                f"INSERT INTO {self.EVENTS_TABLE} "
                "(todo_id, seq, kind, actor, actor_user_id, payload, occurred_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    todo_id,
                    seq,
                    "dismissed",
                    "system",
                    None,
                    json.dumps({"reason": "stale_suggestion_ttl"}),
                    occurred_at,
                ),
            )
            await cur.execute(
                f"UPDATE {self.TABLE} SET status = 'dismissed', "
                "completed_at = %s, completed_by = %s, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = %s AND owner_user_id = %s",
                (occurred_at, None, todo_id, owner_user_id),
            )
        return True

    # ------------------------------------------------------------------
    # Factors / sources (additive child rows)
    # ------------------------------------------------------------------

    async def add_priority_factor(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        factor_type: str,
        value: Decimal | float | int,
        weight: Decimal | float | int = 1,
        observe_event: bool = True,
    ) -> dict | None:
        """Record a priority factor and (optionally) log a ``factor_observed`` event.

        Owner-scoped. Historical factor rows are never overwritten — a new
        observation is a new row, so the read-time fold (b) re-derives
        cleanly. When ``observe_event`` is set, the factor insert and the
        ``factor_observed`` event share one transaction (with the owner
        gate + ``seq`` assignment under the same row lock as
        :meth:`apply_event`). A non-owner returns ``None`` without writing.
        """
        async with self._transaction() as (_conn, cur):
            await cur.execute(
                f"SELECT 1 FROM {self.TABLE} WHERE id = %s AND owner_user_id = %s FOR UPDATE",
                (todo_id, owner_user_id),
            )
            if await cur.fetchone() is None:
                return None
            await cur.execute(
                f"INSERT INTO {self.FACTORS_TABLE} "
                "(todo_id, factor_type, value, weight) VALUES (%s, %s, %s, %s) RETURNING *",
                (todo_id, factor_type, value, weight),
            )
            factor = await cur.fetchone()
            if observe_event:
                await cur.execute(
                    f"SELECT COALESCE(MAX(seq) + 1, 0) AS next_seq "
                    f"FROM {self.EVENTS_TABLE} WHERE todo_id = %s",
                    (todo_id,),
                )
                seq_row = await cur.fetchone()
                seq = int(seq_row["next_seq"]) if seq_row else 0
                await cur.execute(
                    f"INSERT INTO {self.EVENTS_TABLE} "
                    "(todo_id, seq, kind, actor, payload) VALUES (%s, %s, %s, %s, %s)",
                    (
                        todo_id,
                        seq,
                        "factor_observed",
                        "system",
                        json.dumps({"factor_type": factor_type}),
                    ),
                )
        return dict(factor) if factor else None

    async def add_source(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        source_type: str,
        source_ref: str | None = None,
        raw_excerpt: str | None = None,
        captured_via: str | None = None,
    ) -> dict | None:
        """Attach a provenance row to an owned to-do (multi-source merge)."""
        owner_rows = await self._execute(
            f"SELECT 1 FROM {self.TABLE} WHERE id = %s AND owner_user_id = %s",
            (todo_id, owner_user_id),
        )
        if not owner_rows:
            return None
        rows = await self._execute(
            f"INSERT INTO {self.SOURCES_TABLE} "
            "(todo_id, source_type, source_ref, raw_excerpt, captured_via) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING *",
            (todo_id, source_type, source_ref, raw_excerpt, captured_via),
        )
        return dict(rows[0]) if rows else None

    # ------------------------------------------------------------------
    # Reads (owner-scoped; priority folded; snooze-elapsed surfaced)
    # ------------------------------------------------------------------

    async def get(self, todo_id: str, *, owner_user_id: str) -> dict | None:
        """Fetch one owned to-do, with priority folded + snooze surfaced.

        Returns ``None`` for an unknown id OR a row owned by someone else
        (behavior (e) — there is no un-scoped read path).
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s AND owner_user_id = %s",
            (todo_id, owner_user_id),
        )
        if not rows:
            return None
        return await self._project_read(rows[0])

    async def list_todos(
        self,
        *,
        owner_user_id: str,
        status: str | None = None,
        include_terminal: bool = False,
    ) -> list[dict]:
        """List an owner's to-dos (newest first), priority-folded.

        ``status`` filters on the EFFECTIVE status, so a ``snoozed`` row
        whose ``defer_until`` has elapsed is returned by
        ``status='active'`` and excluded by ``status='snoozed'`` (behavior
        (d)). Terminal rows (``done`` / ``dismissed``) are excluded unless
        ``include_terminal`` is set or an explicit terminal ``status`` is
        requested.
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE owner_user_id = %s ORDER BY created_at DESC",
            (owner_user_id,),
        )
        now = _now()
        out: list[dict] = []
        for raw in rows:
            projected = await self._project_read(raw, now=now)
            eff = projected["status"]
            if status is not None:
                if eff != status:
                    continue
            elif not include_terminal and eff in ("done", "dismissed"):
                continue
            out.append(projected)
        return out

    async def list_events(self, todo_id: str, *, owner_user_id: str) -> list[dict]:
        """Return an owned to-do's events in replay order (``seq ASC``).

        Owner-scoped via a join on the parent row; a non-owner gets ``[]``.
        """
        rows = await self._execute(
            f"SELECT e.* FROM {self.EVENTS_TABLE} e "
            f"JOIN {self.TABLE} t ON t.id = e.todo_id "
            "WHERE e.todo_id = %s AND t.owner_user_id = %s "
            "ORDER BY e.seq ASC",
            (todo_id, owner_user_id),
        )
        return [_decode_event_row(r) for r in rows]

    async def list_sources(self, todo_id: str, *, owner_user_id: str) -> list[dict]:
        """Return an owned to-do's provenance rows (oldest capture first)."""
        rows = await self._execute(
            f"SELECT s.* FROM {self.SOURCES_TABLE} s "
            f"JOIN {self.TABLE} t ON t.id = s.todo_id "
            "WHERE s.todo_id = %s AND t.owner_user_id = %s "
            "ORDER BY s.captured_at ASC",
            (todo_id, owner_user_id),
        )
        return [dict(r) for r in rows]

    async def _project_read(
        self, raw: dict[str, Any], *, now: datetime | None = None
    ) -> dict[str, Any]:
        """Decorate a raw ``todos`` row for the read path.

        Folds in ``priority_score`` (b) and rewrites ``status`` to its
        effective value (d). ``now`` is threaded so a batch read uses one
        consistent clock.
        """
        when = now if now is not None else _now()
        out = dict(raw)
        out["status"] = _effective_status(out, now=when)
        out["priority_score"] = await self._priority_score(out["id"])
        return out

    async def _priority_score(self, todo_id: str) -> Decimal | None:
        """Read-time fold over ``todo_priority_factors`` (behavior (b)).

        Returns Σ ``value * weight`` as a :class:`~decimal.Decimal`, or
        ``None`` when the to-do has no factors. Computed on every read so
        the time-dependent deadline-proximity input is never stored stale.
        """
        rows = await self._execute(
            f"SELECT value, weight FROM {self.FACTORS_TABLE} WHERE todo_id = %s",
            (todo_id,),
        )
        if not rows:
            return None
        total = Decimal(0)
        for r in rows:
            value = r["value"] if isinstance(r["value"], Decimal) else Decimal(str(r["value"]))
            weight = r["weight"] if isinstance(r["weight"], Decimal) else Decimal(str(r["weight"]))
            total += value * weight
        return total
