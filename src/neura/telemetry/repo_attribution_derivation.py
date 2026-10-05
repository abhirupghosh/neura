"""Attribute session families to repositories with jev (telemetry migration 028).

The question, the state and the decision rule live in
:mod:`neura.telemetry.repo_attribution`; this module picks the families, reads
their evidence, calls jev and writes the answer. Every function takes an
``asyncpg`` connection on the telemetry pool, the contract of
:mod:`neura.telemetry.session_digest_derivation`, whose eligibility, catch-up
check, bounded reads and spend ledger it reuses.

**Eligible families** — the digest's (:func:`list_candidates`): a final
(``root_complete``) human-driven root, not classed headless or a subagent
(:data:`~neura.telemetry.session_digest_rules.EXCLUDED_CLASSES`; a headless
run *spawned under* a human family is part of it), idle for
``TELEMETRY_REPO_INFERENCE_IDLE_MINUTES``, every member projected under the
current L1 rule version with no failed member and caught up to its newest
event (never inferred from half a family's text), out of failure backoff, and
not yet answered under the current question set
(:data:`~neura.telemetry.repo_attribution.QUESTION_SET_KEY`) — or holding L1
text past the stored answer's ``source_watermark`` / ``source_units``. So a
family is asked once per question-set version and again only when new text
arrives: never twice for the same input. Families never asked come first,
then those with a member still lacking a repository, newest first.

**What counts as lacking a repository** (:func:`slot_sql` / :func:`is_slot`):
no repository, a ``jev`` one, or a deterministic one that names no catalog
repository (:mod:`neura.telemetry.repo_catalog`: ``workspace``,
``worksheets``) and was not verified by git (``git_remote`` /
``git_context`` values, and a touched path one of the host's git roots names,
are kept even outside the catalog — the catalog is stale then, not the
evidence). A catalog repository under another spelling
(``neura-worktrees``) is a repository: :func:`run_normalize_steps` moves it
onto the catalog name, no model call.

**Writes — never over evidence** (:func:`apply_decision`, one short
transaction per family). The *slots* are the family's sessions lacking a
repository as above (every deterministic catalog source outranks ``jev``,
:data:`~neura.telemetry.repo_derivation.REPO_SOURCE_RANKS`): they get the
primary with ``repo_source='jev'`` (or lose a ``jev`` value a newer answer no
longer supports; a non-catalog value stays when the answer is ``none``). A
replaced non-catalog value is recorded in the inference row's
``decision.replaced`` (kept across re-inferences) and its ``primary`` fan-out
row is kept as an ``extra`` record the readers hide. The *targets* are the
slots plus the root: each gets a
``telemetry_session_repos`` row per secondary (``role='secondary'``,
``source='jev'``, ``confidence``) — and the primary as a secondary when the
target's own repository is a different, deterministic one. Every earlier
``jev`` row in the family is dropped first (a member that has since gained a
deterministic repository keeps none of an older answer); a row any other
source wrote is never removed or duplicated, and changed only as above (a
replaced value's row becomes ``extra``; a ``jev`` row for a repository that
already has one is skipped). The family's digest takes the
root's new repository when it had none, and follows a ``jev`` one, cleared
included. Rows are locked ``FOR UPDATE`` first, so live ingest — whose rank
arbitration replaces ``jev`` with any git or catalog answer (never with a
launch-directory or touched-path name outside the catalog) — either waits for
this transaction or has already won.

**Spend.** At most ``max_families`` per run, :data:`CONCURRENCY` calls at a
time, a wall-clock budget for the hourly job, and a daily token cap
(``TELEMETRY_REPO_INFERENCE_DAILY_TOKEN_BUDGET``, UTC day, jev input tokens)
on its own ledger (:data:`STATE_DAILY_SPEND`) that the backfill shares. A
batch's estimate is reserved before its calls go out and each answered call
settles to what the gateway reported; a failed call keeps its reservation.

**Failures.** The key, account or model refused (401 / 402 / 403 / 404, a
non-ZDR route): nobody's fault, nothing recorded, the run stops
(``gateway_unavailable``). Retries ran out on a 429: the family is deferred
(:data:`DEFER_BASE_MINUTES`, no attempt counted) and the run stops. Retries ran
out on 5xx / transport errors for two or more families of a batch none of
which was answered: deferred alike, run stops. Anything else is the family's:
``attempts`` + 1 with exponential backoff (:data:`RETRY_BASE_MINUTES`), and
the hourly job gives up after :data:`MAX_ATTEMPTS` until the family has new
activity (``--retry-failed`` tries again). A failed re-inference keeps the
previous answer.

**Upkeep, every run, no model calls.** A ``confidence`` left on a fan-out row
a deterministic source has since taken over is cleared, and inference rows
whose root has become another session's child are deleted (the new root's
family is inferred instead). While inference is enabled the hourly run then
normalizes catalog spellings (:func:`run_normalize_steps`, bounded by
:data:`MAX_NORMALIZE_PER_RUN` and :data:`NORMALIZE_BUDGET_SECONDS`) before it
infers.

Drivers: :func:`run_incremental` (hourly arq cron, behind
``TELEMETRY_ROLLUPS_ENABLED`` and ``TELEMETRY_REPO_INFERENCE_ENABLED``),
:func:`run_backfill`, :func:`run_normalize`, :func:`run_evaluate` and
:func:`rescore` (``scripts/backfill_session_repo_attribution.py``). All but
:func:`rescore` hold one advisory lock.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

import asyncpg
import structlog

from neura.db.repositories.telemetry_repo import sync_primary_session_repo_sql
from neura.telemetry import repo_attribution as ra
from neura.telemetry.git_context import GitContextRoot, RootIndex
from neura.telemetry.jev import JevClient, JevError, JevResult, safe_error
from neura.telemetry.productivity_derivation import db_now, put_state
from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.repo_catalog import (
    CatalogRepo,
    build_catalog,
    canonical_name_sql,
    canonicalize,
    is_canonical_sql,
)
from neura.telemetry.repo_derivation import (
    REPO_SOURCE_GIT_CONTEXT,
    REPO_SOURCE_GIT_REMOTE,
    REPO_SOURCE_JEV,
    derive_repo_from_cwd,
    repo_locator_from_path,
)
from neura.telemetry.session_digest import DigestUnit
from neura.telemetry.session_digest_derivation import (
    _bounded_read,
    _load_units,
    add_spend,
    family_index_ready,
    filter_caught_up,
    spent_today,
)
from neura.telemetry.session_digest_rules import (
    EXCLUDED_CLASSES,
    excluded_root_sql,
    has_human_sql,
)
from neura.telemetry.session_text import RULE_VERSION
from neura.telemetry.session_text_derivation import (
    bound_write_transaction,
    is_connection_error,
)

logger = structlog.get_logger(__name__)

LOCK_KEY = "neura.repo_inference"
#: ``{"day": "YYYY-MM-DD", "tokens": n, "calls": n}`` — today's jev input tokens (UTC).
STATE_DAILY_SPEND = "repo_inference.daily_spend"
STATE_LAST_RUN = "repo_inference.last_run"
#: jev calls in flight at once (the client bounds itself at 8).
CONCURRENCY = 8
#: Families one hourly run infers (``TELEMETRY_REPO_INFERENCE_MAX_FAMILIES``).
MAX_FAMILIES_PER_RUN = 200
CANDIDATE_PAGE = 200
#: Wall-clock budget of an hourly run, under the cron's 1800 s timeout; one
#: batch (each call at most ~4 attempts × 30 s) fits in the remaining slack.
INCREMENTAL_BUDGET_SECONDS = 900.0
READ_MARGIN = timedelta(minutes=5)
RETRY_BASE_MINUTES = 60
MAX_RETRY_MINUTES = 24 * 60
DEFER_BASE_MINUTES = 30
MAX_ATTEMPTS = 6
#: Evidence rows read per family, per kind.
MAX_REFS = 12
MAX_ATTRIBUTED = 20
MAX_TOUCH_ROWS = 400
MAX_GIT_ROOTS = 5000
OWNER_HISTORY_ROWS = 40
#: Repo sources that make a root's label trustworthy for ``--evaluate``.
STRONG_SOURCES = ("git_remote", "git_context")
WRITE_ACTIONS = frozenset({"edit", "write", "patch", "create", "delete", "rename"})
_ACTION_ORDER = {"write": 0, "edit": 0, "patch": 0, "create": 0, "delete": 1, "rename": 1}
#: Error types that mean the key, the account or the model — not the request.
_UNAVAILABLE_TYPES = frozenset(
    {
        "authentication_error",
        "invalid_api_key",
        "permission_denied",
        "model_not_found",
        "not_found",
    }
)
_UNAVAILABLE_STATUSES = frozenset({401, 402, 403, 404})
_TRANSIENT_STATUSES = frozenset({500, 502, 503, 504})


# ---------------------------------------------------------------- locking


async def try_lock(conn: Any) -> bool:
    return bool(await conn.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", LOCK_KEY))


async def _release(conn: Any) -> None:
    try:
        await conn.execute("SELECT pg_advisory_unlock(hashtext($1))", LOCK_KEY)
    except Exception:
        logger.warning("repo_inference.unlock_failed", exc_info=True)


# ---------------------------------------------------------------- slots

#: Sources that verified the repository with git itself. A value from one of
#: these is never replaced by jev, even when the catalog does not list it
#: (the catalog is stale, not the evidence): it reads as "unattributed" until
#: the repository is added to :data:`~neura.telemetry.repo_catalog.CATALOG`.
GIT_VERIFIED_SOURCES = (REPO_SOURCE_GIT_REMOTE, REPO_SOURCE_GIT_CONTEXT)


def root_named_sql(alias: str = "s") -> str:
    """SQL: a git root stored for the session's host names its repository.

    Ingest's ``verified_identities`` check, per row: such a value — a
    ``git_context`` one, or a touched path git verified (stored as
    ``file_paths``) — is git's own answer, and ingest and the git-context
    sweep write git's spelling of it back whenever it differs.
    """
    return (
        "EXISTS (SELECT 1 FROM telemetry_git_contexts g "
        "JOIN telemetry_devices d ON d.user_id = g.user_id AND d.hostname = g.hostname "
        f"WHERE d.id = {alias}.device_id AND d.user_id = {alias}.user_id "
        f"AND g.repo_name = {alias}.repo_name "
        f"AND g.repo_owner IS NOT DISTINCT FROM {alias}.repo_owner)"
    )


def slot_sql(alias: str = "s") -> str:
    """SQL: the session's repository is jev's to fill (or replace).

    Empty, jev's own, or a deterministic value that names no catalog
    repository (``workspace``, ``worksheets``) and was not verified by git
    (neither a git source nor named by one of the host's git roots).
    :func:`is_slot` is the Python twin.
    """
    return (
        f"({alias}.repo_name IS NULL OR {alias}.repo_source = '{REPO_SOURCE_JEV}' "
        f"OR (NOT {is_canonical_sql(f'{alias}.repo_name')} "
        f"AND {alias}.repo_source IS DISTINCT FROM '{REPO_SOURCE_GIT_REMOTE}' "
        f"AND {alias}.repo_source IS DISTINCT FROM '{REPO_SOURCE_GIT_CONTEXT}' "
        f"AND NOT {root_named_sql(alias)}))"
    )


def is_slot(repo_name: str | None, repo_source: str | None, *, root_named: bool = False) -> bool:
    """Python twin of :func:`slot_sql` for a row already read.

    ``root_named``: :func:`root_named_sql` for the row (read with it).
    """
    if repo_name is None or repo_source == REPO_SOURCE_JEV:
        return True
    return (
        canonicalize(None, repo_name) is None
        and repo_source not in GIT_VERIFIED_SOURCES
        and not root_named
    )


# ---------------------------------------------------------------- candidates


@dataclass(frozen=True)
class FamilyCandidate:
    root_id: str
    last_activity_at: datetime | None
    #: Never answered under the current question set.
    fresh: bool = False
    #: A member has no repository, a ``jev`` one, or a non-catalog one jev may replace.
    needs_repo: bool = False


Cursor = tuple[bool, bool, datetime, str]

_CANDIDATES_SQL = """
WITH touched AS (
  SELECT st.family_root_session_id AS root
  FROM telemetry_session_text_state st
  LEFT JOIN telemetry_session_repo_inference i
    ON i.family_root_session_id = st.family_root_session_id AND i.question_set_version = $1
  WHERE i.family_root_session_id IS NULL
     OR i.inferred_at IS NULL
     OR st.projected_at > i.source_read_at - $2::interval
  GROUP BY 1
)
SELECT c.root::text AS root, f.last_activity_at, f.needs_repo,
       (i.inferred_at IS NULL) AS fresh
FROM touched c
JOIN telemetry_session_text_state rs
  ON rs.session_id = c.root AND rs.family_root_session_id = c.root AND rs.root_complete
LEFT JOIN telemetry_session_repo_inference i
  ON i.family_root_session_id = c.root AND i.question_set_version = $1
CROSS JOIN LATERAL (
  SELECT greatest(
           max(s.last_event_at),
           (SELECT max(t.occurred_at) FROM telemetry_session_text t
            WHERE t.family_root_session_id = c.root)
         ) AS last_activity_at,
         bool_or(st.last_error IS NOT NULL OR st.rule_version <> $3) AS unsettled,
         bool_or({slot}) AS needs_repo
  FROM telemetry_session_text_state st
  JOIN telemetry_sessions s ON s.id = st.session_id
  WHERE st.family_root_session_id = c.root
) f
WHERE NOT f.unsettled
  AND f.last_activity_at < $4
  AND ($5 OR i.family_root_session_id IS NULL
       OR (i.attempts < $6 AND i.next_attempt_at <= clock_timestamp())
       OR f.last_activity_at > i.last_attempt_at)
  AND NOT {excluded}
  AND {has_human}
  AND (NOT $8 OR f.needs_repo)
  AND (i.inferred_at IS NULL
       OR EXISTS (SELECT 1 FROM telemetry_session_text t
                  WHERE t.family_root_session_id = c.root
                    AND t.occurred_at > coalesce(i.source_watermark, '-infinity'))
       OR (SELECT count(*) FROM telemetry_session_text t
           WHERE t.family_root_session_id = c.root) > i.source_units)
  AND ($9::timestamptz IS NULL
       OR ((i.inferred_at IS NULL), f.needs_repo, f.last_activity_at, c.root)
          < ($10::boolean, $11::boolean, $9::timestamptz, $12::uuid))
ORDER BY (i.inferred_at IS NULL) DESC, f.needs_repo DESC, f.last_activity_at DESC, c.root DESC
LIMIT $13
""".format(
    slot=slot_sql("s"),
    excluded=excluded_root_sql("c.root", "$7"),
    has_human=has_human_sql("c.root"),
)


async def list_candidates(
    conn: Any,
    *,
    idle_minutes: int,
    limit: int | None = None,
    after: Cursor | None = None,
    retry_failed: bool = False,
    only_unattributed: bool = False,
) -> list[FamilyCandidate]:
    """Eligible families, never-asked first, then unattributed, then newest (bounded read)."""
    async with _bounded_read(conn):
        cutoff = await db_now(conn) - timedelta(minutes=idle_minutes)
        rows = await conn.fetch(
            _CANDIDATES_SQL,
            ra.QUESTION_SET_KEY,
            READ_MARGIN,
            RULE_VERSION,
            cutoff,
            retry_failed,
            MAX_ATTEMPTS,
            list(EXCLUDED_CLASSES),
            only_unattributed,
            after[2] if after else None,
            after[0] if after else None,
            after[1] if after else None,
            after[3] if after else None,
            limit if limit is not None else CANDIDATE_PAGE,
        )
    return [
        FamilyCandidate(r["root"], r["last_activity_at"], bool(r["fresh"]), bool(r["needs_repo"]))
        for r in rows
    ]


# ---------------------------------------------------------------- catalog


async def load_catalog(conn: Any) -> dict[str, CatalogRepo]:
    """Every repository a session is deterministically attributed to (bounded read)."""
    async with _bounded_read(conn):
        rows = await conn.fetch(
            "SELECT repo_owner, repo_name, count(DISTINCT session_id)::int AS n "
            "FROM telemetry_session_repos WHERE source IS DISTINCT FROM $1 GROUP BY 1, 2",
            REPO_SOURCE_JEV,
        )
    return build_catalog((r["repo_owner"], r["repo_name"], r["n"]) for r in rows)


class OwnerHistory:
    """Each owner's most-used catalog repositories, read once per run."""

    def __init__(self, catalog: dict[str, CatalogRepo]) -> None:
        self.catalog = catalog
        self._cache: dict[str, list[str]] = {}

    async def top(self, conn: Any, user_id: str) -> list[str]:
        if user_id in self._cache:
            return self._cache[user_id]
        rows = await conn.fetch(
            "SELECT r.repo_owner, r.repo_name, count(*)::int AS n "
            "FROM telemetry_session_repos r JOIN telemetry_sessions s ON s.id = r.session_id "
            "WHERE s.user_id = $1 AND r.source IS DISTINCT FROM $2 "
            "GROUP BY 1, 2 ORDER BY n DESC, 2 LIMIT $3",
            user_id,
            REPO_SOURCE_JEV,
            OWNER_HISTORY_ROWS,
        )
        counts: Counter[str] = Counter()
        for r in rows:
            ref = ra.RepoRef.parse(r["repo_name"], r["repo_owner"])
            if ref is not None and ref.key in self.catalog:
                counts[ref.key] += int(r["n"])
        top = [key for key, _ in counts.most_common(ra.OWNER_TOP_REPOS)]
        self._cache[user_id] = top
        return top


# ---------------------------------------------------------------- evidence


def _ref(value: str | None, owner: str | None = None) -> ra.RepoRef | None:
    return ra.RepoRef.parse(value, owner)


def _path_hits(
    rows: Sequence[Any], roots: RootIndex
) -> tuple[list[ra.PathHit], dict[str, tuple[GitContextRoot, int]]]:
    """Touched paths grouped per path (strongest action, summed counts), and git-root hits."""
    grouped: dict[str, list[Any]] = {}
    root_hits: dict[str, tuple[GitContextRoot, int]] = {}
    for r in rows:
        namespace = r["namespace"] or ""
        if namespace.startswith("memory"):
            continue
        path_abs = r["path_abs"] or ""
        display = path_abs or (f"{namespace}:{r['locator']}" if namespace else r["locator"])
        if not display:
            continue
        repo: ra.RepoRef | None = None
        if path_abs:
            hit = roots.match(path_abs) if roots else None
            if hit is not None:
                prev = root_hits.get(hit.root_path)
                root_hits[hit.root_path] = (hit, (prev[1] if prev else 0) + int(r["n"]))
                if hit.repo_name:
                    repo = _ref(hit.repo_name, hit.repo_owner)
            if repo is None:
                located = repo_locator_from_path(path_abs)
                if located is not None:
                    repo = _ref(located[0])
        if repo is None and namespace:
            repo = _ref(namespace)
        entry = grouped.setdefault(display, [repo, r["action"], 0])
        entry[2] += int(r["n"])
        if entry[0] is None:
            entry[0] = repo
        if _ACTION_ORDER.get(r["action"], 2) < _ACTION_ORDER.get(entry[1], 2):
            entry[1] = r["action"]
    hits = [
        ra.PathHit(path=display, repo=repo, action=action, count=count)
        for display, (repo, action, count) in grouped.items()
    ]
    hits.sort(key=lambda h: (h.action not in WRITE_ACTIONS, -h.count, h.path))
    return hits[: ra.MAX_EVIDENCE_PATHS], root_hits


async def _read_evidence(conn: Any, root_id: str) -> ra.FamilyEvidence | None:
    read_at = await db_now(conn)
    members = await conn.fetch(
        "SELECT s.id::text AS id, s.user_id, s.tool, s.cwd, s.repo_owner, s.repo_name, "
        "s.repo_source, s.device_id::text AS device_id "
        "FROM telemetry_session_text_state st JOIN telemetry_sessions s ON s.id = st.session_id "
        "WHERE st.family_root_session_id = $1::uuid ORDER BY s.id",
        root_id,
    )
    root = next((m for m in members if m["id"] == root_id), None)
    if root is None:
        return None
    ids = [m["id"] for m in members]
    span = await conn.fetchrow(
        "SELECT count(*)::int AS units, min(occurred_at) AS first_at, max(occurred_at) AS last_at "
        "FROM telemetry_session_text WHERE family_root_session_id = $1::uuid",
        root_id,
    )
    total = int(span["units"] or 0)
    units: list[DigestUnit]
    units, unloaded, _ = await _load_units(conn, root_id, total)

    cwds: list[str] = []
    cwd_repos: list[ra.RepoRef] = []
    for m in members:
        cwd = (m["cwd"] or "").strip()
        if cwd and cwd not in cwds:
            cwds.append(cwd)
            name, _branch = derive_repo_from_cwd(cwd)
            ref = _ref(name)
            if ref is not None and ref not in cwd_repos:
                cwd_repos.append(ref)

    devices = sorted({m["device_id"] for m in members if m["device_id"]})
    roots = RootIndex([])
    if devices:
        root_rows = await conn.fetch(
            "SELECT g.root_path, g.repo_owner, g.repo_name, g.branch "
            "FROM telemetry_git_contexts g "
            "JOIN telemetry_devices d ON d.user_id = g.user_id AND d.hostname = g.hostname "
            "WHERE d.id = ANY($1::uuid[]) ORDER BY length(g.root_path) DESC LIMIT $2",
            devices,
            MAX_GIT_ROOTS,
        )
        roots = RootIndex(
            GitContextRoot(r["root_path"], r["repo_owner"], r["repo_name"], r["branch"])
            for r in root_rows
        )

    attributed_rows = await conn.fetch(
        "SELECT repo_owner, repo_name, source, count(*)::int AS n FROM telemetry_session_repos "
        "WHERE session_id = ANY($1::uuid[]) AND source IS DISTINCT FROM $2 "
        "GROUP BY 1, 2, 3 ORDER BY n DESC, 2 LIMIT $3",
        ids,
        REPO_SOURCE_JEV,
        MAX_ATTRIBUTED,
    )
    attributed: list[tuple[ra.RepoRef, str]] = []
    for r in attributed_rows:
        ref = _ref(r["repo_name"], r["repo_owner"])
        if ref is not None and all(ref.key != a.key for a, _ in attributed):
            attributed.append((ref, r["source"] or "legacy"))
    prs = await conn.fetch(
        "SELECT repo_owner, repo_name, pr_number FROM telemetry_session_prs "
        "WHERE session_id = ANY($1::uuid[]) GROUP BY 1, 2, 3 "
        "ORDER BY min(first_seen_at), 1, 2, 3 LIMIT $2",
        ids,
        MAX_REFS,
    )
    commits = await conn.fetch(
        "SELECT repo_full_name, short_sha, min(branch) AS branch "
        "FROM telemetry_session_commits WHERE session_id = ANY($1::uuid[]) "
        "GROUP BY 1, 2 ORDER BY min(first_seen_at), 2 LIMIT $2",
        ids,
        MAX_REFS,
    )
    branches = await conn.fetch(
        "SELECT branch, repo_full_name FROM telemetry_session_branches "
        "WHERE session_id = ANY($1::uuid[]) GROUP BY 1, 2 ORDER BY min(first_seen_at), 1 LIMIT $2",
        ids,
        MAX_REFS,
    )
    window_lo = span["first_at"] - timedelta(days=1) if span["first_at"] else None
    window_hi = span["last_at"] + timedelta(days=1) if span["last_at"] else None
    touches = await conn.fetch(
        "SELECT coalesce(extras->>'path_abs', '') AS path_abs, namespace, locator, action, "
        "count(*)::int AS n FROM telemetry_fact_knowledge_touch "
        "WHERE session_id = ANY($1::uuid[]) AND kind = 'file' "
        "AND ($2::timestamptz IS NULL OR occurred_at >= $2) "
        "AND ($3::timestamptz IS NULL OR occurred_at <= $3) "
        "GROUP BY 1, 2, 3, 4 ORDER BY n DESC, 3 LIMIT $4",
        ids,
        window_lo,
        window_hi,
        MAX_TOUCH_ROWS,
    )
    paths, touched_roots = _path_hits(touches, roots)
    git_roots: list[ra.GitRootHit] = []
    for cwd in cwds:
        hit = roots.match(cwd) if roots else None
        if hit is not None and all(g.root != hit.root_path for g in git_roots):
            git_roots.append(
                ra.GitRootHit(hit.root_path, _ref(hit.repo_name, hit.repo_owner), hit.branch, True)
            )
    for root_path, (hit, count) in sorted(touched_roots.items(), key=lambda kv: -kv[1][1]):
        if all(g.root != root_path for g in git_roots):
            git_roots.append(
                ra.GitRootHit(
                    root_path, _ref(hit.repo_name, hit.repo_owner), hit.branch, False, count
                )
            )
    # The digest prompt is handed every member's repository and fan-out row
    # as fact, jev's included, so once the family holds a jev answer its
    # digest may restate that answer: it is not independent evidence then.
    digest = None
    if not any(m["repo_source"] == REPO_SOURCE_JEV for m in members) and not await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM telemetry_session_repos "
        "WHERE session_id = ANY($1::uuid[]) AND source = $2)",
        ids,
        REPO_SOURCE_JEV,
    ):
        digest = await conn.fetchrow(
            "SELECT title, goal FROM telemetry_session_digests "
            "WHERE family_root_session_id = $1::uuid AND redaction_version = $2",
            root_id,
            REDACTION_VERSION,
        )
    return ra.FamilyEvidence(
        root_id=root_id,
        user_id=root["user_id"],
        tool=root["tool"],
        session_count=len(members),
        cwds=cwds,
        cwd_repos=cwd_repos,
        git_roots=git_roots[: ra.MAX_EVIDENCE_REFS],
        prs=[
            (ref, int(r["pr_number"]))
            for r in prs
            if (ref := _ref(r["repo_name"], r["repo_owner"])) is not None
        ],
        commits=[(_ref(r["repo_full_name"]), r["short_sha"], r["branch"]) for r in commits],
        branches=[(r["branch"], _ref(r["repo_full_name"])) for r in branches],
        attributed=attributed,
        paths=paths,
        digest_title=digest["title"] if digest else None,
        digest_goal=digest["goal"] if digest else None,
        units=units,
        unloaded=unloaded,
        source_watermark=span["last_at"],
        source_units=total,
        read_at=read_at,
    )


