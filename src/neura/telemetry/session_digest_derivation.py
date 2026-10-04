"""Write ``telemetry_session_digests`` (L2, migration 025) from the L1 session text.

The prompt, the validation and the rendering live in
:mod:`neura.telemetry.session_digest`; this module picks the families, reads
their text and facts, calls the model and stores the page. Every function
takes an ``asyncpg`` connection on the telemetry pool, the same contract as
:mod:`neura.telemetry.session_text_derivation`.

**Eligible families** (:func:`list_candidates`). A family is the set of L1
state rows sharing a ``family_root_session_id``. Its root must be final (its
own state row names itself, ``root_complete``) and human-driven: the family
holds at least one ``human`` unit — L1 only attributes prompts to a person in
a session no agent or program drives — and the root is not classed headless
(``codex exec``, Grok background calls, the Codex auto-approval reviewer) or
as a subagent by the prompt-quality / productivity facts
(:data:`EXCLUDED_CLASSES`). A headless run *spawned under* a human family is
part of that family and rolled into its digest. The family must also be idle
(no event for ``TELEMETRY_DIGEST_IDLE_MINUTES``), fully projected under the
current L1 rule version with no failed member (:func:`filter_caught_up`
checks every member's watermark against its newest event), out of failure
backoff, and hold text the stored digest did not cover — a member projected
since the digest's input was read, *and* L1 units past its
``source_watermark`` or more of them than ``source_units``.

**Spend.** Each run digests at most :data:`MAX_DIGESTS_PER_RUN` families, at
most :data:`CONCURRENCY` model calls at a time, under a wall-clock budget, and
never past the daily token cap (``TELEMETRY_DIGEST_DAILY_TOKEN_BUDGET``, UTC
day, input + output tokens): before a batch starts its cost is estimated
high (:func:`~neura.telemetry.session_digest.estimate_tokens` plus the output
limit) and the batch is shrunk, or the run stopped, to stay under it. The
estimate is *reserved* in the ledger (:data:`STATE_DAILY_SPEND` in
``telemetry_productivity_state``) before any call goes out, and each call
settles its reservation as it completes: what the gateway billed, plus the
estimate again for every attempt that may have been billed without reporting
usage (a 5xx, a timeout after the request was sent — see
:mod:`~neura.telemetry.gateway_chat`). A batch cancelled mid-flight (arq
timeout, redeploy) therefore leaves its calls charged at the estimate, never
at nothing.

**Failures.** A family whose digest fails backs off exponentially
(:data:`RETRY_BASE_MINUTES`; the hourly job gives up after
:data:`MAX_ATTEMPTS` tries, until the family has new activity; the backfill's
``--retry-failed`` tries again) so it cannot burn the budget hour after hour.
A gateway-wide failure — the key or the model refused, or the gateway
unavailable through every retry — is not the family's: no attempt is
recorded, the run stops at once with status ``gateway_unavailable``, and the
families wait for the next run.

**Upkeep, every run, no model calls.** Digests stored under an older
redaction version are re-redacted in place (:func:`rescrub_stale`) and left
out of search until they are; digests whose root has since become somebody's
child (a late spawn edge) are deleted (:func:`drop_orphaned`) — the new root's
family is digested instead.

Drivers: :func:`run_incremental` (hourly arq cron, behind
``TELEMETRY_ROLLUPS_ENABLED`` and ``TELEMETRY_DIGESTS_ENABLED``) and
:func:`run_backfill` (``scripts/backfill_session_digests.py``: ``--limit``,
``--dry-run``). Both hold one advisory lock, so two never digest the same
family at once.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import structlog

from neura.telemetry import session_digest
from neura.telemetry.gateway_chat import ChatResult, GatewayChatClient, GatewayChatError
from neura.telemetry.jev import safe_error
from neura.telemetry.productivity import HEADLESS_CLASSES, SUBAGENT_CLASSES
from neura.telemetry.productivity_derivation import db_now, get_state, put_state
from neura.telemetry.redacted_cut import drop_partial_token
from neura.telemetry.redaction import REDACTION_VERSION, redact
from neura.telemetry.rule_fingerprint import fingerprint
from neura.telemetry.session_digest import (
    DIGEST_JSON_SCHEMA,
    MAX_OUTPUT_TOKENS,
    PROMPT_VERSION,
    CommitFact,
    DigestParseError,
    DigestUnit,
    FamilyFacts,
    PullRequestFact,
    QuestionFact,
    build_artifacts,
    build_prompt,
    estimate_tokens,
    parse_digest,
    redact_digest,
    render_markdown,
    scrub_stored_digest,
)
from neura.telemetry.session_text import RULE_VERSION
from neura.telemetry.session_text_derivation import (
    REAL_START,
    _bound_transaction,
    _is_connection_error,
)

logger = structlog.get_logger(__name__)

LOCK_KEY = "neura.session_digest"
#: ``{"day": "YYYY-MM-DD", "tokens": n, "calls": n}`` — today's spend (UTC).
STATE_DAILY_SPEND = "session_digest.daily_spend"
STATE_LAST_RUN = "session_digest.last_run"
#: Root session classes never digested (headless runs and subagent transcripts).
EXCLUDED_CLASSES: tuple[str, ...] = tuple(sorted(HEADLESS_CLASSES | SUBAGENT_CLASSES))
#: Model calls in flight at once.
CONCURRENCY = 4
#: Families one incremental run digests.
MAX_DIGESTS_PER_RUN = 40
#: Candidate families one query lists (before the projection check).
CANDIDATE_PAGE = 200
#: Wall-clock budget of one incremental run, under the cron's 1800 s timeout:
#: no batch starts after it, and one batch's calls (at most the client's
#: timeout times its attempts) finish inside the remaining slack.
INCREMENTAL_BUDGET_SECONDS = 1000.0
#: Failed attempts after which the hourly job stops trying a family
#: (``scripts/backfill_session_digests.py --retry-failed`` still does).
MAX_ATTEMPTS = 6
#: Backoff after the n-th failure: ``RETRY_BASE_MINUTES * 2**(n-1)``, capped.
RETRY_BASE_MINUTES = 60
MAX_RETRY_MINUTES = 24 * 60
#: Stale-redaction digests re-scrubbed per run.
MAX_RESCRUB_PER_RUN = 500
#: A family member projected this long before the digest's input was read
#: still counts as possibly unseen: a projection transaction stamps its start
#: time and may commit after the read (its statements are bounded at 30 s).
READ_MARGIN = timedelta(minutes=5)
#: Units read per family. Past it the head and the tail are read (the prompt
#: keeps only ~100k characters anyway); each unit is pre-clipped in SQL.
MAX_FAMILY_UNITS = 8_000
UNIT_FETCH_CHARS = 6_000
#: Fact rows read per family.
MAX_PRS = 50
MAX_COMMITS = 50
MAX_QUESTIONS = 8
MAX_FILES = 30
#: Length ``telemetry_fact_agent_questions`` previews are cut to at ingest
#: (:mod:`neura.telemetry.productivity`), raw — before any redaction.
QUESTION_PREVIEW_CHARS = 160
#: Knowledge-touch actions that changed a file.
WRITE_ACTIONS = ("edit", "write", "patch", "create", "delete", "rename")


# ---------------------------------------------------------------- locking


async def try_lock(conn: Any) -> bool:
    return bool(await conn.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", LOCK_KEY))


async def _release(conn: Any) -> None:
    try:
        await conn.execute("SELECT pg_advisory_unlock(hashtext($1))", LOCK_KEY)
    except Exception:
        logger.warning("session_digest.unlock_failed", exc_info=True)


# ---------------------------------------------------------------- budget


async def spent_today(conn: Any) -> tuple[str, int]:
    """``(UTC day, tokens spent on it)``."""
    day = (await db_now(conn)).date().isoformat()
    state = await get_state(conn, STATE_DAILY_SPEND)
    if state is None or state[1].get("day") != day:
        return day, 0
    return day, int(state[1].get("tokens") or 0)


async def add_spend(
    conn: Any, tokens: int, *, calls: int = 1, reserved_on: str | None = None
) -> None:
    """Add ``tokens`` (negative settles a reservation down) and ``calls`` to today.

    ``reserved_on`` is the day a reservation being settled was charged to:
    when today is a later day, a downward settlement is dropped rather than
    taken off the new day — the earlier day keeps the (conservative) estimate.
    """
    now = await db_now(conn)
    day = now.date().isoformat()
    if tokens < 0 and reserved_on is not None and reserved_on != day:
        tokens = 0
    if tokens == 0 and calls == 0:
        return
    state = await get_state(conn, STATE_DAILY_SPEND)
    details = state[1] if state is not None and state[1].get("day") == day else {}
    await put_state(
        conn,
        STATE_DAILY_SPEND,
        now,
        {
            "day": day,
            "tokens": max(0, int(details.get("tokens") or 0) + tokens),
            "calls": int(details.get("calls") or 0) + calls,
        },
    )


# ---------------------------------------------------------------- candidates


@dataclass(frozen=True)
class Candidate:
    root_id: str
    last_activity_at: datetime | None


#: Families with something the stored digest may not have seen; see the module
#: docstring for every condition. ``$1`` L1 rule version, ``$2`` idle cut-off,
#: ``$3`` max attempts, ``$4`` excluded classes, ``$5`` page size, ``$6`` / ``$7``
#: keyset (last activity, root) or NULLs, ``$8`` read margin, ``$9`` regenerate
#: digests from another prompt version, ``$10`` current prompt version, ``$11``
#: ignore failure backoff and the attempt cap.
#:
#: A failed family waits out its backoff and stops after ``$3`` attempts — but
#: activity since its last attempt makes it eligible again (its text changed;
#: the failure may not recur), so giving up is never permanent.
#:
#: The family's last activity is its members' newest ``last_event_at`` or its
#: newest L1 unit, whichever is later: ``last_event_at`` is the daemon's
#: epoch-0 placeholder for lines with no timestamp (every Grok history line),
#: which would make a live family look idle; L1 stamps those from their
#: neighbours. The human-unit probe uses a partial index (migration 026), so a
#: headless family — most of them — costs one index lookup per run.
_CANDIDATES_SQL = """
WITH touched AS (
  SELECT st.family_root_session_id AS root
  FROM telemetry_session_text_state st
  LEFT JOIN telemetry_session_digests d ON d.family_root_session_id = st.family_root_session_id
  WHERE d.family_root_session_id IS NULL
     OR st.projected_at > d.source_read_at - $8::interval
     OR ($9 AND d.prompt_version <> $10)
  GROUP BY 1
)
SELECT c.root::text AS root, f.last_activity_at
FROM touched c
JOIN telemetry_session_text_state rs
  ON rs.session_id = c.root AND rs.family_root_session_id = c.root AND rs.root_complete
