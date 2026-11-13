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

import contextlib
import importlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Protocol

import structlog

from neura.db.models.review import ReviewRepoSettings
from neura.reviews.limits import (
    JobCaps,
    caps_for,
    over_budget,
    posting_allowed,
    rate_caps,
    scaled_for_shards,
    shard_count,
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
    async def publish_review(self, run_id: Any) -> Any: ...
    async def set_check(self, run_id: Any, state: str, conclusion: str | None) -> int: ...


class NullPoster:
    """Posts nothing (WP-B's poster not installed); every call is logged."""

    def __getattr__(self, name: str) -> Callable[..., Awaitable[None]]:
        async def _noop(*args: Any, **kwargs: Any) -> None:
            log.info("reviews.poster_missing", method=name)

        return _noop


@dataclass(frozen=True)
class JobResult:
    status: str  # succeeded | failed | skipped | cancelled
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
    migration 093. Writing ``pack_inputs`` separately keeps ingest working in that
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
) -> str | None:
    """Record ``review.json``; a new attempt number on a conflicting key. Returns the run id."""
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
    job, run = ctx.job, ctx.run
    command = str(job.get("dedupe_key", "")).endswith(":command")

    if run is not None and run["status"] == "cancelled" and run.get("status_reason") == "oversized":
        if ctx.posting:
            await ctx.poster.publish_review(run["id"])
        return JobResult("skipped", "oversized")
    if run is not None and run["status"] not in ("queued", "running"):
        return JobResult("skipped", f"run_{run['status']}")
    if not command and await ctx.jobs_repo.head_reviewed(
        job["repo"], job["pr_number"], job["head_sha"], tenant_id=ctx.tenant_id
    ):
        await _fail_run(ctx, "superseded", "already_reviewed")
        return JobResult("skipped", "already_reviewed")

    caps, rates = caps_for("review"), rate_caps()
    reviews_today = await ctx.jobs_repo.count_jobs_since(
        ctx.now - timedelta(days=1),
        kind="review",
        repo=job["repo"],
        pr_number=job["pr_number"],
        exclude_job=job["id"],
        tenant_id=ctx.tenant_id,
    )
    sandboxes_hour = await ctx.jobs_repo.count_jobs_since(
        ctx.now - timedelta(hours=1),
        repo=job["repo"],
        exclude_job=job["id"],
        tenant_id=ctx.tenant_id,
    )
    if reviews_today >= rates.per_pr_day_reviews or sandboxes_hour >= rates.per_repo_hour_sandboxes:
        await _fail_run(ctx, "skipped_budget", "budget")
        return JobResult("failed", "budget")
    if ctx.installation_id is None:
        await _fail_run(ctx, "failed", "no_installation")
        return JobResult("failed", "no_installation")
    base_sha = run["base_sha"] if run else ctx.extras.get("base_sha")
    if not base_sha:
        return JobResult("failed", "no_base_sha")

    async with review_reactions(ctx) as progress:
        result = await _execute_review(ctx, base_sha, command, caps)
        progress.completed = (
            result.status == "succeeded"
            and (result.result or {}).get("runner_status") == "completed"
        )
        return result


async def _execute_review(
    ctx: JobContext, base_sha: str, command: bool, caps: JobCaps
) -> JobResult:
    job, run = ctx.job, ctx.run
    if run is not None:
        await ctx.jobs_repo.set_run_status(
            run["id"], "running", only_from=("queued",), tenant_id=ctx.tenant_id
        )
        if ctx.posting and ctx.settings.check_enabled:
            await ctx.poster.set_check(run["id"], "in_progress", None)

    resume_session = None
    resume_archive = None
    session_brief = None
    if (run or {}).get("mode") == "incremental" and ctx.sessions is not None:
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
            mode=(run or {}).get("mode") or "full",
            time_s=caps.time_s,
            tokens=caps.tokens_in + caps.tokens_out,
            **(
                {"resume_session": resume_session, "resume_archive": resume_archive}
                if resume_session
                else {}
            ),
            **({"session_brief": session_brief} if session_brief else {}),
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
        if resume_session is not None and not getattr(prepared, "resumed", True):
            # A new model/provider must start a new CLI session, seeded with the
            # existing rollover brief, rather than append to the old archive.
            resume_session = None
            prepared = replace(
                prepared, job=replace(prepared.job, session_brief=await _rollover_brief(ctx))
            )
        result = await ctx.runner.run_review(
            prepared, labels=sandbox_labels(job["repo"], job["pr_number"], job["id"])
        )
    finally:
        cleanup = getattr(prepared, "cleanup", None)
        if callable(cleanup):
            cleanup()

    usage = usage_dict(getattr(result, "usage", None))
    # A sharded review sums usage over up to MAX_SHARDS parallel CLI runs (A3).
    shards = shard_count(getattr(result, "sandbox", None))
    if over_budget(usage, scaled_for_shards(caps, shards)):
        await _fail_run(ctx, "skipped_budget", "budget")
        return JobResult("failed", "budget", usage=usage)

    new_run_id = await _ingest(
        ctx,
        getattr(result, "review", None) or {},
        (run or {}).get("trigger") or ("comment_command" if command else None),
    )
    if new_run_id is None:
        await _fail_run(ctx, "failed", "ingest_failed")
        return JobResult("failed", "ingest_failed", usage=usage)
    await _record_pack_inputs(ctx, new_run_id, getattr(prepared, "pack_inputs", None))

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
                    context_tokens=usage.get("tokens_in"),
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
                    context_tokens=usage.get("tokens_in"),
                )
        except Exception:
            log.warning("reviews.session_record_failed", job_id=job["id"], exc_info=True)

    if ctx.posting:
        await ctx.poster.publish_review(new_run_id)
    else:
        await ctx.jobs_repo.set_run_post_error(
            new_run_id, {"reason": "posting_disabled"}, tenant_id=ctx.tenant_id
        )
    return JobResult(
        "succeeded",
        getattr(result, "status", None),
        usage=usage,
        result={
            "run_id": new_run_id,
            "runner_status": getattr(result, "status", None),
            **(
                {"model_choice": prepared.choice.record()}
                if getattr(prepared, "choice", None) is not None
                else {}
            ),
        },
    )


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