async def load_evidence(conn: Any, root_id: str) -> ra.FamilyEvidence | None:
    """The family's evidence and L1 text; ``None`` when the root is gone (bounded read)."""
    async with _bounded_read(conn):
        return await _read_evidence(conn, root_id)


# ---------------------------------------------------------------- prepare


@dataclass
class Prepared:
    evidence: ra.FamilyEvidence
    state: ra.State
    candidates: list[ra.Candidate]
    questions: Any
    estimate: int


async def prepare(
    conn: Any,
    evidence: ra.FamilyEvidence,
    catalog: dict[str, CatalogRepo],
    history: OwnerHistory,
    *,
    blind: bool = False,
) -> Prepared:
    state = ra.build_state(evidence, blind=blind)
    mention_text = state.transcript
    if not blind:
        mention_text = "\n".join(
            [evidence.digest_title or "", evidence.digest_goal or "", state.transcript]
        )
    candidates = ra.select_candidates(
        evidence,
        catalog,
        await history.top(conn, evidence.user_id),
        text=mention_text,
        blind=blind,
    )
    qs = ra.question_set(candidates)
    return Prepared(evidence, state, candidates, qs, ra.estimate_tokens(state.text, qs))


# ---------------------------------------------------------------- writes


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

# The replaced value's own ``primary`` fan-out row (``workspace``, from the
# cwd heuristic) is kept as an ``extra`` record rather than deleted: it is
# still what the evidence said, and the readers hide non-catalog names.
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
    """SQL: two name columns name the same catalog repository.

    Ingest stores a former name or a worktree container (``pepper``,
    ``neura-worktrees``) as written while jev answers with the catalog
    name, so fan-out de-duplication compares canonical names.
    """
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
  -- A root with no repository can only mean jev's answer was cleared
  -- (deterministic sources never write NULL), so the digest follows it.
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
  -- The values jev replaced survive a re-inference (the slot then holds jev's
  -- own answer, so a later answer has nothing new to record for it).
  decision = EXCLUDED.decision || jsonb_build_object('replaced',
    coalesce(i.decision -> 'replaced', '[]'::jsonb)
    || coalesce(EXCLUDED.decision -> 'replaced', '[]'::jsonb)),
  last_attempt_at = EXCLUDED.last_attempt_at, next_attempt_at = EXCLUDED.next_attempt_at
