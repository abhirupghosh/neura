"""Async repositories over the ``agent_orchestrator`` Postgres schema.

Five repos — one per table — covering the Phase 1 surface for project
013 (MCP Ticket Orchestration). The hosted MCP server in PR 2 imports
these directly; nothing else needs to know about the SQL shape.

SQL safety
----------
Every query uses asyncpg positional parameters (``$1``, ``$2``, …).
String concatenation / f-strings into the SQL body is **never** used
for values — only for static column-list reuse via the module-private
``_*_COLS`` constants below.

Conventions
-----------
* UUIDs are strings on the wire — we cast at the SQL boundary using
  ``$N::uuid`` so callers don't have to know about :class:`uuid.UUID`.
* ``list_*`` methods return plain lists ordered by the most relevant
  index direction (``created_at DESC`` by default).
* Repos are stateless. Building one is cheap — instantiate per request
  or hoist to a module-global, whichever the caller prefers.

Atomic claim semantics (ADR-0017)
---------------------------------
:meth:`TicketClaimRepository.claim` runs a single
``INSERT INTO ... ON CONFLICT DO NOTHING RETURNING claim_token``
statement. The atomic guarantee comes from the migration's unique
partial index ``uq_ticket_claim_active``. When the insert returns no
rows the repo fetches the active claim's metadata and raises
:class:`ClaimConflictError`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import asyncpg

from neura.agent_orchestrator.errors import (
    ClaimConflictError,
    ClaimReleasedError,
    QuestionAlreadyAnsweredError,
)
from neura.agent_orchestrator.models import (
    LearningKind,
    LearningSeverity,
    RankedBy,
    ReleasedReason,
    TicketClaim,
    TicketLearning,
    TicketProgress,
    TicketQuestion,
    TicketRepoLink,
)
from neura.agent_orchestrator.ticket_id import resolve_ticket_id

SCHEMA = "agent_orchestrator"


# ---------------------------------------------------------------------------
# Static column lists (centralised so SELECT lists match RETURNING)
# ---------------------------------------------------------------------------


_TICKET_CLAIM_COLS = (
    "id, tenant_id, ticket_id, claim_token, claimed_by_user_id, "
    "claimed_at, last_heartbeat_at, released_at, released_reason, "
    "claim_ttl_seconds, metadata"
)
_TICKET_REPOS_COLS = "id, ticket_id, repo_full_name, added_at, added_by_user_id"
_TICKET_PROGRESS_COLS = (
    "id, claim_token, ticket_id, agent_user_id, summary, details, "
    "evidence_refs, created_at, slack_thread_ts, slack_channel, "
    "linear_comment_id, mirrored_to_linear, mirrored_to_slack"
)
_TICKET_QUESTION_COLS = (
    "id, question_id, claim_token, ticket_id, asker_user_id, prompt, "
    "options, slack_message_ts, answered_at, answer, answered_by_user_id, "
    "released_at, released_reason, created_at"
)
_TICKET_LEARNING_COLS = (
    "id, ticket_id, agent_user_id, kind, severity, title, body, tags, created_at"
)


# ---------------------------------------------------------------------------
# Row → model conversion helpers
# ---------------------------------------------------------------------------


def _stringify_uuid(d: dict[str, Any], *keys: str) -> None:
    """Coerce UUID columns to str in-place. asyncpg returns them as ``UUID``."""
    for k in keys:
        v = d.get(k)
        if v is not None:
            d[k] = str(v)


def _row_to_claim(row: asyncpg.Record) -> TicketClaim:
    d = dict(row)
    _stringify_uuid(d, "id", "tenant_id", "claim_token", "claimed_by_user_id")
    return TicketClaim.model_validate(d)


def _row_to_repo_link(row: asyncpg.Record) -> TicketRepoLink:
    d = dict(row)
    _stringify_uuid(d, "id", "added_by_user_id")
    return TicketRepoLink.model_validate(d)


def _row_to_progress(row: asyncpg.Record) -> TicketProgress:
    d = dict(row)
    _stringify_uuid(d, "id", "claim_token", "agent_user_id")
    return TicketProgress.model_validate(d)


def _row_to_question(row: asyncpg.Record) -> TicketQuestion:
    d = dict(row)
    _stringify_uuid(
        d,
        "id",
        "question_id",
        "claim_token",
        "asker_user_id",
        "answered_by_user_id",
    )
    return TicketQuestion.model_validate(d)


def _row_to_learning(row: asyncpg.Record) -> TicketLearning:
    d = dict(row)
    _stringify_uuid(d, "id", "agent_user_id")
    d.pop("tsv", None)  # never surfaced — internal index column
    return TicketLearning.model_validate(d)


# ---------------------------------------------------------------------------
# ticket_claim
# ---------------------------------------------------------------------------


class TicketClaimRepository:
    """CRUD + atomic claim path for ``agent_orchestrator.ticket_claim``.

    Atomic claim is delegated to the unique partial index — see
    :meth:`claim`. Heartbeat / release / reaper queries are all single
    indexed UPDATEs, no application coordination required.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def claim(
        self,
        ticket_id: str | None = None,
        claimed_by_user_id: str | None = None,
        *,
        ttl_seconds: int = 1800,
        tenant_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        linear_issue_id: str | None = None,
    ) -> TicketClaim:
        """Atomically claim ``ticket_id`` (legacy alias: ``linear_issue_id``).

        Returns the new :class:`TicketClaim` on success. Raises
        :class:`ClaimConflictError` carrying the active claim's metadata
        when another agent already holds the ticket.

        The insert uses ``ON CONFLICT DO NOTHING`` against the unique
        partial index ``uq_ticket_claim_active``; the index only spans
        rows with ``released_at IS NULL`` so a released claim never
        blocks a new one.
        """
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        if not claimed_by_user_id:
            raise ValueError("claimed_by_user_id is required")
        insert_sql = f"""
            INSERT INTO {SCHEMA}.ticket_claim (
                tenant_id, ticket_id, claimed_by_user_id,
                claim_ttl_seconds, metadata
            )
            VALUES ($1::uuid, $2, $3::uuid, $4, $5::jsonb)
            ON CONFLICT (ticket_id) WHERE released_at IS NULL DO NOTHING
            RETURNING {_TICKET_CLAIM_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                insert_sql,
                tenant_id,
                ticket_id,
                claimed_by_user_id,
                ttl_seconds,
                metadata or {},
            )
            if row is not None:
                return _row_to_claim(row)

            # Conflict path — fetch the active row to surface useful
            # metadata in the exception. There's a tiny window where the
            # active claim could be released between our INSERT and this
            # SELECT; in that case we treat it as a real conflict still
            # (caller retries) rather than silently re-trying here.
            existing = await conn.fetchrow(
                f"SELECT {_TICKET_CLAIM_COLS} "
                f"FROM {SCHEMA}.ticket_claim "
                f"WHERE ticket_id = $1 AND released_at IS NULL "
                f"LIMIT 1",
                ticket_id,
            )
            if existing is None:
                # Extremely unlikely race: the holder released between
                # our INSERT and SELECT. Bubble up so the caller can
                # retry rather than silently looping inside the repo.
                raise ClaimConflictError(
                    ticket_id=ticket_id,
                    claim_token="",
                    claimed_by_user_id="",
                    claimed_at=datetime.min,
                    last_heartbeat_at=datetime.min,
                )
            raise ClaimConflictError(
                ticket_id=ticket_id,
                claim_token=str(existing["claim_token"]),
                claimed_by_user_id=str(existing["claimed_by_user_id"]),
                claimed_at=existing["claimed_at"],
                last_heartbeat_at=existing["last_heartbeat_at"],
            )

    async def heartbeat(self, claim_token: str) -> TicketClaim:
        """Touch ``last_heartbeat_at = now()`` on the active claim.

        Raises :class:`ClaimReleasedError` if the claim row is already
        released — the caller should treat this as a hard signal to
        stop work and re-claim.
        """
        sql = f"""
            UPDATE {SCHEMA}.ticket_claim
               SET last_heartbeat_at = now()
             WHERE claim_token = $1::uuid AND released_at IS NULL
         RETURNING {_TICKET_CLAIM_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, claim_token)
        if row is None:
            raise ClaimReleasedError(claim_token)
        return _row_to_claim(row)

    async def release(
        self,
        claim_token: str,
        reason: ReleasedReason,
    ) -> TicketClaim | None:
        """Soft-release a claim. Returns the updated row or ``None``.

        Idempotent: re-releasing a row that's already released is a
        no-op and returns ``None`` (no row matches the
        ``released_at IS NULL`` filter).
        """
        sql = f"""
            UPDATE {SCHEMA}.ticket_claim
               SET released_at = now(),
                   released_reason = $2
             WHERE claim_token = $1::uuid AND released_at IS NULL
         RETURNING {_TICKET_CLAIM_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, claim_token, reason)
        return _row_to_claim(row) if row is not None else None

    async def get_active_for_issue(
        self,
        ticket_id: str | None = None,
        *,
        linear_issue_id: str | None = None,
    ) -> TicketClaim | None:
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        sql = f"""
            SELECT {_TICKET_CLAIM_COLS}
              FROM {SCHEMA}.ticket_claim
             WHERE ticket_id = $1 AND released_at IS NULL
             LIMIT 1
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, ticket_id)
        return _row_to_claim(row) if row is not None else None

    async def list_active_for_issues(
        self,
        ticket_ids: list[str] | None = None,
        *,
        linear_issue_ids: list[str] | None = None,
    ) -> dict[str, TicketClaim]:
        """Batch-fetch the active claim (if any) for each ticket id.

        Returns a mapping ``ticket_id -> TicketClaim`` so the kanban
        overlay builder can hydrate many issues in one round-trip. Issue
        ids with no active claim are simply absent from the dict —
        callers should treat absence as ``status="open"``.
        """
        ticket_ids = list(ticket_ids if ticket_ids is not None else linear_issue_ids or [])
        if not ticket_ids:
            return {}
        sql = f"""
            SELECT {_TICKET_CLAIM_COLS}
              FROM {SCHEMA}.ticket_claim
             WHERE ticket_id = ANY($1::text[])
               AND released_at IS NULL
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, ticket_ids)
        return {row["ticket_id"]: _row_to_claim(row) for row in rows}

    async def list_all_for_issue(
        self,
        ticket_id: str | None = None,
        *,
        limit: int = 50,
        linear_issue_id: str | None = None,
    ) -> list[TicketClaim]:
        """Return every claim row for ``ticket_id``, newest first.

        Unlike :meth:`list_active_for_issues`, this includes released
        claims (``released_at IS NOT NULL``). Powers the per-ticket
        "Claim history" drawer tab — the user can see who held the
        ticket, when they released, and why
        (``manual_release`` / ``heartbeat_timeout`` /
        ``workflow_terminal`` / ``client_disconnect``).

        ``claim_ticket`` inserts a fresh row each call because the unique
        partial index ``uq_ticket_claim_active`` only spans rows with
        ``released_at IS NULL``. The history therefore *is* the table
        — no separate audit log needed.

        Sorted by ``claimed_at DESC`` so the most recent claim heads the
        list. ``limit`` defaults to 50; raise the cap if a ticket gets
        re-claimed an order of magnitude more often (no real-world
        ticket today comes close).
        """
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        sql = f"""
            SELECT {_TICKET_CLAIM_COLS}
              FROM {SCHEMA}.ticket_claim
             WHERE ticket_id = $1
             ORDER BY claimed_at DESC
             LIMIT $2
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, ticket_id, limit)
        return [_row_to_claim(row) for row in rows]

    async def reap_stale(self, now: datetime | None = None) -> list[str]:
        """Release every claim whose heartbeat is past its TTL.

        Returns the list of ``claim_token`` strings that were reaped.
        Released rows get ``released_reason = 'heartbeat_timeout'``.
        Pass ``now`` for deterministic tests; defaults to DB-side
        ``now()`` when unset.
        """
        if now is None:
            sql = f"""
                UPDATE {SCHEMA}.ticket_claim
                   SET released_at = now(),
                       released_reason = 'heartbeat_timeout'
                 WHERE released_at IS NULL
                   AND last_heartbeat_at <
                       now() - (claim_ttl_seconds * interval '1 second')
             RETURNING claim_token
            """
            params: tuple[Any, ...] = ()
        else:
            sql = f"""
                UPDATE {SCHEMA}.ticket_claim
                   SET released_at = $1,
                       released_reason = 'heartbeat_timeout'
                 WHERE released_at IS NULL
                   AND last_heartbeat_at <
                       $1::timestamptz - (claim_ttl_seconds * interval '1 second')
             RETURNING claim_token
            """
            params = (now,)
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
        return [str(r["claim_token"]) for r in rows]


