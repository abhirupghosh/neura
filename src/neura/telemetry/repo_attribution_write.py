"""Complete persistence operations for session repository attribution."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import structlog

from neura.telemetry.repo_catalog import canonical_name_sql, canonicalize, is_canonical_sql
from neura.telemetry.repo_derivation import (
    REPO_SOURCE_CWD,
    REPO_SOURCE_FILE_PATHS,
    REPO_SOURCE_GIT_CONTEXT,
    REPO_SOURCE_JEV,
    REPO_SOURCE_RANK_SQL,
    SESSION_REPO_RANK_SQL,
    is_slot,
    repo_source_rank,
    root_named_sql,
    slot_sql,
)
from neura.telemetry.session_text_derivation import bound_write_transaction, is_connection_error

logger = structlog.get_logger(__name__)


def sync_primary_session_repo_sql(placeholder: str) -> tuple[str, str]:
    """Return the shared delete/upsert SQL for one session's primary fan-out row."""
    delete_sql = (
        "DELETE FROM telemetry_session_repos r "
        "USING telemetry_sessions s "
        f"WHERE s.id = {placeholder}::uuid AND r.session_id = s.id "
        "  AND r.role = 'primary' "
        "  AND r.repo_name IS DISTINCT FROM s.repo_name"
    )
    upsert_sql = (
        "INSERT INTO telemetry_session_repos "
        "(session_id, repo_owner, repo_name, role, source, first_seen) "
        "SELECT id, COALESCE(repo_owner, ''), repo_name, 'primary', repo_source, "
        "       COALESCE(started_at, CURRENT_TIMESTAMP) "
        f"FROM telemetry_sessions WHERE id = {placeholder}::uuid AND repo_name IS NOT NULL "
        "ON CONFLICT (session_id, repo_name) DO UPDATE SET "
        "  role = 'primary', "
        "  repo_owner = EXCLUDED.repo_owner, "
        "  source = EXCLUDED.source "
        f"WHERE NOT (EXCLUDED.source = '{REPO_SOURCE_JEV}' "
        f"  AND telemetry_session_repos.source IS DISTINCT FROM '{REPO_SOURCE_JEV}')"
    )
    return delete_sql, upsert_sql


def _is_undefined_table(exc: BaseException) -> bool:
    return getattr(exc, "sqlstate", None) == "42P01" or type(exc).__name__ == "UndefinedTableError"


async def sync_primary_session_repo_on_cursor(cur: Any, session_id: str) -> None:
    """Synchronize the primary fan-out row, tolerating a missing migration table."""
    delete_sql, upsert_sql = sync_primary_session_repo_sql("%s")
    await cur.execute("SAVEPOINT sync_primary_session_repo")
    try:
        await cur.execute(delete_sql, (session_id,))
        await cur.execute(upsert_sql, (session_id,))
    except Exception as exc:
        await cur.execute("ROLLBACK TO SAVEPOINT sync_primary_session_repo")
        if not _is_undefined_table(exc):
            raise
    else:
        await cur.execute("RELEASE SAVEPOINT sync_primary_session_repo")


async def restamp_prior_facts_on_cursor(cur: Any, *, session_id: str, repo_name: str) -> None:
    """Best-effort restamp of facts from earlier ingest batches."""
    await cur.execute("SAVEPOINT restamp_prior_facts")
    try:
        await cur.execute(
            "UPDATE telemetry_fact_events SET repo_name = %s::text "
            "WHERE session_id = %s::uuid AND repo_name IS DISTINCT FROM %s::text",
            (repo_name, str(session_id), repo_name),
        )
    except Exception as exc:
        await cur.execute("ROLLBACK TO SAVEPOINT restamp_prior_facts")
        if not _is_undefined_table(exc):
            logger.warning(
                "telemetry.git_context.restamp_prior_facts_failed",
                session_id=str(session_id),
                exc_info=True,
            )
        return
    await cur.execute("RELEASE SAVEPOINT restamp_prior_facts")


def _rowcount(status: str) -> int:
    try:
        return int(status.rsplit(" ", 1)[-1])
    except (ValueError, AttributeError):
        return 0


@dataclass(frozen=True)
class WriteOutcome:
    written: bool
    facts_restamped: int = 0
    digests_updated: int = 0