"""


def _owner(repo: CatalogRepo) -> str | None:
    return repo.owner or None


@dataclass
class Applied:
    #: Family sessions whose own repository is now jev's primary (or, with no
    #: primary, whose earlier ``jev`` repository was cleared).
    filled: int = 0
    #: Fan-out rows written (primary + secondary).
    rows: int = 0
    #: Non-catalog deterministic values the primary replaced (audit).
    replaced: list[dict[str, Any]] = field(default_factory=list)


def _rowcount(status: str) -> int:
    try:
        return int(status.rsplit(" ", 1)[-1])
    except (ValueError, AttributeError):
        return 0


async def apply_decision(
    conn: Any,
    prepared: Prepared,
    decision: ra.Decision,
    result: JevResult | None,
) -> Applied:
    """Write one family's answer (see the module docstring, "Writes"). One transaction."""
    ev = prepared.evidence
    applied = Applied()
    async with conn.transaction():
        await bound_write_transaction(conn)
        rows = await conn.fetch(_SLOTS_SQL, ev.root_id)
        targets = [r["id"] for r in rows]
        slots = [
            r["id"]
            for r in rows
            if is_slot(r["repo_name"], r["repo_source"], root_named=r["root_named"])
        ]
        # Deterministic values that name no catalog repository: jev's primary
        # replaces them, and the audit row keeps what they were.
        replaceable = [
            r
            for r in rows
            if r["id"] in slots
            and r["repo_name"] is not None
            and r["repo_source"] != REPO_SOURCE_JEV
        ]
        # Every member's earlier jev rows, not only the targets': a member that
        # has since gained a deterministic repository is no longer a target,
        # but the secondaries an earlier answer gave it must still go.
        await conn.execute(_DROP_JEV_ROWS_SQL, ev.root_id)
        primary = decision.primary
        if slots and primary is not None:
            await conn.execute(_FILL_SQL, slots, _owner(primary), primary.name)
            # Every slot now holds the primary (the UPDATE skips those already did).
            applied.filled = len(slots)
            if replaceable:
                await conn.execute(_DEMOTE_REPLACED_SQL, [r["id"] for r in replaceable])
                applied.replaced = [
                    {
                        "session_id": r["id"],
                        "repo_owner": r["repo_owner"],
                        "repo_name": r["repo_name"],
                        "repo_source": r["repo_source"],
                    }
                    for r in replaceable
                ]
            applied.rows += _rowcount(
                await conn.execute(_PRIMARY_ROWS_SQL, slots, decision.primary_probability)
            )
        elif slots:
            applied.filled += _rowcount(await conn.execute(_CLEAR_SQL, slots))
        # Secondaries for every target; the primary too for a target whose own
        # (deterministic) repository is another one — the statement skips any
        # target already holding a row for the repository.
        extra: list[tuple[CatalogRepo, float]] = list(decision.secondaries)
        others = [t for t in targets if t not in slots]
        if extra:
            applied.rows += await _secondaries(conn, targets, extra)
        if primary is not None and others:
            applied.rows += await _secondaries(
                conn, others, [(primary, decision.primary_probability or 0.0)]
            )
        await conn.execute(_DIGEST_REPO_SQL, ev.root_id)
        await _record(conn, prepared, decision, result, applied)
    return applied


