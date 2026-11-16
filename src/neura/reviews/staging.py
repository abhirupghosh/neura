"""Staging ensemble rollout: when a review runs the A4 policy, and how its result is posted.

Owner decisions of 2026-11-14 (neura-review LIVE-CONTRACT amendment A4):

1. **Once per PR.** The ensemble runs for the first review of a PR whose base branch is a
   policy base (``staging``): no earlier review of the PR produced a run and none started an
   ensemble. Every later review and every reply of that PR is today's review, with the
   policy's reviewer pinned (codex, ``gpt-6.1-sol``, ``high``) so the CLI session continues.
2. **Daily token budget** (``REVIEW_STAGING_DAILY_TOKENS``, rolling 24 h, all tokens the runs
   report, cache reads included). A start that would exceed it, counting each running ensemble
   and each finished one that reported no usage at ``REVIEW_STAGING_TOKENS_ESTIMATE``, falls
   back to today's review and logs ``reviews.staging_budget_spent``.
3. **Concurrency** (``REVIEW_STAGING_MAX_CONCURRENT``). An eligible review over the limit is
   deferred (back to ``pending`` for ``REVIEW_STAGING_DEFER_S``, no attempt spent) instead of
   holding a worker slot. After ``REVIEW_STAGING_MAX_WAIT_S`` of deferral it falls back to
   today's review.
4. **A push while the ensemble runs.** The ensemble finishes; its run is ingested and
   **held** (``post_error.reason = held_for_newer_head``, nothing posted) when a live review job
   exists for a newer head. That review is today's incremental review, packed on the smaller
   diff from the held head to the new head (the ensemble's session resumes). When it finishes,
   :func:`combine` carries the held findings forward (``neura.reviews.combine``: dropped where the
   newer push changed their code or the newer review restated them, re-anchored otherwise),
   ingests one combined run at the newest head and posts only that. A follow-up that itself
   goes stale is held too, so the chain always ends with one post on the newest head. If the
   follow-up fails or is skipped and no newer review is queued, the held runs are posted as
   they are (:func:`release_orphans`), which is today's behavior.

The ensemble's start is recorded in the job's ``result`` (``review_policy``) before it runs, so
the rules above survive a worker restart and see running ensembles.

Stacked PRs (owner decision 2 of 2026-11-16, ``neura.reviews.stack_policy``): when a PR's own
base is not a policy base, the base of its stack root decides, so a child of a ``staging`` PR
gets the ensemble under the same rules; the job result records ``stack_root`` and
``policy_base_source``.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import structlog

from neura.reviews import review_policy
from neura.reviews.review_policy import ReviewerPin

log = structlog.get_logger(__name__)

HELD = "held_for_newer_head"
COMBINED = "combined_into"
POLICY_RESULT_KEY = "review_policy"
# ``JobResult.result["staging_post"]``: what a review job did with held runs, so
# ``handlers.handle_review`` knows they are already dealt with.
POST_HELD = "held"
POST_COMBINED = "combined"
POST_RELEASED = "released"
DONE_WITH_HELD = frozenset({POST_HELD, POST_COMBINED, POST_RELEASED})


def _env_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    try:
        value = int(raw) if raw is not None and raw.strip() else default
    except ValueError:
        return default
    return value if value > 0 else default


@dataclass(frozen=True)
class StagingSettings:
    daily_tokens: int = 450_000_000
    """About 26 ensembles a day at the holdout mean (11.56M): the p90 day of staging PRs."""
    tokens_estimate: int = 12_000_000
    """Reserved per running ensemble (holdout mean 11.56M, rounded up)."""
    max_concurrent: int = 2
    """At most 2 ensembles at once: 4 Codex sessions (2 per ensemble)."""
    defer_s: int = 120
    max_wait_s: int = 3600

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> StagingSettings:
        env = os.environ if env is None else env
        d = cls()
        return cls(
            daily_tokens=_env_int(env, "REVIEW_STAGING_DAILY_TOKENS", d.daily_tokens),
            tokens_estimate=_env_int(env, "REVIEW_STAGING_TOKENS_ESTIMATE", d.tokens_estimate),
            max_concurrent=_env_int(env, "REVIEW_STAGING_MAX_CONCURRENT", d.max_concurrent),
            defer_s=_env_int(env, "REVIEW_STAGING_DEFER_S", d.defer_s),
            max_wait_s=_env_int(env, "REVIEW_STAGING_MAX_WAIT_S", d.max_wait_s),
        )


@dataclass(frozen=True)
class Plan:
    """What one review job runs: the ensemble ``policy``, only a reviewer ``pin``, or today's."""

    policy: Any = None
    pin: ReviewerPin | None = None
    defer: str | None = None
    defer_s: int = 0
    note: Mapping[str, Any] = field(default_factory=dict)

    def record(self) -> dict[str, Any]:
        out: dict[str, Any] = dict(self.note)
        if self.policy is not None:
            out[POLICY_RESULT_KEY] = str(self.policy.id)
        if self.pin is not None:
            out["reviewer_pin"] = self.pin.record()
        return out