@dataclass(frozen=True)
class SweepObservation:
    session_id: str
    user_id: str
    owner: str | None
    name: str
    branch: str | None
    source: str
    max_rank: int
    may_correct: bool
    seen_owner: str | None
    seen_name: str | None
    seen_source: str | None


_SWEEP_APPLY_SQL = (
    "UPDATE telemetry_sessions SET "
    "  repo_owner = %s::text, "
    "  repo_name = %s::text, "
    "  repo_source = %s::text, "
    "  branch = COALESCE(branch, %s::text) "
    "WHERE id = %s::uuid AND user_id = %s "
    f"  AND ({SESSION_REPO_RANK_SQL} < %s::int "
    f"       OR (%s::boolean AND repo_source = '{REPO_SOURCE_GIT_CONTEXT}')) "
    "  AND (repo_owner, repo_name, repo_source) IS DISTINCT FROM (%s::text, %s::text, %s::text) "
    "  AND (repo_owner, repo_name, repo_source) "
    "      IS NOT DISTINCT FROM (%s::text, %s::text, %s::text) "
    "RETURNING id"
)

_SWEEP_SYNC_FACTS_SQL = (
    "UPDATE telemetry_fact_events SET repo_name = %s::text "
    "WHERE session_id = %s::uuid AND repo_name IS DISTINCT FROM %s::text"
)


@dataclass(frozen=True)
class SweepOutcome:
    written: bool
    facts_restamped: int = 0


async def _restamp_sweep_facts(cur: Any, *, session_id: str, name: str) -> int:
    await cur.execute("SAVEPOINT git_context_restamp")
    try:
        await cur.execute(_SWEEP_SYNC_FACTS_SQL, (name, session_id, name))
    except Exception as exc:
        await cur.execute("ROLLBACK TO SAVEPOINT git_context_restamp")
        if not _is_undefined_table(exc):
            raise
        return 0
    restamped = int(cur.rowcount or 0)
    await cur.execute("RELEASE SAVEPOINT git_context_restamp")
    return restamped


async def promote_swept_observation(cur: Any, observation: SweepObservation) -> SweepOutcome:
    """Apply one sweep decision with its row savepoint, CAS and dependent writes."""
    await cur.execute("SAVEPOINT git_context_reattribute")
    try:
        await cur.execute(
            _SWEEP_APPLY_SQL,
            (
                observation.owner,
                observation.name,
                observation.source,
                observation.branch,
                observation.session_id,
                observation.user_id,
                observation.max_rank,
                observation.may_correct,
                observation.owner,
                observation.name,
                observation.source,
                observation.seen_owner,
                observation.seen_name,
                observation.seen_source,
            ),
        )
        if await cur.fetchone() is None:
            await cur.execute("RELEASE SAVEPOINT git_context_reattribute")
            return SweepOutcome(written=False)
        await sync_primary_session_repo_on_cursor(cur, observation.session_id)
        facts = await _restamp_sweep_facts(
            cur, session_id=observation.session_id, name=observation.name
        )
    except Exception:
        await cur.execute("ROLLBACK TO SAVEPOINT git_context_reattribute")
        raise
    await cur.execute("RELEASE SAVEPOINT git_context_reattribute")
    return SweepOutcome(written=True, facts_restamped=facts)


@dataclass(frozen=True)
class BackfillRepair:
    session_id: str
    owner: str | None
    name: str | None
    source: str | None
    branch: str | None
    old_owner: str | None
    old_name: str | None
    old_source: str | None
    sync_facts: bool


_BACKFILL_APPLY_SQL = """
UPDATE telemetry_sessions
SET repo_owner  = $2::text,
    repo_name   = $3::text,
    repo_source = $4::text,
    branch      = COALESCE(branch, $5::text)
WHERE id = $1::uuid
  AND repo_owner  IS NOT DISTINCT FROM $6::text
  AND repo_name   IS NOT DISTINCT FROM $7::text
  AND repo_source IS NOT DISTINCT FROM $8::text
"""

_BACKFILL_SYNC_FACTS_SQL = """
UPDATE telemetry_fact_events
SET repo_name = $2::text
WHERE session_id = $1::uuid
  AND repo_name IS DISTINCT FROM $2::text
"""