async def _secondaries(
    conn: Any, sessions: Sequence[str], repos: Sequence[tuple[CatalogRepo, float]]
) -> int:
    status = await conn.execute(
        _SECONDARY_ROWS_SQL,
        list(sessions),
        [repo.owner for repo, _ in repos],
        [repo.name for repo, _ in repos],
        [float(p) for _, p in repos],
    )
    return _rowcount(status)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


async def _record(
    conn: Any,
    prepared: Prepared,
    decision: ra.Decision,
    result: JevResult | None,
    applied: Applied,
) -> None:
    ev = prepared.evidence
    primary = decision.primary
    record = decision.as_record()
    record["replaced"] = applied.replaced
    await conn.execute(
        _RECORD_SQL,
        ev.root_id,
        ra.QUESTION_SET_KEY,
        ev.user_id,
        _json([c.as_dict() for c in prepared.candidates]),
        _json(result.answers if result is not None else {}),
        _owner(primary) if primary else None,
        primary.name if primary else None,
        decision.top_probability,
        _json(
            [
                {"repo_owner": repo.owner, "repo_name": repo.name, "probability": round(p, 4)}
                for repo, p in decision.secondaries
            ]
        ),
        _json(record),
        ev.source_watermark,
        ev.source_units,
        ev.session_count,
        ev.read_at,
        len(prepared.state.text),
        result.input_tokens if result is not None else 0,
        result.cost_usd if result is not None else None,
        result.request_id if result is not None else None,
        result.provider if result is not None else None,
        applied.filled,
    )


async def record_failure(conn: Any, root_id: str, reason: str) -> None:
    """``attempts`` + 1 with exponential backoff; a stored answer is kept."""
    async with conn.transaction():
        await bound_write_transaction(conn)
        await conn.execute(
            "INSERT INTO telemetry_session_repo_inference AS i "
            "(family_root_session_id, question_set_version, user_id, attempts, last_error, "
            "last_attempt_at, next_attempt_at) "
            "SELECT s.id, $2, s.user_id, 1, $3, clock_timestamp(), "
            "clock_timestamp() + make_interval(mins => $4) "
            "FROM telemetry_sessions s WHERE s.id = $1::uuid "
            "ON CONFLICT (family_root_session_id, question_set_version) DO UPDATE SET "
            "attempts = i.attempts + 1, last_error = EXCLUDED.last_error, "
            "last_attempt_at = EXCLUDED.last_attempt_at, "
            "next_attempt_at = clock_timestamp() + make_interval(mins => "
            "least($5, $4 * power(2, i.attempts))::int)",
            root_id,
            ra.QUESTION_SET_KEY,
            reason[:500],
            RETRY_BASE_MINUTES,
            MAX_RETRY_MINUTES,
        )


async def defer_family(conn: Any, root_id: str, reason: str) -> None:
    """Move a family's next try back without counting an attempt (the gateway's fault)."""
    async with conn.transaction():
        await bound_write_transaction(conn)
        await conn.execute(
            "INSERT INTO telemetry_session_repo_inference AS i "
            "(family_root_session_id, question_set_version, user_id, attempts, last_error, "
            "last_attempt_at, next_attempt_at) "
            "SELECT s.id, $2, s.user_id, 0, $3, clock_timestamp(), "
            "clock_timestamp() + make_interval(mins => $4) "
            "FROM telemetry_sessions s WHERE s.id = $1::uuid "
            "ON CONFLICT (family_root_session_id, question_set_version) DO UPDATE SET "
            "last_error = EXCLUDED.last_error, last_attempt_at = EXCLUDED.last_attempt_at, "
            "next_attempt_at = greatest(i.next_attempt_at, EXCLUDED.next_attempt_at)",
            root_id,
            ra.QUESTION_SET_KEY,
            reason[:500],
            DEFER_BASE_MINUTES,
        )


async def _best_effort(write: Any, root_id: str) -> None:
    """A failure / deferral write; a lock timeout leaves the family eligible (logged)."""
    try:
        await write
    except Exception as exc:
        if is_connection_error(exc):
            raise
        logger.warning("repo_inference.state_write_failed", root=root_id, error=type(exc).__name__)


# ---------------------------------------------------------------- upkeep


async def run_upkeep_steps(conn: Any) -> dict[str, int]:
    """Clear confidences deterministic sources took over; drop orphaned inference rows."""
    async with conn.transaction():
        await bound_write_transaction(conn)
        cleared = _rowcount(
            await conn.execute(
                "UPDATE telemetry_session_repos SET confidence = NULL "
                "WHERE confidence IS NOT NULL AND source IS DISTINCT FROM $1",
                REPO_SOURCE_JEV,
            )
        )
        orphaned = _rowcount(
            await conn.execute(
                "DELETE FROM telemetry_session_repo_inference i "
                "USING telemetry_session_text_state st "
                "WHERE st.session_id = i.family_root_session_id "
                "AND st.family_root_session_id <> i.family_root_session_id"
            )
        )
    return {"confidence_cleared": cleared, "orphaned_deleted": orphaned}


async def run_upkeep(conn: Any) -> dict[str, Any]:
    """:func:`run_upkeep_steps` under the job's lock (the job while inference is off)."""
    if not await try_lock(conn):
        return {"status": "locked"}
    try:
        stats = {"status": "upkeep", **await run_upkeep_steps(conn)}
    finally:
        await _release(conn)
    logger.info("repo_inference.upkeep.done", **stats)
    return stats


# ---------------------------------------------------------------- normalize

# Ingest's own statements (and the deterministic backfill's) that re-point a
# session's ``primary`` fan-out row at its repository.
_SYNC_PRIMARY_DELETE_SQL, _SYNC_PRIMARY_UPSERT_SQL = sync_primary_session_repo_sql("$1")