# ---------------------------------------------------------------------------
# ticket_repos
# ---------------------------------------------------------------------------


class TicketRepoRepository:
    """CRUD for the ``(ticket_id, repo_full_name)`` link table."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def add_repo(
        self,
        ticket_id: str | None = None,
        repo_full_name: str | None = None,
        *,
        added_by_user_id: str | None = None,
        linear_issue_id: str | None = None,
    ) -> TicketRepoLink:
        """Add a repo link. Idempotent on ``(ticket_id, repo_full_name)``.

        ``ON CONFLICT DO UPDATE`` with a no-op SET so the row's existing
        ``added_at`` / ``added_by_user_id`` are preserved on re-link
        but the RETURNING clause still produces a row.
        """
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        if not repo_full_name:
            raise ValueError("repo_full_name is required")
        sql = f"""
            INSERT INTO {SCHEMA}.ticket_repos (
                ticket_id, repo_full_name, added_by_user_id
            )
            VALUES ($1, $2, $3::uuid)
            ON CONFLICT (ticket_id, repo_full_name)
            DO UPDATE SET repo_full_name = EXCLUDED.repo_full_name
            RETURNING {_TICKET_REPOS_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                ticket_id,
                repo_full_name,
                added_by_user_id,
            )
        assert row is not None  # noqa: S101 — RETURNING guarantees one row
        return _row_to_repo_link(row)

    async def list_repos(
        self,
        ticket_id: str | None = None,
        *,
        linear_issue_id: str | None = None,
    ) -> list[TicketRepoLink]:
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        sql = f"""
            SELECT {_TICKET_REPOS_COLS}
              FROM {SCHEMA}.ticket_repos
             WHERE ticket_id = $1
             ORDER BY added_at ASC
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, ticket_id)
        return [_row_to_repo_link(r) for r in rows]

    async def list_for_issues(
        self,
        ticket_ids: list[str] | None = None,
        *,
        linear_issue_ids: list[str] | None = None,
    ) -> dict[str, list[str]]:
        """Return ``{ticket_id: [repo_full_name, ...]}`` for a batch.

        Issue ids absent from the mapping have no linked repos. Order
        within each list matches insertion order (``added_at ASC``) so
        the UI can render them deterministically.
        """
        ticket_ids = list(ticket_ids if ticket_ids is not None else linear_issue_ids or [])
        if not ticket_ids:
            return {}
        sql = f"""
            SELECT {_TICKET_REPOS_COLS}
              FROM {SCHEMA}.ticket_repos
             WHERE ticket_id = ANY($1::text[])
             ORDER BY added_at ASC
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, ticket_ids)
        out: dict[str, list[str]] = {}
        for r in rows:
            out.setdefault(r["ticket_id"], []).append(r["repo_full_name"])
        return out

    async def remove_repo(
        self,
        ticket_id: str | None = None,
        repo_full_name: str | None = None,
        *,
        linear_issue_id: str | None = None,
    ) -> bool:
        """Return ``True`` iff a row was removed."""
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        if not repo_full_name:
            raise ValueError("repo_full_name is required")
        sql = f"""
            DELETE FROM {SCHEMA}.ticket_repos
             WHERE ticket_id = $1 AND repo_full_name = $2
        """
        async with self._pool.acquire() as conn:
            result = await conn.execute(sql, ticket_id, repo_full_name)
        return result.endswith(" 1")