async def repair_backfill_session(conn: Any, repair: BackfillRepair) -> WriteOutcome:
    """Apply one deterministic backfill repair under its existing batch savepoint."""
    async with conn.transaction():
        status = await conn.execute(
            _BACKFILL_APPLY_SQL,
            repair.session_id,
            repair.owner,
            repair.name,
            repair.source,
            repair.branch,
            repair.old_owner,
            repair.old_name,
            repair.old_source,
        )
        if _rowcount(status) == 0:
            return WriteOutcome(written=False)
        delete_sql, upsert_sql = sync_primary_session_repo_sql("$1")
        await conn.execute(delete_sql, repair.session_id)
        await conn.execute(upsert_sql, repair.session_id)
        facts = 0
        if repair.sync_facts:
            facts = _rowcount(
                await conn.execute(_BACKFILL_SYNC_FACTS_SQL, repair.session_id, repair.name)
            )
    return WriteOutcome(written=True, facts_restamped=facts)


@dataclass(frozen=True)
class InferenceAudit:
    root_id: str
    question_set_version: str
    user_id: str
    candidates_json: str
    answers_json: str
    source_watermark: datetime | None
    source_units: int
    source_sessions: int
    source_read_at: datetime | None
    input_chars: int
    input_tokens: int
    cost_usd: float | None
    request_id: str | None
    provider: str | None


@dataclass
class Applied:
    filled: int = 0
    rows: int = 0
    replaced: list[dict[str, Any]] = field(default_factory=list)


_SLOTS_SQL = f"""
SELECT s.id::text AS id, s.repo_owner, s.repo_name, s.repo_source,
       {root_named_sql("s")} AS root_named
FROM telemetry_session_text_state st
JOIN telemetry_sessions s ON s.id = st.session_id
WHERE st.family_root_session_id = $1::uuid
  AND (s.id = $1::uuid OR {slot_sql("s")})
ORDER BY s.id
FOR UPDATE OF s
"""

_DROP_JEV_ROWS_SQL = f"""
DELETE FROM telemetry_session_repos r
USING telemetry_session_text_state st
WHERE st.family_root_session_id = $1::uuid AND r.session_id = st.session_id
  AND r.source = '{REPO_SOURCE_JEV}'
"""

_FILL_SQL = f"""
UPDATE telemetry_sessions s
SET repo_owner = $2, repo_name = $3, repo_source = '{REPO_SOURCE_JEV}'
WHERE s.id = ANY($1::uuid[])
  AND {slot_sql("s")}
  AND (s.repo_owner, s.repo_name, s.repo_source)
      IS DISTINCT FROM ($2::text, $3::text, '{REPO_SOURCE_JEV}'::text)
"""

_DEMOTE_REPLACED_SQL = f"""
UPDATE telemetry_session_repos r SET role = 'extra'
WHERE r.session_id = ANY($1::uuid[]) AND r.role = 'primary'
  AND r.source IS DISTINCT FROM '{REPO_SOURCE_JEV}'
  AND NOT {is_canonical_sql("r.repo_name")}
"""

_CLEAR_SQL = f"""
UPDATE telemetry_sessions SET repo_owner = NULL, repo_name = NULL, repo_source = NULL
WHERE id = ANY($1::uuid[]) AND repo_source = '{REPO_SOURCE_JEV}'
"""


def _same_repo_sql(left: str, right: str) -> str:
    return f"{canonical_name_sql(left)} = {canonical_name_sql(right)}"


_PRIMARY_ROWS_SQL = f"""
INSERT INTO telemetry_session_repos
  (session_id, repo_owner, repo_name, role, source, confidence, first_seen)
SELECT s.id, coalesce(s.repo_owner, ''), s.repo_name, 'primary', '{REPO_SOURCE_JEV}', $2,
       coalesce(s.started_at, CURRENT_TIMESTAMP)
FROM telemetry_sessions s
WHERE s.id = ANY($1::uuid[]) AND s.repo_source = '{REPO_SOURCE_JEV}'
  AND NOT EXISTS (SELECT 1 FROM telemetry_session_repos r
                  WHERE r.session_id = s.id AND {_same_repo_sql("r.repo_name", "s.repo_name")})
ON CONFLICT (session_id, repo_name) DO NOTHING
"""