#: Sessions one hourly run normalizes; the backfill's ``--normalize-only``
#: loops until none is left.
MAX_NORMALIZE_PER_RUN = 2000
#: Wall-clock share of an hourly run normalization may use.
NORMALIZE_BUDGET_SECONDS = 300.0
NORMALIZE_PAGE = 200
#: Sessions per write transaction (each under its own savepoint).
NORMALIZE_BATCH = 25

# A spelling one of the host's git roots carries (an old clone whose remote
# is still ``abhirupghosh/pepper``) is left as git spells it: ingest's
# git-context correction and the sweep would write it straight back, and the
# session would flip every hour. Readers canonicalize it anyway.
_NORMALIZE_SESSIONS_SQL = f"""
SELECT s.id::text AS id, s.repo_owner, s.repo_name, s.repo_source
FROM telemetry_sessions s
WHERE s.repo_name IS NOT NULL
  AND {is_canonical_sql("s.repo_name")}
  AND s.repo_name IS DISTINCT FROM {canonical_name_sql("s.repo_name")}
  AND NOT {root_named_sql("s")}
  AND ($1::uuid IS NULL OR s.id > $1::uuid)
ORDER BY s.id
LIMIT $2
"""

_NORMALIZE_ROWS_SQL = f"""
SELECT r.session_id::text AS session_id, r.repo_owner, r.repo_name
FROM telemetry_session_repos r
WHERE r.role <> 'primary'
  AND {is_canonical_sql("r.repo_name")}
  AND r.repo_name IS DISTINCT FROM {canonical_name_sql("r.repo_name")}
ORDER BY r.session_id, r.repo_name
LIMIT $1
"""

# Optimistic: matches only while the row still holds what was read, so a
# concurrent ingest that moved the session wins. The owner is filled only
# where none was observed (a fork's own owner is evidence too).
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

# A non-primary row under another spelling moves onto the catalog name —
# unless the session already holds a row for it, which then stands for both.
# A ``jev`` secondary there is the model's reading of a repository this row
# observed, so the observation takes it over (ingest's ``path_prefix`` upsert
# does the same): otherwise the drop below loses the evidence and the next
# re-inference, which deletes every ``jev`` row, may not write it back.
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

_NONCANONICAL_SQL = f"""
SELECT s.repo_name, count(*)::int AS n,
       (count(*) FILTER (WHERE {slot_sql("s")}))::int AS eligible
FROM telemetry_sessions s
WHERE s.repo_name IS NOT NULL AND NOT {is_canonical_sql("s.repo_name")}
GROUP BY 1 ORDER BY n DESC, 1
"""

_PLAN_SESSIONS_SQL = f"""
SELECT s.repo_name, {canonical_name_sql("s.repo_name")} AS target, count(*)::int AS n
FROM telemetry_sessions s
WHERE s.repo_name IS NOT NULL
  AND {is_canonical_sql("s.repo_name")}
  AND s.repo_name IS DISTINCT FROM {canonical_name_sql("s.repo_name")}
  AND NOT {root_named_sql("s")}
GROUP BY 1, 2 ORDER BY n DESC, 1
"""

_PLAN_ROWS_SQL = f"""
SELECT count(*)::int FROM telemetry_session_repos r
WHERE r.role <> 'primary'
  AND {is_canonical_sql("r.repo_name")}
  AND r.repo_name IS DISTINCT FROM {canonical_name_sql("r.repo_name")}
"""

#: Non-catalog names listed by a normalize report.
NONCANONICAL_REPORT_TOP = 25


@dataclass
class NormalizeResult:
    #: Sessions moved onto their catalog name (a dry run: that would be).
    sessions: int = 0
    #: Rows a concurrent ingest changed first (it wins; nothing written).
    raced: int = 0
    failed: int = 0
    #: Non-primary ``telemetry_session_repos`` rows folded onto the catalog name.
    rows_folded: int = 0
    facts_restamped: int = 0
    digests: int = 0
    #: ``"old -> new"`` → sessions.
    renamed: Counter[str] = field(default_factory=Counter)
    #: More sessions remain past this run's cap.
    limited: bool = False

    def as_dict(self) -> dict[str, Any]:
        out = {k: v for k, v in asdict(self).items() if k != "renamed"}
        out["renamed"] = dict(self.renamed.most_common())
        return out


async def _normalize_one(conn: Any, row: Any, result: NormalizeResult) -> None:
    ref = canonicalize(None, row["repo_name"])
    if ref is None or ref.name == row["repo_name"]:
        return
    async with conn.transaction():  # a savepoint inside the batch
        status = await conn.execute(
            _NORMALIZE_SESSION_SQL,
            row["id"],
            ref.name,
            ref.owner,
            row["repo_name"],
            row["repo_owner"],
            row["repo_source"],
        )
        if _rowcount(status) == 0:
            result.raced += 1
            return
        await conn.execute(_SYNC_PRIMARY_DELETE_SQL, row["id"])
        await conn.execute(_SYNC_PRIMARY_UPSERT_SQL, row["id"])
        try:
            # Best effort, like ingest's re-stamp: stale facts never keep a
            # session on its old spelling.
            async with conn.transaction():
                result.facts_restamped += _rowcount(
                    await conn.execute(_NORMALIZE_FACTS_SQL, row["id"], ref.name)
                )
        except Exception as exc:
            if is_connection_error(exc):
                raise
            logger.warning(
                "repo_inference.normalize_facts_failed",
                session=row["id"],
                error=type(exc).__name__,
            )
        result.digests += _rowcount(
            await conn.execute(_NORMALIZE_DIGEST_SQL, row["id"], row["repo_name"])
        )
    result.sessions += 1
    result.renamed[f"{row['repo_name']} -> {ref.name}"] += 1


async def _normalize_batch(conn: Any, rows: Sequence[Any], result: NormalizeResult) -> None:
    """One write transaction; a failing session rolls back only itself."""
    async with conn.transaction():
        await bound_write_transaction(conn)
        for row in rows:
            try:
                await _normalize_one(conn, row, result)
            except Exception as exc:
                if is_connection_error(exc):
                    raise
                result.failed += 1
                logger.warning(
                    "repo_inference.normalize_failed", session=row["id"], error=type(exc).__name__
                )


async def _fold_rows(conn: Any, limit: int, result: NormalizeResult) -> None:
    """Fold non-primary fan-out rows under another spelling onto the catalog name."""
    while limit > 0:
        async with _bounded_read(conn):
            rows = await conn.fetch(_NORMALIZE_ROWS_SQL, min(limit, NORMALIZE_PAGE))
        if not rows:
            return
        folded = 0
        async with conn.transaction():
            await bound_write_transaction(conn)
            for r in rows:
                ref = canonicalize(None, r["repo_name"])
                if ref is None:
                    continue
                try:
                    async with conn.transaction():
                        await conn.execute(
                            _NORMALIZE_ROW_COPY_SQL,
                            r["session_id"],
                            r["repo_name"],
                            ref.name,
                            ref.owner,
                        )
                        folded += _rowcount(
                            await conn.execute(
                                _NORMALIZE_ROW_DROP_SQL, r["session_id"], r["repo_name"]
                            )
                        )
                except Exception as exc:
                    if is_connection_error(exc):
                        raise
                    result.failed += 1
        result.rows_folded += folded
        limit -= len(rows)
        if not folded:
            return  # nothing moved (every row failed): try again next run


async def run_normalize_steps(
    conn: Any,
    *,
    limit: int = MAX_NORMALIZE_PER_RUN,
    dry_run: bool = False,
    deadline: float | None = None,
) -> NormalizeResult:
    """Move deterministic attributions under another spelling onto the catalog name.

    ``neura-worktrees`` → ``platform``, ``pepper`` → ``platform``, ``ui`` →
    ``UI``: per session (optimistic, a savepoint each) the repository name
    (and the owner, when none was observed), its ``primary`` fan-out row, the
    de-normalised ``telemetry_fact_events.repo_name`` and the family digest's
    repository; the L1 text rows follow on the projection's next pass (it
    re-stamps re-attributed sessions). Then non-primary fan-out rows under
    another spelling are folded onto the catalog name. ``repo_source`` is
    kept: the evidence is the same, only its spelling changes. A spelling one
    of the host's git roots carries (:func:`root_named_sql`) stays: ingest
    would write it straight back. No model call.
    A dry run counts what would move. ``deadline`` (``time.monotonic()``)
    stops between batches.
    """
    result = NormalizeResult()
    if dry_run:
        async with _bounded_read(conn):
            plan = await conn.fetch(_PLAN_SESSIONS_SQL)
            result.rows_folded = int(await conn.fetchval(_PLAN_ROWS_SQL) or 0)
        for r in plan:
            result.sessions += int(r["n"])
            result.renamed[f"{r['repo_name']} -> {r['target']}"] += int(r["n"])
        return result

    def out_of_time() -> bool:
        return deadline is not None and time.monotonic() >= deadline

    after: str | None = None
    budget = limit
    while budget > 0:
        async with _bounded_read(conn):
            page = await conn.fetch(_NORMALIZE_SESSIONS_SQL, after, min(budget, NORMALIZE_PAGE))
        if not page:
            break
        after = page[-1]["id"]
        for i in range(0, len(page), NORMALIZE_BATCH):
            if out_of_time():
                result.limited = True
                return result
            await _normalize_batch(conn, page[i : i + NORMALIZE_BATCH], result)
        budget -= len(page)
        result.limited = budget <= 0  # more may remain for the next run
    if not out_of_time():
        await _fold_rows(conn, limit, result)
    return result


