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

import structlog

from neura.db.repositories.base import BaseRepository
from neura.telemetry.derivation import FactEvent, TaxonomyEntry, derive
from neura.telemetry.repo_derivation import derive_repo_from_cwd

logger = structlog.get_logger(__name__)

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


def _extract_cwd_and_branch(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    """Extract ``(cwd, gitBranch)`` from a parsed Claude/Codex event payload.

    The two tools nest the same field in slightly different places:

    * Claude Code's JSONL emits ``{cwd, gitBranch, ...}`` at the top of
      every event payload.
    * Codex CLI's JSONL wraps the inner shape: ``{type, timestamp,
      payload: {type, cwd, ...}}``. The daemon preserves the outer
      envelope, so on this side ``payload.payload.cwd`` is where the
      working directory lives.

    Be tolerant: if one shape yields a ``cwd`` and the other doesn't,
    take whatever's non-empty. Branch information only comes from
    Claude's ``gitBranch`` field — Codex does not surface it in MVP.
    Returns ``(None, None)`` for any payload that doesn't carry a ``cwd``.
    """
    if not isinstance(payload, dict):
        return (None, None)
    # Claude Code shape: cwd + gitBranch at the top level.
    cwd = payload.get("cwd")
    git_branch = payload.get("gitBranch")
    if not cwd:
        # Codex CLI shape: nested ``payload.cwd``.
        nested = payload.get("payload")
        if isinstance(nested, dict):
            cwd = nested.get("cwd")
            if not git_branch:
                git_branch = nested.get("gitBranch")
    cwd_str = cwd if isinstance(cwd, str) and cwd else None
    branch_str = git_branch if isinstance(git_branch, str) and git_branch else None
    return (cwd_str, branch_str)


# Quick-reject check used by ``_sanitize_for_jsonb`` to skip the
# expensive per-char walk on strings that don't contain any code point
# in the UTF-16 surrogate range (\uD800-\uDFFF). NUL fast-path is a
# plain ``"\x00" in s`` test inline.
_HAS_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def _sanitize_for_jsonb(value: Any) -> Any:
    """Recursively strip jsonb-incompatible code points from string values.

    Postgres's ``jsonb`` rejects two categories of input that
    daemon-side payloads occasionally carry:

    1. **U+0000 (NUL)** — Postgres' text storage layer uses NUL to
       terminate the C string, so jsonb can't store it. NEURA-653.
    2. **Lone UTF-16 surrogates** — half of a pair without its mate.
       Postgres ``jsonb`` rejects these as
       ``InvalidTextRepresentationError`` (NEURA-654).

    Both categories appear in real Claude / Codex transcripts: shell
    ``tool_result`` rows pick up NUL from binary stdout, hook stderr
    round-trips broken bytes from a parent process. None of it carries
    semantic meaning in this domain, so stripping the offending code
    points is safe.

    Pre-fix (NEURA-653 / NEURA-654 first iteration) we did this as a
    post-``json.dumps`` regex replace of ``\\u0000`` and lone surrogate
    JSON escape sequences. That regex had collateral damage (NEURA-658):
    when an assistant message contained the literal 6-char text
    ``\\u0000`` (e.g. when discussing this very bug in chat), the
    replace destroyed it and produced ``"\\"`` — an invalid JSON
    escape that 500'd the whole batch.

    Doing the sanitization on the dict BEFORE ``json.dumps`` sidesteps
    the ambiguity: we only see / strip the actual Unicode code points
    we care about, never their JSON-encoded textual representation.
    Idempotent on clean payloads; passthrough for non-string values.
    """
    if isinstance(value, str):
        if "\x00" not in value and not _HAS_SURROGATE_RE.search(value):
            return value
        out_chars: list[str] = []
        i = 0
        n = len(value)
        while i < n:
            ch = value[i]
            cp = ord(ch)
            if cp == 0x00:
                # Drop NUL outright.
                i += 1
                continue
            if 0xD800 <= cp <= 0xDBFF:
                # High surrogate. Keep only if a low surrogate follows
                # (= valid astral character represented via surrogate pair).
                if i + 1 < n and 0xDC00 <= ord(value[i + 1]) <= 0xDFFF:
                    out_chars.append(ch)
                    out_chars.append(value[i + 1])
                    i += 2
                    continue
                # Lone high — drop.
                i += 1
                continue
            if 0xDC00 <= cp <= 0xDFFF:
                # Lone low (any paired-low was already consumed above).
                i += 1
                continue
            out_chars.append(ch)
            i += 1
        return "".join(out_chars)
    if isinstance(value, dict):
        return {k: _sanitize_for_jsonb(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_for_jsonb(item) for item in value]
    return value


def _payload_for_jsonb(payload: dict[str, Any]) -> str:
    """Render ``payload`` for the ``payload jsonb`` column.

    Pre-encode sanitization via :func:`_sanitize_for_jsonb`; see that
    docstring for the failure modes (NEURA-653 NUL, NEURA-654 lone
    surrogates, NEURA-658 collateral damage from the regex-on-encoded-
    string approach).
    """
    return json.dumps(_sanitize_for_jsonb(payload))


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
        repo_name: str | None = None,
        repo_name_is_null: bool = False,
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

        ``repo_name`` and ``repo_name_is_null`` are mutually exclusive
        filters added in NEURA-656 to back the ``/repos`` grouping UI:

        * ``repo_name="neura"`` → only sessions in that repo.
        * ``repo_name_is_null=True`` → only sessions where the cwd-based
          derivation couldn't recover a repo (the "unsorted" bucket).
        """
        clauses = ["user_id = %s"]
        args: list[Any] = [user_id]
        if tool is not None:
            clauses.append("tool = %s")
            args.append(tool)
        if repo_name_is_null:
            clauses.append("repo_name IS NULL")
        elif repo_name is not None:
            clauses.append("repo_name = %s")
            args.append(repo_name)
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

    async def list_repos_for_user(self, *, user_id: str) -> list[dict]:
        """Return a per-repo rollup of the user's sessions (NEURA-656).

        One row per non-null ``repo_name`` with the session count, most
        recent ``last_event_at``, and the distinct set of tools observed
        in that repo. Sorted by recency (``last_event_at DESC``). No
        pagination — repos per user are bounded by how many distinct
        projects an employee touches and aren't expected to exceed
        single-digit hundreds; if that ever changes, a cursor here is a
        follow-up.

        Sessions with ``repo_name IS NULL`` are intentionally excluded
        from this rollup. They surface in the sessions list endpoint
        via the ``repo_key=__none__`` sentinel.
        """
        rows = await self._execute(
            f"SELECT repo_name AS repo_key, "
            "       COUNT(*)::int AS session_count, "
            "       MAX(last_event_at) AS last_event_at, "
            "       ARRAY_AGG(DISTINCT tool) AS tools "
            f"FROM {self.TABLE} "
            "WHERE user_id = %s AND repo_name IS NOT NULL "
            "GROUP BY repo_name "
            "ORDER BY MAX(last_event_at) DESC NULLS LAST",
            (user_id,),
        )
        return [dict(r) for r in rows]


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
    """Batch-insert event log keyed on ``idempotency_key``.

    Phase 2 (NEURA-647) extends this repo with per-event fact derivation:
    after the raw ``telemetry_events`` insert lands, each accepted row
    is projected via :func:`neura.telemetry.derivation.derive` into a
    :class:`FactEvent` and bulk-inserted into ``telemetry_fact_events``
    inside the same asyncpg transaction. ADR-0023 Decision 3 locks the
    failure mode: derivation errors are caught here, logged via
    structlog, and the raw insert still lands — the fact row is
    recomputable on-demand via ``scripts/backfill_fact_events.py``.
    """

    TABLE = "telemetry_events"
    FACT_TABLE = "telemetry_fact_events"

    # Process-wide taxonomy cache. The first call loads
    # ``tool_taxonomy`` from the telemetry DB; subsequent calls reuse
    # the dict. The cache is at the class level rather than instance
    # so all repository instances (per-request / per-test) share it.
    # New rows added via a seed-only migration require a daemon restart
    # to surface — acceptable because seed updates are coordinated
    # deploys, not hot patches.
    _taxonomy_cache: dict[tuple[str, str], TaxonomyEntry] | None = None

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
        """Insert one session's worth of events, returning (accepted, deduped).

        Phase 2 (NEURA-647): after the raw INSERT, each newly-accepted
        row is derived into a :class:`FactEvent` and bulk-inserted into
        ``telemetry_fact_events`` inside the same transaction. The
        ``RETURNING id, idempotency_key`` clause carries the freshly-
        generated event UUID back so the fact row's
        ``source_event_id`` can be populated correctly. Derivation
        failures are caught and logged; the raw insert always lands
        regardless (ADR-0023 Decision 3).
        """
        keys = [ev.idempotency_key for ev in events]

        async with self._transaction() as (_conn, cur):
            # 1. Lock the session row so concurrent uploads for the same
            #    session serialize on seq assignment. Also pull the
            #    session metadata the fact-row de-normalises
            #    (user_id, repo_name, branch, tool/provider) so the
            #    derivation step doesn't need a second round-trip per
            #    batch.
            await cur.execute(
                "SELECT id, user_id, tool, repo_name, branch "
                "FROM telemetry_sessions WHERE id = %s FOR UPDATE",
                (session_id,),
            )
            locked = await cur.fetchone()
            if not locked:
                # Session was deleted between upsert and event-insert.
                # Treat the whole batch as deduped — the caller can decide
                # whether to retry-with-upsert or surface a 404.
                return (0, len(events))
            session_user_id = locked["user_id"]
            session_provider = locked["tool"]
            session_repo = locked.get("repo_name")
            session_branch = locked.get("branch")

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
                "ON CONFLICT (idempotency_key) DO NOTHING "
                "RETURNING id, idempotency_key",
                tuple(args),
            )
            inserted_rows = await cur.fetchall()
            accepted_now = len(inserted_rows)
            race_deduped = len(new_events) - accepted_now

            # ------------------------------------------------------------
            # Phase 2 fact derivation (NEURA-647). Map each accepted row's
            # idempotency_key → freshly generated event_id, then derive
            # + bulk-insert into ``telemetry_fact_events``. The helper
            # swallows derivation exceptions so a malformed payload
            # never rolls back the parent transaction — the raw row
            # still lands and the fact row is recomputable via the
            # backfill script.
            # ------------------------------------------------------------
            if inserted_rows:
                key_to_event_id = {row["idempotency_key"]: row["id"] for row in inserted_rows}
                accepted_events = [ev for ev in new_events if ev.idempotency_key in key_to_event_id]
                await self._derive_and_insert_fact_events(
                    cur,
                    session_id=session_id,
                    user_id=session_user_id,
                    provider=session_provider,
                    repo_name=session_repo,
                    branch=session_branch,
                    accepted_events=accepted_events,
                    key_to_event_id=key_to_event_id,
                )

            # 5. Enrich the parent session with cwd / repo_name / branch
            #    derived from the first event in this batch that carries
            #    a ``cwd`` (NEURA-656). ``COALESCE`` on every column means
            #    we never overwrite an existing non-NULL value, so this
            #    is safe to call on every batch without checking the row
            #    state first. All-NULL inputs no-op.
            self._enrich_session_metadata_from_events(events)
            cwd_value, branch_value = self._first_cwd_and_branch(events)
            if cwd_value is not None:
                repo_name, derived_branch = derive_repo_from_cwd(cwd_value)
                # Prefer Claude-supplied gitBranch over the worktree-name
                # derived from the path: gitBranch is HEAD-truth, the
                # path-derived branch is a worktree-folder convention.
                effective_branch = branch_value or derived_branch
                await cur.execute(
                    "UPDATE telemetry_sessions SET "
                    "  cwd = COALESCE(cwd, %s), "
                    "  repo_name = COALESCE(repo_name, %s), "
                    "  branch = COALESCE(branch, %s) "
                    "WHERE id = %s",
                    (cwd_value, repo_name, effective_branch, session_id),
                )

            return (accepted_now, deduped + race_deduped)

    @staticmethod
    def _first_cwd_and_branch(events: list[EventInput]) -> tuple[str | None, str | None]:
        """Return the first ``(cwd, gitBranch)`` pair found across ``events``.

        Walks the batch in order; the first event whose payload carries
        a non-empty ``cwd`` wins. ``gitBranch`` is sourced independently
        — an event without ``cwd`` can still contribute a branch hint if
        a later event supplies the ``cwd``.
        """
        cwd: str | None = None
        branch: str | None = None
        for ev in events:
            event_cwd, event_branch = _extract_cwd_and_branch(ev.payload)
            if cwd is None and event_cwd:
                cwd = event_cwd
            if branch is None and event_branch:
                branch = event_branch
            if cwd is not None and branch is not None:
                break
        return (cwd, branch)

    @staticmethod
    def _enrich_session_metadata_from_events(events: list[EventInput]) -> None:
        """Placeholder hook for downstream enrichment (no-op today).

        Kept as a separate method so future extractors (base_commit,
        repo_owner from git remote, etc.) can plug in without churning
        the batch-insert critical path. Reserves the seam noted in
        NEURA-656 for adding ``repo_owner`` once the daemon emits it.
        """
        return None

    # ------------------------------------------------------------------
    # Phase 2 (NEURA-647) — fact derivation helpers
    # ------------------------------------------------------------------

    async def _derive_and_insert_fact_events(
        self,
        cur: Any,
        *,
        session_id: str,
        user_id: str,
        provider: str,
        repo_name: str | None,
        branch: str | None,
        accepted_events: list[EventInput],
        key_to_event_id: dict[str, str],
    ) -> None:
        """Project + bulk-insert ``FactEvent`` rows for an accepted batch.

        Called by :meth:`_insert_session_batch` after the raw events
        land. Uses the same cursor (= same transaction) so a fact-row
        insert that violates a CHECK constraint rolls back only the
        fact-side state, not the raw events that already INSERTed
        cleanly.

        Exceptions are caught at two granularities:

        1. **Per-event derivation** errors (one payload is malformed
           but the rest are fine) — log and skip that single fact
           row, keep deriving the rest.
        2. **Bulk INSERT** errors (CHECK constraint, FK violation) —
           log and swallow. ADR-0023 Decision 3: the raw insert wins;
           the backfill script can re-derive on a fix.

        Idempotent: ``ON CONFLICT (source_event_id) DO NOTHING`` means
        a retried-and-then-succeeded raw insert never duplicates a
        fact row even if the backfill script ran in between.
        """
        if not accepted_events:
            return

        # Build the taxonomy lookup once per call. The cache means the
        # first call per process pays one round-trip; every subsequent
        # call hits a dict.
        try:
            taxonomy = await self._get_taxonomy(cur)
        except Exception:
            logger.warning(
                "telemetry.fact.taxonomy_load_failed",
                session_id=session_id,
                exc_info=True,
            )
            return

        facts: list[FactEvent] = []
        for ev in accepted_events:
            event_id = key_to_event_id.get(ev.idempotency_key)
            if event_id is None:
                # Shouldn't happen — accepted_events is the filtered
                # subset of new_events whose keys are in the map. Belt
                # and braces.
                continue
            try:
                fact = derive(
                    event_id=event_id,
                    session_id=session_id,
                    user_id=user_id,
                    repo_name=repo_name,
                    branch=branch,
                    occurred_at=ev.occurred_at,
                    event_type=ev.type,
                    provider=provider,
                    payload=ev.payload,
                    taxonomy=taxonomy,
                )
            except Exception:
                logger.warning(
                    "telemetry.fact.derivation_failed",
                    session_id=session_id,
                    event_id=event_id,
                    event_type=ev.type,
                    exc_info=True,
                )
                continue
            facts.append(fact)

        if not facts:
            return

        try:
            await self._insert_fact_events(cur, facts)
        except Exception:
            logger.warning(
                "telemetry.fact.insert_failed",
                session_id=session_id,
                count=len(facts),
                exc_info=True,
            )

    async def _insert_fact_events(
        self,
        cur: Any,
        facts: list[FactEvent],
    ) -> None:
        """Bulk-INSERT ``FactEvent`` rows.

        Single multi-VALUES statement with ``ON CONFLICT
        (source_event_id, occurred_at) DO NOTHING`` so re-runs (e.g. a
        live insert immediately followed by a stale backfill pass) are
        idempotent. The CHECK constraints in migration ``002_fact_events``
        validate ``event_type``, ``provider``, ``skill_source`` — if
        a fact row violates those, the whole INSERT raises and the
        caller's catch-all logs it.
        """
        # 31 columns per row — listed once in the ``columns`` string
        # below and once in the values builder below; both lists must
        # stay aligned. The dataclass attribute order intentionally
        # mirrors this column order for grep-ability.
        row_placeholder = "(" + ", ".join(["%s"] * 31) + ")"
        placeholders: list[str] = []
        args: list[Any] = []
        for f in facts:
            placeholders.append(row_placeholder)
            args.extend(
                [
                    f.session_id,
                    f.user_id,
                    f.repo_name,
                    f.branch,
                    f.occurred_at,
                    f.event_type,
                    f.provider,
                    f.gen_ai_system,
                    f.gen_ai_operation_name,
                    f.gen_ai_request_model,
                    f.gen_ai_response_model,
                    f.input_tokens,
                    f.output_tokens,
                    f.cache_read_tokens,
                    f.cache_create_tokens,
                    f.tool_call_id,
                    f.tool_name_raw,
                    f.tool_name_canonical,
                    f.tool_call_input_hash,
                    f.skill_name,
                    f.skill_source,
                    f.error_type,
                    f.file_path,
                    f.bash_command_class,
                    f.subagent_type,
                    f.slash_command,
                    f.hook_outcome,
                    f.denied_reason,
                    f.parent_event_id,
                    f.is_sidechain,
                    f.source_event_id,
                ]
            )

        columns = (
            "session_id, user_id, repo_name, branch, occurred_at, "
            "event_type, provider, gen_ai_system, gen_ai_operation_name, "
            "gen_ai_request_model, gen_ai_response_model, input_tokens, "
            "output_tokens, cache_read_tokens, cache_create_tokens, "
            "tool_call_id, tool_name_raw, tool_name_canonical, "
            "tool_call_input_hash, skill_name, skill_source, error_type, "
            "file_path, bash_command_class, subagent_type, slash_command, "
            "hook_outcome, denied_reason, parent_event_id, is_sidechain, "
            "source_event_id"
        )
        await cur.execute(
            f"INSERT INTO {self.FACT_TABLE} ({columns}) "
            f"VALUES {', '.join(placeholders)} "
            "ON CONFLICT (source_event_id, occurred_at) DO NOTHING",
            tuple(args),
        )

    async def _get_taxonomy(
        self,
        cur: Any,
    ) -> dict[tuple[str, str], TaxonomyEntry]:
        """Lazy-load + cache the ``tool_taxonomy`` table.

        Process-wide cache (class-level). First call per process loads
        all rows in one round-trip; every subsequent call returns the
        cached dict. The cache is invalidated only by a process
        restart — coordinate seed-only migrations with deploys, not
        hot patches.
        """
        cached = type(self)._taxonomy_cache
        if cached is not None:
            return cached
        await cur.execute(
            "SELECT provider, tool_name_raw, tool_name_canonical, category FROM tool_taxonomy"
        )
        rows = await cur.fetchall()
        taxonomy: dict[tuple[str, str], TaxonomyEntry] = {}
        for row in rows:
            taxonomy[(row["provider"], row["tool_name_raw"])] = TaxonomyEntry(
                canonical=row["tool_name_canonical"],
                category=row["category"],
            )
        type(self)._taxonomy_cache = taxonomy
        return taxonomy

    @classmethod
    def _reset_taxonomy_cache_for_testing(cls) -> None:
        """Test-only — clear the class-level taxonomy cache."""
        cls._taxonomy_cache = None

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
