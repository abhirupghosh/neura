"""Which session families the digest job will never digest or has given up on.

The hourly job (:mod:`neura.telemetry.session_digest_derivation`) and the
readers that explain a missing digest
(:meth:`~neura.db.repositories.telemetry_session_digest_repo.TelemetrySessionDigestRepository.missing_reason`)
must agree on these rules, so both take them from here. This module stays
small on purpose: a database read layer imports it, and it must not pull in
the job's model client, its HTTP stack or its prompt.

It is deliberately *not* :mod:`neura.telemetry.session_digest`:
:func:`~neura.telemetry.session_digest.prompt_fingerprint` hashes that whole
module, so a constant added there would force a ``PROMPT_VERSION`` bump and
re-digest every family.

The SQL fragments take the root column and the placeholder of the excluded
classes array, so the asyncpg job (``$4``) and the psycopg reader (``%s``)
render the same predicate.
"""

from __future__ import annotations

from neura.telemetry.productivity import HEADLESS_CLASSES, SUBAGENT_CLASSES

#: ``telemetry_productivity_state`` key of the job's last run (its stats).
STATE_LAST_RUN = "session_digest.last_run"
#: Root session classes never digested (headless runs and subagent transcripts).
EXCLUDED_CLASSES: tuple[str, ...] = tuple(sorted(HEADLESS_CLASSES | SUBAGENT_CLASSES))
#: Failed attempts after which the hourly job stops trying a family until it
#: has new activity (``scripts/backfill_session_digests.py --retry-failed``
#: still does).
MAX_ATTEMPTS = 6


def excluded_root_sql(root: str, classes: str) -> str:
    """True when ``root`` is classed headless or a subagent (:data:`EXCLUDED_CLASSES`).

    ``classes`` is the placeholder bound to ``list(EXCLUDED_CLASSES)``; it
    appears twice, so a positional (``%s``) caller binds the list twice.
    """
    return (
        "(EXISTS (SELECT 1 FROM telemetry_prompt_quality_sessions q "
        f"WHERE q.session_id = {root} AND q.session_class = ANY({classes}::text[])) "
        "OR EXISTS (SELECT 1 FROM telemetry_fact_productivity_sessions q "
        f"WHERE q.session_id = {root} AND q.session_class = ANY({classes}::text[])))"
    )


def has_human_sql(root: str) -> str:
    """True when the family rooted at ``root`` holds a projected ``human`` unit."""
    return (
        "EXISTS (SELECT 1 FROM telemetry_session_text t "
        f"WHERE t.family_root_session_id = {root} AND t.speaker = 'human')"
    )


__all__ = [
    "EXCLUDED_CLASSES",
    "MAX_ATTEMPTS",
    "STATE_LAST_RUN",
    "excluded_root_sql",
    "has_human_sql",
]