async def noncanonical_report(conn: Any) -> dict[str, Any]:
    """Sessions whose repository names no catalog repository (bounded read).

    ``eligible`` counts those jev may fill (not git-verified); ``top`` lists
    the commonest names. Names and counts only.
    """
    async with _bounded_read(conn):
        rows = await conn.fetch(_NONCANONICAL_SQL)
    total = sum(int(r["n"]) for r in rows)
    eligible = sum(int(r["eligible"]) for r in rows)
    by_name: Counter[str] = Counter({r["repo_name"]: int(r["n"]) for r in rows})
    return {
        "sessions": total,
        "distinct_names": len(by_name),
        "eligible_for_jev": eligible,
        "top": dict(by_name.most_common(NONCANONICAL_REPORT_TOP)),
    }


async def run_normalize(
    conn: Any, *, dry_run: bool = False, limit: int | None = None
) -> dict[str, Any]:
    """``--normalize-only``: :func:`run_normalize_steps` to completion, under the job's lock."""
    if not await try_lock(conn):
        return {"status": "locked"}
    started = time.monotonic()
    try:
        result = await run_normalize_steps(
            conn, limit=limit if limit is not None else 1 << 30, dry_run=dry_run
        )
        stats = {
            "status": "completed",
            "mode": "normalize_dry_run" if dry_run else "normalize",
            **result.as_dict(),
            "noncanonical_remaining": await noncanonical_report(conn),
            "elapsed_seconds": round(time.monotonic() - started, 1),
        }
    except asyncpg.QueryCanceledError:
        stats = {"status": "read_timeout", "mode": "normalize"}
    finally:
        await _release(conn)
    logger.info(
        "repo_inference.normalize.done",
        **{k: v for k, v in stats.items() if k not in ("renamed", "noncanonical_remaining")},
    )
    return stats


# ---------------------------------------------------------------- failures


def failure_kind(exc: BaseException) -> str:
    """``unavailable`` | ``rate_limited`` | ``transient`` | ``family``."""
    if not isinstance(exc, JevError):
        return "family"
    if (
        exc.status in _UNAVAILABLE_STATUSES
        or exc.error_type in _UNAVAILABLE_TYPES
        or "non-ZDR" in exc.reason
    ):
        return "unavailable"
    if exc.status == 429:
        return "rate_limited"
    if exc.status in _TRANSIENT_STATUSES or "transport" in exc.reason:
        return "transient"
    return "family"


# ---------------------------------------------------------------- run


@dataclass
class RunResult:
    inferred: int = 0
    #: Dry run: families a real run would ask about now.
    planned: int = 0
    failed: int = 0
    skipped: int = 0
    deferred: int = 0
    #: Families answered without a call: no candidate to ask about.
    no_candidates: int = 0
    primaries: int = 0
    sessions_filled: int = 0
    rows_written: int = 0
    input_tokens: int = 0
    estimated_tokens: int = 0
    cost_usd: float = 0.0
    budget_exhausted: bool = False
    gateway_error: str | None = None
    read_timeout: bool = False
    family_read_timeouts: int = 0
    run_tokens: int = 0
    answered: int = 0

    @property
    def stopped(self) -> bool:
        return self.budget_exhausted or self.gateway_error is not None or self.read_timeout

    @property
    def status(self) -> str | None:
        if self.gateway_error is not None:
            return "gateway_unavailable"
        if self.read_timeout:
            return "read_timeout"
        return "budget_exhausted" if self.budget_exhausted else None

    def as_dict(self) -> dict[str, Any]:
        out = {k: v for k, v in asdict(self).items() if k != "answered"}
        out["cost_usd"] = round(self.cost_usd, 6)
        return out


@dataclass
class RunContext:
    client: JevClient | None
    catalog: dict[str, CatalogRepo]
    history: OwnerHistory
    budget_tokens: int
    dry_run: bool = False
    deadline: float | None = None
    run_cap: int | None = None


async def _call(client: JevClient, item: Prepared) -> tuple[Prepared, JevResult | Exception]:
    try:
        return item, await client.evaluate(item.state.text, item.questions)
    except Exception as exc:
        return item, exc


async def _settle_success(
    conn: Any, item: Prepared, answer: JevResult, result: RunResult, day: str
) -> None:
    result.answered += 1
    result.input_tokens += answer.input_tokens
    result.cost_usd += answer.cost_usd or 0.0
    delta = answer.input_tokens - item.estimate
    result.run_tokens += delta
    await add_spend(conn, delta, calls=0, reserved_on=day, key=STATE_DAILY_SPEND)
    decision = ra.decide(answer.answers, item.candidates)
    try:
        applied = await apply_decision(conn, item, decision, answer)
    except Exception as exc:
        if is_connection_error(exc):
            raise
        reason = f"store failed: {type(exc).__name__}"
        logger.warning("repo_inference.store_failed", root=item.evidence.root_id, reason=reason)
        await _best_effort(
            record_failure(conn, item.evidence.root_id, reason), item.evidence.root_id
        )
        result.failed += 1
        return
    result.inferred += 1
    result.primaries += int(decision.primary is not None)
    result.sessions_filled += applied.filled
    result.rows_written += applied.rows


async def _process_batch(
    conn: Any, ctx: RunContext, batch: Sequence[FamilyCandidate], result: RunResult
) -> bool:
    """Infer one batch; ``False`` once the deadline, the budget or the gateway stops the run."""
    prepared: list[Prepared] = []
    for cand in batch:
        try:
            evidence = await load_evidence(conn, cand.root_id)
        except asyncpg.QueryCanceledError:
            result.family_read_timeouts += 1
            logger.warning("repo_inference.load_timed_out", root=cand.root_id)
            if not ctx.dry_run:
                await _best_effort(
                    record_failure(conn, cand.root_id, "family read timed out"), cand.root_id
                )
                result.failed += 1
            continue
        if evidence is None or not evidence.units:
            result.skipped += 1
            continue
        item = await prepare(conn, evidence, ctx.catalog, ctx.history)
        if not item.candidates:
            # Nothing to ask about (a new user, no evidence, no repo named):
            # recorded as a "none" answer so the family waits for new text.
            result.no_candidates += 1
            if not ctx.dry_run:
                await apply_decision(conn, item, ra.decide({}, []), None)
            continue
        prepared.append(item)
    if not prepared:
        return True
    if ctx.dry_run:
        result.estimated_tokens += sum(p.estimate for p in prepared)
        result.planned += len(prepared)
        return True
    if ctx.deadline is not None and time.monotonic() >= ctx.deadline:
        return False
    day, spent = await spent_today(conn, key=STATE_DAILY_SPEND)
    run_spent = result.run_tokens
    affordable: list[Prepared] = []
    for item in prepared:
        cap = ctx.budget_tokens
        if max(spent, run_spent) + item.estimate > cap or (
            ctx.run_cap is not None and run_spent + item.estimate > ctx.run_cap
        ):
            result.budget_exhausted = True
            break
        spent += item.estimate
        run_spent += item.estimate
        affordable.append(item)
    if not affordable:
        return False
    assert ctx.client is not None
    reserved = sum(p.estimate for p in affordable)
    result.estimated_tokens += reserved
    result.run_tokens += reserved
    await add_spend(conn, reserved, calls=len(affordable), key=STATE_DAILY_SPEND)
    outcomes = await asyncio.gather(*(_call(ctx.client, item) for item in affordable))
    failures: list[tuple[Prepared, Exception]] = []
    answered_before = result.answered
    for item, outcome in outcomes:
        if isinstance(outcome, JevResult):
            await _settle_success(conn, item, outcome, result, day)
        else:
            failures.append((item, outcome))
    await _resolve_failures(conn, failures, result, answered=result.answered > answered_before)
    return not result.stopped


async def _resolve_failures(
    conn: Any,
    failures: Sequence[tuple[Prepared, Exception]],
    result: RunResult,
    *,
    answered: bool,
) -> None:
    kinds = [(item, exc, failure_kind(exc)) for item, exc in failures]
    outage = not answered and sum(1 for _, _, k in kinds if k == "transient") >= 2
    stop: str | None = None
    for item, exc, kind in kinds:
        root_id = item.evidence.root_id
        reason = safe_error(exc)
        if kind == "unavailable":
            result.deferred += 1
            stop = stop or reason
            logger.warning("repo_inference.gateway_unavailable", root=root_id, reason=reason)
            continue
        if kind == "rate_limited" or (kind == "transient" and outage):
            await _best_effort(defer_family(conn, root_id, reason), root_id)
            result.deferred += 1
            stop = stop or reason
            logger.warning("repo_inference.deferred", root=root_id, reason=reason, kind=kind)
            continue
        await _best_effort(record_failure(conn, root_id, reason), root_id)
        result.failed += 1
        logger.warning("repo_inference.failed", root=root_id, reason=reason)
    if stop is not None:
        result.gateway_error = stop


async def _drive(
    conn: Any,
    ctx: RunContext,
    *,
    idle_minutes: int,
    max_families: int,
    retry_failed: bool = False,
    only_unattributed: bool = False,
    progress: Callable[[RunResult], None] | None = None,
) -> tuple[RunResult, bool]:
    """Page through candidates and infer them; ``(result, stopped early)``."""
    result = RunResult()
    after: Cursor | None = None
    started = 0
    while True:
        if ctx.deadline is not None and time.monotonic() >= ctx.deadline:
            return result, True
        try:
            page = await list_candidates(
                conn,
                idle_minutes=idle_minutes,
                after=after,
                retry_failed=retry_failed,
                only_unattributed=only_unattributed,
            )
            if not page:
                return result, False
            ready = await filter_caught_up(conn, page)
        except asyncpg.QueryCanceledError:
            result.read_timeout = True
            logger.warning("repo_inference.read_timed_out", after=bool(after))
            return result, True
        last = page[-1]
        after = (
            (last.fresh, last.needs_repo, last.last_activity_at, last.root_id)
            if last.last_activity_at
            else None
        )
        more_pages = after is not None and len(page) == CANDIDATE_PAGE
        for i in range(0, len(ready), CONCURRENCY):
            if ctx.deadline is not None and time.monotonic() >= ctx.deadline:
                return result, True
            batch = ready[i : i + CONCURRENCY][: max_families - started]
            started += len(batch)
            if not await _process_batch(conn, ctx, batch, result):
                return result, True
            if progress is not None:
                progress(result)
            if started >= max_families:
                return result, more_pages or i + len(batch) < len(ready)
        if not more_pages:
            return result, False