# ---------------------------------------------------------------------------
# ticket_progress
# ---------------------------------------------------------------------------


class TicketProgressRepository:
    """Append-only progress feed for one Linear ticket."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def append(
        self,
        *,
        ticket_id: str | None = None,
        agent_user_id: str,
        summary: str,
        claim_token: str | None = None,
        details: str | None = None,
        evidence_refs: list[dict[str, Any]] | None = None,
        slack_thread_ts: str | None = None,
        slack_channel: str | None = None,
        linear_comment_id: str | None = None,
        mirrored_to_linear: bool = False,
        mirrored_to_slack: bool = False,
        linear_issue_id: str | None = None,
    ) -> TicketProgress:
        """Persist one progress update. ``claim_token`` may be ``None``.

        Migration 038 added optional ``slack_*`` / ``linear_comment_id`` /
        ``mirrored_to_*`` mirror-state kwargs so callers that already know
        where the row was mirrored (e.g. inline single-shot fan-out) can
        persist it on the first insert. The default fan-out path leaves
        these blank and updates them later via
        :meth:`update_mirror_state`.
        """
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        sql = f"""
            INSERT INTO {SCHEMA}.ticket_progress (
                claim_token, ticket_id, agent_user_id,
                summary, details, evidence_refs,
                slack_thread_ts, slack_channel, linear_comment_id,
                mirrored_to_linear, mirrored_to_slack
            )
            VALUES (
                $1::uuid, $2, $3::uuid, $4, $5, $6::jsonb,
                $7, $8, $9, $10, $11
            )
            RETURNING {_TICKET_PROGRESS_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                claim_token,
                ticket_id,
                agent_user_id,
                summary,
                details,
                evidence_refs or [],
                slack_thread_ts,
                slack_channel,
                linear_comment_id,
                mirrored_to_linear,
                mirrored_to_slack,
            )
        assert row is not None  # noqa: S101
        return _row_to_progress(row)

    async def update_mirror_state(
        self,
        progress_id: str,
        *,
        slack_thread_ts: str | None = None,
        slack_channel: str | None = None,
        linear_comment_id: str | None = None,
        mirrored_to_linear: bool | None = None,
        mirrored_to_slack: bool | None = None,
    ) -> TicketProgress | None:
        """Patch mirror-state columns on an existing progress row.

        Any ``None`` argument is treated as "leave unchanged" — the SQL
        uses ``COALESCE($n, current_column)`` so callers can flip a
        single column without clobbering the others. Returns the
        updated row, or ``None`` if no row matched the ``progress_id``.
        """
        sql = f"""
            UPDATE {SCHEMA}.ticket_progress
               SET slack_thread_ts    = COALESCE($2, slack_thread_ts),
                   slack_channel      = COALESCE($3, slack_channel),
                   linear_comment_id  = COALESCE($4, linear_comment_id),
                   mirrored_to_linear = COALESCE($5, mirrored_to_linear),
                   mirrored_to_slack  = COALESCE($6, mirrored_to_slack)
             WHERE id = $1::uuid
         RETURNING {_TICKET_PROGRESS_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                progress_id,
                slack_thread_ts,
                slack_channel,
                linear_comment_id,
                mirrored_to_linear,
                mirrored_to_slack,
            )
        return _row_to_progress(row) if row is not None else None

    async def find_recent_slack_thread(
        self,
        *,
        ticket_id: str | None = None,
        claim_token: str | None = None,
        within_seconds: int = 60,
        linear_issue_id: str | None = None,
    ) -> TicketProgress | None:
        """Return the most recent progress row carrying a Slack thread ts.

        Used by the Slack notifier to decide whether to thread a new DM
        under an existing parent (coalescing) or start a fresh DM.
        Matches by ``(ticket_id, claim_token)`` — when
        ``claim_token`` is ``None`` we still look up rows whose
        ``claim_token IS NULL`` so free-floating progress lines coalesce
        with each other too.
        """
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        if claim_token is None:
            sql = f"""
                SELECT {_TICKET_PROGRESS_COLS}
                  FROM {SCHEMA}.ticket_progress
                 WHERE ticket_id = $1
                   AND claim_token IS NULL
                   AND slack_thread_ts IS NOT NULL
                   AND created_at > now() - ($2 * interval '1 second')
                 ORDER BY created_at DESC
                 LIMIT 1
            """
            params: tuple[Any, ...] = (ticket_id, within_seconds)
        else:
            sql = f"""
                SELECT {_TICKET_PROGRESS_COLS}
                  FROM {SCHEMA}.ticket_progress
                 WHERE ticket_id = $1
                   AND claim_token = $2::uuid
                   AND slack_thread_ts IS NOT NULL
                   AND created_at > now() - ($3 * interval '1 second')
                 ORDER BY created_at DESC
                 LIMIT 1
            """
            params = (ticket_id, claim_token, within_seconds)
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, *params)
        return _row_to_progress(row) if row is not None else None

    async def list_for_issue(
        self,
        ticket_id: str | None = None,
        *,
        limit: int = 50,
        linear_issue_id: str | None = None,
    ) -> list[TicketProgress]:
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        sql = f"""
            SELECT {_TICKET_PROGRESS_COLS}
              FROM {SCHEMA}.ticket_progress
             WHERE ticket_id = $1
             ORDER BY created_at DESC
             LIMIT $2
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, ticket_id, limit)
        return [_row_to_progress(r) for r in rows]

    async def latest_for_issues(
        self,
        ticket_ids: list[str] | None = None,
        *,
        linear_issue_ids: list[str] | None = None,
    ) -> dict[str, TicketProgress]:
        """Batch-fetch the latest progress row per ticket id.

        Uses ``DISTINCT ON`` so we only round-trip once. Issue ids with
        no progress rows are absent from the result; callers should
        treat absence as "no progress yet".
        """
        ticket_ids = list(ticket_ids if ticket_ids is not None else linear_issue_ids or [])
        if not ticket_ids:
            return {}
        sql = f"""
            SELECT DISTINCT ON (ticket_id) {_TICKET_PROGRESS_COLS}
              FROM {SCHEMA}.ticket_progress
             WHERE ticket_id = ANY($1::text[])
             ORDER BY ticket_id, created_at DESC
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, ticket_ids)
        return {row["ticket_id"]: _row_to_progress(row) for row in rows}

    async def latest_for_issue(
        self,
        ticket_id: str | None = None,
        *,
        linear_issue_id: str | None = None,
    ) -> TicketProgress | None:
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        sql = f"""
            SELECT {_TICKET_PROGRESS_COLS}
              FROM {SCHEMA}.ticket_progress
             WHERE ticket_id = $1
             ORDER BY created_at DESC
             LIMIT 1
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, ticket_id)
        return _row_to_progress(row) if row is not None else None


