"""Reads over ``telemetry_session_digests`` (L2 session digests, telemetry migration 025).

A digest is one page per human session family, keyed by the family root;
:mod:`neura.telemetry.session_digest_derivation` writes it. Two reads live
here: the digest of the family a session belongs to (any member resolves to
its root through the L1 state row) and the titles of digests whose root is in
a list of sessions (session lists label root rows with them). Cross-session
search reads digests inside its own ranking statement
(:mod:`neura.db.repositories.telemetry_session_text_repo`).

Everything returned is redacted. Rows are stored redacted; a row stored under
an older :data:`~neura.telemetry.redaction.REDACTION_VERSION` (the hourly job
re-scrubs those, a few hundred per run) is redacted again on the way out, so
a rule added since never waits for the job to reach a row.

``visibility`` is reserved for per-session controls and is not read here
(team sees everything, D2).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import structlog

from neura.db.repositories.base import BaseRepository
from neura.db.repositories.telemetry_repo import _is_undefined_table
from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.session_digest import redact_tree

logger = structlog.get_logger(__name__)

_JSON_FIELDS = ("decisions", "dead_ends", "gotchas", "artifacts", "follow_ups")
#: Fields re-redacted when a row predates the current redactor. ``artifacts``
#: is structural (PR numbers, SHAs, paths) and is re-redacted as such.
_TEXT_FIELDS = ("title", "goal", "summary_md", "decisions", "dead_ends", "gotchas", "follow_ups")

_DIGEST_COLUMNS = (
    "d.family_root_session_id::text AS family_root_session_id, d.user_id, d.tool, "
    "d.repo_owner, d.repo_name, d.branch, d.title, d.goal, d.outcome, d.decisions, "
    "d.dead_ends, d.gotchas, d.artifacts, d.follow_ups, d.summary_md, d.model, "
    "d.prompt_version, d.redaction_version, d.input_tokens, d.output_tokens, "
    "d.source_watermark, d.source_units, d.source_sessions, d.family_started_at, "
    "d.family_last_activity_at, d.generated_at"
)


def _decoded(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def scrub_row(row: dict[str, Any]) -> dict[str, Any]:
    """``row`` with JSON decoded and, when stored under an older redactor, redacted now."""
    out = dict(row)
    for key in _JSON_FIELDS:
        if key in out:
            out[key] = _decoded(out[key])
    if out.get("redaction_version") != REDACTION_VERSION:
        present = {k: out[k] for k in _TEXT_FIELDS if k in out}
        scrubbed, _ = redact_tree(present)
        out.update(scrubbed)
        if "artifacts" in out:
            out["artifacts"], _ = redact_tree(out["artifacts"], structural=True)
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

        Best effort: a missing table (025 not applied) or a failed lookup
        leaves the rows unlabelled rather than failing the list.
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
        except Exception as exc:
            if not _is_undefined_table(exc):
                logger.warning("telemetry.digest_titles_failed", count=len(ids), exc_info=True)
            return {}
        out: dict[str, dict[str, str]] = {}
        for row in rows:
            clean = scrub_row(row)
            out[str(row["id"])] = {"title": clean["title"], "outcome": clean["outcome"]}
        return out