# One worker process runs every slot; this keeps the load check and the start record atomic
# between its slots. A second worker replica would need a database lock here.
_START_LOCK = asyncio.Lock()


def _job_id(ctx: Any) -> str:
    return str(ctx.job["id"])


def _age_s(job: Mapping[str, Any], now: datetime) -> float:
    created = job.get("created_at")
    if isinstance(created, datetime):
        created = created if created.tzinfo else created.replace(tzinfo=UTC)
        return (now - created).total_seconds()
    return 0.0


async def resolve_base_ref(ctx: Any, *, lookup_allowed: bool = True) -> tuple[str | None, dict]:
    """The PR's base branch: as intake recorded it, else from GitHub (then recorded).

    Returns ``(base_ref, note)``. ``note`` says where the value came from, or, when there is
    none, why (with the GitHub HTTP status), and is merged into the job result. Never
    raises: a store error (for example a worker running before migration 094) is noted.
    """
    job, jobs = ctx.job, ctx.jobs_repo
    repo, pr = job["repo"], job["pr_number"]
    try:
        stored = await jobs.pr_base_ref(repo, pr, tenant_id=ctx.tenant_id)
    except Exception as exc:
        log.warning(
            "reviews.staging_base_ref_unknown",
            repo=repo,
            pr=pr,
            reason="store_unavailable",
            error=type(exc).__name__,
        )
        stored, store_error = None, type(exc).__name__
    else:
        store_error = None
    if stored:
        return stored, {"base_ref": stored, "base_ref_source": "intake"}
    if not lookup_allowed:
        return None, {"base_ref_source": "none"}
    lookup = getattr(ctx.runner, "pr_base_ref", None)
    if ctx.installation_id is None or not callable(lookup):
        log.warning("reviews.staging_base_ref_unknown", repo=repo, pr=pr, reason="no_lookup")
        return None, {"staging": "base_ref_unknown", "base_ref_error": "no_lookup"}
    found = await lookup(ctx.installation_id, repo, pr)
    if found.ref is None:
        log.warning(
            "reviews.staging_base_ref_unknown",
            repo=repo,
            pr=pr,
            status=found.status,
            error=found.error,
        )
        return None, {
            "staging": "base_ref_unknown",
            **found.record(),
            **({"base_ref_store_error": store_error} if store_error else {}),
        }
    note: dict[str, Any] = {"base_ref": found.ref, "base_ref_source": "github"}
    if store_error is not None:
        note["base_ref_store_error"] = store_error
        note["base_ref_backfill"] = "skipped:store_error"
    else:  # backfill: one lookup per PR whose rows predate migration 094
        try:
            # Only NULL rows, stamped with GitHub's own updated_at (not the worker clock): a
            # retarget that intake records while this lookup runs keeps the newer value.
            rows = await ctx.review_repo.set_pr_base_ref(
                repo,
                pr,
                found.ref,
                at=found.updated_at or ctx.now,
                only_null=True,
                tenant_id=ctx.tenant_id,
            )
        except Exception as exc:
            log.warning("reviews.staging_base_ref_backfill_failed", repo=repo, pr=pr, exc_info=True)
            note["base_ref_backfill"] = f"failed:{type(exc).__name__}"
        else:
            note["base_ref_backfill"] = rows
            if rows:
                log.info(
                    "reviews.staging_base_ref_backfilled",
                    repo=repo,
                    pr=pr,
                    base_ref=found.ref,
                    rows=rows,
                )
            else:  # no run row to hold it: the next job asks GitHub again
                log.warning("reviews.staging_base_ref_backfill_no_rows", repo=repo, pr=pr)
    return found.ref, note


