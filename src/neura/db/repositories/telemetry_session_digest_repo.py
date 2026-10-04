"""Reads over ``telemetry_session_digests`` (L2 session digests, telemetry migration 025).

A digest is one page per human session family, keyed by the family root;
:mod:`neura.telemetry.session_digest_derivation` writes it. Three reads live
here: the digest of the family a session belongs to (any member resolves to
its root through the L1 state row), the titles of digests whose root is in a
list of sessions (session lists label root rows with them), and why a family
has no digest (:meth:`TelemetrySessionDigestRepository.missing_reason`).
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

from collections.abc import Sequence
from typing import Any

import structlog

from neura.db.repositories.base import BaseRepository
from neura.db.repositories.telemetry_repo import _is_undefined_table
from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.session_digest import decode_digest_json, scrub_stored_digest

logger = structlog.get_logger(__name__)

_DIGEST_COLUMNS = (
    "d.family_root_session_id::text AS family_root_session_id, d.user_id, d.tool, "
    "d.repo_owner, d.repo_name, d.branch, d.title, d.goal, d.outcome, d.decisions, "
    "d.dead_ends, d.gotchas, d.artifacts, d.follow_ups, d.summary_md, d.model, "
    "d.prompt_version, d.redaction_version, d.input_tokens, d.output_tokens, "
    "d.source_watermark, d.source_units, d.source_sessions, d.family_started_at, "
    "d.family_last_activity_at, d.generated_at"
)


def scrub_row(row: dict[str, Any]) -> dict[str, Any]:
    """``row`` with JSON decoded and, when stored under an older redactor, redacted now."""
    if row.get("redaction_version") == REDACTION_VERSION:
        return decode_digest_json(row)
    return scrub_stored_digest(row)[0]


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

    async def missing_reason(self, session_id: str, *, generation_enabled: bool) -> str:
        """Why ``session_id``'s family has no digest: one of the three reasons below.

        * ``not_digestible`` — the family will never get one under the job's
          rules: its root is classed headless or a subagent
          (:data:`~neura.telemetry.session_digest_derivation.EXCLUDED_CLASSES`),
          or its projected text holds no human prompt.
        * ``disabled`` — nothing on this database writes digests: no digest
          exists and the job has never recorded a run, and this process has
          generation switched off. Decided from data first because the API
          and the worker that writes digests are separate processes.
        * ``pending`` — otherwise: the family is waiting to go idle, for the
          projection, or for its turn (or its last try failed and it is
          backing off).
        """
        from neura.telemetry.session_digest_derivation import EXCLUDED_CLASSES, STATE_LAST_RUN

        try:
            rows = await self._execute(
                "WITH r AS (SELECT coalesce((SELECT st.family_root_session_id "
                "FROM telemetry_session_text_state st WHERE st.session_id = %s::uuid), "
                "%s::uuid) AS root) "
                "SELECT EXISTS (SELECT 1 FROM telemetry_session_text_state st "
                "WHERE st.session_id = r.root) AS projected, "
                "(EXISTS (SELECT 1 FROM telemetry_prompt_quality_sessions q "
                "WHERE q.session_id = r.root AND q.session_class = ANY(%s::text[])) "
                "OR EXISTS (SELECT 1 FROM telemetry_fact_productivity_sessions q "
                "WHERE q.session_id = r.root AND q.session_class = ANY(%s::text[]))) AS excluded, "
                "EXISTS (SELECT 1 FROM telemetry_session_text t "
                "WHERE t.family_root_session_id = r.root AND t.speaker = 'human') AS has_human, "
                f"(EXISTS (SELECT 1 FROM {self.TABLE}) OR EXISTS (SELECT 1 FROM "
                "telemetry_productivity_state WHERE key = %s)) AS job_ran FROM r",
                (
                    session_id,
                    session_id,
                    list(EXCLUDED_CLASSES),
                    list(EXCLUDED_CLASSES),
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
        return "pending"
