"""Repository for the review shadow seam (migration ``087_review_findings``).

Stores neura-review runs and findings so Neura is the system of record
(review-corpus ``docs/research/review-agent/DESIGN.md`` section 4.2). Raw SQL on
:class:`BaseRepository`, ``%s`` placeholders, JSON encoded on the way in and
decoded on the way out, like :mod:`neura.db.repositories.code_session_repo`.

Every statement runs inside :func:`neura.db.tenant_context.tenant_scope`: the
three tables have forced row-level security keyed on ``app.current_tenant_id``.

Ingest (:meth:`ReviewRepository.ingest_run`) is one transaction:

1. Insert the run. The unique key (tenant, repo, pr, head_sha, runner, attempt)
   makes it idempotent: when the row already exists with the same
   ``review_sha256`` the call is a replay and changes nothing; with a different
   hash it raises :class:`ReviewRunConflictError` (a new attempt must use a new
   ``attempt`` number).
2. Reconcile drifted fingerprints with the PR's existing rows
   (:func:`neura.reviews.matching.canonical_fingerprints`, every run mode), so a
   re-review that restates a known finding updates that row instead of creating
   (and posting) a new one. Then upsert each finding by fingerprint, in
   fingerprint order so two concurrent ingests for the same PR lock rows in the
   same order and cannot deadlock.
   The finding row is locked (``FOR UPDATE``) before its next ``seq`` is read,
   which keeps the per-finding event sequence gap-free under concurrency; the
   unique ``(finding_id, seq)`` constraint is the backstop.
3. Append one event per finding: ``created`` the first time, ``reopened`` when
   a finding in a closed-by-machine state (:data:`REOPENABLE_STATUSES`) shows up
   again, ``moved`` when its anchor lines or side changed, otherwise ``reseen``.
   Human outcomes (dismissed, disputed, defended, deferred) are never changed by
   a run; the sighting is still recorded. One exception (D12): a coding agent may
   dismiss a finding only while it is non-blocking, so when a later run rates the
   same fingerprint blocking, the agent's dismissal lapses and the finding becomes
   ``disputed`` (a ``reopened`` event with ``lapsed: agent_dismissal``). It blocks
   again until a verified fix or a maintainer's decision. A human dismissal stays.

A finding row mirrors the most recently *ingested* sighting, not the newest
head ("last ingested wins"). Neura has no commit order for a PR's heads and
``review.json`` carries no timestamp, so a late or retried ingest for an older
head moves the anchor, severity and ``last_seen_head_sha`` back to that head (and
can reopen a machine-closed finding). The event log stays exact: every sighting
is an event carrying its own ``head_sha``. Ordering by head needs the PR's
commit graph and belongs with the phase that starts closing findings.

Webhook intake (migration ``088_review_run_intake``,
:meth:`ReviewRepository.enqueue_queued_run`) records a document-less ``queued``
row per PR head before any review exists, collapsing redeliveries onto one row
and superseding the queued row of an older head. An ingest that creates a run
for the same head closes that queued row as ``superseded`` (reason
``fulfilled``) with ``superseded_by`` pointing at the new run, and inherits its
``trigger`` when the ingest did not name one.

Findings absent from a run are left as they are: deciding that a finding is
fixed needs the verifier re-check of later phases (D12), not an absence.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from typing import Any

from neura.db.connection import PoolNotConnectedError, translate_placeholders
from neura.db.models.review import (
    REOPENABLE_STATUSES,
    NewReviewFinding,
    NewReviewRun,
    QueuedReviewRun,
)
from neura.db.pg_text import sanitize_pg_text
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope
from neura.reviews.matching import canonical_fingerprints

_AGENT_DISMISSAL_LAPSED = (
    "A coding agent dismissed this finding while it was non-blocking; a later review rated it "
    "blocking, so the dismissal lapsed (D12). It blocks until a verified fix or a maintainer's "
    "decision."
)
_RUN_JSON_COLUMNS = frozenset({"coverage", "prompt_versions", "review_doc", "error"})
_FINDING_JSON_COLUMNS = frozenset({"evidence", "claims_to_check", "prompt_versions"})
_EVENT_JSON_COLUMNS = frozenset({"payload"})

_RUN_INSERT_COLUMNS = (
    "repo",
    "pr_number",
    "head_sha",
    "base_sha",
    "runner",
    "attempt",
    "external_run_id",
    "schema_version",
    "review_sha256",
    "trigger",
    "model",
    "tier",
    "effort",
    "mode",
    "status",
    "status_reason",
    "confidence_score",
    "summary_md",
    "coverage",
    "files_total",
    "files_reviewed",
    "findings_count",
    "prompt_versions",
    "review_doc",
    "ingested_by",
    "tokens_in",
    "tokens_out",
    "cost_usd",
    "duration_ms",
)

# Content columns a later sighting refreshes (latest run wins).
_FINDING_CONTENT_COLUMNS = (
    "external_finding_id",
    "path",
    "start_line",
    "end_line",
    "side",
    "existing_code",
    "taxonomy_class",
    "mechanism_key",
    "category",
    "severity",
    "confidence",
    "blocking",
    "title",
    "body",
    "suggestion",
    "fix_prompt",
    "evidence",
    "claims_to_check",
    "prompt_versions",
)

# Read projection for runs: everything except the stored document, which can
# be large and is only for re-derivation.
_RUN_READ_COLUMNS = (
    "id",
    "tenant_id",
    "repo",
    "pr_number",
    "head_sha",
    "base_sha",
    "runner",
    "attempt",
    "external_run_id",
    "schema_version",
    "review_sha256",
    "trigger",
    "model",
    "tier",
    "effort",
    "mode",
    "status",
    "status_reason",
    "confidence_score",
    "summary_md",
    "coverage",
    "files_total",
    "files_reviewed",
    "findings_count",
    "prompt_versions",
    "ingested_by",
    "superseded_by",
    "github_delivery_id",
    "github_installation_id",
    "github_pr_updated_at",
    "created_at",
    "updated_at",
)

_QUEUED_INSERT_COLUMNS = (
    "repo",
    "pr_number",
    "head_sha",
    "base_sha",
    "trigger",
    "mode",
    "github_delivery_id",
    "github_installation_id",
    "github_pr_updated_at",
    "base_ref",
    "base_ref_at",
)

# The predicate of migration 088's ``uq_review_runs_pending_head``; ON CONFLICT
# must repeat it to infer that partial index.
_PENDING_PREDICATE = "review_doc IS NULL AND status IN ('queued', 'running')"

_SEVERITY_ORDER = "CASE severity WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 ELSE 3 END"


# --- Review UI reads (the Neura "Reviews" inbox and the widened panel) ---

# A finding in one of these still needs attention: it counts toward the inbox
# and the merge verdict. ``disputed`` stays open until someone adjudicates it.
UNRESOLVED_FINDING_STATUSES: tuple[str, ...] = ("open", "disputed")
INBOX_SEVERITIES: tuple[str, ...] = ("P0", "P1", "P2", "P3")
INBOX_STATES: frozenset[str] = frozenset({"open", "closed", "all"})
# Runs that count as "a review" in "reviewed N times": they finished with a result.
REVIEWED_RUN_STATUSES: tuple[str, ...] = ("completed", "degraded")
# Inbox kinds that carry a person's (or a bot's) words on a finding thread. A
# command (``@platform explain``) on the thread is part of that conversation;
# the linkage predicate in ``list_finding_replies`` keeps PR-level ones out.
# ``comment`` holds bot replies (and replies the router could not tie to a
# finding); ``attach_replies`` places them by the comment they answer.
_REPLY_INBOX_KINDS: tuple[str, ...] = ("thread_reply", "mention", "command", "comment")
MAX_FINDING_REPLIES = 500

# PR metadata columns read from the ``github_prs`` cache (migration 040). That
# table fans one GitHub PR out to one row per linked project, so a reader takes
# the most recently updated copy.
_PR_META_COLUMNS = (
    "title",
    "author_login",
    "head_branch",
    "base_branch",
    "state",
    "draft",
    "additions",
    "deletions",
    "url",
    "merged_at_remote",
    "updated_at_remote",
    "head_sha",
)


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def pr_state(row: Mapping[str, Any]) -> str | None:
    """``open`` / ``closed`` / ``merged`` from a ``github_prs`` row, ``None`` when unknown."""
    if row.get("merged_at_remote") is not None or row.get("state") == "merged":
        return "merged"
    state = row.get("state")
    return state if state in ("open", "closed") else None


@dataclass(frozen=True)
class InboxFilters:
    """Filters for :meth:`ReviewRepository.list_inbox`; ``None`` means no filter.

    ``state`` ``open`` also keeps PRs the GitHub cache has never seen (state
    unknown); ``closed`` covers closed and merged. ``severities`` keeps PRs with
    at least one unresolved finding at any of those levels.
    """

    repo: str | None = None
    author: str | None = None
    state: str = "open"
    min_score: int | None = None
    max_score: int | None = None
    severities: tuple[str, ...] = ()
    # Free-text words; each must appear in the title, repo, ``#number`` or author.
    text: tuple[str, ...] = ()
    limit: int = 50
    offset: int = 0

    def __post_init__(self) -> None:
        if self.state not in INBOX_STATES:
            raise ValueError(f"state must be one of {sorted(INBOX_STATES)}")
        bad = [s for s in self.severities if s not in INBOX_SEVERITIES]
        if bad:
            raise ValueError(f"unknown severities: {bad}")
        if self.limit < 1 or self.offset < 0:
            raise ValueError("limit must be >= 1 and offset >= 0")


def inbox_query(tenant_id: str, filters: InboxFilters) -> tuple[str, list[Any]]:
    """SQL (``%s`` placeholders) and args for one page of the review inbox.

    One row per PR that has a review run, built on the PR's latest run that is
    not superseded (the panel's :func:`pick_latest_run` rule, done in SQL),
    with unresolved finding counts, the number of finished reviews, whether a
    review job is live, and PR metadata from the ``github_prs`` cache. Ordered
    by the latest activity (run or GitHub update), newest first.
    ``total_count`` on every row is the size of the filtered set.
    """
    args: list[Any] = []

    def scope(alias: str = "") -> str:
        prefix = f"{alias}." if alias else ""
        args.append(tenant_id)
        clause = f"{prefix}tenant_id = %s"
        if filters.repo is not None:
            args.append(filters.repo.lower())
            clause += f" AND {prefix}repo = %s"
        return clause

    unresolved = ", ".join(f"'{s}'" for s in UNRESOLVED_FINDING_STATUSES)
    per_severity = ", ".join(
        f"COUNT(*) FILTER (WHERE severity = '{s}') AS open_{s.lower()}" for s in INBOX_SEVERITIES
    )
    latest = (
        "SELECT DISTINCT ON (r.repo, r.pr_number) r.id AS run_id, r.repo, r.pr_number, "
        "r.status AS run_status, r.status_reason AS run_status_reason, r.confidence_score, "
        "r.head_sha, r.base_ref, r.created_at AS run_created_at, r.updated_at AS run_updated_at "
        f"FROM review_runs r WHERE {scope('r')} "
        "ORDER BY r.repo, r.pr_number, (r.status = 'superseded'), r.created_at DESC, r.id DESC"
    )
    reviewed = ", ".join(f"'{s}'" for s in REVIEWED_RUN_STATUSES)
    reviews = (
        "SELECT repo, pr_number, COUNT(*) AS review_count FROM review_runs "
        f"WHERE {scope()} AND status IN ({reviewed}) GROUP BY repo, pr_number"
    )
    open_findings = (
        f"SELECT repo, pr_number, {per_severity}, COUNT(*) AS open_total, "
        "COUNT(*) FILTER (WHERE blocking) AS blocking_open FROM review_findings "
        f"WHERE {scope()} AND status IN ({unresolved}) GROUP BY repo, pr_number"
    )
    live_jobs = (
        "SELECT DISTINCT repo, pr_number FROM review_jobs "
        f"WHERE {scope()} AND kind = 'review' AND status IN ('pending', 'claimed', 'running')"
    )
    gh_cols = ", ".join(f"g.{c}" for c in _PR_META_COLUMNS)
    gh = (
        f"SELECT DISTINCT ON (lower(g.repo_full_name), g.pr_number) "
        f"lower(g.repo_full_name) AS repo, g.pr_number, {gh_cols} FROM github_prs g "
        "WHERE (lower(g.repo_full_name), g.pr_number) IN (SELECT repo, pr_number FROM latest) "
        "ORDER BY lower(g.repo_full_name), g.pr_number, g.updated_at_remote DESC NULLS LAST, "
        "g.id DESC"
    )
    severity_cols = ", ".join(
        f"COALESCE(o.open_{s.lower()}, 0) AS open_{s.lower()}" for s in INBOX_SEVERITIES
    )
    rows = (
        f"SELECT l.*, COALESCE(rv.review_count, 0) AS review_count, {severity_cols}, "
        "COALESCE(o.open_total, 0) AS open_total, "
        "COALESCE(o.blocking_open, 0) AS blocking_open, "
        "(lj.repo IS NOT NULL) AS job_active, "
        "gh.title, gh.author_login, gh.head_branch, gh.base_branch, gh.draft, gh.additions, "
        "gh.deletions, gh.url, gh.updated_at_remote, gh.head_sha AS pr_head_sha, "
        "CASE WHEN gh.merged_at_remote IS NOT NULL OR gh.state = 'merged' THEN 'merged' "
        "WHEN gh.state IN ('open', 'closed') THEN gh.state END AS pr_state, "
        "GREATEST(l.run_updated_at, gh.updated_at_remote) AS activity_at "
        "FROM latest l "
        "LEFT JOIN reviews rv ON rv.repo = l.repo AND rv.pr_number = l.pr_number "
        "LEFT JOIN open_findings o ON o.repo = l.repo AND o.pr_number = l.pr_number "
        "LEFT JOIN live_jobs lj ON lj.repo = l.repo AND lj.pr_number = l.pr_number "
        "LEFT JOIN gh ON gh.repo = l.repo AND gh.pr_number = l.pr_number"
    )

    where: list[str] = []
    if filters.state == "open":
        where.append("(pr_state IS NULL OR pr_state = 'open')")
    elif filters.state == "closed":
        where.append("pr_state IN ('closed', 'merged')")
    if filters.author:
        where.append("author_login ILIKE %s ESCAPE '\\'")
        args.append(f"%{_like_escape(filters.author)}%")
    for word in filters.text:
        where.append(
            "(COALESCE(title, '') || ' ' || repo || ' #' || pr_number::text || ' ' || "
            "COALESCE(author_login, '')) ILIKE %s ESCAPE '\\'"
        )
        args.append(f"%{_like_escape(word)}%")
    if filters.min_score is not None:
        where.append("confidence_score >= %s")
        args.append(filters.min_score)
    if filters.max_score is not None:
        where.append("confidence_score <= %s")
        args.append(filters.max_score)
    if filters.severities:
        # Column names come from the INBOX_SEVERITIES whitelist checked in __post_init__.
        where.append("(" + " OR ".join(f"open_{s.lower()} > 0" for s in filters.severities) + ")")
    where_sql = f"WHERE {' AND '.join(where)} " if where else ""
    args.extend([filters.limit, filters.offset])
    sql = (
        f"WITH latest AS ({latest}), reviews AS ({reviews}), open_findings AS ({open_findings}), "
        f"live_jobs AS ({live_jobs}), gh AS ({gh}), rows AS ({rows}) "
        f"SELECT *, COUNT(*) OVER () AS total_count FROM rows {where_sql}"
        "ORDER BY activity_at DESC NULLS LAST, repo, pr_number DESC LIMIT %s OFFSET %s"
    )
    return sql, args


def attach_replies(
    findings: Sequence[Mapping[str, Any]], replies: Sequence[Mapping[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    """Group thread replies by finding id, oldest first.

    A reply belongs to a finding when the inbox already linked it
    (``finding_id``), else when it answers the finding's inline comment
    (``in_reply_to_id``) or sits in the finding's review thread.
    """
    by_comment = {
        int(f["github_comment_id"]): str(f["id"]) for f in findings if f.get("github_comment_id")
    }
    by_thread = {
        str(f["github_thread_id"]): str(f["id"]) for f in findings if f.get("github_thread_id")
    }
    known = {str(f["id"]) for f in findings}
    roots = set(by_comment)
    out: dict[str, list[dict[str, Any]]] = {}
    for reply in replies:
        # A finding's own posted comment is the finding, not a reply to it.
        if reply.get("github_comment_id") is not None and int(reply["github_comment_id"]) in roots:
            continue
        fid = reply.get("finding_id")
        target = str(fid) if fid is not None and str(fid) in known else None
        if target is None and reply.get("in_reply_to_id") is not None:
            target = by_comment.get(int(reply["in_reply_to_id"]))
        if target is None and reply.get("github_thread_id"):
            target = by_thread.get(str(reply["github_thread_id"]))
        if target is not None:
            out.setdefault(target, []).append(dict(reply))
    for items in out.values():
        items.sort(key=lambda r: (r.get("created_at") is None, r.get("created_at"), str(r["id"])))
    return out


class ReviewRunConflictError(Exception):
    """A run with this idempotency key exists with a different document."""

    def __init__(self, existing_run_id: str) -> None:
        self.existing_run_id = existing_run_id
        super().__init__(
            "a review run with this (repo, pr, head_sha, runner, attempt) already exists "
            "with different content; use a new attempt number"
        )


@dataclass(frozen=True)
class EnqueueResult:
    """Outcome of :meth:`ReviewRepository.enqueue_queued_run`.

    ``created`` is True only when this call inserted the queued row; then (and
    only then) the caller dispatches it. ``reason`` explains a False:
    ``already_queued`` (a pending row holds this head), ``already_reviewed``
    (an ingested run exists for this head) or ``stale_head`` (a newer head of
    the PR was already seen; ``run`` is that row). ``run`` is the row that holds the
    head either way (None only when a concurrent ingest closed the pending row
    between the conflict and the re-read). ``superseded`` counts older-head
    queued rows closed.
    """

    run: dict[str, Any] | None
    created: bool
    reason: str | None = None
    superseded: int = 0


@dataclass(frozen=True)
class IngestResult:
    """Outcome of :meth:`ReviewRepository.ingest_run`.

    ``created`` is False for an idempotent replay; ``finding_counts`` then stays
    empty because nothing was written.
    """

    run: dict[str, Any]
    created: bool
    finding_counts: dict[str, int] = field(default_factory=dict)


def _encode_json(value: Any) -> str | None:
    return None if value is None else json.dumps(value)


def _missing_table(exc: BaseException) -> bool:
    """A table a later migration creates is not there yet (the worker runs no Alembic).

    Used only for ``review_narratives`` (migration 100); remove once 100 is applied everywhere.
    """
    import asyncpg

    return isinstance(exc, asyncpg.exceptions.UndefinedTableError)


def _decode(row: Any, json_columns: Iterable[str]) -> dict[str, Any]:
    out = dict(row)
    for col in json_columns:
        if isinstance(out.get(col), str):
            with contextlib.suppress(json.JSONDecodeError):
                out[col] = json.loads(out[col])
    for key, value in out.items():
        if key in {"id", "first_run_id", "last_run_id", "finding_id", "run_id", "superseded_by"}:
            out[key] = None if value is None else str(value)
    return out


def _anchor(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": row["path"],
        "start_line": row["start_line"],
        "end_line": row["end_line"],
        "side": row["side"],
    }


class ReviewRepository(BaseRepository):
    """Runs, findings and finding events for neura-review in shadow mode."""

    RUNS = "review_runs"
    FINDINGS = "review_findings"
    EVENTS = "review_finding_events"

    @asynccontextmanager
    async def _scoped(self, tenant_id: str) -> AsyncIterator[Any]:
        if self._db.pool is None:
            raise PoolNotConnectedError
        async with (
            self._db.pool.acquire() as conn,
            conn.transaction(),
            tenant_scope(conn, tenant_id),
        ):
            yield conn

    @staticmethod
    async def _lock_pr(conn: Any, tenant_id: str, repo: str, pr_number: int) -> None:
        """Serialize intake and ingest per PR for the rest of the transaction.

        Without it, an intake's "already reviewed?" check and an ingest's
        closing of the queued row can interleave so that a queued row survives
        on a reviewed head, and two heads' intakes can supersede each other.
        """
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
            f"review_runs:{tenant_id}:{repo}#{pr_number}",
        )

    @staticmethod
    async def _fetch(conn: Any, query: str, *args: Any) -> list[dict[str, Any]]:
        records = await conn.fetch(translate_placeholders(query, len(args)), *args)
        return [dict(r) for r in records]

    # ------------------------------------------------------------------ ingest

    async def ingest_run(
        self,
        run: NewReviewRun,
        findings: Sequence[NewReviewFinding],
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> IngestResult:
        """Record one run and its findings; idempotent on the run key."""
        values = asdict(run)
        args = [
            _encode_json(values[c]) if c in _RUN_JSON_COLUMNS else values[c]
            for c in _RUN_INSERT_COLUMNS
        ]
        cols = ", ".join(("tenant_id", *_RUN_INSERT_COLUMNS))
        placeholders = ", ".join(["%s"] * (len(_RUN_INSERT_COLUMNS) + 1))
        async with self._scoped(tenant_id) as conn:
            await self._lock_pr(conn, tenant_id, run.repo, run.pr_number)
            inserted = await self._fetch(
                conn,
                f"INSERT INTO {self.RUNS} ({cols}) VALUES ({placeholders}) "
                "ON CONFLICT (tenant_id, repo, pr_number, head_sha, runner, attempt) "
                f"DO NOTHING RETURNING {', '.join(_RUN_READ_COLUMNS)}",
                tenant_id,
                *args,
            )
            if not inserted:
                existing = await self._fetch(
                    conn,
                    f"SELECT {', '.join(_RUN_READ_COLUMNS)} FROM {self.RUNS} "
                    "WHERE tenant_id = %s AND repo = %s AND pr_number = %s AND head_sha = %s "
                    "AND runner = %s AND attempt = %s",
                    tenant_id,
                    run.repo,
                    run.pr_number,
                    run.head_sha,
                    run.runner,
                    run.attempt,
                )
                row = _decode(existing[0], _RUN_JSON_COLUMNS)
                if row["review_sha256"] != run.review_sha256:
                    raise ReviewRunConflictError(row["id"])
                return IngestResult(run=row, created=False)

            run_row = _decode(inserted[0], _RUN_JSON_COLUMNS)
            run_row = await self._fulfil_queued(conn, tenant_id, run, run_row)
            canonical: dict[str, str] = {}
            # Every re-review, incremental or full, re-derives fingerprints from model text;
            # reconcile them with the PR's rows so a restated finding is not posted again.
            if findings:
                current = await self._fetch(
                    conn,
                    f"SELECT fingerprint, taxonomy_class, path, side, start_line, end_line, "
                    f"existing_code, mechanism_key, title, github_comment_id, created_at "
                    f"FROM {self.FINDINGS} "
                    "WHERE tenant_id = %s AND repo = %s AND pr_number = %s",
                    tenant_id,
                    run.repo,
                    run.pr_number,
                )
                canonical = canonical_fingerprints([asdict(f) for f in findings], current)
            counts = {"created": 0, "reseen": 0, "moved": 0, "reopened": 0}
            for finding in sorted(findings, key=lambda f: f.fingerprint):
                if finding.fingerprint in canonical:
                    finding = replace(finding, fingerprint=canonical[finding.fingerprint])
                event = await self._upsert_finding(conn, tenant_id, run, run_row["id"], finding)
                counts[event] += 1
        return IngestResult(run=run_row, created=True, finding_counts=counts)

    async def _fulfil_queued(
        self, conn: Any, tenant_id: str, run: NewReviewRun, run_row: dict[str, Any]
    ) -> dict[str, Any]:
        """Close the intake's queued row for this head now that a run exists."""
        closed = await self._fetch(
            conn,
            f"UPDATE {self.RUNS} SET status = 'superseded', status_reason = 'fulfilled', "
            "superseded_by = %s::uuid, updated_at = CURRENT_TIMESTAMP "
            "WHERE tenant_id = %s AND repo = %s AND pr_number = %s AND head_sha = %s "
            f"AND {_PENDING_PREDICATE} RETURNING trigger",
            run_row["id"],
            tenant_id,
            run.repo,
            run.pr_number,
            run.head_sha,
        )
        inherited = next((r["trigger"] for r in closed if r["trigger"]), None)
        if run.trigger is not None or inherited is None:
            return run_row
        updated = await self._fetch(
            conn,
            f"UPDATE {self.RUNS} SET trigger = %s WHERE id = %s::uuid "
            f"RETURNING {', '.join(_RUN_READ_COLUMNS)}",
            inherited,
            run_row["id"],
        )
        return _decode(updated[0], _RUN_JSON_COLUMNS)

    # ------------------------------------------------------------------ intake

    async def enqueue_queued_run(
        self,
        queued: QueuedReviewRun,
        *,
        rerun: bool = False,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> EnqueueResult:
        """Record that one PR head needs a review (webhook intake, shadow mode).

        Idempotent per head: a pending row or an ingested run for the same
        (repo, pr, head_sha) wins and nothing is inserted. ``rerun`` (an explicit
        ``@platform review`` of the current head) ignores the ingested runs, so a head whose
        run failed or already completed, or one pushed back over a newer head, is queued
        again; a pending row still wins, and so does a newer head with a later
        ``pull_request.updated_at``. A head already
        superseded, or older (by ``pull_request.updated_at``) than another head
        on the PR, is refused as ``stale_head``. A new row closes the queued
        rows of the PR's older heads as ``superseded`` (reason ``newer_head``),
        since only the newest head is worth reviewing. Runs under a per-PR
        advisory lock shared with :meth:`ingest_run`.
        """
        repo = queued.repo.lower()
        values = {**asdict(queued), "repo": repo}
        args = [values[c] for c in _QUEUED_INSERT_COLUMNS]
        cols = ", ".join(("tenant_id", *_QUEUED_INSERT_COLUMNS, "status"))
        placeholders = ", ".join(["%s"] * (len(_QUEUED_INSERT_COLUMNS) + 1))
        read = ", ".join(_RUN_READ_COLUMNS)
        head_key = (tenant_id, repo, queued.pr_number, queued.head_sha)
        head_where = "tenant_id = %s AND repo = %s AND pr_number = %s AND head_sha = %s"
        async with self._scoped(tenant_id) as conn:
            await self._lock_pr(conn, tenant_id, repo, queued.pr_number)
            reviewed = (
                []
                if rerun
                else await self._fetch(
                    conn,
                    f"SELECT {read} FROM {self.RUNS} WHERE {head_where} "
                    "AND review_doc IS NOT NULL ORDER BY created_at DESC, id DESC LIMIT 1",
                    *head_key,
                )
            )
            if reviewed:
                return EnqueueResult(
                    run=_decode(reviewed[0], _RUN_JSON_COLUMNS),
                    created=False,
                    reason="already_reviewed",
                )
            # A command's head is the PR's current head as of ``github_pr_updated_at``: a newer
            # head stamped later still wins. Only the untimed check (this head's row superseded
            # by a newer head) is skipped, since a force-push back makes that row stale itself.
            untimed_rerun = rerun and queued.github_pr_updated_at is None
            stale = None if untimed_rerun else await self._newer_head(conn, queued, head_key)
            if stale is not None:
                return EnqueueResult(run=stale, created=False, reason="stale_head")
            inserted = await self._fetch(
                conn,
                f"INSERT INTO {self.RUNS} ({cols}) VALUES ({placeholders}, 'queued') "
                f"ON CONFLICT (tenant_id, repo, pr_number, head_sha) WHERE {_PENDING_PREDICATE} "
                f"DO NOTHING RETURNING {read}",
                tenant_id,
                *args,
            )
            if not inserted:
                pending = await self._fetch(
                    conn,
                    f"SELECT {read} FROM {self.RUNS} WHERE {head_where} AND {_PENDING_PREDICATE}",
                    *head_key,
                )
                # Empty only if a concurrent ingest closed that row in between.
                return EnqueueResult(
                    run=_decode(pending[0], _RUN_JSON_COLUMNS) if pending else None,
                    created=False,
                    reason="already_queued",
                )
            row = _decode(inserted[0], _RUN_JSON_COLUMNS)
            if untimed_rerun:
                # No timestamp says which head is newer: leave the other heads' rows alone.
                return EnqueueResult(run=row, created=True)
            # Only ``queued`` rows: a ``running`` one belongs to a live runner,
            # whose ingest closes it. Rows stamped later than this delivery are
            # newer heads and stay (the stale check above makes that rare); so do
            # rows with the same timestamp, since a tie cannot say which is newer.
            superseded = await self._fetch(
                conn,
                f"UPDATE {self.RUNS} SET status = 'superseded', status_reason = 'newer_head', "
                "superseded_by = %s::uuid, updated_at = CURRENT_TIMESTAMP "
                "WHERE tenant_id = %s AND repo = %s AND pr_number = %s AND head_sha <> %s "
                "AND review_doc IS NULL AND status = 'queued' "
                "AND (%s::timestamptz IS NULL OR (github_pr_updated_at IS NULL AND NOT %s) "
                "OR github_pr_updated_at < %s::timestamptz) RETURNING id",
                row["id"],
                *head_key,
                queued.github_pr_updated_at,
                # A command only supersedes rows it can order itself after: an unstamped row
                # of another head may be the newer head.
                rerun,
                queued.github_pr_updated_at,
            )
        return EnqueueResult(run=row, created=True, superseded=len(superseded))

    async def set_pr_base_ref(
        self,
        repo: str,
        pr_number: int,
        base_ref: str,
        *,
        at: datetime | None = None,
        only_null: bool = False,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> int:
        """Record a PR's base branch, as of ``at``, on the PR's run rows; returns rows changed.

        The base ref is PR state: a retarget (``pull_request.edited``) or a backfill updates
        the PR's rows. A row whose ``base_ref_at`` is later than ``at`` is never changed, so an
        old snapshot delivered late cannot undo a newer value (a tie goes to this write: an
        edit stamped in the same second as the snapshot it changes); ``at=None`` is oldest.
        ``only_null`` fills rows that have no value yet. Readers take the latest
        ``base_ref_at`` (:meth:`ReviewJobsRepository.pr_base_ref`).
        """
        null_only = "AND base_ref IS NULL " if only_null else ""
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"UPDATE {self.RUNS} SET base_ref = %s, base_ref_at = %s "
                "WHERE tenant_id = %s AND repo = %s AND pr_number = %s "
                "AND base_ref IS DISTINCT FROM %s "
                "AND (base_ref_at IS NULL OR (%s::timestamptz IS NOT NULL "
                f"AND base_ref_at <= %s::timestamptz)) {null_only}RETURNING id",
                base_ref,
                at,
                tenant_id,
                repo.lower(),
                pr_number,
                base_ref,
                at,
                at,
            )
        return len(rows)

    async def _newer_head(
        self, conn: Any, queued: QueuedReviewRun, head_key: tuple[Any, ...]
    ) -> dict[str, Any] | None:
        """The row that shows this delivery's head is stale, if any.

        Stale means another head of the PR carries a later
        ``pull_request.updated_at`` (a late or redelivered webhook). Without a
        timestamp on this delivery, a head whose own row a newer head already
        superseded counts as stale. A head pushed again later (force-push back)
        carries a newer timestamp and is queued afresh.
        """
        read = ", ".join(_RUN_READ_COLUMNS)
        rows = await self._fetch(
            conn,
            f"SELECT {read} FROM {self.RUNS} WHERE tenant_id = %s AND repo = %s "
            "AND pr_number = %s AND ("
            "(head_sha = %s AND status = 'superseded' AND status_reason = 'newer_head' "
            "AND %s::timestamptz IS NULL) "
            "OR (head_sha <> %s AND %s::timestamptz IS NOT NULL "
            "AND github_pr_updated_at > %s::timestamptz)"
            ") ORDER BY created_at DESC, id DESC LIMIT 1",
            *head_key,
            queued.github_pr_updated_at,
            queued.head_sha,
            queued.github_pr_updated_at,
            queued.github_pr_updated_at,
        )
        return _decode(rows[0], _RUN_JSON_COLUMNS) if rows else None

    async def record_dispatch_outcome(
        self, run_id: str, reason: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> bool:
        """Note on a still-queued row what the dispatch seam did with it.

        Only touches a document-less ``queued`` row, so a late outcome can never
        rewrite a row an ingest or a newer head already closed. Returns whether
        a row was updated.
        """
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"UPDATE {self.RUNS} SET status_reason = %s, updated_at = CURRENT_TIMESTAMP "
                "WHERE tenant_id = %s AND id = %s::uuid AND review_doc IS NULL "
                "AND status = 'queued' RETURNING id",
                reason,
                tenant_id,
                run_id,
            )
        return bool(rows)

    async def _upsert_finding(
        self,
        conn: Any,
        tenant_id: str,
        run: NewReviewRun,
        run_id: str,
        finding: NewReviewFinding,
    ) -> str:
        """Create or refresh one finding row and append its event; returns the event kind."""
        values = asdict(finding)
        content = [
            _encode_json(values[c]) if c in _FINDING_JSON_COLUMNS else values[c]
            for c in _FINDING_CONTENT_COLUMNS
        ]
        key = (tenant_id, run.repo, run.pr_number, finding.fingerprint)
        select_sql = (
            f"SELECT id, status, blocking, path, start_line, end_line, side FROM {self.FINDINGS} "
            "WHERE tenant_id = %s AND repo = %s AND pr_number = %s AND fingerprint = %s "
            "FOR UPDATE"
        )
        current = await self._fetch(conn, select_sql, *key)
        if not current:
            cols = ", ".join(
                (
                    "tenant_id",
                    "repo",
                    "pr_number",
                    "fingerprint",
                    "first_run_id",
                    "last_run_id",
                    "last_seen_head_sha",
                    *_FINDING_CONTENT_COLUMNS,
                )
            )
            placeholders = ", ".join(["%s"] * (7 + len(_FINDING_CONTENT_COLUMNS)))
            created = await self._fetch(
                conn,
                f"INSERT INTO {self.FINDINGS} ({cols}) VALUES ({placeholders}) "
                "ON CONFLICT (tenant_id, repo, pr_number, fingerprint) DO NOTHING RETURNING id",
                *key,
                run_id,
                run_id,
                run.head_sha,
                *content,
            )
            if created:
                await self._append_event(
                    conn,
                    tenant_id,
                    str(created[0]["id"]),
                    run_id,
                    "created",
                    self._event_payload(run, finding),
                )
                return "created"
            # Lost an insert race to a concurrent ingest that has now committed.
            current = await self._fetch(conn, select_sql, *key)

        previous = current[0]
        finding_id = str(previous["id"])
        new_anchor = {
            "path": finding.path,
            "start_line": finding.start_line,
            "end_line": finding.end_line,
            "side": finding.side,
        }
        payload = self._event_payload(run, finding)
        reopen = previous["status"] in REOPENABLE_STATUSES
        lapsed = (
            not reopen
            and previous["status"] == "dismissed"
            and finding.blocking
            and not previous.get("blocking", True)
            and await self._dismissed_by_agent(conn, finding_id)
        )
        if reopen or lapsed:
            event = "reopened"
            payload["previous_status"] = previous["status"]
            if lapsed:
                payload.update(status="disputed", lapsed="agent_dismissal")
        elif _anchor(previous) != new_anchor:
            event = "moved"
            payload["previous_anchor"] = _anchor(previous)
        else:
            event = "reseen"

        sets = [f"{c} = %s" for c in _FINDING_CONTENT_COLUMNS]
        sets += ["last_run_id = %s", "last_seen_head_sha = %s", "updated_at = CURRENT_TIMESTAMP"]
        args: list[Any] = [*content, run_id, run.head_sha]
        if reopen:
            sets += [
                "status = 'open'",
                "status_source = 'review_run'",
                "status_actor = NULL",
                "status_reason = NULL",
                "status_at = CURRENT_TIMESTAMP",
            ]
        elif lapsed:
            sets += [
                "status = 'disputed'",
                "status_source = 'review_run'",
                "status_actor = NULL",
                "status_reason = %s",
                "status_at = CURRENT_TIMESTAMP",
            ]
            args.append(_AGENT_DISMISSAL_LAPSED)
        await conn.execute(
            translate_placeholders(
                f"UPDATE {self.FINDINGS} SET {', '.join(sets)} WHERE id = %s", len(args) + 1
            ),
            *args,
            finding_id,
        )
        await self._append_event(conn, tenant_id, finding_id, run_id, event, payload)
        return event

    async def _dismissed_by_agent(self, conn: Any, finding_id: str) -> bool:
        """Whether the finding's latest ``dismissed`` event came from a coding agent (D12)."""
        rows = await self._fetch(
            conn,
            f"SELECT payload->>'actor_kind' AS actor_kind FROM {self.EVENTS} "
            "WHERE finding_id = %s AND event = 'dismissed' ORDER BY seq DESC LIMIT 1",
            finding_id,
        )
        return bool(rows) and rows[0]["actor_kind"] == "agent"

    @staticmethod
    def _event_payload(run: NewReviewRun, finding: NewReviewFinding) -> dict[str, Any]:
        return {
            "external_run_id": run.external_run_id,
            "external_finding_id": finding.external_finding_id,
            "head_sha": run.head_sha,
            "runner": run.runner,
            "attempt": run.attempt,
            "severity": finding.severity,
            "confidence": finding.confidence,
            "blocking": finding.blocking,
            "anchor": {
                "path": finding.path,
                "start_line": finding.start_line,
                "end_line": finding.end_line,
                "side": finding.side,
            },
        }

    async def _append_event(
        self,
        conn: Any,
        tenant_id: str,
        finding_id: str,
        run_id: str | None,
        event: str,
        payload: dict[str, Any],
        actor: str | None = None,
    ) -> int:
        """Append one event with the next per-finding ``seq`` (caller holds the row lock)."""
        rows = await self._fetch(
            conn,
            f"SELECT COALESCE(MAX(seq) + 1, 0) AS next_seq FROM {self.EVENTS} "
            "WHERE finding_id = %s",
            finding_id,
        )
        seq = int(rows[0]["next_seq"]) if rows else 0
        await conn.execute(
            translate_placeholders(
                f"INSERT INTO {self.EVENTS} "
                "(tenant_id, finding_id, run_id, seq, event, payload, actor) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                7,
            ),
            tenant_id,
            finding_id,
            run_id,
            seq,
            event,
            json.dumps(payload),
            actor,
        )
        return seq

    async def move_finding_anchor(
        self,
        finding_id: str,
        *,
        start_line: int,
        end_line: int,
        head_sha: str,
        source: str,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        """Shift one finding's lines to ``head_sha`` (a rebase moved its code) and log ``moved``.

        Path, side and code stay; the fingerprint excludes lines, so the row keeps its history.
        False when the row is gone or already there.
        """
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"SELECT id, path, start_line, end_line, side FROM {self.FINDINGS} "
                "WHERE tenant_id = %s AND id = %s::uuid FOR UPDATE",
                tenant_id,
                finding_id,
            )
            if not rows or (rows[0]["start_line"], rows[0]["end_line"]) == (start_line, end_line):
                return False
            previous = rows[0]
            await conn.execute(
                translate_placeholders(
                    f"UPDATE {self.FINDINGS} SET start_line = %s, end_line = %s, "
                    "last_seen_head_sha = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s::uuid",
                    4,
                ),
                start_line,
                end_line,
                head_sha,
                finding_id,
            )
            await self._append_event(
                conn,
                tenant_id,
                finding_id,
                None,
                "moved",
                {
                    "source": source,
                    "head_sha": head_sha,
                    "previous_anchor": _anchor(previous),
                    "anchor": {**_anchor(previous), "start_line": start_line, "end_line": end_line},
                },
            )
        return True

    async def mark_findings_seen(
        self,
        finding_ids: Sequence[str],
        *,
        head_sha: str,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> int:
        """Record that these findings' lines were verified unchanged at ``head_sha``.

        A rebase that leaves a finding's code at the same lines does not move it
        (:meth:`move_finding_anchor`), but its anchor now belongs to the new head.
        Returns the number of rows advanced.
        """
        ids = [str(i) for i in finding_ids if i]
        if not ids:
            return 0
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"UPDATE {self.FINDINGS} SET last_seen_head_sha = %s, "
                "updated_at = CURRENT_TIMESTAMP "
                "WHERE tenant_id = %s AND id = ANY(%s::uuid[]) "
                "AND last_seen_head_sha IS DISTINCT FROM %s RETURNING id",
                head_sha,
                tenant_id,
                ids,
                head_sha,
            )
        return len(rows)

    async def retire_unposted_findings(
        self,
        repo: str,
        pr_number: int,
        previous: Mapping[str, str | None],
        *,
        reason: str,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> int:
        """Close open rows that a cross-layer post put up but never got onto GitHub.

        ``previous`` maps each fingerprint to the status its row had before the post (None: the
        post created the row). A created row becomes ``superseded``; a row the post reopened
        goes back to its earlier status. Rows with a GitHub comment are never touched.
        """
        if not previous:
            return 0
        fps = list(previous)
        restore = [previous[fp] or "superseded" for fp in fps]
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"UPDATE {self.FINDINGS} AS f SET status = v.st, status_source = 'review_run', "
                "status_actor = NULL, status_reason = %s, status_at = CURRENT_TIMESTAMP, "
                "updated_at = CURRENT_TIMESTAMP "
                "FROM (SELECT unnest(%s::text[]) AS fp, unnest(%s::text[]) AS st) AS v "
                "WHERE f.tenant_id = %s AND f.repo = %s AND f.pr_number = %s "
                "AND f.fingerprint = v.fp AND f.github_comment_id IS NULL AND f.status = 'open' "
                "RETURNING f.id",
                reason,
                fps,
                restore,
                tenant_id,
                repo.lower(),
                pr_number,
            )
        return len(rows)

    # ------------------------------------------------------------------- reads

    async def list_runs(
        self,
        *,
        repo: str,
        pr_number: int,
        tenant_id: str = DEFAULT_TENANT_ID,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Runs for one PR, newest first (without the stored document)."""
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"SELECT {', '.join(_RUN_READ_COLUMNS)} FROM {self.RUNS} "
                "WHERE tenant_id = %s AND repo = %s AND pr_number = %s "
                "ORDER BY created_at DESC, id DESC LIMIT %s",
                tenant_id,
                repo.lower(),
                pr_number,
                limit,
            )
        return [_decode(r, _RUN_JSON_COLUMNS) for r in rows]

    async def list_findings(
        self,
        *,
        repo: str,
        pr_number: int,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[dict[str, Any]]:
        """Findings for one PR, most severe first, then by location."""
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"SELECT * FROM {self.FINDINGS} "
                "WHERE tenant_id = %s AND repo = %s AND pr_number = %s "
                f"ORDER BY {_SEVERITY_ORDER}, path, start_line, fingerprint",
                tenant_id,
                repo.lower(),
                pr_number,
            )
        return [_decode(r, _FINDING_JSON_COLUMNS) for r in rows]

    async def list_finding_events(
        self,
        finding_ids: Sequence[str],
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[dict[str, Any]]:
        """Events for the given findings in replay order (finding, then ``seq``)."""
        if not finding_ids:
            return []
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"SELECT * FROM {self.EVENTS} "
                "WHERE tenant_id = %s AND finding_id = ANY(%s::uuid[]) "
                "ORDER BY finding_id, seq",
                tenant_id,
                list(finding_ids),
            )
        return [_decode(r, _EVENT_JSON_COLUMNS) for r in rows]

    async def list_inbox(
        self, filters: InboxFilters, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> tuple[list[dict[str, Any]], int]:
        """One page of PRs that have a review run, plus the filtered total.

        See :func:`inbox_query` for the row shape. Rows carry ``pr_state``
        (``open`` / ``closed`` / ``merged`` or ``None`` when the GitHub cache
        has not seen the PR) and ``job_active`` (a review job is pending or
        running).
        """
        sql, args = inbox_query(tenant_id, filters)
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(conn, sql, *args)
        total = int(rows[0]["total_count"]) if rows else 0
        if not rows and filters.offset:
            # Past the last page: count the filtered set so the client can recover.
            count_filters = replace(filters, limit=1, offset=0)
            sql, args = inbox_query(tenant_id, count_filters)
            async with self._scoped(tenant_id) as conn:
                head = await self._fetch(conn, sql, *args)
            total = int(head[0]["total_count"]) if head else 0
        return [_decode(r, ()) for r in rows], total

    async def list_finding_replies(
        self,
        *,
        repo: str,
        pr_number: int,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[dict[str, Any]]:
        """Thread replies on one PR's findings (``review_inbox``), oldest first.

        Only rows that can be tied to a finding are read; pair them with the
        findings via :func:`attach_replies`. Over ``MAX_FINDING_REPLIES`` the
        newest are kept. Rows for a comment deleted on GitHub come back with
        ``comment_deleted`` (and an edited one with ``comment_edited``); the bot's
        such rows past the cap come back too (at most ``MAX_FINDING_REPLIES``), with
        ``change_only``: not to show, only to correct the bot's event copy.
        """
        kinds = ", ".join(f"'{k}'" for k in _REPLY_INBOX_KINDS)
        pr_scope = "tenant_id = %s AND repo = %s AND pr_number = %s"
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                # Only rows tied to one of this PR's findings count toward the cap (not
                # every bot comment on the PR), the finding's own posted comment is not
                # a reply, and past the cap the newest are kept, then read oldest first.
                # Deleted rows are read so a deletion can hide the bot's event copy;
                # edited or deleted rows past the cap still come back, as
                # ``change_only``, so that copy stays hidden (or corrected) there too.
                f"WITH f AS (SELECT github_comment_id, github_thread_id FROM {self.FINDINGS} "
                f"WHERE {pr_scope}), "
                "linked AS (SELECT id, kind, finding_id, github_comment_id, in_reply_to_id, "
                "github_thread_id, actor_login, actor_association, actor_is_bot, "
                "actor_is_pr_author, body, head_sha, created_at, "
                "COALESCE((payload->>'comment_deleted')::boolean, false) AS comment_deleted, "
                "COALESCE((payload->>'comment_edited')::boolean, false) AS comment_edited "
                f"FROM review_inbox WHERE {pr_scope} AND kind IN ({kinds}) "
                "AND (body IS NOT NULL OR COALESCE((payload->>'comment_deleted')::boolean, false)) "
                "AND (finding_id IS NOT NULL "
                "OR in_reply_to_id IN (SELECT github_comment_id FROM f "
                "WHERE github_comment_id IS NOT NULL) "
                "OR github_thread_id IN (SELECT github_thread_id FROM f "
                "WHERE github_thread_id IS NOT NULL)) "
                "AND (github_comment_id IS NULL OR github_comment_id NOT IN "
                "(SELECT github_comment_id FROM f WHERE github_comment_id IS NOT NULL))), "
                "newest AS (SELECT * FROM linked ORDER BY created_at DESC, id DESC LIMIT %s) "
                "SELECT *, false AS change_only FROM newest "
                # Only the bot's comments have event copies to correct; bounded too.
                "UNION ALL (SELECT *, true AS change_only FROM linked "
                "WHERE (comment_deleted OR comment_edited) AND actor_is_bot "
                "AND github_comment_id IS NOT NULL AND id NOT IN (SELECT id FROM newest) "
                "ORDER BY created_at DESC, id DESC LIMIT %s) "
                "ORDER BY created_at, id",
                tenant_id,
                repo.lower(),
                pr_number,
                tenant_id,
                repo.lower(),
                pr_number,
                MAX_FINDING_REPLIES,
                MAX_FINDING_REPLIES,
            )
        return [_decode(r, ()) for r in rows]

    async def get_pr_meta(
        self,
        *,
        repo: str,
        pr_number: int,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """Title, body, author, branches and size of one PR from the ``github_prs`` cache."""
        cols = ", ".join((*_PR_META_COLUMNS, "body"))
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"SELECT {cols} FROM github_prs "
                "WHERE lower(repo_full_name) = %s AND pr_number = %s "
                "ORDER BY updated_at_remote DESC NULLS LAST, id DESC LIMIT 1",
                repo.lower(),
                pr_number,
            )
        return rows[0] if rows else None

    # ``pack_inputs`` (migration 099) is written and read only through the two methods
    # below, never in the shared run projections: the review worker does not run Alembic,
    # so ingest and run reads must keep working before neura-api applies 099.

    async def set_pack_inputs(
        self, run_id: str, pack_inputs: Mapping[str, Any], *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> bool:
        """Record what the run's context pack used (the manifest ``inputs`` and image pins)."""
        value = _encode_json(sanitize_pg_text(dict(pack_inputs)))
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"UPDATE {self.RUNS} SET pack_inputs = %s::jsonb "
                "WHERE tenant_id = %s AND id = %s::uuid RETURNING id",
                value,
                tenant_id,
                run_id,
            )
        return bool(rows)

    async def get_pack_inputs(
        self, run_id: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"SELECT pack_inputs FROM {self.RUNS} WHERE tenant_id = %s AND id = %s::uuid",
                tenant_id,
                run_id,
            )
        if not rows:
            return None
        return _decode(rows[0], ("pack_inputs",))["pack_inputs"]

    # ``review_narratives`` (migration 100, LIVE-CONTRACT A7.1) is read and written only through
    # the three methods below. The worker does not run Alembic, so before neura-api applies 100
    # a write is refused (False) and a read answers None instead of failing the caller.

    NARRATIVES = "review_narratives"
    _NARRATIVE_FIELDS = (
        "repo",
        "pr_number",
        "head_sha",
        "status",
        "doc",
        "generator",
        "created_at",
    )
    _NARRATIVE_COLUMNS = "run_id::text AS run_id, " + ", ".join(_NARRATIVE_FIELDS)

    async def save_narrative(
        self,
        *,
        run_id: str,
        repo: str,
        pr_number: int,
        head_sha: str,
        status: str,
        doc: Mapping[str, Any],
        generator: Mapping[str, Any],
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        """Store the validated narrative of one run (a rerun replaces it)."""
        try:
            async with self._scoped(tenant_id) as conn:
                rows = await self._fetch(
                    conn,
                    f"INSERT INTO {self.NARRATIVES} (tenant_id, run_id, repo, pr_number, "
                    "head_sha, status, doc, generator) "
                    "VALUES (%s, %s::uuid, %s, %s, %s, %s, %s::jsonb, %s::jsonb) "
                    "ON CONFLICT (run_id) DO UPDATE SET head_sha = EXCLUDED.head_sha, "
                    "status = EXCLUDED.status, doc = EXCLUDED.doc, generator = EXCLUDED.generator "
                    "RETURNING id",
                    tenant_id,
                    run_id,
                    repo.lower(),
                    pr_number,
                    head_sha,
                    status,
                    _encode_json(sanitize_pg_text(dict(doc))),
                    _encode_json(sanitize_pg_text(dict(generator))),
                )
        except Exception as exc:
            if not _missing_table(exc):
                raise
            return False
        return bool(rows)

    async def get_narrative(
        self, run_id: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        """The stored narrative row of one run, or None."""
        return await self._narrative_row(
            f"SELECT {self._NARRATIVE_COLUMNS} FROM {self.NARRATIVES} "
            "WHERE tenant_id = %s AND run_id = %s::uuid",
            tenant_id,
            run_id,
            tenant_id=tenant_id,
        )

    async def latest_narrative(
        self, *, repo: str, pr_number: int, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        """The narrative of the PR's newest narrated run, any head (an older head's stays visible).

        Ordered by the run's age, not by when the narrative was written, so a late or regenerated
        narrative of an older run never outranks a newer run's.
        """
        return await self._narrative_row(
            f"SELECT {', '.join('n.' + c for c in self._NARRATIVE_FIELDS)}, "
            f"n.run_id::text AS run_id FROM {self.NARRATIVES} n JOIN {self.RUNS} r "
            "ON r.id = n.run_id AND r.tenant_id = n.tenant_id "
            "WHERE n.tenant_id = %s AND n.repo = %s AND n.pr_number = %s "
            "ORDER BY r.created_at DESC, n.created_at DESC LIMIT 1",
            tenant_id,
            repo.lower(),
            pr_number,
            tenant_id=tenant_id,
        )

    async def _narrative_row(self, sql: str, *args: Any, tenant_id: str) -> dict[str, Any] | None:
        try:
            async with self._scoped(tenant_id) as conn:
                rows = await self._fetch(conn, sql, *args)
        except Exception as exc:
            if not _missing_table(exc):
                raise
            return None
        return _decode(rows[0], ("doc", "generator")) if rows else None

    async def get_review_doc(
        self, run_id: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        """The stored review document of one run, for re-derivation."""
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"SELECT review_doc FROM {self.RUNS} WHERE tenant_id = %s AND id = %s::uuid",
                tenant_id,
                run_id,
            )
        if not rows:
            return None
        return _decode(rows[0], ("review_doc",))["review_doc"]

    async def merged_with_open_blocking_guardrail(
        self,
        *,
        repo: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 100,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> Any:
        """Day-1 stop-the-line guardrail: PRs merged with an open blocking P0/P1 finding."""
        from neura.reviews.telemetry import (
            merged_reviewed_prs_count_query,
            merged_with_open_blocking_query,
            summarize_merged_with_open_blocking,
        )

        rows_sql, rows_args = merged_with_open_blocking_query(
            tenant_id, repo=repo, since=since, until=until, limit=limit
        )
        count_sql, count_args = merged_reviewed_prs_count_query(
            tenant_id, repo=repo, since=since, until=until
        )
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(conn, rows_sql, *rows_args)
            counts = await self._fetch(conn, count_sql, *count_args)
        total = int(counts[0]["total_merged_reviewed"]) if counts else 0
        return summarize_merged_with_open_blocking(rows, total_merged_reviewed=total)