def _skip(repo: str, pr: int, reason: str, note: Mapping[str, Any], **extra: Any) -> Plan:
    """A staging-base PR that does not get the ensemble: logged, and noted on the job."""
    log.info("reviews.staging_skipped", repo=repo, pr=pr, reason=reason, **extra)
    return Plan(note={**note, "staging": reason})


async def plan_review(ctx: Any, settings: StagingSettings | None = None) -> Plan:
    """Decide the policy for one review job (see the module docstring).

    Every outcome for a staging-base PR (or a PR whose base is unknown) is logged and
    recorded under ``staging`` in the job result, so a review that did not get the
    ensemble always says why.
    """
    jobs = ctx.jobs_repo
    if not hasattr(jobs, "ensemble_history"):  # a jobs repository without the A4 queries
        return Plan()
    job = ctx.job
    repo, pr = job["repo"], job["pr_number"]
    enabled = review_policy.enabled()
    own = (job.get("result") or {}).get(POLICY_RESULT_KEY)
    history = None
    if enabled:
        history = await jobs.ensemble_history(
            repo, pr, exclude_job=_job_id(ctx), tenant_id=ctx.tenant_id
        )
        if history["ensembles"] and not own:
            # Whatever the base is now (a retarget, a failed lookup): the ensemble's CLI
            # session continues, as replies do (reply_pin).
            pin = review_policy.reviewer_pin(review_policy.default_policy())
            return Plan(pin=pin, note={"staging": "pinned_after_ensemble"})
    base_ref, note = await resolve_base_ref(ctx, lookup_allowed=enabled)
    if base_ref is None:
        return Plan(note=note) if enabled else Plan()
    stack: dict[str, Any] = {}
    if enabled and not review_policy.is_policy_base(base_ref):
        # Stack mode (owner decision 2 of 2026-11-16): a stacked PR follows its stack root's
        # base, so a child of a staging PR is reviewed like any staging PR.
        from neura.reviews import stack_policy

        decided = await stack_policy.stack_base_ref(ctx, repo, pr, base_ref)
        if decided.root is not None and decided.base_ref:
            stack = decided.record()
            note = {**note, **stack, "own_base_ref": base_ref, "base_ref": decided.base_ref}
            base_ref = decided.base_ref
    if not review_policy.is_policy_base(base_ref):
        return Plan()  # not a policy base: today's review, nothing to record
    if not enabled or history is None:
        return _skip(repo, pr, "disabled", note)
    if history["reviewed"] and not own:
        return _skip(repo, pr, "not_first_review", note, reviewed=history["reviewed"])
    policy = review_policy.policy_for_base_ref(base_ref)
    if policy is None:
        return _skip(repo, pr, "policy_unavailable", note)
    pin = review_policy.reviewer_pin(policy)
    note = {**note, "policy": review_policy.policy_record(policy)}
    if own:
        # A retried attempt of an ensemble that already started: same decision, no new budget.
        return Plan(policy=policy, pin=pin, note={**note, "staging": "ensemble_retry"})
    settings = settings or StagingSettings.from_env()
    async with _START_LOCK:
        load = await jobs.ensemble_load(
            ctx.now - timedelta(days=1), exclude_job=_job_id(ctx), tenant_id=ctx.tenant_id
        )
        # Running ensembles and finished ones that reported no usage count at the estimate.
        estimated = load["inflight"] + load.get("unmetered", 0) + 1
        committed = load["tokens"] + estimated * settings.tokens_estimate
        if committed > settings.daily_tokens:
            log.warning(
                "reviews.staging_budget_spent",
                repo=repo,
                pr=pr,
                spent=load["tokens"],
                inflight=load["inflight"],
                unmetered=load.get("unmetered", 0),
                budget=settings.daily_tokens,
            )
            return _skip(repo, pr, "daily_budget_spent", note)
        if load["inflight"] >= settings.max_concurrent:
            if _age_s(job, ctx.now) < settings.max_wait_s:
                log.info("reviews.staging_deferred", repo=repo, pr=pr, inflight=load["inflight"])
                # A deferred job writes no result; record why it is waiting.
                await jobs.annotate_result(
                    _job_id(ctx),
                    ctx.worker_id,
                    {"staging": "deferred_concurrency", "base_ref": base_ref},
                    tenant_id=ctx.tenant_id,
                )
                return Plan(defer="staging_concurrency", defer_s=settings.defer_s, note=note)
            return _skip(repo, pr, "concurrency_wait_exceeded", note)
        record = {
            POLICY_RESULT_KEY: str(policy.id),
            "base_ref": base_ref,
            "staging_started_at": ctx.now.isoformat(),
            **stack,
        }
        if not await jobs.annotate_result(
            _job_id(ctx), ctx.worker_id, record, tenant_id=ctx.tenant_id
        ):
            return _skip(repo, pr, "job_not_ours", note)
    log.info("reviews.staging_ensemble", repo=repo, pr=pr, policy=str(policy.id))
    return Plan(policy=policy, pin=pin, note={**note, "staging": "ensemble"})


