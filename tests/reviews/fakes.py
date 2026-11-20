"""In-memory stand-ins for the live review repositories (unit tests only)."""

from __future__ import annotations

import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from neura.db.models.review import LIVE_JOB_STATUSES, ReviewRepoSettings
from neura.db.repositories.review_jobs_repo import EnqueueResult


class FakeJobsRepo:
    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []
        self.inbox: list[dict[str, Any]] = []
        self.pending_changes: list[tuple] = []
        self.runs: dict[str, dict[str, Any]] = {}
        self.findings: list[dict[str, Any]] = []
        self.settings: dict[str, ReviewRepoSettings] = {}
        self.post_errors: dict[str, Any] = {}
        self.reviewed_heads: set[str] = set()
        self.calls: list[tuple[str, Any]] = []
        self.extra_ensemble_tokens = 0

    async def get_settings(self, repo, *, tenant_id="platform"):
        return self.settings.get(repo.lower(), ReviewRepoSettings.defaults(repo))

    async def enqueue(self, job, *, tenant_id="platform"):
        for j in self.jobs:
            if j["dedupe_key"] == job.dedupe_key and j["status"] in LIVE_JOB_STATUSES:
                return EnqueueResult(j, False)
        row = {
            **asdict(job),
            "id": str(uuid.uuid4()),
            "status": "pending",
            "attempts": 0,
            "status_reason": None,
            "created_at": datetime.now(UTC),
        }
        self.jobs.append(row)
        return EnqueueResult(row, True)

    async def supersede_pending(self, repo, pr_number, kind, *, keep_head=None, tenant_id=""):
        out = []
        for j in self.jobs:
            if (j["repo"], j["pr_number"], j["kind"], j["status"]) == (
                repo,
                pr_number,
                kind,
                "pending",
            ) and j["head_sha"] != keep_head:
                j["status"] = "superseded"
                out.append(j)
        return out

    async def cancel_pr_jobs(self, repo, pr_number, reason, *, kinds=None, tenant_id=""):
        out = []
        for j in self.jobs:
            if (
                (j["repo"], j["pr_number"]) == (repo, pr_number)
                and j["status"] in ("pending", "claimed")
                and (kinds is None or j["kind"] in kinds)
            ):
                j["status"], j["status_reason"] = "cancelled", reason
                out.append(j)
        return out

    async def count_jobs_since(
        self,
        since,
        *,
        kind=None,
        repo=None,
        pr_number=None,
        exclude_job=None,
        started_only=True,
        exclude_command_verbs=None,
        tenant_id="",
    ):
        ok = {"claimed", "running", "succeeded", "failed"} | (
            set() if started_only else {"pending"}
        )
        verbs = set(exclude_command_verbs or ())

        def static_reply(j):
            if j["kind"] != "reply" or not verbs:
                return False
            row = next((r for r in self.inbox if r["id"] == j.get("inbox_id")), None)
            command = (row or {}).get("command") or {}
            return bool(row) and row["kind"] == "command" and command.get("verb") in verbs

        return sum(
            1
            for j in self.jobs
            if j["status"] in ok
            and (kind is None or j["kind"] == kind)
            and (repo is None or j["repo"] == repo)
            and (pr_number is None or j["pr_number"] == pr_number)
            and j["id"] != exclude_job
            and not static_reply(j)
        )

    async def insert_inbox(self, event, *, tenant_id="platform"):
        for r in self.inbox:
            if (r["delivery_id"], r["kind"]) == (event.delivery_id, event.kind):
                return r, False
        row = {**asdict(event), "id": str(uuid.uuid4())}
        self.inbox.append(row)
        if event.github_comment_id is not None:
            waiting = [
                c
                for c in self.pending_changes
                if c[:2] == (event.repo.lower(), event.github_comment_id)
            ]
            for c in waiting:
                self.pending_changes.remove(c)
                await self.update_inbox_comment(c[0], c[1], c[2], updated_at=c[3])
        return row, True

    async def set_inbox_consumed(self, inbox_id, consumer, *, tenant_id=""):
        next(r for r in self.inbox if r["id"] == inbox_id)["consumed_by"] = consumer

    async def update_inbox_comment(
        self, repo, comment_id, body, *, updated_at=None, pending=None, tenant_id=""
    ):
        """Mirrors the Postgres rule: newer-or-equal edits apply, a deletion always,
        an edit of a deleted comment only when strictly newer; unknown comments wait."""
        rows = [
            r
            for r in self.inbox
            if r["repo"].lower() == repo.lower()
            and r.get("github_comment_id") == comment_id
            and "pending" not in (r.get("payload") or {})
        ]
        if not rows:
            if pending is not None:
                self.pending_changes.append((repo.lower(), comment_id, body, updated_at))
            return "pending"
        changed = False
        for r in rows:
            payload = r.get("payload") or {}
            stored = payload.get("comment_updated_at")
            deleted = bool(payload.get("comment_deleted"))
            if body is None:
                ok = True
            elif deleted:
                ok = updated_at is not None and stored is not None and updated_at > stored
            else:
                ok = updated_at is None or stored is None or updated_at >= stored
            if not ok:
                continue
            r["body"] = body
            newest = max((t for t in (stored, updated_at) if t is not None), default=None)
            r["payload"] = {
                **payload,
                "comment_deleted": body is None,
                "comment_edited": body is not None,
                "comment_updated_at": newest,
            }
            changed = True
        return "changed" if changed else "stale"

    async def annotate_inbox(self, inbox_id, note, *, tenant_id=""):
        row = next(r for r in self.inbox if r["id"] == inbox_id)
        row["payload"] = {**(row.get("payload") or {}), **note}

    async def set_run_mode(self, run_id, mode, *, only_queued=False, tenant_id=""):
        run = self.runs.get(run_id)
        allowed = ("queued",) if only_queued else ("queued", "running")
        if run is None or run.get("status") not in allowed:
            return False
        run["mode"] = mode
        return True

    async def start_run(self, run_id, *, tenant_id=""):
        self.calls.append(("start_run", (run_id,)))
        run = self.runs.get(run_id)
        if run is None or run.get("status") != "queued":
            return None
        run["status"] = "running"
        return run.get("mode")

    async def live_job_for_key(self, dedupe_key, *, tenant_id=""):
        return next(
            (
                j
                for j in reversed(self.jobs)
                if j["dedupe_key"] == dedupe_key and j["status"] in LIVE_JOB_STATUSES
            ),
            None,
        )

    async def has_live_run_job(self, run_id, *, tenant_id=""):
        return any(
            j.get("run_id") == run_id and j["kind"] == "review" and j["status"] in LIVE_JOB_STATUSES
            for j in self.jobs
        )

    async def has_live_key(self, dedupe_key, *, tenant_id=""):
        return any(
            j["dedupe_key"] == dedupe_key and j["status"] in LIVE_JOB_STATUSES for j in self.jobs
        )

    async def get_inbox(self, inbox_id, *, tenant_id=""):
        return next((r for r in self.inbox if r["id"] == inbox_id), None)

    async def open_findings(self, repo, pr_number, *, tenant_id=""):
        return [f for f in self.findings if f.get("status", "open") == "open"]

    async def finding_for_thread(
        self, repo, pr_number, *, comment_ids=(), thread_id=None, fingerprint=None, tenant_id=""
    ):
        ids = set(comment_ids)
        for f in self.findings:
            if (
                f.get("github_comment_id") in ids
                or (thread_id and f.get("github_thread_id") == thread_id)
                or (fingerprint and f.get("fingerprint") == fingerprint)
            ):
                return f
        return None

    async def latest_head(self, repo, pr_number, *, tenant_id=""):
        rows = [*self.jobs, *self.runs.values()]
        heads = [
            r["head_sha"]
            for r in rows
            if r.get("head_sha") and r.get("pr_number", pr_number) == pr_number
        ]
        return heads[-1] if heads else None

    async def get_run(self, run_id, *, tenant_id=""):
        return self.runs.get(run_id)

    async def set_run_status(
        self, run_id, status, *, reason=None, only_from=("queued", "running"), tenant_id=""
    ):
        self.calls.append(("set_run_status", (run_id, status, reason)))
        run = self.runs.get(run_id)
        if run and run["status"] in only_from:
            run["status"] = status
            run["status_reason"] = reason or run.get("status_reason")
            return True
        return False

    async def set_run_post_error(self, run_id, error, *, tenant_id=""):
        self.post_errors[run_id] = error
        if run_id in self.runs:
            self.runs[run_id]["post_error"] = error

    async def head_reviewed(self, repo, pr_number, head_sha, *, tenant_id=""):
        return head_sha in self.reviewed_heads

    async def pr_base_ref(self, repo, pr_number, *, tenant_id=""):
        rows = [
            (i, r)
            for i, r in enumerate(self.runs.values())
            if r.get("base_ref") and r.get("repo") == repo and r.get("pr_number") == pr_number
        ]
        if not rows:
            return None
        floor = datetime.min.replace(tzinfo=UTC)

        def newest(item):
            at = item[1].get("base_ref_at")
            return (at is not None, at or floor, item[0])

        return max(rows, key=newest)[1]["base_ref"]

    async def set_pr_base_ref(
        self, repo, pr_number, base_ref, *, at=None, only_null=False, tenant_id=""
    ):
        n = 0
        for r in self.runs.values():
            if (r.get("repo"), r.get("pr_number")) != (repo, pr_number):
                continue
            if r.get("base_ref") == base_ref or (only_null and r.get("base_ref") is not None):
                continue
            cur = r.get("base_ref_at")
            if cur is not None and (at is None or cur > at):
                continue
            r["base_ref"], r["base_ref_at"], n = base_ref, at, n + 1
        return n

    async def latest_run_for_head(self, repo, pr_number, head_sha, *, tenant_id=""):
        return None

    async def latest_installation(self, repo, *, tenant_id=""):
        return 130437722

    # queue protocol
    async def requeue_expired(self, *, tenant_id=""):
        return {"requeued": 0, "failed": 0}

    async def claim(self, worker_id, *, lease_seconds=900, kinds=None, tenant_id=""):
        for j in self.jobs:
            if j["status"] == "pending":
                j.update(status="claimed", claimed_by=worker_id, attempts=j["attempts"] + 1)
                return j
        return None

    async def mark_running(self, job_id, worker_id, *, sandbox_id=None, tenant_id=""):
        self._job(job_id)["status"] = "running"
        return True

    async def heartbeat(self, job_id, worker_id, *, lease_seconds=900, tenant_id=""):
        return self._job(job_id)["status"] in ("claimed", "running")

    async def finish(
        self,
        job_id,
        worker_id,
        status,
        *,
        reason=None,
        usage=None,
        actions=None,
        result=None,
        error=None,
        tenant_id="",
    ):
        j = self._job(job_id)
        merged = j.get("result") if result is None else {**(j.get("result") or {}), **result}
        j.update(status=status, status_reason=reason, usage=usage, result=merged, error=error)
        return j

    # staging rollout (LIVE-CONTRACT A4)
    async def annotate_result(self, job_id, worker_id, patch, *, tenant_id=""):
        j = self._job(job_id)
        if j["status"] not in ("claimed", "running"):
            return False
        j["result"] = {**(j.get("result") or {}), **dict(patch)}
        return True

    async def defer(self, job_id, worker_id, *, seconds, reason, refund_attempt=True, tenant_id=""):
        j = self._job(job_id)
        if j["status"] not in ("claimed", "running"):
            return False
        j.update(status="pending", status_reason=reason, deferred_s=seconds)
        if refund_attempt:
            j["attempts"] = max(j["attempts"] - 1, 0)
        return True

    async def ensemble_history(self, repo, pr_number, *, exclude_job=None, tenant_id=""):
        mine = [
            j
            for j in self.jobs
            if (j["repo"], j["pr_number"], j["kind"]) == (repo, pr_number, "review")
            and j["id"] != exclude_job
        ]
        return {
            "ensembles": sum(1 for j in mine if "review_policy" in (j.get("result") or {})),
            "reviewed": sum(
                1
                for j in mine
                if j["status"] == "succeeded" and "run_id" in (j.get("result") or {})
            ),
        }

    async def ensemble_load(self, since, *, exclude_job=None, tenant_id=""):
        tokens = inflight = unmetered = 0
        for j in self.jobs:
            if j["id"] == exclude_job or "review_policy" not in (j.get("result") or {}):
                continue
            if j["status"] in ("claimed", "running"):
                inflight += 1
            elif (j.get("usage") or {}).get("tokens_in") is None:
                unmetered += 1
            else:
                u = j.get("usage") or {}
                tokens += sum(
                    int(u.get(k) or 0) for k in ("tokens_in", "tokens_out", "cache_read_tokens")
                )
        return {
            "tokens": tokens + self.extra_ensemble_tokens,
            "inflight": inflight,
            "unmetered": unmetered,
        }

    async def newer_live_review(self, repo, pr_number, head_sha, *, job_id=None, tenant_id=""):
        seen_me = job_id is None
        newest = None
        for j in self.jobs:
            if j["id"] == job_id:
                seen_me = True
                continue
            if (
                seen_me
                and (j["repo"], j["pr_number"], j["kind"]) == (repo, pr_number, "review")
                and j["status"] in LIVE_JOB_STATUSES
                and j["head_sha"] != head_sha
            ):
                newest = j["head_sha"]
        return newest

    async def held_runs(self, repo, pr_number, *, tenant_id=""):
        return [
            {"id": rid, **{k: r.get(k) for k in ("head_sha", "base_sha", "status")}}
            for rid, r in self.runs.items()
            if (self.post_errors.get(rid) or {}).get("reason") == "held_for_newer_head"
            and not r.get("posted_at")
        ]

    # stacked PRs
    async def retarget_runs(self, repo, pr_number, head_sha, base_sha, *, tenant_id=""):
        self.calls.append(("retarget_runs", (repo, pr_number, head_sha, base_sha)))
        moved = 0
        for r in self.runs.values():
            if r.get("head_sha") == head_sha and r.get("base_sha") != base_sha:
                r["base_sha"] = base_sha
                moved += 1
        return moved

    async def carry_run_post(self, run_id, from_run_id, *, tenant_id=""):
        self.calls.append(("carry_run_post", (run_id, from_run_id)))
        run, source = self.runs.get(run_id), self.runs.get(from_run_id)
        if run is None or source is None or run.get("posted_at") or not source.get("posted_at"):
            return False
        run["posted_at"] = source["posted_at"]
        return True

    async def latest_pr_closed(self, repo, pr_number, *, tenant_id=""):
        rows = [
            r
            for r in self.inbox
            if r["kind"] == "pr_closed" and (r["repo"], r["pr_number"]) == (repo, pr_number)
        ]
        return rows[-1] if rows else None

    async def closed_pr_for_branch(
        self, repo, head_ref, *, head_repo=None, closed_after=None, tenant_id=""
    ):
        rows = [
            r
            for r in self.inbox
            if r["kind"] == "pr_closed"
            and r["repo"] == repo
            and (r.get("payload") or {}).get("head_ref") == head_ref
            and (r.get("payload") or {}).get("head_repo") == (head_repo or repo).lower()
            and (
                closed_after is None
                or r.get("created_at") is None
                or r["created_at"] >= closed_after
            )
        ]
        return rows[-1] if rows else None

    async def has_live_job(self, repo, pr_number, *, kinds=None, tenant_id=""):
        return any(
            (j["repo"], j["pr_number"]) == (repo, pr_number)
            and j["status"] in ("claimed", "running")
            and (kinds is None or j.get("kind") in kinds)
            for j in self.jobs
        )

    async def parent_busy(self, repo, pr_number, *, kinds=None, tenant_id=""):
        jobs = any(
            (j["repo"], j["pr_number"]) == (repo, pr_number)
            and j["status"] in ("pending", "claimed", "running")
            and (kinds is None or j.get("kind", "review") in kinds)
            for j in self.jobs
        )
        runs = any(
            (r.get("repo"), r.get("pr_number")) == (repo, pr_number)
            and r.get("status") in ("queued", "running")
            and not r.get("has_document")
            for r in self.runs.values()
        )
        return jobs or runs

    def _job(self, job_id):
        return next(j for j in self.jobs if j["id"] == job_id)


