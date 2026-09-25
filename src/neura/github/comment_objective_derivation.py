"""Evaluate eligible review comments with jev and store the answers (project 033, spec §6).

Moves rows between the two databases (ADR-0023, joined here in code):

* **main DB** — candidate comments (``github_pr_comment_facts`` +
  ``github_pr_comments`` + ``github_prs``), results in
  ``github_pr_comment_objective``, failures in
  ``github_pr_comment_objective_queue`` (migration 077);
* **telemetry DB** — originating sessions and their human prompts, through a
  :class:`~neura.telemetry.originating_sessions.TelemetryReader`.

A comment is a candidate when it is eligible
(:func:`~neura.github.comment_objective.is_eligible`) and has no evaluation,
an evaluation under an older question set, or one older than the comment row
or its fact (edited body, re-derived class). Queued comments wait: ``retry``
until ``next_attempt_at`` (exponential backoff), ``no_session`` for
:data:`NO_SESSION_RECHECK` (links appear as telemetry is ingested).

Idempotent: results upsert by ``comment_id``. Resumable: selection only
returns pending rows, so an interrupted run continues where it stopped.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import structlog

from neura.github.comment_objective import (
    ELIGIBLE_CLASSES,
    INELIGIBLE_REVIEWER_KINDS,
    QUESTION_SET,
    CommentInput,
    ObjectiveRow,
    PrInput,
    build_state,
    select_prompts,
    to_row,
)
from neura.telemetry.jev import JevClient, QuestionSet, safe_error
from neura.telemetry.originating_sessions import Resolution, TelemetryReader, resolve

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
       f.class, f.reviewer_kind,
       p.repo_full_name, p.pr_number, p.title, p.body AS pr_body, p.head_branch
FROM github_pr_comment_facts f
JOIN github_pr_comments c ON c.id = f.comment_id
JOIN github_prs p ON p.id = f.pr_id
LEFT JOIN github_pr_comment_objective o ON o.comment_id = f.comment_id
LEFT JOIN github_pr_comment_objective_queue q ON q.comment_id = f.comment_id
WHERE f.class = ANY($1::text[])
  AND NOT (f.reviewer_kind = ANY($2::text[]))
  AND ($4::text IS NULL OR c.id > $4::uuid)
  AND (
        o.comment_id IS NULL
     OR o.question_set <> $3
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

_UPSERT_SQL = """
INSERT INTO github_pr_comment_objective (
    comment_id, pr_id, question_set, originating_session_ids, link_confidence, link_rule,
    prompt_count, issue_unspecified_p, preventable_p, missing, missing_probs, agent_error_p,
    evaluated_at, input_tokens
) VALUES ($1::uuid, $2::uuid, $3, $4::text[], $5, $6, $7, $8, $9, $10, $11::jsonb, $12,
          now(), $13)
ON CONFLICT (comment_id) DO UPDATE SET
    pr_id = EXCLUDED.pr_id, question_set = EXCLUDED.question_set,
    originating_session_ids = EXCLUDED.originating_session_ids,
    link_confidence = EXCLUDED.link_confidence, link_rule = EXCLUDED.link_rule,
    prompt_count = EXCLUDED.prompt_count,
    issue_unspecified_p = EXCLUDED.issue_unspecified_p, preventable_p = EXCLUDED.preventable_p,
    missing = EXCLUDED.missing, missing_probs = EXCLUDED.missing_probs,
    agent_error_p = EXCLUDED.agent_error_p, evaluated_at = now(),
    input_tokens = EXCLUDED.input_tokens
"""

_ENQUEUE_SQL = """
INSERT INTO github_pr_comment_objective_queue (
    comment_id, state, attempts, last_error, updated_at, next_attempt_at
) VALUES ($1::uuid, $2, 1, $3, now(), now() + $4::interval)
ON CONFLICT (comment_id) DO UPDATE SET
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
            )
            await self._conn.execute(
                "DELETE FROM github_pr_comment_objective_queue WHERE comment_id = $1::uuid",
                row.comment_id,
            )

    async def enqueue(self, comment_id: str, state: str, error: str | None) -> None:
        base = RETRY_BASE if state == "retry" else NO_SESSION_RECHECK
        await self._conn.execute(_ENQUEUE_SQL, comment_id, state, error, base, RETRY_CAP)