_SECONDARY_ROWS_SQL = f"""
INSERT INTO telemetry_session_repos
  (session_id, repo_owner, repo_name, role, source, confidence, first_seen)
SELECT s.id, x.owner, x.name, 'secondary', '{REPO_SOURCE_JEV}', x.p,
       coalesce(s.started_at, CURRENT_TIMESTAMP)
FROM telemetry_sessions s
CROSS JOIN unnest($2::text[], $3::text[], $4::real[]) AS x(owner, name, p)
WHERE s.id = ANY($1::uuid[])
  AND {canonical_name_sql("s.repo_name")} IS DISTINCT FROM {canonical_name_sql("x.name")}
  AND NOT EXISTS (SELECT 1 FROM telemetry_session_repos r
                  WHERE r.session_id = s.id AND {_same_repo_sql("r.repo_name", "x.name")})
ON CONFLICT (session_id, repo_name) DO NOTHING
"""

_DIGEST_REPO_SQL = f"""
UPDATE telemetry_session_digests d SET repo_owner = s.repo_owner, repo_name = s.repo_name
FROM telemetry_sessions s
WHERE d.family_root_session_id = $1::uuid AND s.id = d.family_root_session_id
  AND (d.repo_name IS NULL OR s.repo_source = '{REPO_SOURCE_JEV}' OR s.repo_name IS NULL)
  AND (d.repo_owner, d.repo_name) IS DISTINCT FROM (s.repo_owner, s.repo_name)
"""

_RECORD_SQL = """
INSERT INTO telemetry_session_repo_inference AS i (
  family_root_session_id, question_set_version, user_id, candidates, probabilities,
  primary_owner, primary_name, primary_probability, secondaries, decision,
  source_watermark, source_units, source_sessions, source_read_at,
  input_chars, input_tokens, cost_usd, request_id, provider, applied_sessions,
  inferred_at, attempts, last_error, last_attempt_at, next_attempt_at
) VALUES (
  $1::uuid, $2, $3, $4::jsonb, $5::jsonb, $6, $7, $8, $9::jsonb, $10::jsonb,
  $11, $12, $13, $14, $15, $16, $17, $18, $19, $20,
  clock_timestamp(), 0, NULL, clock_timestamp(), clock_timestamp()
)
ON CONFLICT (family_root_session_id, question_set_version) DO UPDATE SET
  user_id = EXCLUDED.user_id, candidates = EXCLUDED.candidates,
  probabilities = EXCLUDED.probabilities, primary_owner = EXCLUDED.primary_owner,
  primary_name = EXCLUDED.primary_name, primary_probability = EXCLUDED.primary_probability,
  secondaries = EXCLUDED.secondaries,
  source_watermark = EXCLUDED.source_watermark, source_units = EXCLUDED.source_units,
  source_sessions = EXCLUDED.source_sessions, source_read_at = EXCLUDED.source_read_at,
  input_chars = EXCLUDED.input_chars, input_tokens = EXCLUDED.input_tokens,
  cost_usd = EXCLUDED.cost_usd, request_id = EXCLUDED.request_id,
  provider = EXCLUDED.provider, applied_sessions = EXCLUDED.applied_sessions,
  inferred_at = EXCLUDED.inferred_at, attempts = 0, last_error = NULL,
  decision = EXCLUDED.decision || jsonb_build_object('replaced',
    coalesce(i.decision -> 'replaced', '[]'::jsonb)
    || coalesce(EXCLUDED.decision -> 'replaced', '[]'::jsonb)),
  last_attempt_at = EXCLUDED.last_attempt_at, next_attempt_at = EXCLUDED.next_attempt_at
"""

_NORMALIZE_SESSION_SQL = """
UPDATE telemetry_sessions
SET repo_name = $2::text,
    repo_owner = CASE WHEN coalesce(repo_owner, '') = '' THEN $3::text ELSE repo_owner END
WHERE id = $1::uuid
  AND repo_name = $4::text
  AND repo_owner IS NOT DISTINCT FROM $5::text
  AND repo_source IS NOT DISTINCT FROM $6::text
"""

_NORMALIZE_FACTS_SQL = """
UPDATE telemetry_fact_events SET repo_name = $2::text
WHERE session_id = $1::uuid AND repo_name IS DISTINCT FROM $2::text
"""

