"""Evaluate eligible review comments with jev and store the answers (project 033, spec §6).

Moves rows between the two databases (ADR-0023, joined here in code):

* **main DB** — candidate comments (``github_pr_comment_facts`` +
  ``github_pr_comments`` + ``github_prs``), results in
  ``github_pr_comment_objective``, failures in
  ``github_pr_comment_objective_queue`` (migration 077);
* **telemetry DB** — originating sessions and their human prompts, through a
  :class:`~neura.telemetry.originating_sessions.TelemetryReader`;
* **GitHub** (optional :class:`~neura.github.pr_commit_source.PrCommitSource`) —
  each PR's full commit messages (trailers) and, per inline comment, the PR
  commit that last touched the commented line (blame). Without it the stored
  ``github_pr_commits`` list is used and line-level attribution is skipped.

Commit attribution: each comment is resolved with a
:class:`~neura.telemetry.commit_attribution.PrContext` (PR commits, the
commented line's commit, the PR author's linked user), so the commit rules of
:func:`~neura.telemetry.originating_sessions.resolve` run before the PR-level
ones. A comment with no session is queued ``no_session`` with an
``unattributed_reason`` (migration 078).

A comment is a candidate when it is eligible
(:func:`~neura.github.comment_objective.is_eligible`) and has no evaluation,
an evaluation under an older question set, or one older than the comment row
or its fact (edited body, re-derived class). A candidate is only re-asked when
its evaluation input changed: the stored ``input_hash`` fingerprints
(question-set key, jev state). A row touched for an unrelated reason (a
``updated_at`` bump, a re-classification to the same class) is just stamped
``evaluated_at = now()`` and costs no jev call. Queued comments wait: ``retry``
until ``next_attempt_at`` (exponential backoff), ``no_session`` for
:data:`NO_SESSION_RECHECK` (links appear as telemetry is ingested).

Idempotent: results upsert by ``comment_id``. Resumable: selection only
returns pending rows, so an interrupted run continues where it stopped.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import structlog

from neura.github import review_themes
from neura.github.comment_classifier import clean_body
from neura.github.comment_objective import (
    ELIGIBLE_CLASSES,
    INELIGIBLE_REVIEWER_KINDS,
    MAX_PRIOR_COMMENTS,
    QUESTION_SET,
    V2_BOOLEANS,
    CommentInput,
    ObjectiveRow,
    PrInput,
    PriorComment,
    SessionPlan,
    aftermath_from_row,
    build_state,
    build_state_v2,
    select_prompts,
    to_row,
)
from neura.telemetry.commit_attribution import PrCommit, PrContext
from neura.telemetry.jev import JevClient, QuestionSet, safe_error
from neura.telemetry.jev_windows import input_hash
from neura.telemetry.originating_sessions import (
    MemoReader,
    Resolution,
    TelemetryReader,
    explain_unattributed,
    resolve,
)

if TYPE_CHECKING:
    from neura.github.pr_commit_source import PrCommitSource

logger = structlog.get_logger(__name__)

LOCK_KEY = "neura.comment_objective"
NO_SESSION_RECHECK = timedelta(days=1)
RETRY_BASE = timedelta(minutes=15)
RETRY_CAP = timedelta(hours=24)
DEFAULT_MAX_COMMENTS = 300
DEFAULT_BATCH_SIZE = 50

_CANDIDATES_SQL = """
SELECT c.id::text AS comment_id, c.pr_id::text AS pr_id, c.body, c.path,
       coalesce(c.created_at_remote, c.created_at) AS comment_created_at,
       c.line, c.original_line, c.side, c.commit_id, c.original_commit_id,
       c.diff_hunk, c.is_resolved, c.is_outdated, c.github_comment_id,
       f.class, f.reviewer_kind, f.rule_id, f.addressed_evidence,
       o.question_set AS prev_question_set, o.input_hash AS prev_input_hash,
       p.repo_full_name, p.pr_number, p.title, p.body AS pr_body, p.head_branch,
       p.author_login AS pr_author_login, p.created_at_remote AS pr_created_at,
       (SELECT count(*) FROM github_pr_commits pc
         WHERE lower(pc.repo_full_name) = lower(p.repo_full_name)
           AND pc.pr_number = p.pr_number
           AND pc.committed_at > coalesce(c.created_at_remote, c.created_at)) AS later_commits,
       (SELECT l.user_id::text FROM user_identity_links l
         WHERE l.provider = 'github' AND lower(l.external_id) = lower(p.author_login)
         ORDER BY l.user_id LIMIT 1) AS author_user_id