async def _stats(conn: Any, result: RunResult, budget_tokens: int, started: float) -> dict:
    day, spent = await spent_today(conn, key=STATE_DAILY_SPEND)
    return {
        **result.as_dict(),
        "spent_today": spent,
        "day": day,
        "budget_tokens": budget_tokens,
        "question_set": ra.QUESTION_SET_KEY,
        "elapsed_seconds": round(time.monotonic() - started, 1),
    }


_INDEX_MISSING = {"status": "index_missing", "hint": "build it per docs/telemetry-analytics.md"}


async def run_incremental(
    conn: Any,
    client: JevClient,
    *,
    idle_minutes: int,
    budget_tokens: int,
    max_families: int = MAX_FAMILIES_PER_RUN,
    budget_seconds: float = INCREMENTAL_BUDGET_SECONDS,
) -> dict[str, Any]:
    """Upkeep, normalize catalog spellings, then infer up to ``max_families`` families."""
    if not await try_lock(conn):
        return {"status": "locked"}
    started = time.monotonic()
    try:
        upkeep = await run_upkeep_steps(conn)
        normalized = await run_normalize_steps(
            conn, deadline=started + min(NORMALIZE_BUDGET_SECONDS, budget_seconds)
        )
        upkeep = {
            **upkeep,
            "normalized_sessions": normalized.sessions,
            "normalized_rows": normalized.rows_folded,
            "normalize_failed": normalized.failed,
        }
        if not await family_index_ready(conn):
            stats = {**_INDEX_MISSING, **upkeep}
            await put_state(conn, STATE_LAST_RUN, await db_now(conn), stats)
            return stats
        catalog = await load_catalog(conn)
        ctx = RunContext(
            client=client,
            catalog=catalog,
            history=OwnerHistory(catalog),
            budget_tokens=budget_tokens,
            deadline=started + budget_seconds,
        )
        result, stopped = await _drive(
            conn, ctx, idle_minutes=idle_minutes, max_families=max_families
        )
        stats = {
            "status": result.status or ("partial" if stopped else "completed"),
            **await _stats(conn, result, budget_tokens, started),
            **upkeep,
        }
        await put_state(conn, STATE_LAST_RUN, await db_now(conn), stats)
        logger.info("repo_inference.incremental.done", **stats)
        return stats
    except asyncpg.QueryCanceledError:
        stats = {"status": "read_timeout"}
        logger.warning("repo_inference.catalog_timed_out")
        return stats
    finally:
        await _release(conn)


async def run_backfill(
    conn: Any,
    client: JevClient | None,
    *,
    idle_minutes: int,
    budget_tokens: int,
    limit: int | None = None,
    max_tokens: int | None = None,
    dry_run: bool = False,
    retry_failed: bool = False,
    only_unattributed: bool = False,
    progress: Callable[[RunResult], None] | None = None,
) -> dict[str, Any]:
    """Infer every eligible family (or ``limit``), never-asked and unattributed first.

    ``dry_run`` builds every state and reports the estimated tokens without a
    call or a write (``client`` may be ``None``). ``max_tokens`` caps this
    run's own spend on top of the daily ledger.
    """
    if not dry_run and client is None:
        raise ValueError("a client is required unless dry_run")
    if not await try_lock(conn):
        return {"status": "locked"}
    started = time.monotonic()
    try:
        upkeep = {} if dry_run else await run_upkeep_steps(conn)
        if not await family_index_ready(conn):
            return {**_INDEX_MISSING, **upkeep}
        catalog = await load_catalog(conn)
        ctx = RunContext(
            client=client,
            catalog=catalog,
            history=OwnerHistory(catalog),
            budget_tokens=budget_tokens,
            dry_run=dry_run,
            run_cap=max_tokens,
        )
        result, stopped = await _drive(
            conn,
            ctx,
            idle_minutes=idle_minutes,
            max_families=limit if limit is not None else 1 << 30,
            retry_failed=retry_failed,
            only_unattributed=only_unattributed,
            progress=progress,
        )
        stats = {
            "status": result.status or "completed",
            "mode": "dry_run" if dry_run else "backfill",
            **await _stats(conn, result, budget_tokens, started),
            "limited": stopped and not result.stopped,
            "catalog_repos": len(catalog),
            **upkeep,
        }
        logger.info("repo_inference.backfill.done", **stats)
        return stats
    finally:
        await _release(conn)


# ---------------------------------------------------------------- evaluate


_EVAL_SAMPLE_SQL = """
SELECT rs.session_id::text AS root
FROM telemetry_session_text_state rs
JOIN telemetry_sessions s ON s.id = rs.session_id
WHERE rs.family_root_session_id = rs.session_id AND rs.root_complete
  AND rs.last_error IS NULL AND rs.rule_version = $1
  AND s.repo_name IS NOT NULL AND s.repo_source = ANY($2::text[])
  AND {canonical}
  AND NOT {excluded}
  AND {has_human}
ORDER BY md5(rs.session_id::text || $4)
LIMIT $5
""".format(
    canonical=is_canonical_sql("s.repo_name"),
    excluded=excluded_root_sql("rs.session_id", "$3"),
    has_human=has_human_sql("rs.session_id"),
)

#: The two state modes ``--evaluate`` scores.
EVAL_MODES = ("full", "blind")


@dataclass
class ModeScore:
    """Accuracy of one state mode against deterministic labels."""

    families: int = 0
    label_in_candidates: int = 0
    top1: int = 0
    top2: int = 0
    decided: int = 0
    decided_correct: int = 0
    multi_tp: int = 0
    multi_fp: int = 0
    multi_fn: int = 0
    input_tokens: int = 0
    cost_usd: float = 0.0
    errors: int = 0

    def add(self, labels: set[str], primary: str, decision: ra.Decision, keys: dict) -> None:
        self.families += 1
        ranked = [keys.get(label, label.lower()) for label in decision.ranked_labels()]
        self.label_in_candidates += int(primary in keys.values())
        self.top1 += int(bool(ranked) and ranked[0] == primary)
        self.top2 += int(primary in ranked[:2])
        if decision.primary is not None:
            self.decided += 1
            self.decided_correct += int(decision.primary.key == primary)
        predicted = {repo.key for repo in decision.repos()}
        self.multi_tp += len(predicted & labels)
        self.multi_fp += len(predicted - labels)
        self.multi_fn += len(labels - predicted)

    def report(self) -> dict[str, Any]:
        return {
            "families": self.families,
            "errors": self.errors,
            "label_in_candidates": _ratio(self.label_in_candidates, self.families),
            "primary_top1_accuracy": _ratio(self.top1, self.families),
            "primary_top2_accuracy": _ratio(self.top2, self.families),
            "primary_decided_rate": _ratio(self.decided, self.families),
            "primary_decided_precision": _ratio(self.decided_correct, self.decided),
            "primary_recall": _ratio(self.decided_correct, self.families),
            "multi_repo_precision": _ratio(self.multi_tp, self.multi_tp + self.multi_fp),
            "multi_repo_recall": _ratio(self.multi_tp, self.multi_tp + self.multi_fn),
            "input_tokens": self.input_tokens,
            "cost_usd": round(self.cost_usd, 6),
        }


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


@dataclass
class EvaluateResult:
    full: ModeScore = field(default_factory=ModeScore)
    blind: ModeScore = field(default_factory=ModeScore)
    sampled: int = 0
    skipped: int = 0
    budget_exhausted: bool = False
    gateway_error: str | None = None
    #: One record per scored family: ids, repository names and jev's raw
    #: probabilities only (never text) — what :func:`rescore` re-reads.
    rows: list[dict[str, Any]] = field(default_factory=list)
    primary_min_p: float = ra.PRIMARY_MIN_P
    secondary_min_p: float = ra.SECONDARY_MIN_P


async def sample_strong_families(conn: Any, n: int, *, seed: str = "") -> list[str]:
    """``n`` eligible roots whose own catalog repository came from git (bounded read)."""
    async with _bounded_read(conn):
        rows = await conn.fetch(
            _EVAL_SAMPLE_SQL,
            RULE_VERSION,
            list(STRONG_SOURCES),
            list(EXCLUDED_CLASSES),
            seed,
            n,
        )

    @dataclass(frozen=True)
    class _Root:
        root_id: str

    ready = await filter_caught_up(conn, [_Root(r["root"]) for r in rows])
    return [r.root_id for r in ready]


def evaluation_evidence(evidence: ra.FamilyEvidence) -> ra.FamilyEvidence:
    """The evidence ``--evaluate`` asks about: the label withheld.

    The "already attributed" line *is* the label, and a digest title / goal
    that names a repository restates it (the digest is written from the
    family's deterministic repositories), so both are dropped. The blind
    state carries neither anyway.
    """
    return replace(
        evidence,
        attributed=[],
        digest_title=None if ra.names_a_repo(evidence.digest_title) else evidence.digest_title,
        digest_goal=None if ra.names_a_repo(evidence.digest_goal) else evidence.digest_goal,
    )