async def reply_pin(ctx: Any) -> ReviewerPin | None:
    """The reviewer pin a reply keeps: the policy's, when this PR had an ensemble review."""
    jobs = ctx.jobs_repo
    if not review_policy.enabled() or not hasattr(jobs, "ensemble_history"):
        return None
    history = await jobs.ensemble_history(
        ctx.job["repo"], ctx.job["pr_number"], tenant_id=ctx.tenant_id
    )
    if not history["ensembles"]:
        return None
    return review_policy.reviewer_pin(review_policy.default_policy())


# ------------------------------------------------------------------ hold and combine


async def held_runs(ctx: Any) -> list[dict[str, Any]]:
    jobs = ctx.jobs_repo
    if not hasattr(jobs, "held_runs"):
        return []
    return await jobs.held_runs(ctx.job["repo"], ctx.job["pr_number"], tenant_id=ctx.tenant_id)


async def newer_head(ctx: Any) -> str | None:
    jobs = ctx.jobs_repo
    if not hasattr(jobs, "newer_live_review"):
        return None
    job = ctx.job
    return await jobs.newer_live_review(
        job["repo"], job["pr_number"], job["head_sha"], job_id=_job_id(ctx), tenant_id=ctx.tenant_id
    )


async def hold(ctx: Any, run_id: str, newer: str, *, policy: Any = None) -> None:
    """Keep ``run_id`` unposted until the review of ``newer`` combines it."""
    await ctx.jobs_repo.set_run_post_error(
        run_id,
        {
            "reason": HELD,
            "newer_head": newer,
            **({"policy": str(policy.id)} if policy is not None else {}),
        },
        tenant_id=ctx.tenant_id,
    )
    log.info("reviews.review_held", run_id=run_id, newer_head=newer)
    if ctx.posting and ctx.settings.check_enabled:
        set_check = getattr(ctx.poster, "set_check", None)
        if callable(set_check):
            try:
                await set_check(run_id, "completed", "neutral")
            except Exception:
                log.warning("reviews.held_check_failed", run_id=run_id, exc_info=True)


@dataclass(frozen=True)
class Combination:
    run_id: str | None
    carried: int = 0
    dropped: list[dict[str, str]] = field(default_factory=list)
    released: list[str] = field(default_factory=list)
    combined_from: list[str] = field(default_factory=list)
    """Held runs the combined run carries; :func:`mark_combined` marks them once it is posted."""
    """Held runs that could not be diffed (their head is gone) and were posted as they are."""


def _carry_sync(
    mirror: Path,
    rows: Sequence[Mapping[str, Any]],
    docs: Sequence[Mapping[str, Any]],
    newest: Mapping[str, Any],
    head: str,
    base: str | None,
) -> tuple[list[Any], list[str]]:
    from neura.reviews.combine import HeldPart, carry_forward, git_delta, git_reader

    read = git_reader(mirror, head)
    parts: list[Any] = []
    undiffable: list[str] = []
    for row, doc in zip(rows, docs, strict=True):
        try:
            delta = git_delta(mirror, str(row["head_sha"]), head)
        except Exception:
            undiffable.append(str(row["id"]))
            continue
        report = carry_forward(
            doc.get("findings") or [],
            delta,
            read,
            newer=newest.get("findings") or [],
            same_base=(row.get("base_sha") or base) == base,
        )
        parts.append(HeldPart(run_id=str(row["id"]), doc=doc, report=report))
    return parts, undiffable


