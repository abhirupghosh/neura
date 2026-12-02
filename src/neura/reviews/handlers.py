"""Job-kind registry and the built-in ``review`` handler (LIVE-CONTRACT 3.5).

``review`` is built in. ``reply`` and ``recheck`` resolve lazily to
``neura.reviews.conversation.handle`` (WP-C) and ``neura.reviews.recheck.handle``
(WP-D); an ``ImportError`` (or a module without ``handle``) disables the kind
and the worker ends such jobs ``skipped`` / ``handler_missing``. This file never
needs edits from WP-C or WP-D.

The poster is WP-B's ``neura.reviews.poster``; until it is importable the
worker uses :class:`NullPoster`, which posts nothing and logs what it would do.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Protocol

import structlog

from neura.db.models.review import ReviewRepoSettings
from neura.reviews import cross_layer, rebase, staging
from neura.reviews.ingest import run_telemetry
from neura.reviews.limits import (
    JobCaps,
    caps_for,
    over_budget,
    posting_allowed,
    primary_context_tokens,
    review_cap_hit,
    run_count,
    scaled_for_runs,
)
from neura.reviews.reaction_status import review_reactions
from neura.reviews.runner_bridge import (
    PackFailedError,
    PackInputsMissingError,
    RunnerBridge,
    sandbox_labels,
    usage_dict,
)

log = structlog.get_logger(__name__)


class PosterLike(Protocol):
    async def publish_review(self, run_id: Any, **kwargs: Any) -> Any: ...
    async def set_check(self, run_id: Any, state: str, conclusion: str | None) -> int: ...


class NullPoster:
    """Posts nothing (WP-B's poster not installed); every call is logged."""

    def __getattr__(self, name: str) -> Callable[..., Awaitable[None]]:
        async def _noop(*args: Any, **kwargs: Any) -> None:
            log.info("reviews.poster_missing", method=name)

        return _noop


@dataclass(frozen=True)
class JobResult:
    status: str  # succeeded | failed | skipped | cancelled | deferred (worker re-queues it)
    reason: str | None = None
    usage: Mapping[str, Any] | None = None
    actions_applied: int = 0
    result: Mapping[str, Any] | None = None
    actions: Any = None


@dataclass(frozen=True)
class JobContext:
    job: dict[str, Any]
    run: dict[str, Any] | None
    findings: list[dict[str, Any]]
    inbox: dict[str, Any] | None
    settings: ReviewRepoSettings
    installation_id: int | None
    runner: RunnerBridge
    poster: Any
    sessions: Any
    now: datetime
    # Beyond the contract minimum: storage handles and identity for handlers.
    jobs_repo: Any = None
    review_repo: Any = None
    tenant_id: str = "platform"
    worker_id: str = ""
    extras: Mapping[str, Any] = field(default_factory=dict)

    @property
    def posting(self) -> bool:
        return posting_allowed(self.settings)


Handler = Callable[[JobContext], Awaitable[JobResult]]

EXTERNAL_HANDLERS: dict[str, str] = {
    "reply": "neura.reviews.conversation",
    "recheck": "neura.reviews.recheck",
    "narrate": "neura.reviews.narrate",
}


def resolve_handler(kind: str) -> Handler | None:
    """The handler for a job kind, or None when that kind is disabled."""
    if kind == "review":
        return handle_review
    module_name = EXTERNAL_HANDLERS.get(kind)
    if module_name is None:
        return None
    try:
        module = importlib.import_module(module_name)
    except ImportError:
        return None
    handler = getattr(module, "handle", None)
    return handler if callable(handler) else None


def build_poster(**deps: Any) -> Any:
    """WP-B's poster via ``neura.reviews.poster.build_review_poster(**deps)``, else NullPoster."""
    try:
        module = importlib.import_module("neura.reviews.poster")
    except ImportError:
        return NullPoster()
    factory = getattr(module, "build_review_poster", None)
    if callable(factory):
        return factory(**deps)
    cls = getattr(module, "ReviewPoster", None)
    return cls(**deps) if cls is not None else NullPoster()


# --------------------------------------------------------------------- review


async def _record_pack_inputs(
    ctx: JobContext, run_id: str, pack_inputs: Mapping[str, Any] | None
) -> None:
    """Store what the pack used; best effort, after the run is safely ingested.

    The worker does not run Alembic, so it may start before neura-api has applied
    migration 099. Writing ``pack_inputs`` separately keeps ingest working in that
    window; the value is only lost for runs ingested before the column exists.
    """
    if pack_inputs is None:
        return
    try:
        await ctx.review_repo.set_pack_inputs(run_id, pack_inputs, tenant_id=ctx.tenant_id)
    except Exception:
        log.warning("reviews.pack_inputs_record_failed", run_id=run_id, exc_info=True)


async def _ingest(
    ctx: JobContext,
    document: dict[str, Any],
    trigger: str | None,
    telemetry: Mapping[str, Any] | None = None,
) -> str | None:
    """Record ``review.json``; a new attempt number on a conflicting key. Returns the run id.

    ``telemetry`` (:func:`neura.reviews.ingest.run_telemetry`) is given only for the run a
    runner produced; combined, restacked and repaired documents leave it null.
    """
    from neura.db.repositories.review_repo import ReviewRunConflictError
    from neura.reviews.ingest import prepare_ingest
    from neura.reviews.validation import review_errors

    errors = review_errors(document)
    if errors:
        log.warning("reviews.worker_review_invalid", job_id=ctx.job["id"], errors=errors[:5])
        return None
    for attempt in range(1, 21):
        run, findings = prepare_ingest(
            document,
            attempt=attempt,
            trigger=trigger,  # type: ignore[arg-type]
            ingested_by=f"worker:{ctx.worker_id}",
            telemetry=telemetry,
        )
        try:
            result = await ctx.review_repo.ingest_run(run, findings, tenant_id=ctx.tenant_id)
        except ReviewRunConflictError:
            continue
        return str(result.run["id"])
    return None


async def _fail_run(ctx: JobContext, status: str, reason: str) -> None:
    if ctx.run is not None:
        await ctx.jobs_repo.set_run_status(
            ctx.run["id"], status, reason=reason, tenant_id=ctx.tenant_id
        )


async def handle_review(ctx: JobContext) -> JobResult:
    """The review job, plus the staging rollout's release of held runs (``staging``)."""
    try:
        result = await _handle_review(ctx)
    except Exception:
        await staging.release_orphans(ctx)
        raise
    if (
        result.status != "deferred"
        and (result.result or {}).get("staging_post") not in staging.DONE_WITH_HELD
    ):
        await staging.release_orphans(ctx)
    return result


async def _handle_review(ctx: JobContext) -> JobResult:
    job, run = ctx.job, ctx.run
    command = str(job.get("dedupe_key", "")).endswith(":command")
    retarget = rebase.is_retarget_job(job)
    if retarget:
        # A base change of a reviewed head (owner decision 3): bypass the head dedupe, but a
        # push that moved the PR on since makes this job moot (its own review sees the base).
        if not rebase.enabled():
            return JobResult("skipped", "retarget_disabled")
        latest = await ctx.jobs_repo.latest_head(
            job["repo"], job["pr_number"], tenant_id=ctx.tenant_id
        )
        if latest is not None and latest != job["head_sha"]:
            return JobResult("skipped", "superseded_by_push")

    if run is not None and run["status"] == "cancelled" and run.get("status_reason") == "oversized":
        if ctx.posting:
            await ctx.poster.publish_review(run["id"])
        return JobResult("skipped", "oversized")
    if run is not None and run["status"] not in ("queued", "running"):
        return JobResult("skipped", f"run_{run['status']}")
    if not (command or retarget) and await ctx.jobs_repo.head_reviewed(
        job["repo"], job["pr_number"], job["head_sha"], tenant_id=ctx.tenant_id
    ):
        await _fail_run(ctx, "superseded", "already_reviewed")
        return JobResult("skipped", "already_reviewed")

    caps = caps_for("review")
    if await review_cap_hit(
        ctx.jobs_repo,
        job["repo"],
        job["pr_number"],
        ctx.now,
        exclude_job=job["id"],
        tenant_id=ctx.tenant_id,
    ):
        await _fail_run(ctx, "skipped_budget", "budget")
        return JobResult("failed", "budget")
    if ctx.installation_id is None:
        await _fail_run(ctx, "failed", "no_installation")
        return JobResult("failed", "no_installation")
    base_sha = run["base_sha"] if run else ctx.extras.get("base_sha")
    if retarget:
        # The stored rows can lag the retarget: a review of this head that was running when
        # the base changed ingests a run with the old base after the router moved the rows.
        # Read the PR's base now and point the head's runs at it again.
        fresh = await _current_base_sha(ctx)
        if fresh is None:
            return JobResult("skipped", "retarget_base_unknown")
        if fresh != base_sha:
            await ctx.jobs_repo.retarget_runs(
                job["repo"], job["pr_number"], job["head_sha"], fresh, tenant_id=ctx.tenant_id
            )
        base_sha = fresh
    if not base_sha:
        return JobResult("failed", "no_base_sha")

    if retarget:
        # A retarget job only rescopes an already reviewed PR: it never starts the once-per-PR
        # ensemble, and keeps the ensemble's reviewer pin when the PR had one.
        plan = staging.Plan(pin=await staging.reply_pin(ctx), note={"staging": "retarget"})
    else:
        plan = await staging.plan_review(ctx)
    if plan.defer:
        return JobResult("deferred", plan.defer, result={"defer_s": plan.defer_s})
    if plan.policy is not None:
        caps = replace(caps, time_s=int(plan.policy.job_caps()["time_s"]))

    async with review_reactions(ctx) as progress:
        result = await _execute_review(ctx, base_sha, command, caps, plan)
        progress.completed = (
            result.status == "succeeded"
            and (result.result or {}).get("runner_status") == "completed"
        ) or rebase.is_noop_skip(result.status, result.reason)
        return result


async def _execute_review(
    ctx: JobContext,
    base_sha: str,
    command: bool,
    caps: JobCaps,
    plan: staging.Plan | None = None,
) -> JobResult:
    job, run = ctx.job, ctx.run
    plan = plan or staging.Plan()
    policy = plan.policy
    extra = plan.record()
    retarget = rebase.is_retarget_job(job)
    mode = "incremental" if retarget else (run or {}).get("mode") or "full"
    if run is not None:
        # Read the mode as the row turns running: a full request may have upgraded it after
        # this job loaded the run (set_run_mode only touches queued rows, so the two serialize).
        started = await ctx.jobs_repo.start_run(run["id"], tenant_id=ctx.tenant_id)
        if started and not retarget:
            mode = started
        if ctx.posting and ctx.settings.check_enabled:
            await ctx.poster.set_check(run["id"], "in_progress", None)

    resume_session = None
    resume_archive = None
    session_brief = None
    held = [] if policy is not None else await staging.held_runs(ctx)
    scope, why = await _scope_request(ctx, mode, retarget, policy, held)
    unscoped = why == rebase.BASELINE_DEGRADED
    if unscoped:
        extra["rescope"] = {"applies": False, "reason": why}
    if retarget and scope is None and not unscoped:
        # Today a base change triggers no review; without a previous review to compare with,
        # (or with the kill switch on) a retarget job keeps it that way.
        return await _skip_rescoped(ctx, "retarget_no_previous_review", extra)
    parent = await _parent_layer(ctx)
    extra_refs = [h["head_sha"] for h in held] + list(parent.refs if parent is not None else ())
    if scope is not None:
        extra_refs += _anchor_heads(ctx, scope.prev_head)
    if mode == "incremental" and ctx.sessions is not None and policy is None:
        active = await ctx.sessions.active(job["repo"], job["pr_number"])
        if active is not None and not ctx.sessions.needs_rollover(active):
            origin = await ctx.review_repo.get_review_doc(
                active["origin_run_id"], tenant_id=ctx.tenant_id
            )
            model = ((origin or {}).get("reviewer") or {}).get("model")
            if model:
                resume_archive = await ctx.sessions.load(active)
                if resume_archive is not None:
                    resume_session = {**active, "model": model}
        if resume_session is None:
            session_brief = await _rollover_brief(ctx)

    try:
        prepared = await ctx.runner.prepare_review(
            job_id=job["id"],
            repo=job["repo"],
            pr_number=job["pr_number"],
            base_sha=base_sha,
            head_sha=job["head_sha"],
            installation_id=ctx.installation_id,
            mode=mode,
            time_s=caps.time_s,
            tokens=caps.tokens_in + caps.tokens_out,
            **(
                {"resume_session": resume_session, "resume_archive": resume_archive}
                if resume_session
                else {}
            ),
            **({"session_brief": session_brief} if session_brief else {}),
            **({"policy": policy} if policy is not None else {}),
            **({"reviewer_pin": plan.pin} if plan.pin is not None else {}),
            **({"since_sha": held[-1]["head_sha"]} if held else {}),
            **({"extra_refs": extra_refs} if extra_refs else {}),
            **({"scope": scope} if scope is not None else {}),
        )
    except (PackInputsMissingError, PackFailedError) as exc:
        # A review without its knowledge inputs is a different review; fail it visibly
        # (run status_reason, job error, a neutral check) rather than post one built
        # without them. Other packer failures surface the packer's error line the same way.
        reason = "pack_inputs_missing" if isinstance(exc, PackInputsMissingError) else "pack_failed"
        log.error(f"reviews.{reason}", job_id=job["id"], error=str(exc))
        await _fail_run(ctx, "failed", reason)
        if run is not None and ctx.posting and ctx.settings.check_enabled:
            with contextlib.suppress(Exception):
                await ctx.poster.set_check(run["id"], "completed", "neutral")
        return JobResult("failed", reason, result={"detail": str(exc)[:500]})
    try:
        decision = getattr(prepared, "scope", None)
        if decision is not None:
            extra["rescope"] = decision.record()
            await _reanchor_open_findings(ctx, prepared, decision)
        if getattr(prepared, "skip", None):
            return await _skip_rescoped(
                ctx, prepared.skip, extra, prepared=prepared, scope=scope, base_sha=base_sha
            )
        if retarget and not unscoped and (decision is None or not decision.applies):
            reason = getattr(decision, "reason", None) or "undecided"
            return await _skip_rescoped(ctx, f"retarget_{reason}", extra)
        return await _run_and_publish(
            ctx,
            prepared,
            command,
            caps,
            plan,
            held,
            resume_session,
            extra,
            base_sha,
            parent,
            scope,
        )
    finally:
        cleanup = getattr(prepared, "cleanup", None)
        if callable(cleanup):
            cleanup()


async def _run_and_publish(
    ctx: JobContext,
    prepared: Any,
    command: bool,
    caps: JobCaps,
    plan: staging.Plan,
    held: list[dict[str, Any]],
    resume_session: Mapping[str, Any] | None,
    extra: dict[str, Any],
    base_sha: str | None = None,
    parent: cross_layer.ParentLayer | None = None,
    scope: rebase.ScopeRequest | None = None,
) -> JobResult:
    job, run = ctx.job, ctx.run
    policy = plan.policy
    if resume_session is not None and not getattr(prepared, "resumed", True):
        # A new model/provider must start a new CLI session, seeded with the
        # existing rollover brief, rather than append to the old archive.
        resume_session = None
        prepared = replace(
            prepared, job=replace(prepared.job, session_brief=await _rollover_brief(ctx))
        )
    budgets = getattr(getattr(prepared, "job", None), "budgets", None)
    if budgets is not None:
        caps = replace(caps, time_s=budgets.time_s)
    result = await ctx.runner.run_review(
        prepared, labels=sandbox_labels(job["repo"], job["pr_number"], job["id"])
    )

    usage = usage_dict(getattr(result, "usage", None))
    sandbox = getattr(result, "sandbox", None)
    if policy is not None:
        applied = isinstance(sandbox, Mapping) and isinstance(sandbox.get("ensemble"), Mapping)
        extra["policy_applied"] = applied
        if applied:
            extra["ensemble"] = _ensemble_digest(sandbox["ensemble"])
        else:
            log.warning(
                "reviews.policy_not_applied",
                job_id=job["id"],
                policy=str(policy.id),
                hint="the launcher ran an ordinary review: is it older than A4?",
            )
    # Sharded (A3) and ensemble (A4) reviews sum usage over several CLI runs.
    runs = run_count(sandbox)
    if over_budget(usage, scaled_for_runs(caps, runs)):
        await _fail_run(ctx, "skipped_budget", "budget")
        return JobResult("failed", "budget", usage=usage, result=extra or None)

    trigger = (run or {}).get("trigger") or ("comment_command" if command else None)
    document = getattr(result, "review", None) or {}
    document = await _stack_document(ctx, prepared, document, extra, base_sha, parent, scope)
    telemetry = run_telemetry(usage, getattr(result, "duration_s", None))
    new_run_id = await _ingest(ctx, document, trigger, telemetry)
    if new_run_id is None:
        await _fail_run(ctx, "failed", "ingest_failed")
        return JobResult("failed", "ingest_failed", usage=usage, result=extra or None)
    await _record_pack_inputs(ctx, new_run_id, getattr(prepared, "pack_inputs", None))
    context_tokens = primary_context_tokens(sandbox)
    if context_tokens is None:
        context_tokens = usage.get("tokens_in")

    session = getattr(result, "session", None)
    if session is not None and ctx.sessions is not None:
        try:
            if resume_session is not None:
                if session["cli_session_id"] != resume_session["cli_session_id"]:
                    raise RuntimeError("incremental review changed its CLI session")
                advanced = await ctx.sessions.append_turn(
                    resume_session,
                    head_sha=job["head_sha"],
                    archive=session["archive"],
                    context_tokens=context_tokens,
                )
                if not advanced:
                    raise RuntimeError(
                        "incremental review session advance lost its compare-and-swap"
                    )
            else:
                await ctx.sessions.start(
                    repo=job["repo"],
                    pr_number=job["pr_number"],
                    reviewer=getattr(prepared, "reviewer", None) or session.get("reviewer"),
                    cli_session_id=session["cli_session_id"],
                    head_sha=job["head_sha"],
                    archive=session["archive"],
                    origin_run_id=new_run_id,
                    context_tokens=context_tokens,
                )
        except Exception:
            log.warning("reviews.session_record_failed", job_id=job["id"], exc_info=True)

    posted_run = new_run_id
    newer = await staging.newer_head(ctx) if (policy is not None or held) else None
    if newer:
        await staging.hold(ctx, new_run_id, newer, policy=policy)
        extra["staging_post"] = staging.POST_HELD
        posted_run = None
    elif held:
        try:
            combo = await staging.combine(
                ctx, prepared, new_run_id, document, held, ingest=_ingest, trigger=trigger
            )
        except Exception:
            log.warning("reviews.combine_failed", job_id=job["id"], exc_info=True)
            combo = staging.Combination(run_id=None)
        if combo.run_id is not None:
            # Post first, mark after: a failure in between leaves the held runs held.
            await staging.publish_run(ctx, combo.run_id)
            await staging.mark_combined(ctx, [*combo.combined_from, new_run_id], combo.run_id)
            posted_run = None
            extra.update(
                staging_post=staging.POST_COMBINED,
                combined_run_id=combo.run_id,
                combined_from=combo.combined_from,
                carried=combo.carried,
                dropped=combo.dropped,
            )
        else:
            # No combined run: post what is still held as it is, then this run last, so the
            # sticky summary and check end on the newest head.
            still_held = await staging.held_runs(ctx)
            extra["released"] = await staging.publish_held(ctx, still_held)
            extra["staging_post"] = staging.POST_RELEASED
    if posted_run is not None:
        carried = (extra.get("rescope") or {}).get("carried") or []
        await staging.publish_run(ctx, posted_run, skip_inline=carried)
        # A7.1: the narrative follows the posted findings and never delays them. Held and
        # combined runs are not narrated yet.
        from neura.reviews import narrate

        if await narrate.maybe_enqueue(ctx, run_id=str(posted_run), status=document.get("status")):
            extra["narrate"] = "queued"
    return JobResult(
        "succeeded",
        getattr(result, "status", None),
        usage=usage,
        result={
            **extra,
            "run_id": new_run_id,
            "runner_status": getattr(result, "status", None),
            **(
                {"model_choice": prepared.choice.record()}
                if getattr(prepared, "choice", None) is not None
                else {}
            ),
        },
    )


# ------------------------------------------------------------------ stacked PRs


async def _scope_request(
    ctx: JobContext,
    mode: str,
    retarget: bool,
    policy: Any,
    held: list[dict[str, Any]],
) -> tuple[rebase.ScopeRequest | None, str | None]:
    """The previous review to rescope against (owner decision 3), or None for today's review.

    The second value says why there is none when that matters: ``BASELINE_DEGRADED`` when the
    previous review at the old head is degraded or failed or stored no coverage, so it may have
    missed files and the next review must not be narrowed (a retarget job then runs unscoped).

    Incremental reviews and retarget jobs, ensemble policies included (every pass pack is
    narrowed the same way); never a follow-up that combines held runs (the staging rollout owns
    those), and never an explicit ``@platform review`` command, which reviews what was asked.
    A plain push is narrowed too while ``REVIEW_DELTA_ROUNDS`` is on (LIVE-CONTRACT A9), also
    after a ``coverage_failed`` review, whose unreviewed files then join the scope.
    """
    if not rebase.enabled() or held or str(ctx.job.get("dedupe_key", "")).endswith(":command"):
        return None, None
    if mode != "incremental" and not retarget:
        return None, None
    repo = ctx.review_repo
    if repo is None or not hasattr(repo, "list_runs"):
        return None, None
    try:
        runs = await repo.list_runs(
            repo=ctx.job["repo"], pr_number=ctx.job["pr_number"], tenant_id=ctx.tenant_id
        )
        previous = next(
            (r for r in runs if r.get("status") in ("completed", "degraded", "failed")), None
        )
        if previous is None:
            return None, None
        doc = (
            await repo.get_review_doc(str(previous["id"]), tenant_id=ctx.tenant_id)
            if previous.get("status") != "failed"
            else None
        )
    except Exception:
        log.warning("reviews.rescope_previous_unknown", job_id=ctx.job["id"], exc_info=True)
        return None, None
    delta = rebase.delta_rounds_enabled() and not retarget
    partial = previous.get("status") != "completed" or not (doc or {}).get("coverage")
    missed = rebase.missed_files(previous.get("status"), doc) if partial and delta else None
    if partial and missed is None:
        log.info(
            rebase.BASELINE_DEGRADED,
            job_id=ctx.job["id"],
            previous_run=str(previous.get("id")),
            previous_status=previous.get("status"),
            coverage=bool((doc or {}).get("coverage")),
        )
        return None, rebase.BASELINE_DEGRADED
    base, head = (doc or {}).get("base_sha"), (doc or {}).get("head_sha")
    if not (isinstance(base, str) and isinstance(head, str) and base and head):
        return None, None
    return (
        rebase.ScopeRequest(
            prev_base=base,
            prev_head=head,
            force=retarget,
            delta=delta,
            missed=missed,
            covered=rebase.coverage_paths(doc) if missed is not None else frozenset(),
            previous=doc,
            previous_run_id=str(previous["id"]) if previous.get("id") else None,
        ),
        None,
    )


async def _current_base_sha(ctx: JobContext) -> str | None:
    """The PR's base commit as GitHub reports it now (uncached), or None when unknown."""
    pull = getattr(getattr(ctx.runner, "stack_resolver", None), "pull", None)
    if not callable(pull) or ctx.installation_id is None:
        return None
    pr = await pull(ctx.installation_id, ctx.job["repo"], ctx.job["pr_number"])
    base = (pr or {}).get("base") if isinstance(pr, Mapping) else None
    sha = base.get("sha") if isinstance(base, Mapping) else None
    head = (pr or {}).get("head") if isinstance(pr, Mapping) else None
    if isinstance(head, Mapping) and head.get("sha") not in (None, ctx.job["head_sha"]):
        return None  # a push moved the PR on; its own review takes the new base
    return sha if isinstance(sha, str) and len(sha) == 40 else None


async def _parent_layer(ctx: JobContext) -> cross_layer.ParentLayer | None:
    try:
        return await cross_layer.plan(ctx)
    except Exception:
        log.warning("reviews.cross_layer_plan_failed", job_id=ctx.job["id"], exc_info=True)
        return None


def _mirror_of(prepared: Any) -> Path | None:
    mirror = getattr(prepared, "mirror", None) or getattr(
        getattr(prepared, "job", None), "mirror", None
    )
    return Path(mirror) if mirror else None


async def _reanchor_open_findings(
    ctx: JobContext, prepared: Any, decision: rebase.ScopeDecision
) -> None:
    """Shift open findings stored at the previous head onto this head (rebases only)."""
    mirror = _mirror_of(prepared)
    new = ctx.job["head_sha"]
    if not decision.applies or mirror is None:
        return
    # Rows keep the lines of the head that last saw them, which can be older than the previous
    # review's head (a finding an incremental review did not restate): shift each from its own.
    groups: dict[str, list[dict[str, Any]]] = {}
    for f in _open_rows(ctx):
        sha = f.get("last_seen_head_sha")
        if isinstance(sha, str) and sha and sha != new:
            groups.setdefault(sha, []).append(f)
    move = getattr(ctx.review_repo, "move_finding_anchor", None)
    seen = getattr(ctx.review_repo, "mark_findings_seen", None)
    moved, unchanged, lost = 0, 0, []
    for old, rows in groups.items():
        try:
            if not await asyncio.to_thread(rebase.has_commit, mirror, old):
                lost += [str(r.get("fingerprint") or "") for r in rows]
                continue
            report = await asyncio.to_thread(rebase.reanchor_rows, mirror, rows, old, new)
            for m in report.moved if callable(move) else ():
                await move(
                    m.finding_id,
                    start_line=m.start_line,
                    end_line=m.end_line,
                    head_sha=new,
                    source="rebase",
                    tenant_id=ctx.tenant_id,
                )
            # Code found at the same lines on the new head: those lines now belong to it.
            if report.verified and callable(seen):
                await seen(report.verified, head_sha=new, tenant_id=ctx.tenant_id)
        except Exception:
            log.warning("reviews.reanchor_failed", job_id=ctx.job["id"], head=old, exc_info=True)
            continue
        moved += len(report.moved)
        unchanged += report.unchanged
        lost += report.lost
    if groups:
        log.info(
            "reviews.findings_reanchored",
            job_id=ctx.job["id"],
            moved=moved,
            unchanged=unchanged,
            lost=lost,
        )


MAX_ANCHOR_HEADS = 10


def _open_rows(ctx: JobContext) -> list[dict[str, Any]]:
    return [f for f in ctx.findings if f.get("status") in rebase.OPEN_STATUSES]


def _anchor_heads(ctx: JobContext, prev_head: str) -> list[str]:
    """Heads the open findings were last seen at (fetched so a rebase can re-anchor them)."""
    heads = {
        str(f["last_seen_head_sha"])
        for f in _open_rows(ctx)
        if f.get("last_seen_head_sha") and f["last_seen_head_sha"] != ctx.job["head_sha"]
    }
    heads.discard(prev_head)
    return sorted(heads)[:MAX_ANCHOR_HEADS]


async def _skip_rescoped(
    ctx: JobContext,
    reason: str,
    extra: dict[str, Any],
    *,
    prepared: Any = None,
    scope: rebase.ScopeRequest | None = None,
    base_sha: str | None = None,
) -> JobResult:
    """No file of the PR changed against its last review: nothing is reviewed or posted.

    For a push with no change of its own (a restack), the earlier review is recorded as a
    completed run at the new head, so the head counts as reviewed (and a stacked child can
    post on it); it fulfils the queued run. Nothing is published.
    """
    carried = None
    if reason == rebase.NO_OWN_CHANGE and scope is not None and base_sha:
        carried = await _record_restack(ctx, prepared, scope, base_sha)
        if carried:
            extra["restack_run_id"] = carried
    if ctx.run is not None and carried is None:
        await _fail_run(ctx, "superseded", reason)
    if ctx.run is not None and ctx.posting and ctx.settings.check_enabled:
        try:
            await ctx.poster.set_check(ctx.run["id"], "completed", "neutral")
        except Exception:
            log.warning("reviews.rescope_check_failed", job_id=ctx.job["id"], exc_info=True)
    log.info("reviews.rescope_no_review", job_id=ctx.job["id"], reason=reason)
    return JobResult("skipped", reason, result=extra or None)


async def _record_restack(
    ctx: JobContext, prepared: Any, scope: rebase.ScopeRequest, base_sha: str
) -> str | None:
    """Ingest the previous review as a completed run at the new head (best effort).

    The record takes the previous run's ``posted_at``: what it carries is already on the PR, so
    its open summary-only findings still count as raised (``cross_layer._raised_on_parent``).
    """
    head = str(ctx.job["head_sha"])
    previous = scope.previous
    mirror = _mirror_of(prepared)
    if not previous or mirror is None or scope.prev_head == head:
        return None  # a retarget at the same head is reviewed already
    try:
        statuses = rebase.doc_statuses(previous, ctx.findings)
        run_id = f"{previous.get('run_id') or 'run'}.restack-{head[:12]}"
        doc = await asyncio.to_thread(
            rebase.restacked_document,
            mirror,
            previous,
            statuses,
            head=head,
            base=base_sha,
            run_id=run_id,
        )
        rid = await _ingest(ctx, doc, (ctx.run or {}).get("trigger"))
    except Exception:
        log.warning("reviews.restack_record_failed", job_id=ctx.job["id"], exc_info=True)
        return None
    if rid is None:
        return None
    carry = getattr(ctx.jobs_repo, "carry_run_post", None)
    if scope.previous_run_id and callable(carry):
        try:
            await carry(rid, scope.previous_run_id, tenant_id=ctx.tenant_id)
        except Exception:
            log.warning("reviews.restack_post_carry_failed", job_id=ctx.job["id"], exc_info=True)
    log.info("reviews.restack_recorded", job_id=ctx.job["id"], run_id=rid)
    return rid


async def _stack_document(
    ctx: JobContext,
    prepared: Any,
    document: dict[str, Any],
    extra: dict[str, Any],
    base_sha: str | None,
    parent: cross_layer.ParentLayer | None,
    scope: rebase.ScopeRequest | None = None,
) -> dict[str, Any]:
    """The review document after the stacked-PR rules (decisions 3 and 4)."""
    if not document:
        return document
    mirror = _mirror_of(prepared)
    decision = getattr(prepared, "scope", None)
    # Cross-layer first: a finding on an open parent's code goes to the parent, which the
    # rescope filter below would otherwise drop as code this PR's earlier review covered.
    if parent is not None and base_sha:
        document, record = await cross_layer.apply(
            ctx, mirror, document, parent, base_sha=base_sha, ingest=_ingest
        )
        if record is not None:
            extra["cross_layer"] = record
    if decision is not None and decision.applies:
        try:
            on_parent = await _stacked_on_open_branch(ctx)
            document, dropped = await asyncio.to_thread(
                partial(rebase.filter_findings, keep_base_code=on_parent),
                mirror,
                document,
                decision,
            )
            document = rebase.scope_summary(document, decision)
            extra["rescope"] = {**extra.get("rescope", {}), "dropped": dropped}
        except Exception:
            log.warning("reviews.rescope_filter_failed", job_id=ctx.job["id"], exc_info=True)
        # The narrowed review restates only its files: keep the earlier review's still-open
        # findings elsewhere in the summary and score (never posted inline again).
        try:
            statuses = {str(f.get("fingerprint")): str(f.get("status")) for f in ctx.findings}
            document, carried = await asyncio.to_thread(
                rebase.carry_out_of_scope,
                mirror,
                decision,
                getattr(scope, "previous", None),
                statuses,
                document,
            )
            if carried:
                extra["rescope"] = {**extra.get("rescope", {}), "carried": carried}
        except Exception:
            log.warning("reviews.rescope_carry_failed", job_id=ctx.job["id"], exc_info=True)
    return document


async def _stacked_on_open_branch(ctx: JobContext) -> bool:
    """True unless the PR's base (as intake recorded it) is a long-lived branch.

    A PR based on a feature branch is stacked on a parent that may still be open: code on its
    base is the parent's, so the rescope filter keeps findings there, as before stacked-PR
    support. An unknown base keeps them too.
    """
    from neura.reviews.stack_policy import long_lived

    lookup = getattr(ctx.jobs_repo, "pr_base_ref", None)
    if not callable(lookup):
        return True
    try:
        base_ref = await lookup(ctx.job["repo"], ctx.job["pr_number"], tenant_id=ctx.tenant_id)
    except Exception:
        log.warning("reviews.rescope_base_ref_unknown", job_id=ctx.job["id"], exc_info=True)
        return True
    return not long_lived(base_ref)


def _ensemble_digest(report: Mapping[str, Any]) -> dict[str, Any]:
    """The A4 report fields Neura logs (everything else in the report may change)."""
    cost = report.get("cost") if isinstance(report.get("cost"), Mapping) else {}
    stats = report.get("stats") if isinstance(report.get("stats"), Mapping) else {}
    spec = report.get("spec") if isinstance(report.get("spec"), Mapping) else {}
    return {
        "spec": spec.get("name"),
        "cli_runs": cost.get("cli_runs"),
        "generation_s": report.get("generation_s"),
        "gate_s": report.get("gate_s"),
        "posted": stats.get("posted"),
        "summary_only": stats.get("summary_only"),
    }


async def _rollover_brief(ctx: JobContext) -> str:
    """Seed a replacement review session with persisted findings and real thread history."""
    from neura_review.agent.turn import FindingView, build_rollover_brief

    from neura.github.client import GitHubClient
    from neura.reviews.github_review_client import ReviewGitHubClient

    repo, pr = ctx.job["repo"], ctx.job["pr_number"]
    recent = await ctx.jobs_repo.recent_inbox(repo, pr, limit=10, tenant_id=ctx.tenant_id)
    github = ReviewGitHubClient(GitHubClient.from_installation(ctx.installation_id))
    comments = await github.list_review_comments(repo, pr)
    views = []
    for f in ctx.findings:
        root = f.get("github_comment_id")
        thread = tuple(
            {
                "author": str((c.get("user") or {}).get("login") or "?"),
                "body": str(c.get("body") or ""),
            }
            for c in comments
            if root is not None and (c.get("id") == root or c.get("in_reply_to_id") == root)
        )
        views.append(
            FindingView(
                fingerprint=f["fingerprint"],
                severity=f["severity"],
                title=f["title"],
                status=f["status"],
                path=f.get("path"),
                start_line=f.get("start_line"),
                body=str(f.get("body_md") or f.get("body") or ""),
                thread=thread,
            )
        )
    return build_rollover_brief(
        repo=repo,
        pr_number=pr,
        title=(ctx.run or {}).get("title"),
        findings=views,
        recent_events=[
            {"kind": e["kind"], "actor": e.get("actor_login"), "body": e.get("body")}
            for e in reversed(recent)
        ],
    )