_NORMALIZE_DIGEST_SQL = """
UPDATE telemetry_session_digests d SET repo_owner = s.repo_owner, repo_name = s.repo_name
FROM telemetry_sessions s
WHERE d.family_root_session_id = $1::uuid AND s.id = d.family_root_session_id
  AND lower(d.repo_name) = lower($2::text)
"""

_NORMALIZE_ROW_COPY_SQL = f"""
INSERT INTO telemetry_session_repos AS t
  (session_id, repo_owner, repo_name, role, source, confidence, first_seen)
SELECT r.session_id, CASE WHEN coalesce(r.repo_owner, '') = '' THEN $4::text
                          ELSE r.repo_owner END,
       $3::text, r.role, r.source, r.confidence, r.first_seen
FROM telemetry_session_repos r
WHERE r.session_id = $1::uuid AND r.repo_name = $2::text AND r.role <> 'primary'
ON CONFLICT (session_id, repo_name) DO UPDATE SET
  role = EXCLUDED.role, source = EXCLUDED.source, confidence = EXCLUDED.confidence,
  repo_owner = CASE WHEN t.repo_owner <> '' THEN t.repo_owner ELSE EXCLUDED.repo_owner END
WHERE t.source = '{REPO_SOURCE_JEV}' AND t.role <> 'primary'
"""

_NORMALIZE_ROW_DROP_SQL = """
DELETE FROM telemetry_session_repos
WHERE session_id = $1::uuid AND repo_name = $2::text AND role <> 'primary'
"""


async def _write_secondaries(conn: Any, sessions: list[str], repos: list[tuple[Any, float]]) -> int:
    status = await conn.execute(
        _SECONDARY_ROWS_SQL,
        sessions,
        [repo.owner for repo, _ in repos],
        [repo.name for repo, _ in repos],
        [float(probability) for _, probability in repos],
    )
    return _rowcount(status)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


async def replace_family_inference(conn: Any, decision: Any, audit: InferenceAudit) -> Applied:
    """Replace one family's inferred state and its audit atomically."""
    applied = Applied()
    async with conn.transaction():
        await bound_write_transaction(conn)
        rows = await conn.fetch(_SLOTS_SQL, audit.root_id)
        targets = [row["id"] for row in rows]
        slots = [
            row["id"]
            for row in rows
            if is_slot(row["repo_name"], row["repo_source"], root_named=row["root_named"])
        ]
        replaceable = [
            row
            for row in rows
            if row["id"] in slots
            and row["repo_name"] is not None
            and row["repo_source"] != REPO_SOURCE_JEV
        ]
        await conn.execute(_DROP_JEV_ROWS_SQL, audit.root_id)
        primary = decision.primary
        if slots and primary is not None:
            await conn.execute(_FILL_SQL, slots, primary.owner or None, primary.name)
            applied.filled = len(slots)
            if replaceable:
                await conn.execute(_DEMOTE_REPLACED_SQL, [row["id"] for row in replaceable])
                applied.replaced = [
                    {
                        "session_id": row["id"],
                        "repo_owner": row["repo_owner"],
                        "repo_name": row["repo_name"],
                        "repo_source": row["repo_source"],
                    }
                    for row in replaceable
                ]
            applied.rows += _rowcount(
                await conn.execute(_PRIMARY_ROWS_SQL, slots, decision.primary_probability)
            )
        elif slots:
            applied.filled += _rowcount(await conn.execute(_CLEAR_SQL, slots))
        secondaries = list(decision.secondaries)
        others = [target for target in targets if target not in slots]
        if secondaries:
            applied.rows += await _write_secondaries(conn, targets, secondaries)
        if primary is not None and others:
            applied.rows += await _write_secondaries(
                conn, others, [(primary, decision.primary_probability or 0.0)]
            )
        await conn.execute(_DIGEST_REPO_SQL, audit.root_id)
        record = decision.as_record()
        record["replaced"] = applied.replaced
        await conn.execute(
            _RECORD_SQL,
            audit.root_id,
            audit.question_set_version,
            audit.user_id,
            audit.candidates_json,
            audit.answers_json,
            primary.owner or None if primary else None,
            primary.name if primary else None,
            decision.top_probability,
            _json(
                [
                    {
                        "repo_owner": repo.owner,
                        "repo_name": repo.name,
                        "probability": round(probability, 4),
                    }
                    for repo, probability in decision.secondaries
                ]
            ),
            _json(record),
            audit.source_watermark,
            audit.source_units,
            audit.source_sessions,
            audit.source_read_at,
            audit.input_chars,
            audit.input_tokens,
            audit.cost_usd,
            audit.request_id,
            audit.provider,
            applied.filled,
        )
    return applied