def family_labels(
    root: ra.RepoRef | None, attributed: Sequence[tuple[ra.RepoRef, str]]
) -> tuple[str, set[str]] | None:
    """``(primary key, every label key)`` in catalog keys, or ``None`` to skip the family.

    Labels that name no catalog repository are ignored; a family whose root
    repository is not in the catalog has no primary label and is skipped.
    """
    primary = root.canonical if root is not None else None
    if primary is None:
        return None
    labels = {ref.canonical.key for ref, _ in attributed if ref.canonical is not None}
    labels.add(primary.key)
    return primary.key, labels


def _candidate_record(c: ra.Candidate) -> dict[str, str]:
    return {"label": c.label, "owner": c.repo.owner, "name": c.repo.name}


def _candidates_from(records: Sequence[Mapping[str, str]]) -> list[ra.Candidate]:
    return [ra.Candidate(CatalogRepo(r["owner"], r["name"])) for r in records]


def score_records(
    rows: Sequence[Mapping[str, Any]],
    *,
    primary_min_p: float = ra.PRIMARY_MIN_P,
    secondary_min_p: float = ra.SECONDARY_MIN_P,
) -> dict[str, ModeScore]:
    """Re-score saved evaluation records at the given thresholds (no jev calls)."""
    scores = {mode: ModeScore() for mode in EVAL_MODES}
    for row in rows:
        labels = set(row["labels"])
        for mode in EVAL_MODES:
            got = row.get(mode)
            if not isinstance(got, Mapping) or "answers" not in got:
                continue
            candidates = _candidates_from(got["candidates"])
            decision = ra.decide(
                got["answers"],
                candidates,
                primary_min_p=primary_min_p,
                secondary_min_p=secondary_min_p,
            )
            scores[mode].add(labels, row["label"], decision, {c.label: c.key for c in candidates})
    return scores


def sweep(
    rows: Sequence[Mapping[str, Any]],
    *,
    primary_min_p: float = ra.PRIMARY_MIN_P,
    secondary_min_p: float = ra.SECONDARY_MIN_P,
    thresholds: Sequence[float] = ra.SWEEP_THRESHOLDS,
) -> dict[str, list[dict[str, Any]]]:
    """Precision / recall per mode at each threshold in ``thresholds``.

    The primary columns move ``primary_min_p`` (``secondary_min_p`` held),
    the multi-repository columns move ``secondary_min_p`` (``primary_min_p``
    held), so each column answers "what if only this threshold changed".
    """
    out: dict[str, list[dict[str, Any]]] = {mode: [] for mode in EVAL_MODES}
    for p in thresholds:
        primary = score_records(rows, primary_min_p=p, secondary_min_p=secondary_min_p)
        multi = score_records(rows, primary_min_p=primary_min_p, secondary_min_p=p)
        for mode in EVAL_MODES:
            pr, mr = primary[mode].report(), multi[mode].report()
            out[mode].append(
                {
                    "p": p,
                    "primary_decided_rate": pr["primary_decided_rate"],
                    "primary_decided_precision": pr["primary_decided_precision"],
                    "primary_recall": pr["primary_recall"],
                    "multi_repo_precision": mr["multi_repo_precision"],
                    "multi_repo_recall": mr["multi_repo_recall"],
                }
            )
    return out


def rescore(
    rows: Sequence[Mapping[str, Any]],
    *,
    primary_min_p: float = ra.PRIMARY_MIN_P,
    secondary_min_p: float = ra.SECONDARY_MIN_P,
) -> dict[str, Any]:
    """The ``--evaluate`` report of saved records, at new thresholds, without a call."""
    scores = score_records(rows, primary_min_p=primary_min_p, secondary_min_p=secondary_min_p)
    return {
        "mode": "rescore",
        "question_set": rows[0].get("question_set") if rows else ra.QUESTION_SET_KEY,
        "thresholds": {"primary_min_p": primary_min_p, "secondary_min_p": secondary_min_p},
        "families_scored": len(rows),
        **{mode: scores[mode].report() for mode in EVAL_MODES},
        "sweep": sweep(rows, primary_min_p=primary_min_p, secondary_min_p=secondary_min_p),
    }


async def run_evaluate(
    conn: Any,
    client: JevClient,
    *,
    n: int,
    seed: str = "",
    max_tokens: int | None = None,
    primary_min_p: float = ra.PRIMARY_MIN_P,
    secondary_min_p: float = ra.SECONDARY_MIN_P,
    progress: Callable[[EvaluateResult], None] | None = None,
) -> dict[str, Any]:
    """Score jev against deterministic labels, with and without the evidence. Never writes.

    For each sampled family the label is the root's own catalog repository
    (from ``git_remote`` / ``git_context``) and the multi-repo label set every
    deterministic catalog repository of the family; names outside the catalog
    are ignored and a family with no catalog label is skipped. The *full*
    state is the production one minus the label (:func:`evaluation_evidence`);
    the *blind* state is the transcript alone, its candidates from text
    mentions and the owner's history only. Two jev calls per family, bounded
    by ``max_tokens``; nothing is written, not even the spend ledger. The
    report carries both modes at the given thresholds and a sweep over
    :data:`~neura.telemetry.repo_attribution.SWEEP_THRESHOLDS`; ``rows`` holds
    the raw answers so :func:`rescore` can re-threshold them later.
    """
    started = time.monotonic()
    catalog = await load_catalog(conn)
    history = OwnerHistory(catalog)
    roots = await sample_strong_families(conn, n, seed=seed)
    out = EvaluateResult(
        sampled=len(roots), primary_min_p=primary_min_p, secondary_min_p=secondary_min_p
    )
    spent = 0
    for root_id in roots:
        evidence = await load_evidence(conn, root_id)
        if evidence is None or not evidence.units:
            out.skipped += 1
            continue
        root_row = await conn.fetchrow(
            "SELECT repo_owner, repo_name FROM telemetry_sessions WHERE id = $1::uuid", root_id
        )
        root_ref = _ref(root_row["repo_name"], root_row["repo_owner"]) if root_row else None
        labelled = family_labels(root_ref, evidence.attributed)
        if labelled is None:
            out.skipped += 1
            continue
        primary, labels = labelled
        asked = evaluation_evidence(evidence)
        modes = [
            ("full", await prepare(conn, asked, catalog, history)),
            ("blind", await prepare(conn, asked, catalog, history, blind=True)),
        ]
        estimate = sum(p.estimate for _, p in modes)
        if max_tokens is not None and spent + estimate > max_tokens:
            out.budget_exhausted = True
            break
        row: dict[str, Any] = {
            "root": root_id,
            "question_set": ra.QUESTION_SET_KEY,
            "label": primary,
            "labels": sorted(labels),
        }
        for name, item in modes:
            score = out.full if name == "full" else out.blind
            keys = {c.label: c.key for c in item.candidates}
            if not item.candidates:
                score.add(labels, primary, ra.decide({}, []), {})
                row[name] = {"candidates": [], "answers": {}, "note": "no candidates"}
                continue
            try:
                answer = await client.evaluate(item.state.text, item.questions)
            except Exception as exc:
                if failure_kind(exc) == "unavailable":
                    out.gateway_error = safe_error(exc)
                    return _evaluate_report(out, started)
                score.errors += 1
                row[name] = {"error": safe_error(exc)}
                continue
            spent += answer.input_tokens
            score.input_tokens += answer.input_tokens
            score.cost_usd += answer.cost_usd or 0.0
            decision = ra.decide(
                answer.answers,
                item.candidates,
                primary_min_p=primary_min_p,
                secondary_min_p=secondary_min_p,
            )
            score.add(labels, primary, decision, keys)
            row[name] = {
                "top": keys.get(decision.top_label or "", decision.top_label),
                "p": decision.top_probability,
                "primary": decision.primary.key if decision.primary else None,
                "secondaries": [repo.key for repo, _ in decision.secondaries],
                "candidates": [_candidate_record(c) for c in item.candidates],
                "answers": answer.answers,
            }
        out.rows.append(row)
        if progress is not None:
            progress(out)
    return _evaluate_report(out, started)


def _evaluate_report(out: EvaluateResult, started: float) -> dict[str, Any]:
    return {
        "mode": "evaluate",
        "question_set": ra.QUESTION_SET_KEY,
        "thresholds": {
            "primary_min_p": out.primary_min_p,
            "secondary_min_p": out.secondary_min_p,
        },
        "sampled": out.sampled,
        "skipped": out.skipped,
        "budget_exhausted": out.budget_exhausted,
        "gateway_error": out.gateway_error,
        "full": out.full.report(),
        "blind": out.blind.report(),
        "sweep": sweep(
            out.rows, primary_min_p=out.primary_min_p, secondary_min_p=out.secondary_min_p
        ),
        "elapsed_seconds": round(time.monotonic() - started, 1),
        "families": out.rows,
    }


__all__ = [
    "CONCURRENCY",
    "LOCK_KEY",
    "MAX_ATTEMPTS",
    "MAX_FAMILIES_PER_RUN",
    "STATE_DAILY_SPEND",
    "STATE_LAST_RUN",
    "FamilyCandidate",
    "RunResult",
    "apply_decision",
    "failure_kind",
    "list_candidates",
    "load_catalog",
    "load_evidence",
    "prepare",
    "run_backfill",
    "run_evaluate",
    "run_incremental",
    "run_upkeep",
]