@dataclass
class RunStats:
    evaluated: int = 0
    no_session: int = 0
    failed: int = 0
    input_tokens: int = 0
    last_id: str | None = None
    pr_resolutions: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "evaluated": self.evaluated,
            "no_session": self.no_session,
            "failed": self.failed,
            "input_tokens": self.input_tokens,
            "pr_resolutions": self.pr_resolutions,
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


async def process_batch(
    rows: Sequence[dict[str, Any]],
    store: MainStore,
    reader: TelemetryReader,
    jev: JevClient,
    stats: RunStats,
    *,
    qs: QuestionSet = QUESTION_SET,
    resolutions: dict[tuple[str, int], Resolution | None] | None = None,
) -> None:
    """Resolve each PR once, evaluate its comments concurrently, write serially."""
    cache = resolutions if resolutions is not None else {}
    jobs: list[tuple[CommentInput, Resolution, int, str]] = []
    for row in rows:
        stats.last_id = row["comment_id"]
        comment, pr = _inputs(row)
        key = (pr.repo_full_name.lower(), pr.pr_number)
        try:
            if key not in cache:
                cache[key] = await resolve(reader, pr.repo_full_name, pr.pr_number)
                stats.pr_resolutions += 1
        except Exception as exc:  # noqa: BLE001 — queued, retried next run
            logger.warning("comment_objective.resolve_failed", pr=key, error=safe_error(exc))
            await store.enqueue(comment.comment_id, "retry", f"resolve: {safe_error(exc)}"[:500])
            stats.failed += 1
            continue
        res = cache[key]
        prompts = select_prompts(res.prompts, before=comment.created_at) if res else []
        if res is None or not prompts:
            await store.enqueue(comment.comment_id, "no_session", None)
            stats.no_session += 1
            continue
        jobs.append((comment, res, len(prompts), build_state(prompts, pr, comment)))

    results = await asyncio.gather(
        *(jev.evaluate(state, qs) for *_, state in jobs), return_exceptions=True
    )
    for (comment, res, n_prompts, _), result in zip(jobs, results, strict=True):
        if isinstance(result, BaseException):
            logger.warning(
                "comment_objective.jev_failed",
                comment_id=comment.comment_id,
                error=safe_error(result),
            )
            await store.enqueue(comment.comment_id, "retry", f"jev: {safe_error(result)}"[:500])
            stats.failed += 1
            continue
        row = to_row(comment, res.session_ids, res.link_confidence, result, qs)
        row.link_rule = res.rule
        row.prompt_count = n_prompts
        await store.save(row)
        stats.evaluated += 1
        stats.input_tokens += row.input_tokens


async def run(
    store: MainStore,
    reader: TelemetryReader,
    jev: JevClient,
    *,
    max_comments: int | None = DEFAULT_MAX_COMMENTS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    include_queued: bool = False,
    progress: Callable[[RunStats], None] | None = None,
) -> dict[str, Any]:
    """Evaluate pending comments (``max_comments=None``: all of them, the backfill)."""
    if not await store.try_lock():
        return {"status": "locked"}
    stats = RunStats()
    resolutions: dict[tuple[str, int], Resolution | None] = {}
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
                QUESTION_SET.key, after_id=after, limit=limit, include_queued=include_queued
            )
            if not rows:
                break
            await process_batch(rows, store, reader, jev, stats, resolutions=resolutions)
            seen += len(rows)
            after = rows[-1]["comment_id"]
            if progress is not None:
                progress(stats)
            if len(rows) < limit:
                break
    finally:
        await store.unlock()
    return {"status": "ok", **stats.as_dict()}