class FakeSessionsRepo:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.rolled: list[tuple[str, int]] = []

    async def roll_over_pr(self, repo, pr_number, *, tenant_id=""):
        self.rolled.append((repo, pr_number))
        return 1

    async def start(self, session, *, tenant_id=""):
        for r in self.rows:
            if r["status"] == "active" and (r["repo"], r["pr_number"]) == (
                session.repo,
                session.pr_number,
            ):
                r["status"] = "rolled_over"
        row = {**asdict(session), "id": str(uuid.uuid4()), "status": "active"}
        self.rows.append(row)
        return row

    async def active(self, repo, pr_number, *, tenant_id=""):
        return next((r for r in self.rows if r["status"] == "active"), None)

    async def advance(
        self,
        session_id,
        *,
        turn,
        head_sha,
        archive_path,
        archive_sha256,
        context_tokens,
        tenant_id="",
    ):
        r = next(r for r in self.rows if r["id"] == session_id)
        if r["status"] != "active" or turn <= r["turn"]:
            return False
        r.update(
            turn=turn,
            head_sha=head_sha,
            archive_path=archive_path,
            archive_sha256=archive_sha256,
            context_tokens=context_tokens,
        )
        return True

    async def set_status(self, session_id, status, *, tenant_id=""):
        next(r for r in self.rows if r["id"] == session_id)["status"] = status