@dataclass(frozen=True)
class SpellingCandidate:
    session_id: str
    old_owner: str | None
    old_name: str
    old_source: str | None
    new_owner: str | None
    new_name: str


@dataclass(frozen=True)
class NormalizeOutcome:
    written: bool
    facts_restamped: int = 0
    digests_updated: int = 0


async def normalize_session_spelling(conn: Any, candidate: SpellingCandidate) -> NormalizeOutcome:
    """Normalize one session spelling and its dependent stored representations."""
    async with conn.transaction():
        status = await conn.execute(
            _NORMALIZE_SESSION_SQL,
            candidate.session_id,
            candidate.new_name,
            candidate.new_owner,
            candidate.old_name,
            candidate.old_owner,
            candidate.old_source,
        )
        if _rowcount(status) == 0:
            return NormalizeOutcome(written=False)
        delete_sql, upsert_sql = sync_primary_session_repo_sql("$1")
        await conn.execute(delete_sql, candidate.session_id)
        await conn.execute(upsert_sql, candidate.session_id)
        facts = 0
        try:
            async with conn.transaction():
                facts = _rowcount(
                    await conn.execute(
                        _NORMALIZE_FACTS_SQL, candidate.session_id, candidate.new_name
                    )
                )
        except Exception as exc:
            if is_connection_error(exc):
                raise
            logger.warning(
                "repo_inference.normalize_facts_failed",
                session=candidate.session_id,
                error=type(exc).__name__,
            )
        digests = _rowcount(
            await conn.execute(_NORMALIZE_DIGEST_SQL, candidate.session_id, candidate.old_name)
        )
    return NormalizeOutcome(written=True, facts_restamped=facts, digests_updated=digests)


async def fold_non_primary_alias(
    conn: Any, *, session_id: str, old_name: str, new_name: str, owner: str | None
) -> int:
    """Fold one non-primary fan-out row onto the catalog spelling."""
    async with conn.transaction():
        await conn.execute(_NORMALIZE_ROW_COPY_SQL, session_id, old_name, new_name, owner)
        return _rowcount(await conn.execute(_NORMALIZE_ROW_DROP_SQL, session_id, old_name))


_INLINE_ENRICH_SQL = (
    "UPDATE telemetry_sessions SET "
    "  cwd = COALESCE(cwd, %s::text), "
    "  repo_owner = CASE "
    f"    WHEN %s::int > {REPO_SOURCE_RANK_SQL} THEN %s::text "
    "    WHEN repo_name IS NOT DISTINCT FROM %s::text "
    "    THEN COALESCE(repo_owner, %s::text) "
    "    ELSE repo_owner END, "
    "  repo_name = CASE "
    f"    WHEN %s::int > {REPO_SOURCE_RANK_SQL} THEN %s::text "
    "    ELSE repo_name END, "
    "  branch = COALESCE(branch, %s::text), "
    "  repo_source = CASE "
    f"    WHEN %s::int > {REPO_SOURCE_RANK_SQL} THEN %s::text "
    "    ELSE repo_source END "
    "FROM (SELECT repo_name AS old_repo_name, repo_source AS old_repo_source "
    "      FROM telemetry_sessions WHERE id = %s) o "
    "WHERE telemetry_sessions.id = %s "
    "RETURNING telemetry_sessions.repo_name, telemetry_sessions.repo_owner, "
    "          telemetry_sessions.repo_source, o.old_repo_name, "
    "          o.old_repo_source"
)