LEFT JOIN telemetry_session_digests d ON d.family_root_session_id = c.root
LEFT JOIN telemetry_session_digest_state ds ON ds.family_root_session_id = c.root
CROSS JOIN LATERAL (
  SELECT greatest(
           max(s.last_event_at),
           (SELECT max(t.occurred_at) FROM telemetry_session_text t
            WHERE t.family_root_session_id = c.root)
         ) AS last_activity_at,
         bool_or(st.last_error IS NOT NULL OR st.rule_version <> $1) AS unsettled
  FROM telemetry_session_text_state st
  JOIN telemetry_sessions s ON s.id = st.session_id
  WHERE st.family_root_session_id = c.root
) f
WHERE NOT f.unsettled
  AND f.last_activity_at < $2
  AND (ds.family_root_session_id IS NULL OR $11
       OR (ds.attempts < $3 AND ds.next_attempt_at <= clock_timestamp())
       OR f.last_activity_at > ds.last_attempt_at)
  AND NOT EXISTS (SELECT 1 FROM telemetry_prompt_quality_sessions q
                  WHERE q.session_id = c.root AND q.session_class = ANY($4::text[]))
  AND NOT EXISTS (SELECT 1 FROM telemetry_fact_productivity_sessions q
                  WHERE q.session_id = c.root AND q.session_class = ANY($4::text[]))
  AND EXISTS (SELECT 1 FROM telemetry_session_text t
              WHERE t.family_root_session_id = c.root AND t.speaker = 'human')
  AND (d.family_root_session_id IS NULL
       OR ($9 AND d.prompt_version <> $10)
       OR EXISTS (SELECT 1 FROM telemetry_session_text t
                  WHERE t.family_root_session_id = c.root
                    AND t.occurred_at > coalesce(d.source_watermark, '-infinity'))
       OR (SELECT count(*) FROM telemetry_session_text t
           WHERE t.family_root_session_id = c.root) > d.source_units)
  AND ($6::timestamptz IS NULL
       OR (f.last_activity_at, c.root) < ($6::timestamptz, $7::uuid))