FROM github_pr_comment_facts f
JOIN github_pr_comments c ON c.id = f.comment_id
JOIN github_prs p ON p.id = f.pr_id
LEFT JOIN github_pr_comment_objective o
       ON o.comment_id = f.comment_id AND o.question_set = $3
LEFT JOIN github_pr_comment_objective_queue q ON q.comment_id = f.comment_id
WHERE f.class = ANY($1::text[])
  AND NOT (f.reviewer_kind = ANY($2::text[]))
  AND ($4::text IS NULL OR c.id > $4::uuid)
  AND (
        o.comment_id IS NULL
     OR $8::boolean
     OR greatest(c.updated_at, f.classified_at) > o.evaluated_at
  )
  AND (
        q.comment_id IS NULL
     OR $6::boolean
     OR (q.state = 'retry' AND q.next_attempt_at <= now())
     OR (q.state = 'no_session' AND q.updated_at <= now() - $7::interval)
  )
ORDER BY c.id
LIMIT $5
"""

#: Earlier eligible comments of one repo (for the same-theme context): bodies are
#: cut to their head here; only a first line reaches the state.
_REPO_COMMENTS_SQL = """
SELECT DISTINCT ON (c.github_comment_id, c.kind)
       c.github_comment_id, left(c.body, 600) AS body, c.path, f.rule_id, f.class,
       coalesce(c.created_at_remote, c.created_at) AS created_at, p.pr_number
FROM github_pr_comment_facts f
JOIN github_pr_comments c ON c.id = f.comment_id
JOIN github_prs p ON p.id = f.pr_id
WHERE lower(p.repo_full_name) = lower($1)
  AND f.class = ANY($2::text[])
  AND NOT (f.reviewer_kind = ANY($3::text[]))
ORDER BY c.github_comment_id, c.kind, c.id
"""
MAX_REPO_COMMENTS = 5_000

_UPSERT_SQL = """
INSERT INTO github_pr_comment_objective (
    comment_id, pr_id, question_set, originating_session_ids, link_confidence, link_rule,
    prompt_count, issue_unspecified_p, preventable_p, missing, missing_probs, agent_error_p,
    evaluated_at, input_tokens, input_hash,
    requirement_stated_p, constraint_stated_p, convention_documented_p,
    knowable_before_coding_p, agent_ignored_instruction_p, verification_would_catch_p,
    comment_valid_p, comment_addressed, aftermath
) VALUES ($1::uuid, $2::uuid, $3, $4::text[], $5, $6, $7, $8, $9, $10, $11::jsonb, $12,
          now(), $13, $14, $15, $16, $17, $18, $19, $20, $21, $22, $23::jsonb)
