"""Reads over ``telemetry_session_digests`` (L2 session digests, telemetry migration 025).

A digest is one page per human session family, keyed by the family root;
:mod:`neura.telemetry.session_digest_derivation` writes it. Three reads live
here: the digest of the family a session belongs to (any member resolves to
its root through the L1 state row), the titles of digests whose root is in a
list of sessions (session lists label root rows with them), and why a family
has no digest (:meth:`TelemetrySessionDigestRepository.missing_reason`, by the
job's own rules in :mod:`neura.telemetry.session_digest_rules`). A fourth,
:meth:`TelemetrySessionDigestRepository.export_page`, pages the knowledge-base
export feed — digests and the tombstones of deleted ones, in change order
(telemetry migration 027; :mod:`neura.server.api_telemetry_export`).
Cross-session search reads digests inside its own ranking statement
(:mod:`neura.db.repositories.telemetry_session_text_repo`).

Everything returned is redacted. Rows are stored redacted; a row stored under
an older :data:`~neura.telemetry.redaction.REDACTION_VERSION` (the hourly job
re-scrubs those, a few hundred per run) is redacted again on the way out, so
a rule added since never waits for the job to reach a row.

``visibility`` is reserved for per-session controls and is not read here
(team sees everything, D2).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import structlog

from neura.db.repositories.base import BaseRepository
from neura.db.repositories.telemetry_repo import _is_undefined_table
from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.session_digest import decode_digest_json, scrub_stored_digest
from neura.telemetry.session_digest_derivation import redact_identifier
from neura.telemetry.session_digest_rules import (
    EXCLUDED_CLASSES,
    MAX_ATTEMPTS,
    STATE_LAST_RUN,
    excluded_root_sql,
    has_human_sql,
)
from neura.telemetry.session_text_derivation import MAX_ATTEMPTS as L1_MAX_ATTEMPTS

logger = structlog.get_logger(__name__)

_DIGEST_COLUMNS = (
    "d.family_root_session_id::text AS family_root_session_id, d.user_id, d.tool, "
    "d.repo_owner, d.repo_name, d.branch, d.title, d.goal, d.outcome, d.decisions, "
    "d.dead_ends, d.gotchas, d.artifacts, d.follow_ups, d.summary_md, d.model, "
    "d.prompt_version, d.redaction_version, d.input_tokens, d.output_tokens, "
    "d.source_watermark, d.source_units, d.source_sessions, d.family_started_at, "
    "d.family_last_activity_at, d.generated_at"
)


#: The flags :meth:`TelemetrySessionDigestRepository.missing_reason` decides
#: from, for one session's family. The exclusion and human-prompt predicates
#: are the job's own (:mod:`neura.telemetry.session_digest_rules`).
#:
#: ``gave_up``: the job has failed the family :data:`MAX_ATTEMPTS` times and
#: stopped trying — and, as in its candidate query, the family has had no
#: activity since the last attempt (activity would make it eligible again).
#: ``member_blocked``: a member's L1 projection failed past its own retry cap
#: (``session_text_derivation.MAX_ATTEMPTS``); the job never digests a family
#: with a failed member, and the L1 retry queue has given up on it.
#:
#: Parameters: session id twice, excluded classes twice, digest attempt cap,
#: L1 attempt cap, the job's last-run state key.
_MISSING_REASON_SQL = (
    "WITH r AS (SELECT coalesce((SELECT st.family_root_session_id "
    "FROM telemetry_session_text_state st WHERE st.session_id = %s::uuid), "
    "%s::uuid) AS root) "
    "SELECT EXISTS (SELECT 1 FROM telemetry_session_text_state st "
    "WHERE st.session_id = r.root) AS projected, "
    f"{excluded_root_sql('r.root', '%s')} AS excluded, "
    f"{has_human_sql('r.root')} AS has_human, "
    "EXISTS (SELECT 1 FROM telemetry_session_digest_state ds "
    "WHERE ds.family_root_session_id = r.root AND ds.attempts >= %s "
    "AND NOT coalesce((SELECT greatest(max(s.last_event_at), "
    "(SELECT max(t.occurred_at) FROM telemetry_session_text t "
    "WHERE t.family_root_session_id = r.root)) "
    "FROM telemetry_session_text_state fs JOIN telemetry_sessions s ON s.id = fs.session_id "
    "WHERE fs.family_root_session_id = r.root) > ds.last_attempt_at, false)) AS gave_up, "
    "EXISTS (SELECT 1 FROM telemetry_session_text_state fs "
    "WHERE fs.family_root_session_id = r.root AND fs.last_error IS NOT NULL "
    "AND fs.attempts >= %s) AS member_blocked, "
    "(EXISTS (SELECT 1 FROM telemetry_session_digests) OR EXISTS (SELECT 1 FROM "
    "telemetry_productivity_state WHERE key = %s)) AS job_ran FROM r"
)


#: The export feed's digest columns: the reads' set plus the change stamp (027).
_EXPORT_COLUMNS = f"{_DIGEST_COLUMNS}, d.changed_at"
#: Ceiling on one export page's reads; both are index range scans.
EXPORT_TIMEOUT_MS = 10_000
#: Digest columns stored as the root session captured them (not redacted on
#: write); the export redacts them structurally, as ``artifacts`` already are.
_RAW_IDENTIFIER_COLUMNS = ("repo_owner", "repo_name", "branch")


@dataclass(frozen=True)
class ExportPage:
    """One page of the digest export feed, oldest change first.

    ``items`` are digest rows (``kind='digest'``, JSON decoded and redacted:
    the content by :func:`scrub_row`, the raw ``repo_owner`` / ``repo_name`` /
    ``branch`` structurally, by the digest job's identifier rule) and
    tombstones (``kind='deleted'``: only ``family_root_session_id`` and
    ``changed_at``), merged on ``(changed_at, family_root_session_id)``.
    ``horizon`` is the newest change the page could include.
    """

    items: list[dict[str, Any]]
    has_more: bool
    horizon: datetime


def _export_sql(table: str, stamp: str, key: str, columns: str, *, keyset: bool) -> str:
    """One table's page: ``stamp`` and ``key`` are table-qualified columns.

    Qualified on purpose: the select list exposes ``family_root_session_id``
    as ``::text``, and a bare name in ``ORDER BY`` binds to that output column
    first — sorting text under the database collation, which no index on
    ``(stamp, uuid)`` can supply and which only happens to match uuid order.
    """
    after = f" AND ({stamp}, {key}) > (%s::timestamptz, %s::uuid)"
    return (
        f"SELECT {columns} FROM {table} WHERE {stamp} <= %s"
        f"{after if keyset else ''} ORDER BY {stamp}, {key} LIMIT %s"
    )


def scrub_row(row: dict[str, Any]) -> dict[str, Any]:
    """``row`` with JSON decoded and, when stored under an older redactor, redacted now."""
    if row.get("redaction_version") == REDACTION_VERSION:
        return decode_digest_json(row)
    return scrub_stored_digest(row)[0]


class UnservableDigestError(Exception):
    """A stored digest the export feed cannot serve: it will not decode or re-scrub.

    Raised rather than skipped: skipping would move the collector's cursor
    past the family for good, and serving it as stored could ship text the
    current redactor would remove. The route answers 503 naming the root, so
    an operator can re-digest or delete that family. The arguments are kept
    in ``args`` so the error survives ``pickle`` / ``copy``.
    """

    def __init__(self, root: str, changed_at: datetime, error: str) -> None:
        super().__init__(root, changed_at, error)
        self.root = root
        self.changed_at = changed_at
        self.error = error

    def __str__(self) -> str:
        return f"digest {self.root} (changed {self.changed_at.isoformat()}): {self.error}"


def _scrub_export_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``rows`` with every digest decoded and redacted (CPU-bound regex).

    Content is redacted again when stored under an older redactor; the raw
    identifier columns are redacted structurally on every row.
    """
    out: list[dict[str, Any]] = []
    for row in rows:
        if row["kind"] != "digest":
            out.append(row)
            continue
        try:
            clean = scrub_row(row)
            for key in _RAW_IDENTIFIER_COLUMNS:
                if key in clean:
                    clean[key] = redact_identifier(clean[key])
            out.append(clean)
        # RecursionError: stored JSON nested past the interpreter's limit is
        # this row's fault, so it names the root like any other bad row.
        except (ValueError, TypeError, RecursionError) as exc:
            raise UnservableDigestError(
                str(row["family_root_session_id"]), row["changed_at"], type(exc).__name__
            ) from exc
    return out


class TelemetrySessionDigestRepository(BaseRepository):
    """Reads over ``telemetry_session_digests``."""

    TABLE = "telemetry_session_digests"

    async def get_for_session(self, session_id: str) -> dict[str, Any] | None:
        """The digest of ``session_id``'s family, or ``None``.

        The family root comes from the session's L1 state row; a session the
        projection has not reached yet is looked up as its own root.
        """
        try:
            rows = await self._execute(
                f"SELECT {_DIGEST_COLUMNS} FROM (SELECT coalesce("
                "(SELECT st.family_root_session_id FROM telemetry_session_text_state st "
                "WHERE st.session_id = %s::uuid), %s::uuid) AS root) r "
                f"JOIN {self.TABLE} d ON d.family_root_session_id = r.root",
                (session_id, session_id),
            )
        except Exception as exc:
            if _is_undefined_table(exc):
                return None
            raise
        return scrub_row(rows[0]) if rows else None

    async def titles_for(self, session_ids: Sequence[str]) -> dict[str, dict[str, str]]:
        """``root id -> {title, outcome}`` for the listed sessions that are digest roots.

        Best effort: a missing table (025 not applied), a failed lookup or a
        row that will not re-scrub leaves the rows unlabelled rather than
        failing the list. This method owns that policy; it never raises.
        """
        ids = sorted({str(s) for s in session_ids if s})
        if not ids:
            return {}
        try:
            rows = await self._execute(
                "SELECT family_root_session_id::text AS id, title, outcome, redaction_version "
                f"FROM {self.TABLE} WHERE family_root_session_id = ANY(%s::uuid[])",
                (ids,),
            )
            out: dict[str, dict[str, str]] = {}
            for row in rows:
                clean = scrub_row(row)
                out[str(row["id"])] = {"title": clean["title"], "outcome": clean["outcome"]}
        except Exception as exc:
            if not _is_undefined_table(exc):
                logger.warning("telemetry.digest_titles_failed", count=len(ids), exc_info=True)
            return {}
        return out

    async def export_page(
        self,
        *,
        after: tuple[datetime, str] | None,
        limit: int,
        settle_seconds: int,
        timeout_ms: int = EXPORT_TIMEOUT_MS,
    ) -> ExportPage:
        """Digests and tombstones changed after ``after``, oldest first (migration 027).

        Only changes stamped at least ``settle_seconds`` before the database
        clock are served (the ``horizon``). Stamps are taken mid-transaction,
        so a write can commit after a later-stamped one; the window is a
        margin over how long a write can stay open after its stamp (its
        statement and idle timeouts, ``bound_write_transaction``), so a change
        does not appear behind a cursor this page hands out unless its
        ``COMMIT`` itself stalls past the window. The one write outside those
        timeouts is the substrate purge, whose ``TRUNCATE`` holds ``ACCESS
        EXCLUSIVE`` on the digest table from before its tombstones are stamped
        until it commits, so no later-stamped change can commit ahead of them
        (and this read waits for it). Both reads share one snapshot
        (``REPEATABLE READ``) and one horizon, so the merge never skips a row
        one read saw and the other did not.

        The merge sorts raw rows; only the digests on the returned page are
        decoded and re-scrubbed, in a worker thread — a stale row's re-scrub
        is CPU-bound regex, and after a redaction bump most of a page can be
        stale. Raises on a missing table/column (027 not applied) or the
        statement timeout, which the route maps, and
        :class:`UnservableDigestError` for a digest that will not decode or
        re-scrub.
        """
        keyset = after is not None
        tail: tuple[Any, ...] = (*after, limit + 1) if after is not None else (limit + 1,)
        async with self._transaction() as (conn, cur):
            run = conn.execute  # type: ignore[attr-defined]
            await run("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            await run(f"SET LOCAL statement_timeout = '{int(timeout_ms)}ms'")
            await cur.execute(  # type: ignore[attr-defined]
                "SELECT clock_timestamp() - make_interval(secs => %s) AS horizon",
                (float(settle_seconds),),
            )
            horizon = (await cur.fetchall())[0]["horizon"]  # type: ignore[attr-defined]
            await cur.execute(  # type: ignore[attr-defined]
                _export_sql(
                    f"{self.TABLE} d",
                    "d.changed_at",
                    "d.family_root_session_id",
                    _EXPORT_COLUMNS,
                    keyset=keyset,
                ),
                (horizon, *tail),
            )
            digests = await cur.fetchall()  # type: ignore[attr-defined]
            await cur.execute(  # type: ignore[attr-defined]
                _export_sql(
                    "telemetry_session_digest_tombstones t",
                    "t.deleted_at",
                    "t.family_root_session_id",
                    "t.family_root_session_id::text AS family_root_session_id, "
                    "t.deleted_at AS changed_at",
                    keyset=keyset,
                ),
                (horizon, *tail),
            )
            tombstones = await cur.fetchall()  # type: ignore[attr-defined]
        merged = sorted(
            [{**r, "kind": "digest"} for r in digests]
            + [{**r, "kind": "deleted"} for r in tombstones],
            # uuid order is byte order, which is lower-case hex text order.
            key=lambda r: (r["changed_at"], str(r["family_root_session_id"])),
        )
        items = merged[:limit]
        if any(r["kind"] == "digest" for r in items):
            items = await asyncio.to_thread(_scrub_export_rows, items)
        return ExportPage(items, len(merged) > limit, horizon)

    async def missing_reason(self, session_id: str, *, generation_enabled: bool) -> str:
        """Why ``session_id``'s family has no digest: one of the four reasons below.

        * ``not_digestible`` — the family will never get one under the job's
          rules: its root is classed headless or a subagent
          (:data:`~neura.telemetry.session_digest_rules.EXCLUDED_CLASSES`),
          or its projected text holds no human prompt.
        * ``disabled`` — nothing on this database writes digests: no digest
          exists and the job has never recorded a run, and this process has
          generation switched off. Decided from data first because the API
          and the worker that writes digests are separate processes.
        * ``failed`` — the job has stopped trying: its digest failed
          :data:`~neura.telemetry.session_digest_rules.MAX_ATTEMPTS` times
          with no activity since, or a member's projection failed past the
          L1 retry cap (a family with a failed member is never digested).
          Retrying will not help; new activity in the family, or an operator
          re-running the backfills (``backfill_session_digests.py
          --retry-failed``, ``backfill_session_text.py``), might.
        * ``pending`` — otherwise: the family is waiting to go idle, for the
          projection, or for its turn (or its last try failed and it is
          backing off).
        """
        try:
            rows = await self._execute(
                _MISSING_REASON_SQL,
                (
                    session_id,
                    session_id,
                    list(EXCLUDED_CLASSES),
                    list(EXCLUDED_CLASSES),
                    MAX_ATTEMPTS,
                    L1_MAX_ATTEMPTS,
                    STATE_LAST_RUN,
                ),
            )
        except Exception as exc:
            if not _is_undefined_table(exc):
                logger.warning("telemetry.digest_missing_reason_failed", exc_info=True)
            return "pending" if generation_enabled else "disabled"
        row = rows[0] if rows else {}
        if row.get("excluded") or (row.get("projected") and not row.get("has_human")):
            return "not_digestible"
        if not generation_enabled and not row.get("job_ran"):
            return "disabled"
        if row.get("gave_up") or row.get("member_blocked"):
            return "failed"
        return "pending"
