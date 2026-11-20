"""Queue, inbox and settings storage for live reviews (migration ``089_review_live``).

LIVE-CONTRACT sections 3.1, 3.4, 3.5 and 6. Raw asyncpg SQL inside
:func:`neura.db.tenant_context.tenant_scope` (every table has forced RLS).

Claim protocol: a job is claimable when it is ``pending``, its ``not_before``
has passed, and no other job of the same PR is ``claimed`` or ``running``.
``FOR UPDATE SKIP LOCKED`` alone does not make "one running job per PR" safe
under concurrency (two workers can lock two different rows of one PR), so the
claim also takes a transaction-scoped advisory lock on the PR and re-checks
under it. A claim sets a lease; heartbeats extend it; :meth:`requeue_expired`
returns an expired job to ``pending`` (or ``failed`` / ``lease_expired`` when
it has no attempts left).
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from neura.db.connection import PoolNotConnectedError
from neura.db.models.review import (
    LIVE_JOB_STATUSES,
    NARRATE_KIND,
    NewInboxEvent,
    NewReviewJob,
    ReviewRepoSettings,
)
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope

_JOB_JSON = ("usage", "actions", "result", "error")
_INBOX_JSON = ("command", "payload")
_UUID_COLUMNS = frozenset(
    {"id", "run_id", "inbox_id", "finding_id", "origin_run_id", "first_run_id", "last_run_id"}
)
DEFAULT_LEASE_SECONDS = 15 * 60
_LIVE = ", ".join(f"'{s}'" for s in sorted(LIVE_JOB_STATUSES))


def _json(value: Any) -> str | None:
    return None if value is None else json.dumps(value, default=str)


def decode_row(row: Any, json_columns: Iterable[str] = ()) -> dict[str, Any]:
    out = dict(row)
    for col in json_columns:
        if isinstance(out.get(col), str):
            with contextlib.suppress(json.JSONDecodeError):
                out[col] = json.loads(out[col])
    for key in _UUID_COLUMNS & out.keys():
        if out[key] is not None:
            out[key] = str(out[key])
    return out


@dataclass(frozen=True)
class EnqueueResult:
    job: dict[str, Any] | None
    created: bool


class ReviewJobsRepository(BaseRepository):
    """``review_jobs``, ``review_inbox`` and ``review_repo_settings``."""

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

    # ------------------------------------------------------------- settings

    async def get_settings(
        self, repo: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> ReviewRepoSettings:
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM review_repo_settings WHERE repo = $1", repo.lower()
            )
        return ReviewRepoSettings.from_row(dict(row)) if row else ReviewRepoSettings.defaults(repo)

    async def upsert_settings(
        self, settings: ReviewRepoSettings, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> None:
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                "INSERT INTO review_repo_settings (tenant_id, repo, posting_enabled, "
                "check_enabled, conversation_enabled, max_changed_lines, max_changed_files, "
                "debounce_seconds) VALUES ($1, $2, $3, $4, $5, $6, $7, $8) "
                "ON CONFLICT (tenant_id, repo) DO UPDATE SET "
                "posting_enabled = EXCLUDED.posting_enabled, "
                "check_enabled = EXCLUDED.check_enabled, "
                "conversation_enabled = EXCLUDED.conversation_enabled, "
                "max_changed_lines = EXCLUDED.max_changed_lines, "
                "max_changed_files = EXCLUDED.max_changed_files, "
                "debounce_seconds = EXCLUDED.debounce_seconds, updated_at = now()",
                tenant_id,
                settings.repo.lower(),
                settings.posting_enabled,
                settings.check_enabled,
                settings.conversation_enabled,
                settings.max_changed_lines,
                settings.max_changed_files,
                settings.debounce_seconds,
            )

    # ----------------------------------------------------------------- jobs

    async def enqueue(
        self, job: NewReviewJob, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> EnqueueResult:
        """Insert a pending job; a live job with the same ``dedupe_key`` wins (created False)."""
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "INSERT INTO review_jobs (tenant_id, kind, repo, pr_number, head_sha, run_id, "
                "inbox_id, dedupe_key, not_before, max_attempts) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, COALESCE($9, now()), $10) "
                f"ON CONFLICT (tenant_id, dedupe_key) WHERE status IN ({_LIVE}) DO NOTHING "
                "RETURNING *",
                tenant_id,
                job.kind,
                job.repo.lower(),
                job.pr_number,
                job.head_sha,
                job.run_id,
                job.inbox_id,
                job.dedupe_key,
                job.not_before,
                job.max_attempts,
            )
            if row is not None:
                return EnqueueResult(decode_row(row, _JOB_JSON), True)
            existing = await conn.fetchrow(
                f"SELECT * FROM review_jobs WHERE dedupe_key = $1 AND status IN ({_LIVE})",
                job.dedupe_key,
            )
        return EnqueueResult(decode_row(existing, _JOB_JSON) if existing else None, False)

    async def supersede_pending(
        self,
        repo: str,
        pr_number: int,
        kind: str,
        *,
        keep_head: str | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[dict[str, Any]]:
        """Mark pending jobs of one kind for a PR ``superseded`` (all but ``keep_head``)."""
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(
                "UPDATE review_jobs SET status = 'superseded', status_reason = 'newer_head', "
                "updated_at = now() WHERE repo = $1 AND pr_number = $2 AND kind = $3 "
                "AND status = 'pending' AND ($4::text IS NULL OR head_sha <> $4) RETURNING *",
                repo.lower(),
                pr_number,
                kind,
                keep_head,
            )
        return [decode_row(r, _JOB_JSON) for r in rows]

    async def claim(
        self,
        worker_id: str,
        *,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        kinds: Iterable[str] | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """Claim the oldest claimable job, or None. Never two live session jobs for one PR.

        ``narrate`` jobs (LIVE-CONTRACT A7.1) read and write no session, so they run in their own
        lane in both directions: a live narrate job holds back nothing, and a live review, reply or
        recheck job does not hold back a narrate job.
        """
        kind_list = list(kinds) if kinds is not None else None
        async with self._scoped(tenant_id) as conn:
            # Oldest pending job per idle PR and lane, read without row locks so
            # concurrent workers see every PR; each candidate is then locked
            # individually (SKIP LOCKED) under the PR's advisory lock for its lane.
            candidates = await conn.fetch(
                "SELECT id, repo, pr_number, kind FROM (SELECT DISTINCT ON (repo, pr_number, "
                f"kind = '{NARRATE_KIND}') id, "
                "repo, pr_number, kind, not_before, created_at FROM review_jobs j "
                "WHERE status = 'pending' AND not_before <= now() "
                "AND ($1::text[] IS NULL OR kind = ANY($1)) "
                f"AND (j.kind = '{NARRATE_KIND}' OR NOT EXISTS (SELECT 1 FROM review_jobs b "
                "WHERE b.repo = j.repo AND b.pr_number = j.pr_number "
                f"AND b.kind <> '{NARRATE_KIND}' AND b.status IN ('claimed', 'running'))) "
                f"ORDER BY repo, pr_number, kind = '{NARRATE_KIND}', not_before, created_at) c "
                "ORDER BY not_before, created_at LIMIT 16",
                kind_list,
            )
            for cand in candidates:
                narrate = cand["kind"] == NARRATE_KIND
                lane = "review_narrate" if narrate else "review_jobs"
                locked = await conn.fetchval(
                    "SELECT pg_try_advisory_xact_lock(hashtextextended($1, 0))",
                    f"{lane}:{tenant_id}:{cand['repo']}#{cand['pr_number']}",
                )
                if not locked:
                    continue
                busy = not narrate and await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM review_jobs WHERE repo = $1 AND pr_number = $2 "
                    f"AND kind <> '{NARRATE_KIND}' AND status IN ('claimed', 'running'))",
                    cand["repo"],
                    cand["pr_number"],
                )
                if busy:
                    continue
                row = await conn.fetchrow(
                    "UPDATE review_jobs SET status = 'claimed', claimed_by = $2, "
                    "lease_expires_at = now() + make_interval(secs => $3), "
                    "attempts = attempts + 1, updated_at = now() "
                    "WHERE id = (SELECT id FROM review_jobs WHERE id = $1 AND status = 'pending' "
                    "FOR UPDATE SKIP LOCKED) RETURNING *",
                    cand["id"],
                    worker_id,
                    lease_seconds,
                )
                if row is not None:
                    return decode_row(row, _JOB_JSON)
        return None

    async def mark_running(
        self,
        job_id: str,
        worker_id: str,
        *,
        sandbox_id: str | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "UPDATE review_jobs SET status = 'running', "
                "sandbox_id = COALESCE($3, sandbox_id), updated_at = now() "
                "WHERE id = $1 AND claimed_by = $2 AND status IN ('claimed', 'running') "
                "RETURNING id",
                job_id,
                worker_id,
                sandbox_id,
            )
        return row is not None

    async def heartbeat(
        self,
        job_id: str,
        worker_id: str,
        *,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        """Extend the lease; False when the job is no longer ours (cancelled, requeued)."""
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "UPDATE review_jobs SET lease_expires_at = now() + make_interval(secs => $3), "
                "updated_at = now() WHERE id = $1 AND claimed_by = $2 "
                "AND status IN ('claimed', 'running') RETURNING id",
                job_id,
                worker_id,
                lease_seconds,
            )
        return row is not None

    async def finish(
        self,
        job_id: str,
        worker_id: str,
        status: str,
        *,
        reason: str | None = None,
        usage: Mapping[str, Any] | None = None,
        actions: Any = None,
        result: Any = None,
        error: Any = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """Close a job we hold. None when it was taken away (e.g. cancelled meanwhile).

        ``result`` is merged into what :meth:`annotate_result` recorded, not replaced.
        """
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "UPDATE review_jobs SET status = $3, status_reason = $4, usage = $5::jsonb, "
                "actions = $6::jsonb, "
                # Merge: a start record (``annotate_result``) outlives the job's last word.
                "result = CASE WHEN $7::jsonb IS NULL THEN result "
                "ELSE COALESCE(result, '{}'::jsonb) || $7::jsonb END, error = $8::jsonb, "
                "lease_expires_at = NULL, updated_at = now() "
                "WHERE id = $1 AND claimed_by = $2 AND status IN ('claimed', 'running') "
                "RETURNING *",
                job_id,
                worker_id,
                status,
                reason,
                _json(dict(usage) if usage is not None else None),
                _json(actions),
                _json(result),
                _json(error),
            )
        return decode_row(row, _JOB_JSON) if row else None

    async def annotate_result(
        self,
        job_id: str,
        worker_id: str,
        patch: Mapping[str, Any],
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        """Merge ``patch`` into the result of a job we still hold (before ``finish``).

        The staging ensemble records its policy here when it starts, so the once-per-PR rule,
        the daily token budget and the concurrency limit see it while it runs and after a
        worker restart.
        """
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "UPDATE review_jobs SET result = COALESCE(result, '{}'::jsonb) || $3::jsonb, "
                "updated_at = now() WHERE id = $1 AND claimed_by = $2 "
                "AND status IN ('claimed', 'running') RETURNING id",
                job_id,
                worker_id,
                _json(dict(patch)),
            )
        return row is not None

    async def defer(
        self,
        job_id: str,
        worker_id: str,
        *,
        seconds: int,
        reason: str,
        refund_attempt: bool = True,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        """Give a held job back to ``pending`` for ``seconds``.

        By default the claim's attempt is refunded. ``refund_attempt=False`` keeps it spent, so a
        job deferred again and again still reaches ``max_attempts``.
        """
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "UPDATE review_jobs SET status = 'pending', status_reason = $4, "
                "not_before = now() + make_interval(secs => $3), "
                "attempts = CASE WHEN $5 THEN GREATEST(attempts - 1, 0) ELSE attempts END, "
                "claimed_by = NULL, "
                "lease_expires_at = NULL, updated_at = now() "
                "WHERE id = $1 AND claimed_by = $2 AND status IN ('claimed', 'running') "
                "RETURNING id",
                job_id,
                worker_id,
                float(seconds),
                reason[:200],
                refund_attempt,
            )
        return row is not None

    async def ensemble_history(
        self,
        repo: str,
        pr_number: int,
        *,
        exclude_job: str | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, int]:
        """Earlier review jobs of a PR: ``ensembles`` started, ``reviewed`` that produced a run."""
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT count(*) FILTER (WHERE result ? 'review_policy') AS ensembles, "
                "count(*) FILTER (WHERE status = 'succeeded' AND result ? 'run_id') AS reviewed "
                "FROM review_jobs WHERE repo = $1 AND pr_number = $2 AND kind = 'review' "
                "AND ($3::uuid IS NULL OR id <> $3)",
                repo.lower(),
                pr_number,
                exclude_job,
            )
        return {"ensembles": int(row["ensembles"] or 0), "reviewed": int(row["reviewed"] or 0)}

    async def ensemble_load(
        self,
        since: datetime,
        *,
        exclude_job: str | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, int]:
        """Ensemble token spend since ``since`` (finished jobs) and ensembles running now.

        Tokens are everything the runs reported: uncached input and cache writes
        (``tokens_in``), output and cache reads. ``unmetered`` counts finished ensembles that
        recorded no usage (a launcher timeout or failure); the caller charges them at its
        per-ensemble estimate, since they ran but reported nothing.
        """
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT COALESCE(sum(COALESCE((usage->>'tokens_in')::bigint, 0) "
                "+ COALESCE((usage->>'tokens_out')::bigint, 0) "
                "+ COALESCE((usage->>'cache_read_tokens')::bigint, 0)) "
                "FILTER (WHERE status NOT IN ('claimed', 'running') AND updated_at >= $1), 0) "
                "AS tokens, count(*) FILTER (WHERE status IN ('claimed', 'running')) AS inflight, "
                "count(*) FILTER (WHERE status NOT IN ('claimed', 'running') AND updated_at >= $1 "
                "AND (usage IS NULL OR usage->>'tokens_in' IS NULL)) AS unmetered "
                "FROM review_jobs WHERE kind = 'review' AND result ? 'review_policy' "
                "AND ($2::uuid IS NULL OR id <> $2)",
                since,
                exclude_job,
            )
        return {
            "tokens": int(row["tokens"] or 0),
            "inflight": int(row["inflight"] or 0),
            "unmetered": int(row["unmetered"] or 0),
        }

    async def newer_live_review(
        self,
        repo: str,
        pr_number: int,
        head_sha: str,
        *,
        job_id: str | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> str | None:
        """The head of a live review job for another, newer head of this PR, or None."""
        async with self._scoped(tenant_id) as conn:
            return await conn.fetchval(
                "SELECT head_sha FROM review_jobs j WHERE repo = $1 AND pr_number = $2 "
                f"AND kind = 'review' AND status IN ({_LIVE}) AND head_sha <> $3 "
                "AND ($4::uuid IS NULL OR (id <> $4 AND created_at >= "
                "(SELECT created_at FROM review_jobs WHERE id = $4))) "
                "ORDER BY created_at DESC LIMIT 1",
                repo.lower(),
                pr_number,
                head_sha,
                job_id,
            )

    async def held_runs(
        self, repo: str, pr_number: int, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> list[dict[str, Any]]:
        """Runs whose results wait for a newer head's review (oldest first)."""
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(
                "SELECT id, head_sha, base_sha, status, created_at FROM review_runs "
                "WHERE repo = $1 AND pr_number = $2 AND posted_at IS NULL "
                "AND post_error->>'reason' = 'held_for_newer_head' ORDER BY created_at",
                repo.lower(),
                pr_number,
            )
        return [decode_row(r) for r in rows]

    async def requeue_expired(self, *, tenant_id: str = DEFAULT_TENANT_ID) -> dict[str, int]:
        """Expired leases go back to pending, or fail when attempts are exhausted."""
        async with self._scoped(tenant_id) as conn:
            failed = await conn.fetch(
                "UPDATE review_jobs SET status = 'failed', status_reason = 'lease_expired', "
                "lease_expires_at = NULL, updated_at = now() "
                "WHERE status IN ('claimed', 'running') AND lease_expires_at < now() "
                "AND attempts >= max_attempts RETURNING id"
            )
            requeued = await conn.fetch(
                "UPDATE review_jobs SET status = 'pending', claimed_by = NULL, "
                "lease_expires_at = NULL, sandbox_id = NULL, updated_at = now() "
                "WHERE status IN ('claimed', 'running') AND lease_expires_at < now() "
                "AND attempts < max_attempts RETURNING id"
            )
        return {"requeued": len(requeued), "failed": len(failed)}

    async def cancel_pr_jobs(
        self,
        repo: str,
        pr_number: int,
        reason: str,
        *,
        kinds: Iterable[str] | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[dict[str, Any]]:
        """``pending|claimed -> cancelled`` (a running job is left to finish)."""
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(
                "UPDATE review_jobs SET status = 'cancelled', status_reason = $3, "
                "lease_expires_at = NULL, updated_at = now() WHERE repo = $1 AND pr_number = $2 "
                "AND status IN ('pending', 'claimed') AND ($4::text[] IS NULL OR kind = ANY($4)) "
                "RETURNING *",
                repo.lower(),
                pr_number,
                reason,
                list(kinds) if kinds is not None else None,
            )
        return [decode_row(r, _JOB_JSON) for r in rows]

    async def has_live_key(self, dedupe_key: str, *, tenant_id: str = DEFAULT_TENANT_ID) -> bool:
        """True while a job with ``dedupe_key`` is live (the key :meth:`enqueue` would lose to)."""
        async with self._scoped(tenant_id) as conn:
            return bool(
                await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM review_jobs WHERE dedupe_key = $1 "
                    f"AND status IN ({_LIVE}))",
                    dedupe_key,
                )
            )

    async def has_live_run_job(self, run_id: str, *, tenant_id: str = DEFAULT_TENANT_ID) -> bool:
        """True while a ``review`` job working on ``run_id`` is live."""
        async with self._scoped(tenant_id) as conn:
            return bool(
                await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM review_jobs WHERE run_id = $1 "
                    f"AND kind = 'review' AND status IN ({_LIVE}))",
                    run_id,
                )
            )

    async def get_job(
        self, job_id: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow("SELECT * FROM review_jobs WHERE id = $1", job_id)
        return decode_row(row, _JOB_JSON) if row else None

    async def list_jobs(
        self, repo: str, pr_number: int, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> list[dict[str, Any]]:
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(
                "SELECT * FROM review_jobs WHERE repo = $1 AND pr_number = $2 ORDER BY created_at",
                repo.lower(),
                pr_number,
            )
        return [decode_row(r, _JOB_JSON) for r in rows]

    async def count_jobs_since(
        self,
        since: datetime,
        *,
        kind: str | None = None,
        repo: str | None = None,
        pr_number: int | None = None,
        exclude_job: str | None = None,
        started_only: bool = True,
        exclude_command_verbs: Iterable[str] | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> int:
        """Jobs created since ``since`` (for caps). ``started_only`` counts jobs that ran.

        ``exclude_command_verbs`` leaves out reply jobs answering a command with one of these
        verbs (static answers that never start a sandbox)."""
        statuses = (
            ["claimed", "running", "succeeded", "failed"]
            if started_only
            else ["pending", "claimed", "running", "succeeded", "failed"]
        )
        async with self._scoped(tenant_id) as conn:
            return int(
                await conn.fetchval(
                    "SELECT count(*) FROM review_jobs WHERE created_at >= $1 "
                    "AND status = ANY($2::text[]) AND ($3::text IS NULL OR kind = $3) "
                    "AND ($4::text IS NULL OR repo = $4) "
                    "AND ($5::int IS NULL OR pr_number = $5) "
                    "AND ($6::uuid IS NULL OR id <> $6) "
                    "AND ($7::text[] IS NULL OR kind <> 'reply' OR NOT EXISTS ("
                    "SELECT 1 FROM review_inbox i WHERE i.id = review_jobs.inbox_id "
                    "AND i.kind = 'command' AND i.command->>'verb' = ANY($7::text[])))",
                    since,
                    statuses,
                    kind,
                    repo.lower() if repo else None,
                    pr_number,
                    exclude_job,
                    sorted(exclude_command_verbs) if exclude_command_verbs is not None else None,
                )
            )

    # ---------------------------------------------------------------- runs

    async def get_run(
        self, run_id: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT id, repo, pr_number, head_sha, base_sha, status, status_reason, trigger, "
                "mode, runner, github_installation_id, posted_at, post_error, "
                "review_doc IS NOT NULL AS has_document, created_at FROM review_runs WHERE id = $1",
                run_id,
            )
        return decode_row(row, ("post_error",)) if row else None

    async def set_run_mode(
        self,
        run_id: str,
        mode: str,
        *,
        only_queued: bool = False,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        """Change the mode of a pending (document-less ``queued``/``running``) run.

        Without ``only_queued``, only for a row no live job works on: the router checks that
        first. With it, only a ``queued`` row changes, so a live job that has not started picks
        the new mode up: the worker reads the mode in :meth:`start_run`, which moves the row to
        ``running`` under the same row lock, so the two serialize and the mode it runs is the
        mode the caller was told."""
        statuses = "('queued')" if only_queued else "('queued', 'running')"
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "UPDATE review_runs SET mode = $2, updated_at = CURRENT_TIMESTAMP "
                f"WHERE id = $1 AND review_doc IS NULL AND status IN {statuses} "
                "RETURNING id",
                run_id,
                mode,
            )
        return row is not None

    async def start_run(self, run_id: str, *, tenant_id: str = DEFAULT_TENANT_ID) -> str | None:
        """Move a ``queued`` run to ``running`` and return the mode it runs in, or None when the
        row was not queued. The mode is read in the same locked update, after any
        :meth:`set_run_mode` that committed first."""
        async with self._scoped(tenant_id) as conn:
            return await conn.fetchval(
                "UPDATE review_runs SET status = 'running' "
                "WHERE id = $1 AND status = 'queued' RETURNING mode",
                run_id,
            )

    async def live_job_for_key(
        self, dedupe_key: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        """The live job holding ``dedupe_key`` (the one :meth:`enqueue` would lose to), or None."""
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                f"SELECT * FROM review_jobs WHERE dedupe_key = $1 AND status IN ({_LIVE}) "
                "ORDER BY created_at DESC LIMIT 1",
                dedupe_key,
            )
        return decode_row(row, _JOB_JSON) if row else None

    async def set_run_status(
        self,
        run_id: str,
        status: str,
        *,
        reason: str | None = None,
        only_from: Iterable[str] = ("queued", "running"),
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        """Move a document-less run (``queued``/``running``) to ``status``."""
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "UPDATE review_runs SET status = $2, status_reason = COALESCE($3, status_reason) "
                "WHERE id = $1 AND status = ANY($4::text[]) RETURNING id",
                run_id,
                status,
                reason,
                list(only_from),
            )
        return row is not None

    async def set_run_post_error(
        self, run_id: str, error: Mapping[str, Any], *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> None:
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                "UPDATE review_runs SET post_error = $2::jsonb WHERE id = $1",
                run_id,
                _json(dict(error)),
            )

    async def head_reviewed(
        self, repo: str, pr_number: int, head_sha: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> bool:
        async with self._scoped(tenant_id) as conn:
            return bool(
                await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM review_runs WHERE repo = $1 AND pr_number = $2 "
                    "AND head_sha = $3 AND status IN ('completed', 'degraded'))",
                    repo.lower(),
                    pr_number,
                    head_sha,
                )
            )

    async def open_findings(
        self, repo: str, pr_number: int, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> list[dict[str, Any]]:
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(
                "SELECT id, fingerprint, status, severity, github_comment_id, github_thread_id, "
                "disputed_by_human FROM review_findings WHERE repo = $1 AND pr_number = $2 "
                "AND status IN ('open', 'disputed', 'defended') ORDER BY fingerprint",
                repo.lower(),
                pr_number,
            )
        return [decode_row(r) for r in rows]

    async def finding_for_thread(
        self,
        repo: str,
        pr_number: int,
        *,
        comment_ids: Iterable[int] = (),
        thread_id: str | None = None,
        fingerprint: str | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """The finding whose stored comment id, thread id, or fingerprint matches."""
        ids = [int(c) for c in comment_ids if c is not None]
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT id, fingerprint, status, github_comment_id, github_thread_id, "
                "disputed_by_human FROM review_findings WHERE repo = $1 AND pr_number = $2 AND ("
                "github_comment_id = ANY($3::bigint[]) OR ($4::text IS NOT NULL AND "
                "github_thread_id = $4) OR ($5::text IS NOT NULL AND fingerprint = $5)) LIMIT 1",
                repo.lower(),
                pr_number,
                ids,
                thread_id,
                fingerprint,
            )
        return decode_row(row) if row else None

    # --------------------------------------------------------------- inbox

    async def insert_inbox(
        self, event: NewInboxEvent, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> tuple[dict[str, Any] | None, bool]:
        """Insert one inbox row; a redelivery (same delivery id and kind) returns created False."""
        async with self._scoped(tenant_id) as conn:
            if event.github_comment_id is not None:
                # Ordered with that comment's edits and deletions (see _lock_comment).
                await _lock_comment(conn, tenant_id, event.repo, event.github_comment_id)
            row = await conn.fetchrow(
                "INSERT INTO review_inbox (tenant_id, delivery_id, kind, repo, pr_number, "
                "head_sha, finding_id, github_comment_id, github_thread_id, in_reply_to_id, "
                "actor_login, actor_association, actor_is_bot, actor_is_pr_author, body, "
                "command, payload, consumed_by) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, "
                "$10, $11, $12, $13, $14, $15, $16::jsonb, $17::jsonb, $18) "
                "ON CONFLICT (tenant_id, delivery_id, kind) DO NOTHING RETURNING *",
                tenant_id,
                event.delivery_id,
                event.kind,
                event.repo.lower(),
                event.pr_number,
                event.head_sha,
                event.finding_id,
                event.github_comment_id,
                event.github_thread_id,
                event.in_reply_to_id,
                event.actor_login,
                event.actor_association,
                event.actor_is_bot,
                event.actor_is_pr_author,
                event.body,
                _json(event.command),
                _json(event.payload),
                event.consumed_by,
            )
            if row is not None:
                # An edit or deletion that arrived before this created event.
                if (
                    event.github_comment_id is not None
                    and _PENDING_CHANGE not in event.payload
                    and await _apply_pending_changes(
                        conn, tenant_id, event.repo, event.github_comment_id
                    )
                ):
                    row = await conn.fetchrow("SELECT * FROM review_inbox WHERE id = $1", row["id"])
                return decode_row(row, _INBOX_JSON), True
            existing = await conn.fetchrow(
                "SELECT * FROM review_inbox WHERE delivery_id = $1 AND kind = $2",
                event.delivery_id,
                event.kind,
            )
        return (decode_row(existing, _INBOX_JSON) if existing else None), False

    async def get_inbox(
        self, inbox_id: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow("SELECT * FROM review_inbox WHERE id = $1", inbox_id)
        return decode_row(row, _INBOX_JSON) if row else None

    async def set_inbox_consumed(
        self, inbox_id: str, consumer: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> None:
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                "UPDATE review_inbox SET consumed_by = $2 WHERE id = $1", inbox_id, consumer
            )

    async def annotate_inbox(
        self, inbox_id: str, note: Mapping[str, Any], *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> None:
        """Merge ``note`` into the row's ``payload`` (what the router did with the event)."""
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                "UPDATE review_inbox SET payload = COALESCE(payload, '{}'::jsonb) || $2::jsonb "
                "WHERE id = $1",
                inbox_id,
                _json(dict(note)),
            )

    async def update_inbox_comment(
        self,
        repo: str,
        comment_id: int,
        body: str | None,
        *,
        updated_at: datetime | None = None,
        pending: NewInboxEvent | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> str:
        """Apply a GitHub edit (``body``) or deletion (``None``) to the rows of one comment.

        Returns ``changed``, ``stale`` (an older edit than the stored one, or an edit
        of a deleted comment that is not newer than the deletion) or ``pending`` (no
        row for the comment yet: ``pending`` is stored and applied when the created
        event lands). A deleted comment keeps its row (jobs may point at it) but
        loses its body, so conversations stop showing it.
        """
        async with self._scoped(tenant_id) as conn:
            await _lock_comment(conn, tenant_id, repo, comment_id)
            exists, changed = await _apply_comment_change(
                conn, tenant_id, repo, comment_id, body, updated_at
            )
            if exists:
                return "changed" if changed else "stale"
            if pending is None:
                return "pending"
            change = {"body": body, "updated_at": updated_at.isoformat() if updated_at else None}
            await conn.execute(
                "INSERT INTO review_inbox (tenant_id, delivery_id, kind, repo, pr_number, "
                "github_comment_id, actor_login, actor_is_bot, actor_is_pr_author, payload, "
                "consumed_by) VALUES ($1, $2, 'comment', $3, $4, $5, $6, $7, $8, $9::jsonb, "
                "'ignored') ON CONFLICT (tenant_id, delivery_id, kind) DO NOTHING",
                tenant_id,
                pending.delivery_id,
                repo.lower(),
                pending.pr_number,
                comment_id,
                pending.actor_login,
                pending.actor_is_bot,
                pending.actor_is_pr_author,
                _json({_PENDING_CHANGE: change}),
            )
            # The created event may have landed meanwhile: apply now if it did.
            await _apply_pending_changes(conn, tenant_id, repo, comment_id)
        return "pending"

    async def recent_inbox(
        self, repo: str, pr_number: int, *, limit: int = 10, tenant_id: str = DEFAULT_TENANT_ID
    ) -> list[dict[str, Any]]:
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(
                "SELECT * FROM review_inbox WHERE repo = $1 AND pr_number = $2 "
                "ORDER BY created_at DESC LIMIT $3",
                repo.lower(),
                pr_number,
                limit,
            )
        return [decode_row(r, _INBOX_JSON) for r in rows]

    async def latest_head(
        self, repo: str, pr_number: int, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> str | None:
        """The newest head Neura knows for a PR (runs, then jobs), or None."""
        async with self._scoped(tenant_id) as conn:
            return await conn.fetchval(
                "SELECT head_sha FROM (SELECT head_sha, created_at FROM review_runs "
                "WHERE repo = $1 AND pr_number = $2 UNION ALL SELECT head_sha, created_at "
                "FROM review_jobs WHERE repo = $1 AND pr_number = $2) h "
                "ORDER BY created_at DESC LIMIT 1",
                repo.lower(),
                pr_number,
            )

    async def latest_observed_head(
        self, repo: str, pr_number: int, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> tuple[str, datetime] | None:
        """The head GitHub reported last for a PR, with GitHub's ``pull_request.updated_at``.

        Only rows that observed the head count: queued runs from intake and commands, which
        carry ``github_pr_updated_at``. A completed run's ingest row and a job are not
        observations (an older review that finishes after a push inserts a fresh row), so they
        never make an old head look current. The timestamp is on GitHub's clock, comparable
        with the ``github_prs`` cache's ``updated_at_remote``.
        """
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT head_sha, github_pr_updated_at FROM review_runs "
                "WHERE repo = $1 AND pr_number = $2 AND github_pr_updated_at IS NOT NULL "
                "ORDER BY github_pr_updated_at DESC, created_at DESC LIMIT 1",
                repo.lower(),
                pr_number,
            )
        return (str(row["head_sha"]), row["github_pr_updated_at"]) if row else None

    async def pr_base_ref(
        self, repo: str, pr_number: int, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> str | None:
        """The PR's base branch as intake recorded it (migration 094), or None.

        The value GitHub reported latest (``base_ref_at``) wins, not the newest row: a
        late delivery for a new head carries an older snapshot.
        """
        async with self._scoped(tenant_id) as conn:
            return await conn.fetchval(
                "SELECT base_ref FROM review_runs WHERE repo = $1 AND pr_number = $2 "
                "AND base_ref IS NOT NULL "
                "ORDER BY base_ref_at DESC NULLS LAST, created_at DESC LIMIT 1",
                repo.lower(),
                pr_number,
            )

    async def latest_run_for_head(
        self, repo: str, pr_number: int, head_sha: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        """The newest run of this head (base sha, installation) for jobs without a run."""
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT id, base_sha, github_installation_id, mode, trigger FROM review_runs "
                "WHERE repo = $1 AND pr_number = $2 AND head_sha = $3 "
                "ORDER BY created_at DESC LIMIT 1",
                repo.lower(),
                pr_number,
                head_sha,
            )
        return decode_row(row) if row else None

    # ------------------------------------------------------ stacked PRs

    async def retarget_runs(
        self,
        repo: str,
        pr_number: int,
        head_sha: str,
        base_sha: str,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> int:
        """Point every run of this head at a new base commit (a ``pull_request.edited`` retarget).

        Rechecks and replies read ``base_sha`` from these rows; the base a review document was
        made against stays in the document. The branch name (``base_ref``, migration 094) is
        recorded by the intake with its own ordering (``ReviewRepository.set_pr_base_ref``).
        """
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(
                "UPDATE review_runs SET base_sha = $4, updated_at = now() "
                "WHERE repo = $1 AND pr_number = $2 AND head_sha = $3 "
                "AND base_sha IS DISTINCT FROM $4 RETURNING id",
                repo.lower(),
                pr_number,
                head_sha,
                base_sha,
            )
        return len(rows)

    async def carry_run_post(
        self, run_id: str, from_run_id: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> bool:
        """Give ``run_id`` the ``posted_at`` of ``from_run_id`` (a restack record: what it carries
        is already on the PR). Only an unposted run takes it; False when nothing changed."""
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "UPDATE review_runs AS r SET posted_at = p.posted_at, updated_at = now() "
                "FROM review_runs AS p WHERE r.id = $1 AND p.id = $2 "
                "AND r.posted_at IS NULL AND p.posted_at IS NOT NULL RETURNING r.id",
                run_id,
                from_run_id,
            )
        return row is not None

    async def latest_pr_closed(
        self, repo: str, pr_number: int, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        """The newest ``pr_closed`` inbox event of a PR (``created_at``, ``payload``), or None."""
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT id, created_at, head_sha, payload FROM review_inbox "
                "WHERE repo = $1 AND pr_number = $2 AND kind = 'pr_closed' "
                "ORDER BY created_at DESC LIMIT 1",
                repo.lower(),
                pr_number,
            )
        return decode_row(row, _INBOX_JSON) if row else None

    async def closed_pr_for_branch(
        self,
        repo: str,
        head_ref: str,
        *,
        head_repo: str | None = None,
        closed_after: Any = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """The newest closed PR whose head was ``head_ref`` in ``head_repo`` (default: this repo).

        ``closed_after`` (a timestamp) skips PRs closed before it, so an old PR that reused the
        branch name is not taken for a newer stack's parent. Events from before head repos were
        recorded do not match.
        """
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT pr_number, created_at, head_sha, payload FROM review_inbox "
                "WHERE repo = $1 AND kind = 'pr_closed' AND payload->>'head_ref' = $2 "
                "AND payload->>'head_repo' = $3 "
                "AND ($4::timestamptz IS NULL OR created_at >= $4::timestamptz) "
                "ORDER BY created_at DESC LIMIT 1",
                repo.lower(),
                head_ref,
                (head_repo or repo).lower(),
                closed_after,
            )
        return decode_row(row, _INBOX_JSON) if row else None

    async def has_live_job(
        self,
        repo: str,
        pr_number: int,
        *,
        kinds: Iterable[str] | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        """True while a job of the PR (of ``kinds``, default any) is claimed or running."""
        async with self._scoped(tenant_id) as conn:
            return bool(
                await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM review_jobs WHERE repo = $1 AND pr_number = $2 "
                    "AND status IN ('claimed', 'running') "
                    "AND ($3::text[] IS NULL OR kind = ANY($3::text[])))",
                    repo.lower(),
                    pr_number,
                    list(kinds) if kinds is not None else None,
                )
            )

    async def parent_busy(
        self,
        repo: str,
        pr_number: int,
        *,
        kinds: Iterable[str] | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        """True while the PR has a live job (pending included; of ``kinds``, default any) or a
        run waiting for a review.

        A cross-layer post must not land then: its ingest would close the queued run of the
        PR's own head, or race the summary of the review that is about to run.
        """
        async with self._scoped(tenant_id) as conn:
            return bool(
                await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM review_jobs WHERE repo = $1 AND pr_number = $2 "
                    "AND status IN ('pending', 'claimed', 'running') "
                    "AND ($3::text[] IS NULL OR kind = ANY($3::text[]))) OR EXISTS (SELECT 1 "
                    "FROM review_runs WHERE repo = $1 AND pr_number = $2 AND review_doc IS NULL "
                    "AND status IN ('queued', 'running'))",
                    repo.lower(),
                    pr_number,
                    list(kinds) if kinds is not None else None,
                )
            )

    @asynccontextmanager
    async def parent_post_lock(
        self, repo: str, pr_number: int, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> AsyncIterator[None]:
        """Serialize cross-layer posts onto one parent PR, across workers (advisory lock).

        Held on its own connection for the check, ingest and publish of one post, so two
        children never both post the same fingerprint.
        """
        if self._db.pool is None:
            raise PoolNotConnectedError
        key = f"review_parent_post:{tenant_id}:{repo.lower()}#{pr_number}"
        async with self._db.pool.acquire() as conn:
            await conn.execute("SELECT pg_advisory_lock(hashtextextended($1, 0))", key)
            try:
                yield
            finally:
                await conn.execute("SELECT pg_advisory_unlock(hashtextextended($1, 0))", key)

    async def latest_installation(
        self, repo: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> int | None:
        async with self._scoped(tenant_id) as conn:
            return await conn.fetchval(
                "SELECT github_installation_id FROM review_runs WHERE repo = $1 "
                "AND github_installation_id IS NOT NULL ORDER BY created_at DESC LIMIT 1",
                repo.lower(),
            )


# An edit or deletion stored before its comment's created event (payload key).
_PENDING_CHANGE = "pending_comment_change"
# The comment's last GitHub ``updated_at`` this row reflects: the newest change wins.
_STORED_UPDATED_AT = (
    "COALESCE(payload->>'comment_updated_at', payload->'comment'->>'updated_at')::timestamptz"
)


async def _lock_comment(conn: Any, tenant_id: str, repo: str, comment_id: int) -> None:
    """Serialize a comment's created event with its edits and deletions.

    Without it, a created event and an edit delivered together each miss the
    other's uncommitted row: the edit stores a pending change, the insert finds
    none, and the change is never applied. Under this lock, whichever commits
    second sees the first (read committed) and applies or stores accordingly.
    """
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
        f"review_inbox_comment:{tenant_id}:{repo.lower()}:{comment_id}",
    )


async def _apply_comment_change(
    conn: Any,
    tenant_id: str,
    repo: str,
    comment_id: int,
    body: str | None,
    updated_at: datetime | None,
) -> tuple[bool, bool]:
    """(any row for the comment, rows changed). Webhooks arrive out of order: an edit
    applies only when it is not older than the stored state, an edit of a deleted
    comment only when strictly newer than the deletion, and a deletion always."""
    scope = (
        "tenant_id = $1 AND repo = $2 AND github_comment_id = $3 "
        f"AND NOT (payload ? '{_PENDING_CHANGE}')"
    )
    exists = await conn.fetchval(
        f"SELECT count(*) FROM review_inbox WHERE {scope}", tenant_id, repo.lower(), comment_id
    )
    if not exists:
        return False, False
    deleted_flag = "COALESCE((payload->>'comment_deleted')::boolean, false)"
    rows = await conn.fetch(
        "UPDATE review_inbox SET body = $4, payload = COALESCE(payload, '{}'::jsonb) || "
        "jsonb_build_object('comment_deleted', $5::boolean, 'comment_edited', NOT $5::boolean, "
        f"'comment_updated_at', to_jsonb(GREATEST({_STORED_UPDATED_AT}, $6::timestamptz))) "
        f"WHERE {scope} AND ("
        "$5::boolean "
        f"OR (NOT {deleted_flag} AND ($6::timestamptz IS NULL OR {_STORED_UPDATED_AT} IS NULL "
        f"OR $6::timestamptz >= {_STORED_UPDATED_AT})) "
        f"OR ({deleted_flag} AND $6::timestamptz IS NOT NULL "
        f"AND {_STORED_UPDATED_AT} IS NOT NULL AND $6::timestamptz > {_STORED_UPDATED_AT})"
        ") RETURNING id",
        tenant_id,
        repo.lower(),
        comment_id,
        body,
        body is None,
        updated_at,
    )
    return True, bool(rows)


async def _apply_pending_changes(conn: Any, tenant_id: str, repo: str, comment_id: int) -> bool:
    """Apply, oldest first, then drop the changes stored for a comment before it existed."""
    pending = await conn.fetch(
        "SELECT id, payload FROM review_inbox WHERE tenant_id = $1 AND repo = $2 "
        f"AND github_comment_id = $3 AND payload ? '{_PENDING_CHANGE}' ORDER BY created_at, id",
        tenant_id,
        repo.lower(),
        comment_id,
    )
    if not pending:
        return False
    changed = False
    for row in pending:
        payload = row["payload"]
        change = (json.loads(payload) if isinstance(payload, str) else payload)[_PENDING_CHANGE]
        ts = change.get("updated_at")
        exists, did = await _apply_comment_change(
            conn,
            tenant_id,
            repo,
            comment_id,
            change.get("body"),
            datetime.fromisoformat(ts) if ts else None,
        )
        if not exists:
            return changed
        changed = changed or did
    await conn.execute(
        "DELETE FROM review_inbox WHERE id = ANY($1::uuid[])", [r["id"] for r in pending]
    )
    return changed