ON CONFLICT (comment_id, question_set) DO UPDATE SET
    pr_id = EXCLUDED.pr_id, question_set = EXCLUDED.question_set,
    originating_session_ids = EXCLUDED.originating_session_ids,
    link_confidence = EXCLUDED.link_confidence, link_rule = EXCLUDED.link_rule,
    prompt_count = EXCLUDED.prompt_count,
    issue_unspecified_p = EXCLUDED.issue_unspecified_p, preventable_p = EXCLUDED.preventable_p,
    missing = EXCLUDED.missing, missing_probs = EXCLUDED.missing_probs,
    agent_error_p = EXCLUDED.agent_error_p, evaluated_at = now(),
    input_tokens = EXCLUDED.input_tokens, input_hash = EXCLUDED.input_hash,
    requirement_stated_p = EXCLUDED.requirement_stated_p,
    constraint_stated_p = EXCLUDED.constraint_stated_p,
    convention_documented_p = EXCLUDED.convention_documented_p,
    knowable_before_coding_p = EXCLUDED.knowable_before_coding_p,
    agent_ignored_instruction_p = EXCLUDED.agent_ignored_instruction_p,
    verification_would_catch_p = EXCLUDED.verification_would_catch_p,
    comment_valid_p = EXCLUDED.comment_valid_p,
    comment_addressed = EXCLUDED.comment_addressed, aftermath = EXCLUDED.aftermath
"""

_ENQUEUE_SQL = """
INSERT INTO github_pr_comment_objective_queue (
    comment_id, state, attempts, last_error, updated_at, next_attempt_at, unattributed_reason
) VALUES ($1::uuid, $2, 1, $3, now(), now() + $4::interval, $6)
ON CONFLICT (comment_id) DO UPDATE SET
    unattributed_reason = EXCLUDED.unattributed_reason,
    attempts = CASE WHEN github_pr_comment_objective_queue.state = EXCLUDED.state
                    THEN github_pr_comment_objective_queue.attempts + 1 ELSE 1 END,
    state = EXCLUDED.state, last_error = EXCLUDED.last_error, updated_at = now(),
    next_attempt_at = now() + CASE
        WHEN EXCLUDED.state = 'retry' THEN least(
            $5::interval, $4::interval * power(2, github_pr_comment_objective_queue.attempts)
        )
        ELSE $4::interval END