async def enrich_ingested_session(
    cur: Any,
    *,
    session_id: str,
    stored_owner: str | None,
    stored_name: str | None,
    stored_source: str | None,
    cwd: str | None,
    branch: str | None,
    owner: str | None,
    name: str | None,
    source: str,
    has_prior_events: bool,
) -> Any | None:
    """Arbitrate observed/cwd evidence, then synchronize dependent rows."""
    incoming_rank = repo_source_rank(source) if name else 0
    if (
        incoming_rank
        and source == REPO_SOURCE_CWD
        and canonicalize(None, name) is None
        and (
            stored_source == REPO_SOURCE_JEV
            or (
                stored_source == REPO_SOURCE_FILE_PATHS
                and canonicalize(stored_owner, stored_name) is not None
            )
        )
    ):
        incoming_rank = 0
    await cur.execute(
        _INLINE_ENRICH_SQL,
        (
            cwd,
            incoming_rank,
            owner,
            name,
            owner,
            incoming_rank,
            name,
            branch,
            incoming_rank,
            source,
            session_id,
            session_id,
        ),
    )
    enriched = await cur.fetchone()
    if enriched and (
        enriched["repo_name"] != enriched["old_repo_name"]
        or (
            enriched.get("old_repo_source") == REPO_SOURCE_JEV
            and enriched.get("repo_source") != REPO_SOURCE_JEV
        )
    ):
        await sync_primary_session_repo_on_cursor(cur, session_id)
        if (
            has_prior_events
            and enriched["repo_name"]
            and enriched.get("repo_source") == REPO_SOURCE_GIT_CONTEXT
        ):
            await restamp_prior_facts_on_cursor(
                cur, session_id=session_id, repo_name=enriched["repo_name"]
            )
    return enriched


async def correct_git_context_cwd(
    cur: Any,
    *,
    session_id: str,
    owner: str | None,
    name: str,
    has_prior_events: bool,
) -> bool:
    """Correct a git-context spelling when a later host root wins."""
    await cur.execute(
        "UPDATE telemetry_sessions SET repo_owner = %s::text, repo_name = %s::text "
        "WHERE id = %s AND repo_source = %s::text "
        "  AND (repo_owner, repo_name) IS DISTINCT FROM (%s::text, %s::text) "
        "RETURNING repo_name",
        (owner, name, session_id, REPO_SOURCE_GIT_CONTEXT, owner, name),
    )
    if await cur.fetchone() is None:
        return False
    await sync_primary_session_repo_on_cursor(cur, session_id)
    if has_prior_events:
        await restamp_prior_facts_on_cursor(cur, session_id=session_id, repo_name=name)
    return True


async def promote_verified_touches(
    cur: Any,
    *,
    session_id: str,
    owner: str | None,
    name: str,
    stored_name: str | None,
    has_prior_events: bool,
) -> bool:
    """Promote git-verified touched paths without changing local owner state."""
    await cur.execute(
        "UPDATE telemetry_sessions SET "
        "  repo_owner = %s::text, "
        "  repo_name = %s::text, "
        "  repo_source = %s::text "
        "WHERE id = %s "
        f"  AND {repo_source_rank(REPO_SOURCE_FILE_PATHS) + 1} "
        f"      > {REPO_SOURCE_RANK_SQL} "
        "  AND ((repo_owner, repo_name) "
        "      IS DISTINCT FROM (%s::text, %s::text) "
        "    OR repo_source = %s::text)",
        (
            owner,
            name,
            REPO_SOURCE_FILE_PATHS,
            session_id,
            owner,
            name,
            REPO_SOURCE_JEV,
        ),
    )
    if not cur.rowcount:
        return False
    await sync_primary_session_repo_on_cursor(cur, session_id)
    if stored_name is not None or has_prior_events:
        await restamp_prior_facts_on_cursor(cur, session_id=session_id, repo_name=name)
    return True


async def promote_touched_path_guess(
    cur: Any, *, session_id: str, owner: str | None, name: str
) -> bool:
    """Fill an empty or jev-only slot from the lower-confidence path guess."""
    await cur.execute(
        "UPDATE telemetry_sessions SET "
        "  repo_owner = %s::text, "
        "  repo_name = %s::text, "
        "  repo_source = %s::text "
        f"WHERE id = %s AND (repo_name IS NULL OR repo_source = %s) "
        f"  AND {repo_source_rank(REPO_SOURCE_FILE_PATHS)} "
        f"      > {REPO_SOURCE_RANK_SQL}",
        (owner, name, REPO_SOURCE_FILE_PATHS, session_id, REPO_SOURCE_JEV),
    )
    if not cur.rowcount:
        return False
    await sync_primary_session_repo_on_cursor(cur, session_id)
    return True