ORDER BY f.last_activity_at DESC, c.root DESC
LIMIT $5
"""


async def list_candidates(
    conn: Any,
    *,
    idle_minutes: int,
    limit: int | None = None,
    after: tuple[datetime, str] | None = None,
    regenerate: bool = False,
    retry_failed: bool = False,
) -> list[Candidate]:
    """Eligible families, most recently active first (keyset ``after``).

    ``limit`` defaults to :data:`CANDIDATE_PAGE`, read at call time.
    """
    cutoff = await db_now(conn) - timedelta(minutes=idle_minutes)
    rows = await conn.fetch(
        _CANDIDATES_SQL,
        RULE_VERSION,
        cutoff,
        MAX_ATTEMPTS,
        list(EXCLUDED_CLASSES),
        limit if limit is not None else CANDIDATE_PAGE,
        after[0] if after else None,
        after[1] if after else None,
        READ_MARGIN,
        regenerate,
        PROMPT_VERSION,
        retry_failed,
    )
    return [Candidate(r["root"], r["last_activity_at"]) for r in rows]


async def filter_caught_up(conn: Any, candidates: Sequence[Candidate]) -> list[Candidate]:
    """The candidates every member of which is projected through its newest event.

    One backward index probe per member; a family with text the hourly
    projection has not reached yet waits for it rather than being digested
    from half its text.
    """
    if not candidates:
        return []
    rows = await conn.fetch(
        "SELECT st.family_root_session_id::text AS root, bool_and(st.projected_seq >= "
        "coalesce((SELECT max(e.seq) FROM telemetry_events e WHERE e.session_id = st.session_id),"
        " -1)) AS caught_up FROM telemetry_session_text_state st "
        "WHERE st.family_root_session_id = ANY($1::uuid[]) GROUP BY 1",
        [c.root_id for c in candidates],
    )
    ready = {r["root"] for r in rows if r["caught_up"]}
    return [c for c in candidates if c.root_id in ready]


# ---------------------------------------------------------------- family input


@dataclass
class FamilyInput:
    root_id: str
    user_id: str
    tool: str
    repo_owner: str | None
    repo_name: str | None
    branch: str | None
    units: list[DigestUnit]
    facts: FamilyFacts
    source_watermark: datetime | None
    source_units: int
    source_sessions: int
    read_at: datetime


_UNIT_COLUMNS = (
    "t.session_id::text AS session_id, t.seq, t.unit_index, t.speaker, t.occurred_at, "
    f"CASE WHEN length(t.text) > {UNIT_FETCH_CHARS} "
    f"THEN left(t.text, {UNIT_FETCH_CHARS * 2 // 3}) || ' […] ' || "
    f"right(t.text, {UNIT_FETCH_CHARS // 3}) ELSE t.text END AS text"
)


async def _load_units(conn: Any, root_id: str, total: int) -> list[DigestUnit]:
    order = "t.occurred_at, t.session_id, t.seq, t.unit_index"
    base = (
        f"SELECT {_UNIT_COLUMNS} FROM telemetry_session_text t "
        "WHERE t.family_root_session_id = $1::uuid"
    )
    if total <= MAX_FAMILY_UNITS:
        rows = await conn.fetch(f"{base} ORDER BY {order}", root_id)
    else:
        half = MAX_FAMILY_UNITS // 2
        head = await conn.fetch(f"{base} ORDER BY {order} LIMIT $2", root_id, half)
        desc = order.replace(",", " DESC,") + " DESC"
        tail = await conn.fetch(f"{base} ORDER BY {desc} LIMIT $2", root_id, half)
        rows = list(head) + list(reversed(tail))
    return [
        DigestUnit(
            session_id=r["session_id"],
            seq=int(r["seq"]),
            unit_index=int(r["unit_index"]),
            speaker=r["speaker"],
            occurred_at=r["occurred_at"],
            text=r["text"],
            is_root=r["session_id"] == root_id,
        )
        for r in rows
    ]


def _repo_label(owner: str | None, name: str | None) -> str | None:
    if owner and name:
        return f"{owner}/{name}"
    return name or None


async def _load_facts(
    conn: Any,
    root: dict[str, Any],
    session_ids: list[str],
    sessions: list[Any],
    started: datetime | None,
    last: datetime | None,
) -> FamilyFacts:
    repos: list[str] = []
    branches: list[str] = []
    root_repo = _repo_label(root["repo_owner"], root["repo_name"])
    for label in [root_repo, *(_repo_label(s["repo_owner"], s["repo_name"]) for s in sessions)]:
        if label and label not in repos:
            repos.append(label)
    extra = await conn.fetch(
        "SELECT DISTINCT repo_owner, repo_name FROM telemetry_session_repos "
        "WHERE session_id = ANY($1::uuid[]) ORDER BY 1, 2",
        session_ids,
    )
    for r in extra:
        label = _repo_label(r["repo_owner"] or None, r["repo_name"])
        if label and label not in repos and not any(x.endswith(f"/{label}") for x in repos):
            repos.append(label)
    for b in [root["branch"], *(s["branch"] for s in sessions)]:
        b = _structural(b)
        if b and b not in branches:
            branches.append(b)

    prs = await conn.fetch(
        "SELECT repo_owner, repo_name, pr_number, "
        "min(CASE confidence WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END) AS rank, "
        "min(first_seen_at) AS first_seen FROM telemetry_session_prs "
        "WHERE session_id = ANY($1::uuid[]) GROUP BY 1, 2, 3 ORDER BY first_seen, 1, 2, 3 LIMIT $2",
        session_ids,
        MAX_PRS,
    )
    commits = await conn.fetch(
        "SELECT short_sha, repo_full_name, min(branch) AS branch, min(first_seen_at) AS first_seen "
        "FROM telemetry_session_commits WHERE session_id = ANY($1::uuid[]) "
        "GROUP BY 1, 2 ORDER BY first_seen, 1 LIMIT $2",
        session_ids,
        MAX_COMMITS,
    )
    outcome = await conn.fetchrow(
        "SELECT outcome, outcome_confidence FROM telemetry_fact_session_outcomes "
        "WHERE session_id = $1::uuid",
        root["id"],
    )
    modes = await conn.fetch(
        "SELECT mode, sum(count)::int AS n FROM telemetry_fact_session_failure_modes "
        "WHERE session_id = ANY($1::uuid[]) GROUP BY 1 ORDER BY 2 DESC, 1",
        session_ids,
    )
    questions = await conn.fetch(
        "SELECT question_preview, answer_preview FROM telemetry_fact_agent_questions "
        "WHERE session_id = ANY($1::uuid[]) AND question_preview <> '' "
        "ORDER BY occurred_at, source_event_id LIMIT $2",
        session_ids,
        MAX_QUESTIONS,
    )
    # The family's span bounds the hypertable scan to its chunks.
    window_lo = started - timedelta(days=1) if started else None
    window_hi = last + timedelta(days=1) if last else None
    files = await conn.fetch(
        "SELECT locator, count(*) AS n FROM telemetry_fact_knowledge_touch "
        "WHERE session_id = ANY($1::uuid[]) AND kind = 'file' AND action = ANY($2::text[]) "
        "AND ($3::timestamptz IS NULL OR occurred_at >= $3) "
        "AND ($4::timestamptz IS NULL OR occurred_at <= $4) "
        "GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT $5",
        session_ids,
        list(WRITE_ACTIONS),
        window_lo,
        window_hi,
        MAX_FILES,
    )
    confidence = ("high", "medium", "low")
    return FamilyFacts(
        tool=root["tool"],
        repo=root_repo,
        branch=_structural(root["branch"]),
        session_count=len(session_ids),
        started_at=started,
        last_activity_at=last,
        repos=repos,
        branches=branches,
        prs=[
            PullRequestFact(
                r["repo_owner"], r["repo_name"], int(r["pr_number"]), confidence[r["rank"]]
            )
            for r in prs
        ],
        commits=[
            CommitFact(
                r["short_sha"], _structural(r["repo_full_name"]) or "", _structural(r["branch"])
            )
            for r in commits
        ],
        outcome_signal=outcome["outcome"] if outcome else None,
        outcome_confidence=(
            float(outcome["outcome_confidence"])
            if outcome and outcome["outcome_confidence"] is not None
            else None
        ),
        failure_modes=[(r["mode"], int(r["n"])) for r in modes],
        questions=[
            QuestionFact(_preview_text(r["question_preview"]), _preview_text(r["answer_preview"]))
            for r in questions
        ],
        # Paths go to the model and into the stored artifacts: shaped secrets out.
        files_touched=[redact(r["locator"], structural=True).text for r in files],
    )


def _structural(value: str | None) -> str | None:
    """An identifier (branch, repo name) with shaped secrets redacted; ``None`` / empty kept."""
    return redact(value, structural=True).text if value else value


def _preview_text(raw: str | None) -> str:
    """A question / answer preview, safe to put in a prompt.

    Previews are raw text cut at :data:`QUESTION_PREVIEW_CHARS`: a secret
    straddling the cut is too short for its pattern, so a preview at the cut
    length loses its trailing token run before it is redacted.
    """
    text = raw or ""
    if len(text) >= QUESTION_PREVIEW_CHARS:
        text = drop_partial_token(text).rstrip()
    return redact(text).text


async def load_family(conn: Any, root_id: str) -> FamilyInput | None:
    """The family's members, units and facts; ``None`` when the root is gone."""
    read_at = await db_now(conn)
    sessions = await conn.fetch(
        "SELECT s.id::text AS id, s.user_id, s.tool, s.repo_owner, s.repo_name, s.branch, "
        "s.last_event_at FROM telemetry_session_text_state st "
        "JOIN telemetry_sessions s ON s.id = st.session_id "
        "WHERE st.family_root_session_id = $1::uuid ORDER BY s.id",
        root_id,
    )
    root = next((dict(s) for s in sessions if s["id"] == root_id), None)
    if root is None:
        return None
    span = await conn.fetchrow(
        "SELECT count(*)::int AS units, min(occurred_at) AS first_at, max(occurred_at) AS last_at "
        "FROM telemetry_session_text WHERE family_root_session_id = $1::uuid",
        root_id,
    )
    total = int(span["units"] or 0)
    units = await _load_units(conn, root_id, total)
    real_last = [
        s["last_event_at"]
        for s in sessions
        if s["last_event_at"] and s["last_event_at"] > REAL_START
    ]
    last_candidates = [t for t in [span["last_at"], *real_last] if t is not None]
    last = max(last_candidates) if last_candidates else None
    session_ids = [s["id"] for s in sessions]
    facts = await _load_facts(conn, root, session_ids, list(sessions), span["first_at"], last)
    return FamilyInput(
        root_id=root_id,
        user_id=root["user_id"],
        tool=root["tool"],
        repo_owner=root["repo_owner"],
        repo_name=root["repo_name"],
        branch=root["branch"],
        units=units,
        facts=facts,
        source_watermark=span["last_at"],
        source_units=total,
        source_sessions=len(session_ids),
        read_at=read_at,
    )