"""


class MainStore:
    """Main-DB reads/writes over one asyncpg connection."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    async def try_lock(self) -> bool:
        return bool(
            await self._conn.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", LOCK_KEY)
        )

    async def unlock(self) -> None:
        await self._conn.execute("SELECT pg_advisory_unlock(hashtext($1))", LOCK_KEY)

    async def candidates(
        self,
        qs_key: str,
        *,
        after_id: str | None,
        limit: int,
        include_queued: bool = False,
        reattribute: bool = False,
    ) -> list[dict[str, Any]]:
        rows = await self._conn.fetch(
            _CANDIDATES_SQL,
            sorted(ELIGIBLE_CLASSES),
            sorted(INELIGIBLE_REVIEWER_KINDS),
            qs_key,
            after_id,
            limit,
            include_queued,
            NO_SESSION_RECHECK,
            reattribute,
        )
        return [dict(r) for r in rows]

    async def save(self, row: ObjectiveRow) -> None:
        async with self._conn.transaction():
            await self._conn.execute(
                _UPSERT_SQL,
                row.comment_id,
                row.pr_id,
                row.question_set,
                row.originating_session_ids,
                row.link_confidence,
                row.link_rule,
                row.prompt_count,
                row.issue_unspecified_p,
                row.preventable_p,
                row.missing,
                json.dumps(row.missing_probs),
                row.agent_error_p,
                row.input_tokens,
                row.input_hash,
                *(row.v2_probs.get(col) for col in V2_BOOLEANS.values()),
                row.comment_addressed,
                json.dumps(row.aftermath),
            )
            await self._conn.execute(
                "DELETE FROM github_pr_comment_objective_queue WHERE comment_id = $1::uuid",
                row.comment_id,
            )

    async def touch(
        self,
        comment_id: str,
        session_ids: Sequence[str] | None = None,
        link_confidence: str | None = None,
        link_rule: str | None = None,
        question_set: str = QUESTION_SET.key,
    ) -> None:
        """Mark an unchanged evaluation current without asking jev again.

        The attribution (sessions, rule, confidence) is refreshed even when the jev input is
        unchanged: a stronger rule can name the same prompts through different sessions."""
        async with self._conn.transaction():
            await self._conn.execute(
                "UPDATE github_pr_comment_objective SET evaluated_at = now(), "
                "originating_session_ids = coalesce($2::text[], originating_session_ids), "
                "link_confidence = coalesce($3, link_confidence), "
                "link_rule = coalesce($4, link_rule) "
                "WHERE comment_id = $1::uuid AND question_set = $5",
                comment_id,
                list(session_ids) if session_ids is not None else None,
                link_confidence,
                link_rule,
                question_set,
            )
            await self._conn.execute(
                "DELETE FROM github_pr_comment_objective_queue WHERE comment_id = $1::uuid",
                comment_id,
            )

    async def enqueue(
        self, comment_id: str, state: str, error: str | None, reason: str | None = None
    ) -> None:
        base = RETRY_BASE if state == "retry" else NO_SESSION_RECHECK
        async with self._conn.transaction():
            if state == "no_session":
                # A comment re-resolved to no session must not keep a stale evaluation
                # (the dashboard would still count it as linked).
                await self._conn.execute(
                    "DELETE FROM github_pr_comment_objective WHERE comment_id = $1::uuid",
                    comment_id,
                )
            await self._conn.execute(
                _ENQUEUE_SQL, comment_id, state, error, base, RETRY_CAP, reason
            )

    async def repo_comments(self, repo_full_name: str) -> list[dict[str, Any]]:
        """Eligible comments of one repo, newest first (bounded): the same-theme pool."""
        rows = await self._conn.fetch(
            _REPO_COMMENTS_SQL,
            repo_full_name,
            sorted(ELIGIBLE_CLASSES),
            sorted(INELIGIBLE_REVIEWER_KINDS),
        )
        out = [dict(r) for r in rows]
        out.sort(key=lambda r: r["created_at"] or datetime.min.replace(tzinfo=UTC), reverse=True)
        return out[:MAX_REPO_COMMENTS]

    async def pr_commits(self, repo_full_name: str, pr_number: int) -> list[PrCommit]:
        """The PR's stored commits (``github_pr_commits``, migration 075): headline only."""
        rows = await self._conn.fetch(
            "SELECT sha, message_headline, committed_at, author_login FROM github_pr_commits "
            "WHERE lower(repo_full_name) = lower($1) AND pr_number = $2 "
            "ORDER BY committed_at NULLS LAST, sha",
            repo_full_name,
            pr_number,
        )
        return [
            PrCommit(
                sha=r["sha"].lower(),
                message=r["message_headline"] or "",
                committed_at=r["committed_at"],
                author_login=r["author_login"],
            )
            for r in rows
        ]


@dataclass
class RunStats:
    evaluated: int = 0
    no_session: int = 0
    unattributed: dict[str, int] = field(default_factory=dict)
    rules: dict[str, int] = field(default_factory=dict)
    unchanged: int = 0
    failed: int = 0
    input_tokens: int = 0
    last_id: str | None = None
    pr_resolutions: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "evaluated": self.evaluated,
            "no_session": self.no_session,
            "unchanged": self.unchanged,
            "failed": self.failed,
            "input_tokens": self.input_tokens,
            "pr_resolutions": self.pr_resolutions,
            "unattributed": dict(sorted(self.unattributed.items())),
            "rules": dict(sorted(self.rules.items())),
            "last_id": self.last_id,
            "question_set": QUESTION_SET.key,
        }


def _inputs(row: dict[str, Any]) -> tuple[CommentInput, PrInput]:
    comment = CommentInput(
        comment_id=row["comment_id"],
        pr_id=row["pr_id"],
        body=row.get("body"),
        path=row.get("path"),
        klass=row["class"],
        reviewer_kind=row.get("reviewer_kind") or "unknown",
        created_at=row.get("comment_created_at"),
    )
    pr = PrInput(
        pr_id=row["pr_id"],
        repo_full_name=row["repo_full_name"],
        pr_number=int(row["pr_number"]),
        title=row.get("title") or "",
        body=row.get("pr_body"),
        head_branch=row.get("head_branch"),
    )
    return comment, pr


