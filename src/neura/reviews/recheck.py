"""Recheck handler (job kind ``recheck``, LIVE-CONTRACT 2 WP-D, founder F4).

On every push with open findings the worker runs one ``recheck`` job per head. This handler:

1. polls the PR's review threads (GraphQL) and feeds resolves and unresolves the webhook has not
   delivered into the status machine. Until the ``pull_request_review_thread`` subscription is
   live this poll is the only way a human resolve is seen;
2. asks the verifier (``RunnerBridge.run_recheck`` -> ``neura_review.recheck``) about every
   live finding, plus findings the bot already marked fixed (a regression check);
3. applies each verdict as a D12 ``FixVerified`` through the status bridge;
4. for a confirmed fix: posts ``Fixed in <sha>`` and resolves the thread, unless a human is
   disputing the finding (sticky ``disputed_by_human``, status ``disputed``, or the latest human
   reply reads as a dispute), in which case the status moves but the thread stays open;
5. for a regression of a bot-resolved finding: reopens it and unresolves the thread;
6. re-renders the sticky summary when anything changed.

A failed or unclean verifier run confirms nothing (every verdict is ``uncertain``); the handler
records ``recheck_failed`` on each finding and ends the job ``failed`` with the runner's reason.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import structlog
from neura_review.recheck.verdict import FindingVerdict, Verdict

from neura.reviews.status_bridge import (
    FindingStatusStore,
    PgFindingStatusStore,
    ThreadState,
    bridge,
    event_from_thread,
    human_dispute_active,
    match_thread,
    reraise,
)

logger = structlog.get_logger(__name__)

LIVE_STATUSES = frozenset({"open", "disputed", "defended", "resolved_unchanged", "stale"})
MAX_FINDINGS = 50

try:  # WP-A's registry types; the fallback keeps this module importable on its own.
    from neura.reviews.handlers import JobResult  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover - exercised only before WP-A lands

    @dataclass(frozen=True)
    class JobResult:  # type: ignore[no-redef]
        status: str
        reason: str | None = None
        usage: dict[str, Any] | None = None
        actions_applied: int = 0


class ThreadPoller(Protocol):
    async def threads(
        self, repo: str, pr_number: int, installation_id: int | None
    ) -> list[ThreadState]: ...


class GitHubThreadPoller:
    """Review-thread state through the existing GraphQL client (installation token)."""

    async def threads(
        self, repo: str, pr_number: int, installation_id: int | None
    ) -> list[ThreadState]:
        if installation_id is None:
            return []
        from neura.github.client import GitHubClient

        owner, name = repo.split("/", 1)
        client = GitHubClient(installation_id=int(installation_id))
        try:
            result = await client.get_review_threads(owner, name, pr_number)
        finally:
            close = getattr(client, "aclose", None) or getattr(client, "close", None)
            if close is not None:
                await close()
        return [ThreadState.from_graphql(t) for t in result.threads]


@dataclass
class RecheckOutcome:
    """What the handler did, for the job's ``result`` column and the tests."""

    polled: int = 0
    thread_changes: list[str] = field(default_factory=list)
    fixed: list[str] = field(default_factory=list)
    resolved: list[str] = field(default_factory=list)
    kept_open_disputed: list[str] = field(default_factory=list)
    reopened: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    uncertain: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def actions(self) -> int:
        return len(self.resolved) + len(self.reopened)

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def recheck_candidates(
    findings: Sequence[Mapping[str, Any]], head_sha: str
) -> list[Mapping[str, Any]]:
    """Live findings, plus bot-resolved fixed ones (regression check), at most MAX_FINDINGS.

    A finding already verified fixed at this very head is not asked about again.
    """
    live = [f for f in findings if f.get("status") in LIVE_STATUSES]
    regress = [
        f
        for f in findings
        if f.get("status") == "fixed"
        and (
            (f.get("resolved_by_bot_sha") and f.get("resolved_by_bot_sha") != head_sha)
            or _resolve_pending(f)
        )
    ]
    return (live + regress)[:MAX_FINDINGS]


def _resolve_pending(row: Mapping[str, Any]) -> bool:
    """Verified fixed and posted, but the bot never resolved the thread (the resolve call failed).

    Such a finding is re-verified on the next recheck so a transient GitHub error does not leave
    the thread open forever. A human dispute keeps it out (the thread stays open by design).
    """
    return (
        row.get("status") == "fixed"
        and not row.get("resolved_by_bot_sha")
        and bool(row.get("github_thread_id") or row.get("github_comment_id"))
        and not row.get("disputed_by_human")
    )