def input_fingerprint() -> str:
    """A short hash of everything that decides what the model sees and what is stored.

    :func:`~neura.telemetry.session_digest.prompt_fingerprint` covers the pure
    module (prompt, selection, schema, validation, rendering); the rest of the
    input is shaped here — which units are read and how they are pre-clipped
    (:data:`_UNIT_COLUMNS`, :data:`MAX_FAMILY_UNITS`, :func:`_load_units`),
    which facts are read and how (:func:`_load_facts`, its caps,
    :data:`WRITE_ACTIONS`, :func:`_preview_text`, :func:`_structural`) and how
    the prompt is assembled (:func:`prepare`). Pinned to
    :data:`~neura.telemetry.session_digest.PROMPT_VERSION` by ``tests``: an edit
    to any of them must bump the version.
    """
    return fingerprint(
        session_digest,
        _UNIT_COLUMNS,
        MAX_FAMILY_UNITS,
        UNIT_FETCH_CHARS,
        _load_units,
        _load_facts,
        _preview_text,
        _structural,
        _repo_label,
        load_family,
        prepare,
        MAX_PRS,
        MAX_COMMITS,
        MAX_QUESTIONS,
        MAX_FILES,
        QUESTION_PREVIEW_CHARS,
        WRITE_ACTIONS,
    )