ResolutionKey = tuple[str, int, datetime | None, str | None]


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _line_anchor(row: dict[str, Any]) -> tuple[str, int] | None:
    """``(ref, line)`` to blame for an inline comment on the PR's side of the diff.

    The comment's *original* commit + line pin where it was made (``line`` / ``commit_id``
    move with later pushes and are NULL once outdated). Left-side (base) lines are
    deleted code: no PR commit wrote them.
    """
    if not row.get("path") or (row.get("side") or "RIGHT") != "RIGHT":
        return None
    for ref_key, line_key in (("original_commit_id", "original_line"), ("commit_id", "line")):
        ref, line = row.get(ref_key), _int(row.get(line_key))
        if isinstance(ref, str) and ref and line:
            return ref, line
    return None


async def _pr_context(
    row: dict[str, Any],
    store: MainStore,
    source: PrCommitSource | None,
    commits_cache: dict[tuple[str, int], list[PrCommit]],
) -> PrContext:
    repo, number = row["repo_full_name"], int(row["pr_number"])
    key = (repo.lower(), number)
    if key not in commits_cache:
        commits = await source.commits(repo, number) if source is not None else None
        commits_cache[key] = commits if commits else await store.pr_commits(repo, number)
    ctx = PrContext(
        commits=commits_cache[key],
        author_login=row.get("pr_author_login"),
        author_user_id=row.get("author_user_id"),
    )
    anchor = _line_anchor(row) if source is not None and ctx.commits else None
    if anchor is not None:
        sha = await source.line_commit(repo, anchor[0], row["path"], anchor[1])  # type: ignore[union-attr]
        if sha and sha in set(ctx.shas):
            ctx.line_sha = sha
    return ctx


def _first_line(body: str | None) -> str:
    """First non-empty prose line of a comment (quotes, fences and HTML comments skipped)."""
    in_fence = False
    for raw in (body or "").splitlines():
        stripped = raw.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence or not stripped or stripped.startswith((">", "<!--")):
            continue
        line = clean_body(stripped).strip().lstrip("#*-• ").strip()
        if line:
            return line
    return ""


def prior_same_theme(
    row: Mapping[str, Any], pool: Sequence[Mapping[str, Any]], limit: int = MAX_PRIOR_COMMENTS
) -> list[PriorComment]:
    """Up to ``limit`` earlier comments with this comment's review theme (slip type + path
    area, :mod:`neura.github.review_themes`), newest first; first lines only, deduped.

    ``pool`` is the repo's eligible comments, newest first (:meth:`MainStore.repo_comments`).
    The catch-all slip type has no theme, so it gets no prior comments.
    """
    slip = review_themes.slip_type(
        row.get("body"), rule_id=row.get("rule_id"), cls=row.get("class")
    )
    if slip == review_themes.UNTHEMED_SLIP:
        return []
    area = review_themes.path_area(row.get("path"))
    before = row.get("comment_created_at")
    own = row.get("github_comment_id")
    out: list[PriorComment] = []
    seen: set[str] = set()
    for c in pool:
        created = c.get("created_at")
        if before is None or created is None or created >= before:
            continue
        if own is not None and c.get("github_comment_id") == own:
            continue
        if review_themes.path_area(c.get("path")) != area:
            continue
        if (
            review_themes.slip_type(c.get("body"), rule_id=c.get("rule_id"), cls=c.get("class"))
            != slip
        ):
            continue
        line = _first_line(c.get("body"))
        if not line or line in seen:
            continue
        seen.add(line)
        out.append(PriorComment(line, c.get("pr_number"), c.get("path")))
        if len(out) >= limit:
            break
    return out