# ---------------------------------------------------------------------------
# ticket_question
# ---------------------------------------------------------------------------


class TicketQuestionRepository:
    """CRUD for ``ticket_question`` rows.

    PR 4 calls :meth:`set_slack_message_ts` when the Block Kit modal is
    posted, and :meth:`answer` when the Slack interactivity webhook
    fires. Re-answering an answered row raises
    :class:`QuestionAlreadyAnsweredError`.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def create(
        self,
        *,
        question_id: str,
        ticket_id: str | None = None,
        asker_user_id: str,
        prompt: str,
        claim_token: str | None = None,
        options: dict[str, Any] | list[Any] | None = None,
        linear_issue_id: str | None = None,
    ) -> TicketQuestion:
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        sql = f"""
            INSERT INTO {SCHEMA}.ticket_question (
                question_id, claim_token, ticket_id,
                asker_user_id, prompt, options
            )
            VALUES ($1::uuid, $2::uuid, $3, $4::uuid, $5, $6::jsonb)
            RETURNING {_TICKET_QUESTION_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                question_id,
                claim_token,
                ticket_id,
                asker_user_id,
                prompt,
                options,
            )
        assert row is not None  # noqa: S101
        return _row_to_question(row)

    async def set_slack_message_ts(
        self, question_id: str, slack_message_ts: str
    ) -> TicketQuestion | None:
        sql = f"""
            UPDATE {SCHEMA}.ticket_question
               SET slack_message_ts = $2
             WHERE question_id = $1::uuid
         RETURNING {_TICKET_QUESTION_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, question_id, slack_message_ts)
        return _row_to_question(row) if row is not None else None

    async def answer(
        self,
        question_id: str,
        *,
        answer: str,
        answered_by_user_id: str | None,
    ) -> TicketQuestion:
        """Record an answer. Raises if the row is already answered."""
        sql = f"""
            UPDATE {SCHEMA}.ticket_question
               SET answer = $2,
                   answered_by_user_id = $3::uuid,
                   answered_at = now()
             WHERE question_id = $1::uuid AND answered_at IS NULL
         RETURNING {_TICKET_QUESTION_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, question_id, answer, answered_by_user_id)
        if row is None:
            raise QuestionAlreadyAnsweredError(question_id)
        return _row_to_question(row)

    async def release(
        self,
        question_id: str,
        reason: str,
    ) -> TicketQuestion | None:
        """Mark a question as released (cancelled / abandoned). Idempotent."""
        sql = f"""
            UPDATE {SCHEMA}.ticket_question
               SET released_at = now(),
                   released_reason = $2
             WHERE question_id = $1::uuid AND released_at IS NULL
         RETURNING {_TICKET_QUESTION_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, question_id, reason)
        return _row_to_question(row) if row is not None else None

    async def get(self, question_id: str) -> TicketQuestion | None:
        sql = f"""
            SELECT {_TICKET_QUESTION_COLS}
              FROM {SCHEMA}.ticket_question
             WHERE question_id = $1::uuid
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, question_id)
        return _row_to_question(row) if row is not None else None

    async def count_open_for_issues(
        self,
        ticket_ids: list[str] | None = None,
        *,
        linear_issue_ids: list[str] | None = None,
    ) -> dict[str, int]:
        """Return ``{ticket_id: open_question_count}`` for a batch.

        Open == ``answered_at IS NULL AND released_at IS NULL``. Issue
        ids with no open questions are absent from the mapping; callers
        should treat absence as zero.
        """
        ticket_ids = list(ticket_ids if ticket_ids is not None else linear_issue_ids or [])
        if not ticket_ids:
            return {}
        sql = f"""
            SELECT ticket_id, COUNT(*) AS open_count
              FROM {SCHEMA}.ticket_question
             WHERE ticket_id = ANY($1::text[])
               AND answered_at IS NULL
               AND released_at IS NULL
             GROUP BY ticket_id
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, ticket_ids)
        return {row["ticket_id"]: int(row["open_count"]) for row in rows}

    async def list_open_for_issue(
        self,
        ticket_id: str | None = None,
        *,
        linear_issue_id: str | None = None,
    ) -> list[TicketQuestion]:
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        sql = f"""
            SELECT {_TICKET_QUESTION_COLS}
              FROM {SCHEMA}.ticket_question
             WHERE ticket_id = $1
               AND answered_at IS NULL
               AND released_at IS NULL
             ORDER BY created_at ASC
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, ticket_id)
        return [_row_to_question(r) for r in rows]