# ---------------------------------------------------------------- generate + store


@dataclass
class Generated:
    family: FamilyInput
    result: ChatResult
    model: str


@dataclass
class Prepared:
    family: FamilyInput
    system: str
    user: str
    estimate: int


def prepare(family: FamilyInput) -> Prepared:
    system, user, _ = build_prompt(family.units, family.facts)
    return Prepared(family, system, user, estimate_tokens(system, user) + MAX_OUTPUT_TOKENS)


async def _generate(client: GatewayChatClient, item: Prepared) -> Generated:
    result = await client.complete_json(
        system=item.system,
        user=item.user,
        schema=DIGEST_JSON_SCHEMA,
        schema_name="session_digest",
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    return Generated(item.family, result, result.model or client.model)


_UPSERT_SQL = """
INSERT INTO telemetry_session_digests (
  family_root_session_id, user_id, tool, repo_owner, repo_name, branch,
  title, goal, outcome, decisions, dead_ends, gotchas, artifacts, follow_ups, summary_md,
  model, prompt_version, redaction_version, redaction_hits, input_tokens, output_tokens,
  source_watermark, source_units, source_sessions, source_read_at,
  family_started_at, family_last_activity_at, generated_at
) VALUES (
  $1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11::jsonb, $12::jsonb, $13::jsonb,
  $14::jsonb, $15, $16, $17, $18, $19, $20, $21, $22, $23, $24, $25, $26, $27, clock_timestamp()
)
ON CONFLICT (family_root_session_id) DO UPDATE SET
  user_id = EXCLUDED.user_id, tool = EXCLUDED.tool, repo_owner = EXCLUDED.repo_owner,
  repo_name = EXCLUDED.repo_name, branch = EXCLUDED.branch, title = EXCLUDED.title,
  goal = EXCLUDED.goal, outcome = EXCLUDED.outcome, decisions = EXCLUDED.decisions,
  dead_ends = EXCLUDED.dead_ends, gotchas = EXCLUDED.gotchas, artifacts = EXCLUDED.artifacts,
  follow_ups = EXCLUDED.follow_ups, summary_md = EXCLUDED.summary_md, model = EXCLUDED.model,
  prompt_version = EXCLUDED.prompt_version, redaction_version = EXCLUDED.redaction_version,
  redaction_hits = EXCLUDED.redaction_hits, input_tokens = EXCLUDED.input_tokens,
  output_tokens = EXCLUDED.output_tokens, source_watermark = EXCLUDED.source_watermark,
  source_units = EXCLUDED.source_units, source_sessions = EXCLUDED.source_sessions,
  source_read_at = EXCLUDED.source_read_at, family_started_at = EXCLUDED.family_started_at,
  family_last_activity_at = EXCLUDED.family_last_activity_at, generated_at = EXCLUDED.generated_at
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


async def store_digest(conn: Any, generated: Generated) -> int:
    """Validate, redact and upsert one digest; returns the redaction hits.

    Raises :class:`~neura.telemetry.session_digest.DigestParseError` when the
    answer is unusable (nothing is written).
    """
    family = generated.family
    digest = redact_digest(parse_digest(generated.result.content))
    artifacts = build_artifacts(family.facts)
    page = redact(render_markdown(digest, artifacts))
    hits = digest.redaction_hits + page.hits
    async with conn.transaction():
        await _bound_transaction(conn)
        await conn.execute(
            _UPSERT_SQL,
            family.root_id,
            family.user_id,
            family.tool,
            family.repo_owner,
            family.repo_name,
            family.branch,
            digest.title,
            digest.goal,
            digest.outcome,
            _json(digest.decisions),
            _json(digest.dead_ends),
            _json(digest.gotchas),
            _json(artifacts),
            _json(digest.follow_ups),
            page.text,
            generated.model,
            PROMPT_VERSION,
            REDACTION_VERSION,
            hits,
            generated.result.input_tokens,
            generated.result.output_tokens,
            family.source_watermark,
            family.source_units,
            family.source_sessions,
            family.read_at,
            family.facts.started_at,
            family.facts.last_activity_at,
        )
        await conn.execute(
            "DELETE FROM telemetry_session_digest_state WHERE family_root_session_id = $1::uuid",
            family.root_id,
        )
    return hits


def failure_reason(exc: BaseException) -> str:
    """What is persisted about a failure: never model output or prompt text."""
    if isinstance(exc, DigestParseError):
        return str(exc)
    return safe_error(exc)


async def record_failure(conn: Any, root_id: str, reason: str) -> None:
    async with conn.transaction():
        await _bound_transaction(conn)
        await conn.execute(
            "INSERT INTO telemetry_session_digest_state AS ds "
            "(family_root_session_id, attempts, last_error, last_attempt_at, next_attempt_at) "
            "VALUES ($1::uuid, 1, $2, clock_timestamp(), "
            "clock_timestamp() + make_interval(mins => $3)) "
            "ON CONFLICT (family_root_session_id) DO UPDATE SET attempts = ds.attempts + 1, "
            "last_error = EXCLUDED.last_error, last_attempt_at = EXCLUDED.last_attempt_at, "
            "next_attempt_at = clock_timestamp() + make_interval(mins => "
            "least($4, $3 * power(2, ds.attempts))::int)",
            root_id,
            reason[:500],
            RETRY_BASE_MINUTES,
            MAX_RETRY_MINUTES,
        )


async def _record_failure_safely(conn: Any, root_id: str, reason: str) -> None:
    """:func:`record_failure`, logged rather than raised unless the connection died.

    Its write can hit the same lock timeout as the digest it records; the
    family then stays eligible and is retried next run.
    """
    try:
        await record_failure(conn, root_id, reason)
    except Exception as exc:
        if _is_connection_error(exc):
            raise
        logger.warning(
            "session_digest.record_failure_failed", root=root_id, error=type(exc).__name__
        )


# ---------------------------------------------------------------- upkeep


async def rescrub_stale(conn: Any, limit: int = MAX_RESCRUB_PER_RUN) -> int:
    """Re-redact digests stored under an older redaction version (no model call).

    Each row is its own transaction; one that fails (a lock timeout, a row
    that will not decode) is logged and skipped so it cannot block the run —
    or, coming back first every hour, every run after it. A dead connection
    still ends the run. Returns the rows re-scrubbed.
    """
    rows = await conn.fetch(
        "SELECT family_root_session_id::text AS root, title, goal, decisions, dead_ends, gotchas, "
        "follow_ups, artifacts, summary_md FROM telemetry_session_digests "
        "WHERE redaction_version <> $1 ORDER BY generated_at, family_root_session_id LIMIT $2",
        REDACTION_VERSION,
        limit,
    )
    done = 0
    for row in rows:
        try:
            scrubbed, hits = scrub_stored_digest(dict(row))
            async with conn.transaction():
                await _bound_transaction(conn)
                await conn.execute(
                    "UPDATE telemetry_session_digests SET title = $2, goal = $3, "
                    "summary_md = $4, decisions = $5::jsonb, dead_ends = $6::jsonb, "
                    "gotchas = $7::jsonb, follow_ups = $8::jsonb, redaction_version = $9, "
                    "redaction_hits = redaction_hits + $10, artifacts = $11::jsonb "
                    "WHERE family_root_session_id = $1::uuid",
                    row["root"],
                    scrubbed["title"],
                    scrubbed["goal"],
                    scrubbed["summary_md"],
                    _json(scrubbed["decisions"]),
                    _json(scrubbed["dead_ends"]),
                    _json(scrubbed["gotchas"]),
                    _json(scrubbed["follow_ups"]),
                    REDACTION_VERSION,
                    hits,
                    _json(scrubbed["artifacts"]),
                )
        except Exception as exc:
            if _is_connection_error(exc):
                raise
            logger.warning(
                "session_digest.rescrub_failed", root=row["root"], error=type(exc).__name__
            )
            continue
        done += 1
    return done


async def drop_orphaned(conn: Any) -> int:
    """Delete digests (and failure rows) whose root now sits under another root."""
    async with conn.transaction():
        await _bound_transaction(conn)
        await conn.execute(
            "DELETE FROM telemetry_session_digest_state ds USING telemetry_session_text_state st "
            "WHERE st.session_id = ds.family_root_session_id "
            "AND st.family_root_session_id <> ds.family_root_session_id"
        )
        deleted = await conn.fetch(
            "DELETE FROM telemetry_session_digests d USING telemetry_session_text_state st "
            "WHERE st.session_id = d.family_root_session_id "
            "AND st.family_root_session_id <> d.family_root_session_id "
            "RETURNING d.family_root_session_id"
        )
    return len(deleted)


# ---------------------------------------------------------------- run


@dataclass
class RunResult:
    digested: int = 0
    #: Dry run: families a real run would digest now.
    planned: int = 0
    failed: int = 0
    skipped: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_tokens: int = 0
    redaction_hits: int = 0
    budget_exhausted: bool = False
    #: Families whose call hit a gateway-wide failure (no attempt recorded).
    deferred: int = 0
    #: The gateway-wide failure that stopped the run, if one did.
    gateway_error: str | None = None

    @property
    def stopped(self) -> bool:
        """The budget or a gateway-wide failure ended the run."""
        return self.budget_exhausted or self.gateway_error is not None

    @property
    def status(self) -> str | None:
        """``gateway_unavailable`` / ``budget_exhausted`` when one stopped the run."""
        if self.gateway_error is not None:
            return "gateway_unavailable"
        return "budget_exhausted" if self.budget_exhausted else None

    def as_dict(self) -> dict[str, Any]:
        return {
            "digested": self.digested,
            "planned": self.planned,
            "failed": self.failed,
            "skipped": self.skipped,
            "deferred": self.deferred,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "estimated_tokens": self.estimated_tokens,
            "redaction_hits": self.redaction_hits,
            "budget_exhausted": self.budget_exhausted,
            "gateway_error": self.gateway_error,
        }


async def _attempt(
    client: GatewayChatClient, item: Prepared
) -> tuple[Prepared, Generated | Exception]:
    try:
        return item, await _generate(client, item)
    except Exception as exc:
        return item, exc


def _charge(item: Prepared, tokens: int, maybe_billed_attempts: int) -> int:
    """What one call costs the ledger: the gateway's usage, plus the estimate for
    every attempt that may have been billed without reporting any."""
    return tokens + item.estimate * maybe_billed_attempts


async def _settle(
    conn: Any, item: Prepared, outcome: Generated | Exception, result: RunResult, day: str
) -> None:
    """Settle one call's reservation, then store its digest or record its failure."""
    root_id = item.family.root_id
    if isinstance(outcome, Exception):
        billed_in = billed_out = attempts = 0
        if isinstance(outcome, GatewayChatError):
            billed_in, billed_out = outcome.input_tokens, outcome.output_tokens
            attempts = outcome.maybe_billed_attempts
        result.input_tokens += billed_in
        result.output_tokens += billed_out
        charged = _charge(item, billed_in + billed_out, attempts)
        await add_spend(conn, charged - item.estimate, reserved_on=day)
        reason = failure_reason(outcome)
        if isinstance(outcome, GatewayChatError) and outcome.gateway_unavailable:
            # The key, the model or the gateway — not this family. Recording it
            # would exclude every family after MAX_ATTEMPTS outage hours.
            result.deferred += 1
            result.gateway_error = reason
            logger.warning("session_digest.gateway_unavailable", root=root_id, reason=reason)
            return
        await _record_failure_safely(conn, root_id, reason)
        result.failed += 1
        logger.warning("session_digest.generate_failed", root=root_id, reason=reason)
        return
    usage = outcome.result
    result.input_tokens += usage.input_tokens
    result.output_tokens += usage.output_tokens
    charged = _charge(item, usage.input_tokens + usage.output_tokens, usage.maybe_billed_attempts)
    await add_spend(conn, charged - item.estimate, reserved_on=day)
    try:
        result.redaction_hits += await store_digest(conn, outcome)
    except Exception as exc:
        # A dead connection ends the run; anything else (an unusable answer, a
        # lock timeout on the write, the root deleted meanwhile) belongs to
        # this family and backs it off.
        if _is_connection_error(exc):
            raise
        reason = (
            failure_reason(exc)
            if isinstance(exc, DigestParseError)
            else f"store failed: {type(exc).__name__}"
        )
        await _record_failure_safely(conn, root_id, reason)
        result.failed += 1
        logger.warning("session_digest.store_failed", root=root_id, reason=reason)
        return
    result.digested += 1


async def _process_batch(
    conn: Any,
    client: GatewayChatClient | None,
    batch: Sequence[Candidate],
    result: RunResult,
    *,
    budget_tokens: int,
    dry_run: bool,
) -> bool:
    """Digest one batch; ``False`` once the token budget or the gateway stops the run.

    The batch's estimate is reserved in the ledger before any call goes out;
    each call settles its own reservation as it completes (the calls run
    concurrently, the bookkeeping one at a time on ``conn``). If the batch is
    cancelled the calls still in flight are cancelled and keep their
    reservation.
    """
    prepared: list[Prepared] = []
    for cand in batch:
        family = await load_family(conn, cand.root_id)
        if family is None or not family.units:
            result.skipped += 1
            continue
        prepared.append(prepare(family))
    if not prepared:
        return True
    if dry_run:
        result.estimated_tokens += sum(p.estimate for p in prepared)
        result.planned += len(prepared)
        return True
    day, spent = await spent_today(conn)
    affordable: list[Prepared] = []
    for item in prepared:
        if spent + item.estimate > budget_tokens:
            result.budget_exhausted = True
            break
        spent += item.estimate
        affordable.append(item)
    if not affordable:
        return False
    assert client is not None
    reserved = sum(p.estimate for p in affordable)
    result.estimated_tokens += reserved
    await add_spend(conn, reserved, calls=0)
    tasks = [asyncio.ensure_future(_attempt(client, item)) for item in affordable]
    try:
        for next_done in asyncio.as_completed(tasks):
            item, outcome = await next_done
            await _settle(conn, item, outcome, result, day)
    finally:
        for task in tasks:
            task.cancel()
    return not result.stopped


async def _drive(
    conn: Any,
    client: GatewayChatClient | None,
    *,
    idle_minutes: int,
    budget_tokens: int,
    max_digests: int,
    deadline: float | None,
    dry_run: bool,
    regenerate: bool,
    retry_failed: bool = False,
    progress: Callable[[RunResult], None] | None = None,
) -> tuple[RunResult, bool]:
    """Page through candidates and digest them; ``(result, stopped early)``.

    "Stopped early" means eligible families may remain: the deadline, the
    token budget, a gateway-wide failure or ``max_digests`` ended the walk
    before the candidates did.
    """
    result = RunResult()
    after: tuple[datetime, str] | None = None
    started = 0
    page_size = CANDIDATE_PAGE
    while True:
        page = await list_candidates(
            conn,
            idle_minutes=idle_minutes,
            limit=page_size,
            after=after,
            regenerate=regenerate,
            retry_failed=retry_failed,
        )
        if not page:
            return result, False
        last = page[-1]
        after = (last.last_activity_at, last.root_id) if last.last_activity_at else None
        more_pages = after is not None and len(page) == page_size
        ready = await filter_caught_up(conn, page)
        for i in range(0, len(ready), CONCURRENCY):
            if deadline is not None and time.monotonic() >= deadline:
                return result, True
            batch = ready[i : i + CONCURRENCY][: max_digests - started]
            started += len(batch)
            if not await _process_batch(
                conn, client, batch, result, budget_tokens=budget_tokens, dry_run=dry_run
            ):
                return result, True
            if progress is not None:
                progress(result)
            if started >= max_digests:
                return result, more_pages or i + len(batch) < len(ready)
        if not more_pages:
            return result, False


async def run_incremental(
    conn: Any,
    client: GatewayChatClient,
    *,
    idle_minutes: int,
    budget_tokens: int,
    max_digests: int = MAX_DIGESTS_PER_RUN,
    budget_seconds: float = INCREMENTAL_BUDGET_SECONDS,
) -> dict[str, Any]:
    """Upkeep, then digest up to ``max_digests`` eligible families."""
    if not await try_lock(conn):
        return {"status": "locked"}
    started = time.monotonic()
    try:
        rescrubbed = await rescrub_stale(conn)
        orphaned = await drop_orphaned(conn)
        result, stopped = await _drive(
            conn,
            client,
            idle_minutes=idle_minutes,
            budget_tokens=budget_tokens,
            max_digests=max_digests,
            deadline=started + budget_seconds,
            dry_run=False,
            regenerate=False,
        )
        day, spent = await spent_today(conn)
        stats = {
            "status": result.status or ("partial" if stopped else "completed"),
            **result.as_dict(),
            "rescrubbed": rescrubbed,
            "orphaned_deleted": orphaned,
            "spent_today": spent,
            "day": day,
            "budget_tokens": budget_tokens,
            "prompt_version": PROMPT_VERSION,
            "elapsed_seconds": round(time.monotonic() - started, 1),
        }
        await put_state(conn, STATE_LAST_RUN, await db_now(conn), stats)
        logger.info("session_digest.incremental.done", **stats)
        return stats
    finally:
        await _release(conn)


async def run_backfill(
    conn: Any,
    client: GatewayChatClient | None,
    *,
    idle_minutes: int,
    budget_tokens: int,
    limit: int | None = None,
    dry_run: bool = False,
    regenerate: bool = False,
    retry_failed: bool = False,
    progress: Callable[[RunResult], None] | None = None,
) -> dict[str, Any]:
    """Digest every eligible family (or ``limit`` of them), newest activity first.

    ``dry_run`` builds every prompt and reports the estimated token cost
    without calling the model or writing anything (``client`` may be
    ``None``). ``regenerate`` also re-digests families whose digest came from
    another :data:`~neura.telemetry.session_digest.PROMPT_VERSION`;
    ``retry_failed`` includes families in failure backoff or past
    :data:`MAX_ATTEMPTS` (each failure still backs them off again). The daily
    token budget applies (pass a larger ``budget_tokens`` deliberately for a
    one-off backfill); a run it stops reports ``budget_exhausted`` and the
    next run continues — digested families are no longer eligible.
    """
    if not dry_run and client is None:
        raise ValueError("a client is required unless dry_run")
    if not await try_lock(conn):
        return {"status": "locked"}
    started = time.monotonic()
    try:
        rescrubbed = 0 if dry_run else await rescrub_stale(conn)
        orphaned = 0 if dry_run else await drop_orphaned(conn)
        result, stopped = await _drive(
            conn,
            client,
            idle_minutes=idle_minutes,
            budget_tokens=budget_tokens,
            max_digests=limit if limit is not None else 1 << 30,
            deadline=None,
            dry_run=dry_run,
            regenerate=regenerate,
            retry_failed=retry_failed,
            progress=progress,
        )
        day, spent = await spent_today(conn)
        stats = {
            "status": result.status or "completed",
            "mode": "dry_run" if dry_run else ("regenerate" if regenerate else "backfill"),
            **result.as_dict(),
            "limited": stopped and not result.stopped,
            "rescrubbed": rescrubbed,
            "orphaned_deleted": orphaned,
            "spent_today": spent,
            "day": day,
            "budget_tokens": budget_tokens,
            "prompt_version": PROMPT_VERSION,
            "elapsed_seconds": round(time.monotonic() - started, 1),
        }
        logger.info("session_digest.backfill.done", **stats)
        return stats
    finally:
        await _release(conn)