async def _plan(reader: Any, session_ids: Sequence[str], before: datetime | None) -> SessionPlan:
    """The originating sessions' plan / final assistant summary (text only), if the reader
    supports it (``assistant_texts``); an empty plan otherwise."""
    fn = getattr(reader, "assistant_texts", None)
    if fn is None or not session_ids:
        return SessionPlan()
    return SessionPlan(tuple(await fn(list(session_ids), before)))


async def build_state_for(
    row: Mapping[str, Any],
    comment: CommentInput,
    pr: PrInput,
    prompts: Sequence[Any],
    res: Resolution,
    reader: Any,
    store: Any,
    qs: QuestionSet,
    repo_pools: dict[str, list[dict[str, Any]]],
) -> tuple[str, dict[str, Any]]:
    """``(state, aftermath dict)`` for ``qs``: v1 keeps its original layout."""
    if qs.version < 2:
        return build_state(prompts, pr, comment), {}
    after = aftermath_from_row(row)
    key = pr.repo_full_name.lower()
    if key not in repo_pools:
        fetch = getattr(store, "repo_comments", None)
        repo_pools[key] = await fetch(pr.repo_full_name) if fetch is not None else []
    prior = prior_same_theme(row, repo_pools[key])
    # Same bound as the prompts: sessions attributed through a later commit keep their plan.
    before = comment.created_at
    plan = await _plan(reader, res.session_ids, before)
    state = build_state_v2(
        prompts,
        pr,
        comment,
        diff_hunk=row.get("diff_hunk"),
        plan=plan,
        aftermath=after,
        prior=prior,
    )
    return state, after.as_dict()


async def process_batch(
    rows: Sequence[dict[str, Any]],
    store: MainStore,
    reader: TelemetryReader,
    jev: JevClient,
    stats: RunStats,
    *,
    qs: QuestionSet = QUESTION_SET,
    resolutions: dict[ResolutionKey, Resolution | None] | None = None,
    commit_source: PrCommitSource | None = None,
    commits_cache: dict[tuple[str, int], list[PrCommit]] | None = None,
    repo_pools: dict[str, list[dict[str, Any]]] | None = None,
) -> None:
    """Resolve originating sessions per (PR, comment time, commented line's commit), evaluate
    changed comments concurrently, write each as it completes.

    Resolution depends on the comment time (only sessions steered before it count) and on the
    PR commit behind the commented line, so it is keyed by ``(repo, pr, created_at,
    line_sha)``; wrap ``reader`` in :class:`~neura.telemetry.originating_sessions.MemoReader`
    to share the telemetry reads.
    """
    cache = resolutions if resolutions is not None else {}
    pr_commits = commits_cache if commits_cache is not None else {}
    pools = repo_pools if repo_pools is not None else {}
    jobs: list[tuple[CommentInput, Resolution, int, str, str, dict[str, Any]]] = []
    for row in rows:
        stats.last_id = row["comment_id"]
        comment, pr = _inputs(row)
        key: ResolutionKey = (pr.repo_full_name.lower(), pr.pr_number, comment.created_at, None)
        try:
            ctx = await _pr_context(row, store, commit_source, pr_commits)
            key = (*key[:3], ctx.line_sha)
            if key not in cache:
                cache[key] = await resolve(
                    reader,
                    pr.repo_full_name,
                    pr.pr_number,
                    before=comment.created_at,
                    context=ctx,
                )
                stats.pr_resolutions += 1
            res = cache[key]
            prompts = select_prompts(res.prompts, before=comment.created_at) if res else []
            reason = (
                await explain_unattributed(reader, pr.repo_full_name, ctx)
                if res is None or not prompts
                else None
            )
        except Exception as exc:  # noqa: BLE001 — queued, retried next run
            logger.warning("comment_objective.resolve_failed", pr=key, error=safe_error(exc))
            await store.enqueue(comment.comment_id, "retry", f"resolve: {safe_error(exc)}"[:500])
            stats.failed += 1
            continue
        if res is None or not prompts:
            await store.enqueue(comment.comment_id, "no_session", None, reason)
            stats.no_session += 1
            stats.unattributed[reason or "no_match"] = (
                stats.unattributed.get(reason or "no_match", 0) + 1
            )
            continue
        try:
            state, after = await build_state_for(
                row, comment, pr, prompts, res, reader, store, qs, pools
            )
        except Exception as exc:  # noqa: BLE001 — queued, retried next run
            logger.warning("comment_objective.state_failed", error=safe_error(exc))
            await store.enqueue(comment.comment_id, "retry", f"state: {safe_error(exc)}"[:500])
            stats.failed += 1
            continue
        stats.rules[res.rule] = stats.rules.get(res.rule, 0) + 1
        digest = input_hash(qs.key, state)
        if row.get("prev_question_set") == qs.key and row.get("prev_input_hash") == digest:
            await store.touch(
                comment.comment_id,
                res.session_ids,
                res.link_confidence,
                res.rule,
                question_set=qs.key,
            )
            stats.unchanged += 1
            continue
        jobs.append((comment, res, len(prompts), state, digest, after))

    async def write(
        job: tuple[CommentInput, Resolution, int, str, str, dict[str, Any]], task: Any
    ) -> None:
        comment, res, n_prompts, _state, digest, after = job
        result = task.exception() or task.result()
        if isinstance(result, BaseException):
            logger.warning(
                "comment_objective.jev_failed",
                comment_id=comment.comment_id,
                error=safe_error(result),
            )
            await store.enqueue(comment.comment_id, "retry", f"jev: {safe_error(result)}"[:500])
            stats.failed += 1
            return
        out = to_row(comment, res.session_ids, res.link_confidence, result, qs)
        out.link_rule = res.rule
        out.prompt_count = n_prompts
        out.input_hash = digest
        if after:
            out.aftermath = after
            out.comment_addressed = after.get("addressed")
        await store.save(out)
        stats.evaluated += 1
        stats.input_tokens += out.input_tokens

    tasks = {asyncio.ensure_future(jev.evaluate(job[3], qs)): job for job in jobs}
    pending = set(tasks)
    try:
        while pending:
            finished, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in finished:
                await write(tasks[task], task)
    finally:
        for task in pending:
            task.cancel()