# ---------------------------------------------------------------------------
# ticket_learning
# ---------------------------------------------------------------------------


class TicketLearningRepository:
    """CRUD + search for ``ticket_learning``.

    :meth:`search` mirrors ``agent_workbench.agent_learning.search``:
    when a ``query`` term is set the result ranks by ``ts_rank_cd``;
    otherwise it falls back to ``created_at DESC``.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def record(
        self,
        *,
        ticket_id: str | None = None,
        agent_user_id: str,
        kind: LearningKind,
        body: str,
        title: str | None = None,
        severity: LearningSeverity = "info",
        tags: list[str] | None = None,
        linear_issue_id: str | None = None,
    ) -> TicketLearning:
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        sql = f"""
            INSERT INTO {SCHEMA}.ticket_learning (
                ticket_id, agent_user_id, kind, severity,
                title, body, tags
            )
            VALUES ($1, $2::uuid, $3, $4, $5, $6, $7::text[])
            RETURNING {_TICKET_LEARNING_COLS}
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                ticket_id,
                agent_user_id,
                kind,
                severity,
                title,
                body,
                list(tags or []),
            )
        assert row is not None  # noqa: S101
        return _row_to_learning(row)

    async def count_recent_for_issues(
        self,
        ticket_ids: list[str] | None = None,
        *,
        within_days: int = 7,
        linear_issue_ids: list[str] | None = None,
    ) -> dict[str, int]:
        """Return ``{ticket_id: count}`` of learnings recorded in
        the last ``within_days`` days. Used by the kanban overlay to
        surface a "fresh memory" badge per card without round-tripping
        per issue.
        """
        ticket_ids = list(ticket_ids if ticket_ids is not None else linear_issue_ids or [])
        if not ticket_ids:
            return {}
        sql = f"""
            SELECT ticket_id, COUNT(*) AS recent_count
              FROM {SCHEMA}.ticket_learning
             WHERE ticket_id = ANY($1::text[])
               AND created_at > now() - ($2 * interval '1 day')
             GROUP BY ticket_id
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, ticket_ids, within_days)
        return {row["ticket_id"]: int(row["recent_count"]) for row in rows}

    async def list_recent_for_issue(
        self,
        ticket_id: str | None = None,
        *,
        limit: int = 10,
        linear_issue_id: str | None = None,
    ) -> list[TicketLearning]:
        """Recent learnings for one issue, ordered ``created_at DESC``.

        The kanban detail drawer surfaces this list; ranking by recency
        rather than ``ts_rank`` keeps the timeline view chronological.
        """
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id)
        sql = f"""
            SELECT {_TICKET_LEARNING_COLS}
              FROM {SCHEMA}.ticket_learning
             WHERE ticket_id = $1
             ORDER BY created_at DESC
             LIMIT $2
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, ticket_id, limit)
        return [_row_to_learning(r) for r in rows]

    async def search(
        self,
        *,
        query: str | None = None,
        ticket_id: str | None = None,
        tags_any: list[str] | None = None,
        tags_all: list[str] | None = None,
        kind: LearningKind | None = None,
        limit: int = 25,
        offset: int = 0,
        linear_issue_id: str | None = None,
    ) -> tuple[list[TicketLearning], RankedBy]:
        """Full-text or recency search over ticket learnings.

        Returns ``(rows, ranked_by)`` so callers can render the right
        affordance ("by relevance" vs "most recent first"). Filters
        compose freely; tag filters use ``&&`` (any) and ``@>`` (all).
        """
        clauses: list[str] = []
        params: list[Any] = []
        ticket_id = resolve_ticket_id(ticket_id, linear_issue_id, required=False)

        use_fts = bool(query and query.strip())
        rank_param_idx: int | None = None
        if use_fts:
            params.append(query)
            rank_param_idx = len(params)
            clauses.append(f"tsv @@ websearch_to_tsquery('english', ${rank_param_idx})")

        if ticket_id is not None:
            params.append(ticket_id)
            clauses.append(f"ticket_id = ${len(params)}")
        if kind is not None:
            params.append(kind)
            clauses.append(f"kind = ${len(params)}")
        if tags_any:
            params.append(list(tags_any))
            clauses.append(f"tags && ${len(params)}::text[]")
        if tags_all:
            params.append(list(tags_all))
            clauses.append(f"tags @> ${len(params)}::text[]")

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

        if use_fts:
            order_sql = (
                f"ORDER BY ts_rank_cd(tsv, "
                f"websearch_to_tsquery('english', ${rank_param_idx})) DESC, "
                "created_at DESC"
            )
            ranked_by: RankedBy = "ts_rank"
        else:
            order_sql = "ORDER BY created_at DESC"
            ranked_by = "recency"

        params.append(limit)
        params.append(offset)
        sql = f"""
            SELECT {_TICKET_LEARNING_COLS}
              FROM {SCHEMA}.ticket_learning
             {where_sql}
             {order_sql}
             LIMIT ${len(params) - 1} OFFSET ${len(params)}
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
        return [_row_to_learning(r) for r in rows], ranked_by


__all__ = [
    "TicketClaimRepository",
    "TicketLearningRepository",
    "TicketProgressRepository",
    "TicketQuestionRepository",
    "TicketRepoRepository",
]