async def combine(
    ctx: Any,
    prepared: Any,
    new_run_id: str,
    newest: Mapping[str, Any],
    held: Sequence[Mapping[str, Any]],
    *,
    ingest: Any,
    trigger: str | None,
) -> Combination:
    """Ingest one combined run at this head from ``newest`` and the ``held`` runs.

    Nothing is marked here: the caller posts the combined run, then :func:`mark_combined`.
    A failure before that leaves every held run held, so the fallback posts them all.
    """
    from neura.reviews.combine import combined_document

    job = getattr(prepared, "job", None)
    mirror = getattr(job, "mirror", None)
    if mirror is None:
        return Combination(run_id=None)
    docs = []
    rows = []
    for row in held:
        doc = await ctx.review_repo.get_review_doc(str(row["id"]), tenant_id=ctx.tenant_id)
        if doc:
            rows.append(row)
            docs.append(doc)
        else:  # nothing to carry; never leave it held for a later, unrelated head
            await ctx.jobs_repo.set_run_post_error(
                str(row["id"]), {"reason": "held_without_document"}, tenant_id=ctx.tenant_id
            )
    head = ctx.job["head_sha"]
    parts, undiffable = await asyncio.to_thread(
        _carry_sync, Path(mirror), rows, docs, newest, head, newest.get("base_sha")
    )
    released = await publish_held(ctx, [{"id": rid} for rid in undiffable])
    if not parts:
        return Combination(run_id=None, released=released)
    combined = combined_document(newest, parts, run_id=f"{newest['run_id']}.combined")
    combined_id = await ingest(ctx, combined, trigger)
    if combined_id is None:
        return Combination(run_id=None, released=released)
    dropped = [d for p in parts for d in p.report.dropped]
    carried = sum(len(p.report.kept) for p in parts)
    log.info(
        "reviews.review_combined",
        run_id=combined_id,
        held=[p.run_id for p in parts],
        carried=carried,
        dropped=len(dropped),
    )
    return Combination(
        run_id=combined_id,
        carried=carried,
        dropped=dropped,
        released=released,
        combined_from=[p.run_id for p in parts],
    )


async def mark_combined(ctx: Any, run_ids: Sequence[str], combined_id: str) -> None:
    """Record that ``run_ids`` were posted through ``combined_id`` (after it is posted).

    Best effort: a run left marked held is carried again by the next review, and the poster
    never reposts a finding it already posted.
    """
    for rid in run_ids:
        try:
            await ctx.jobs_repo.set_run_post_error(
                rid, {"reason": COMBINED, "run_id": combined_id}, tenant_id=ctx.tenant_id
            )
        except Exception:
            log.warning("reviews.combined_mark_failed", run_id=rid, exc_info=True)


async def publish_run(ctx: Any, run_id: str, *, skip_inline: Sequence[str] = ()) -> None:
    """Post one run, or record ``posting_disabled`` when this repo does not post.

    ``skip_inline``: fingerprints kept in the summary only (findings a narrowed review carried
    forward from the earlier review, never posted inline again).
    """
    if ctx.posting:
        if skip_inline:
            await ctx.poster.publish_review(run_id, skip_inline=tuple(skip_inline))
        else:
            await ctx.poster.publish_review(run_id)
    else:
        await ctx.jobs_repo.set_run_post_error(
            run_id, {"reason": "posting_disabled"}, tenant_id=ctx.tenant_id
        )


async def publish_held(ctx: Any, held: Sequence[Mapping[str, Any]]) -> list[str]:
    """Post held runs as they are, oldest first; one failure never stops the rest.

    Callers post the newest run after these, so the sticky summary ends on the newest head.
    """
    released = []
    for row in held:
        rid = str(row["id"])
        try:
            await publish_run(ctx, rid)
            released.append(rid)
        except Exception:
            log.warning("reviews.held_publish_failed", run_id=rid, exc_info=True)
    return released


async def release_orphans(ctx: Any) -> list[str]:
    """Post held runs as they are when no review of a newer head is left to combine them."""
    try:
        held = await held_runs(ctx)
        if not held or await newer_head(ctx):
            return []
        released = await publish_held(ctx, held)
        log.warning("reviews.held_released", job_id=_job_id(ctx), runs=released)
        return released
    except Exception:
        log.warning("reviews.held_release_failed", job_id=_job_id(ctx), exc_info=True)
        return []