async def run(
    store: MainStore,
    reader: TelemetryReader,
    jev: JevClient,
    *,
    max_comments: int | None = DEFAULT_MAX_COMMENTS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    include_queued: bool = False,
    reattribute: bool = False,
    progress: Callable[[RunStats], None] | None = None,
    commit_source: PrCommitSource | None = None,
) -> dict[str, Any]:
    """Evaluate pending comments (``max_comments=None``: all of them, the backfill).

    ``commit_source`` (GitHub) adds commit trailers and line blame; the caller closes it.
    """
    if not await store.try_lock():
        return {"status": "locked"}
    stats = RunStats()
    reader = MemoReader(reader)
    resolutions: dict[ResolutionKey, Resolution | None] = {}
    commits_cache: dict[tuple[str, int], list[PrCommit]] = {}
    repo_pools: dict[str, list[dict[str, Any]]] = {}
    try:
        after: str | None = None
        seen = 0
        while True:
            limit = batch_size
            if max_comments is not None:
                limit = min(limit, max_comments - seen)
                if limit <= 0:
                    break
            rows = await store.candidates(
                QUESTION_SET.key,
                after_id=after,
                limit=limit,
                include_queued=include_queued,
                reattribute=reattribute,
            )
            if not rows:
                break
            await process_batch(
                rows,
                store,
                reader,
                jev,
                stats,
                resolutions=resolutions,
                commit_source=commit_source,
                commits_cache=commits_cache,
                repo_pools=repo_pools,
            )
            seen += len(rows)
            after = rows[-1]["comment_id"]
            if progress is not None:
                progress(stats)
            if len(rows) < limit:
                break
    finally:
        await store.unlock()
    return {"status": "ok", **stats.as_dict()}