def finding_spec(row: Mapping[str, Any]) -> dict[str, Any]:
    """A ``neura_review.recheck.RecheckFinding`` mapping from a ``review_findings`` row."""
    raised = row.get("last_seen_head_sha")
    return {
        "fingerprint": row["fingerprint"],
        "severity": row.get("severity") or "P2",
        "title": row.get("title") or "",
        "path": row["path"],
        "start_line": row.get("start_line"),
        "end_line": row.get("end_line"),
        "category": row.get("category") or "",
        "taxonomy_class": row.get("taxonomy_class") or "",
        "mechanism_key": row.get("mechanism_key") or "",
        "body": row.get("body") or "",
        "existing_code": row.get("existing_code") or "",
        "sibling_paths": list(row.get("sibling_paths") or ()),
        "raised_at_sha": raised if isinstance(raised, str) and len(raised) == 40 else None,
        "status": row.get("status") or "open",
        "blocking": bool(row.get("blocking", True)),
        "finding_id": str(row["id"]),
    }


def recheck_spec(
    job: Mapping[str, Any], run: Mapping[str, Any] | None, findings: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """The ``RecheckRequest.from_mapping`` shape, minus the repository source.

    ``RunnerBridge.run_recheck`` adds ``mirror`` (or ``bundle``) for the clone it makes and builds
    the request; reviewer, model and effort follow the run that raised the findings (D2: the same
    CLI verifies what it reviewed).
    """
    run = run or {}
    previous = run.get("head_sha")
    if previous == job["head_sha"]:
        previous = None
    return {
        "repo": job["repo"],
        "pr_number": int(job["pr_number"]),
        "base_sha": run.get("base_sha"),
        "head_sha": job["head_sha"],
        "previous_head_sha": previous,
        "findings": [finding_spec(f) for f in findings],
        "reviewer": run.get("runner") or "claude",
        "model": run.get("model") or "",
        "effort": run.get("effort") or "medium",
        "job_id": str(job["id"]),
        "run_id": f"recheck-{job['id']}",
    }


def _usage(result: Any) -> dict[str, Any] | None:
    u = _get(result, "usage")
    if u is None:
        return None
    return {
        "tokens_in": _get(u, "input_tokens"),
        "tokens_out": _get(u, "output_tokens"),
        "turns": _get(u, "turns"),
        "cost_usd": _get(u, "cost_usd"),
    }


def _verdicts(result: Any) -> dict[str, FindingVerdict]:
    out: dict[str, FindingVerdict] = {}
    for v in _get(result, "verdicts") or ():
        fv = v if isinstance(v, FindingVerdict) else FindingVerdict.from_dict(v)
        out[fv.fingerprint] = fv
    return out


async def _latest_reviewed_run(
    ctx: Any, job: Mapping[str, Any], tenant_id: str
) -> Mapping[str, Any] | None:
    """A push's recheck job has no run of its own; the newest completed run of the PR gives the
    base, the previous head and the reviewer CLI (live e2e: base_sha was None)."""
    repo = getattr(ctx, "review_repo", None)
    if repo is None or not hasattr(repo, "list_runs"):
        return None
    runs = await repo.list_runs(
        repo=str(job["repo"]), pr_number=int(job["pr_number"]), tenant_id=tenant_id
    )
    for r in runs:
        if r.get("status") in ("completed", "degraded") and r.get("base_sha"):
            return r
    return None


async def _with_current_base(
    ctx: Any, job: Mapping[str, Any], run: Mapping[str, Any] | None, tenant_id: str
) -> Mapping[str, Any] | None:
    """``run`` with the base of the newest run at the job's head, when that differs.

    After a rebase onto a new base (a stacked parent merged) the push's queued run carries the
    new base while the last reviewed run still has the old one; the verifier must diff against
    the PR's current base (owner decision 3 of 2026-11-16).
    """
    jobs = getattr(ctx, "jobs_repo", None)
    if run is None or jobs is None or not hasattr(jobs, "latest_run_for_head"):
        return run
    try:
        current = await jobs.latest_run_for_head(
            str(job["repo"]), int(job["pr_number"]), str(job["head_sha"]), tenant_id=tenant_id
        )
    except Exception:  # noqa: BLE001 - the reviewed run's base is today's behaviour
        logger.warning("review.recheck.current_base_unknown", job_id=str(job["id"]), exc_info=True)
        return run
    base = (current or {}).get("base_sha")
    if isinstance(base, str) and base and base != run.get("base_sha"):
        return {**run, "base_sha": base}
    return run


def _store_for(ctx: Any) -> FindingStatusStore:
    store = getattr(ctx, "status_store", None)
    if store is not None:
        return store
    db = getattr(ctx, "db", None)
    if db is None:
        # The worker's JobContext (handlers.py) carries the repositories, not the pool.
        for repo in (getattr(ctx, "review_repo", None), getattr(ctx, "jobs_repo", None)):
            db = getattr(repo, "_db", None)
            if db is not None:
                break
    if db is None:
        raise RuntimeError("JobContext carries neither status_store nor a database handle")
    return PgFindingStatusStore(db)


async def _poll_threads(
    ctx: Any,
    findings: list[dict[str, Any]],
    store: FindingStatusStore,
    poller: ThreadPoller,
    outcome: RecheckOutcome,
    tenant_id: str,
) -> None:
    job = ctx.job
    try:
        threads = await poller.threads(job["repo"], int(job["pr_number"]), ctx.installation_id)
    except Exception as exc:  # noqa: BLE001 - a failed poll must not stop the recheck
        outcome.errors.append(f"thread poll failed: {type(exc).__name__}")
        logger.warning(
            "review.recheck.thread_poll_failed", job_id=str(job["id"]), error=type(exc).__name__
        )
        return
    outcome.polled = len(threads)
    for i, row in enumerate(findings):
        thread = match_thread(row, threads)
        if thread is None:
            continue
        event = event_from_thread(row, thread)
        if event is None:
            continue
        change = bridge(row, event)
        payload = {**change.payload, "via": "graphql_poll", "thread_id": thread.thread_id}
        change = type(change)(**{**change.__dict__, "payload": payload})
        if await store.apply_change(change, run_id=_run_id(ctx), tenant_id=tenant_id):
            outcome.thread_changes.append(
                f"{change.fingerprint}:{change.from_status}->{change.to_status}"
            )
            findings[i] = {**row, "status": change.to_status}


def _run_id(ctx: Any) -> str | None:
    run = getattr(ctx, "run", None)
    rid = _get(run, "id") if run is not None else None
    return str(rid) if rid else None


async def _refresh_summary(
    ctx: Any, run: Mapping[str, Any] | None, outcome: RecheckOutcome
) -> None:
    rid = _get(run, "id")
    if not rid:
        return
    try:
        await ctx.poster.update_summary(str(rid))
    except Exception as exc:  # noqa: BLE001
        outcome.errors.append(f"summary update failed: {type(exc).__name__}")


async def handle(ctx: Any) -> JobResult:
    """Registered as job kind ``recheck`` (``neura.reviews.handlers`` imports this lazily)."""
    job = ctx.job
    tenant_id = str(_get(job, "tenant_id") or "default")
    head = str(job["head_sha"])
    store = _store_for(ctx)
    poller: ThreadPoller = getattr(ctx, "thread_poller", None) or GitHubThreadPoller()
    outcome = RecheckOutcome()
    findings = [dict(f) for f in (ctx.findings or ())]

    await _poll_threads(ctx, findings, store, poller, outcome, tenant_id)

    run = ctx.run if isinstance(getattr(ctx, "run", None), Mapping) else None
    if run is None:
        run = await _latest_reviewed_run(ctx, job, tenant_id)
        run = await _with_current_base(ctx, job, run, tenant_id)
    fixed_at_head = any(
        f.get("status") == "fixed" and f.get("resolved_by_bot_sha") == head for f in findings
    )
    candidates = recheck_candidates(findings, head)
    if not candidates:
        if fixed_at_head:
            await _refresh_summary(ctx, run, outcome)
        return JobResult(
            status="succeeded", reason="no_open_findings", usage=None, actions_applied=0
        )
    spec = recheck_spec(job, run, candidates)
    result = await _maybe_await(
        ctx.runner.run_recheck(spec, installation_id=getattr(ctx, "installation_id", None))
    )
    usage = _usage(result)
    status = _get(result, "status")
    if status != "completed":
        reason = str(_get(result, "reason") or "recheck_failed")
        for row in candidates:
            await store.record_event(
                str(row["id"]),
                "recheck_failed",
                {"head_sha": head, "reason": reason, "job_id": str(job["id"])},
                actor="neura-review:verifier",
                run_id=_run_id(ctx),
                tenant_id=tenant_id,
            )
        logger.info("review.recheck.failed", job_id=str(job["id"]), reason=reason)
        return JobResult(status="failed", reason=reason, usage=usage, actions_applied=0)

    verdicts = _verdicts(result)
    for row in candidates:
        await _apply_verdict(
            ctx, row, verdicts.get(row["fingerprint"]), head, store, outcome, tenant_id
        )

    if (
        outcome.fixed
        or outcome.reopened
        or outcome.resolved
        or outcome.thread_changes
        or fixed_at_head
    ):
        await _refresh_summary(ctx, run, outcome)
    logger.info(
        "review.recheck.done",
        job_id=str(job["id"]),
        **{k: len(v) if isinstance(v, list) else v for k, v in outcome.to_dict().items()},
    )
    return JobResult(status="succeeded", reason=None, usage=usage, actions_applied=outcome.actions)


async def _maybe_await(value: Any) -> Any:
    if hasattr(value, "__await__"):
        return await value
    return value


async def _apply_verdict(
    ctx: Any,
    row: Mapping[str, Any],
    verdict: FindingVerdict | None,
    head: str,
    store: FindingStatusStore,
    outcome: RecheckOutcome,
    tenant_id: str,
) -> None:
    fp, fid, job_id = row["fingerprint"], str(row["id"]), job_uuid(ctx)
    if verdict is None or verdict.verdict is Verdict.UNCERTAIN:
        outcome.uncertain.append(fp)
        return
    was_fixed = row.get("status") == "fixed"
    if was_fixed:
        if verdict.verdict is Verdict.NOT_FIXED:
            change = reraise(row, f"verifier found the mechanism again at {head}")
            change = type(change)(
                **{**change.__dict__, "payload": {**change.payload, "verdict": verdict.to_dict()}}
            )
            if change.changed and await store.apply_change(
                change, run_id=_run_id(ctx), tenant_id=tenant_id
            ):
                outcome.reopened.append(fp)
                try:
                    await ctx.poster.unresolve_thread(
                        row["id"],
                        job_id=job_id,
                        reason=f"Regression at {head[:12]}: {verdict.explanation}"[:500],
                    )
                except Exception as exc:  # noqa: BLE001
                    outcome.errors.append(f"{fp}: unresolve failed: {type(exc).__name__}")
        elif verdict.confirmed and _resolve_pending(row):
            await _resolve(ctx, row, head, store, outcome, tenant_id)
        else:
            outcome.unchanged.append(fp)
        return

    event = verdict.to_event(head)
    if event is None:
        outcome.uncertain.append(fp)
        return
    change = bridge(row, event)
    change = type(change)(
        **{
            **change.__dict__,
            "payload": {**change.payload, "verdict": verdict.to_dict(), "job_id": str(job_id)},
        }
    )
    if change.to_status != "fixed":
        await store.apply_change(change, run_id=_run_id(ctx), tenant_id=tenant_id)
        outcome.unchanged.append(fp)
        return
    replies = await store.thread_replies(fid, tenant_id=tenant_id)
    disputed = human_dispute_active(row, replies)
    if disputed:
        change = type(change)(
            **{**change.__dict__, "payload": {**change.payload, "resolve_skipped": "human_dispute"}}
        )
    if not await store.apply_change(change, run_id=_run_id(ctx), tenant_id=tenant_id):
        outcome.errors.append(f"{fp}: finding changed during the recheck")
        return
    outcome.fixed.append(fp)
    if disputed:
        outcome.kept_open_disputed.append(fp)
        return
    if not (row.get("github_thread_id") or row.get("github_comment_id")):
        return  # never posted (P3, or posting off): nothing to resolve
    await _resolve(ctx, row, head, store, outcome, tenant_id)


async def _resolve(
    ctx: Any,
    row: Mapping[str, Any],
    head: str,
    store: FindingStatusStore,
    outcome: RecheckOutcome,
    tenant_id: str,
) -> None:
    fp, fid, job_id = row["fingerprint"], str(row["id"]), job_uuid(ctx)
    replies = await store.thread_replies(fid, tenant_id=tenant_id)
    if human_dispute_active(row, replies):
        outcome.kept_open_disputed.append(fp)
        return
    try:
        ok = await ctx.poster.resolve_thread(row["id"], fixed_sha=head, job_id=job_id)
    except Exception as exc:  # noqa: BLE001
        outcome.errors.append(f"{fp}: resolve failed: {type(exc).__name__}")
        return
    if ok:
        await store.mark_resolved_by_bot(fid, head, tenant_id=tenant_id)
        outcome.resolved.append(fp)


def job_uuid(ctx: Any) -> Any:
    return ctx.job["id"]
