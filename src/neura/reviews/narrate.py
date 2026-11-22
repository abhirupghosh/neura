"""Job kind ``narrate``: the PR narrative of one reviewed run (neura-review LIVE-CONTRACT A7.1).

After a review run ingests with status ``completed`` or ``degraded`` and its findings are posted,
``maybe_enqueue`` queues a narrate job for that run, but only for repositories listed in
``REVIEW_NARRATE_REPOS`` (the per-repository flag; empty means off everywhere) and only while a
launcher advertises the ``narrate`` capability. The handler clones a read-only mirror just long
enough to build the small narrate pack (``neura_review.packer.narrate``), runs the narrator on
the launcher, validates the document against the vendored ``narrative.schema.json``, stores it
in ``review_narratives`` and re-renders the sticky summary, which then carries the collapsed
"What this PR changes" block.

Posting findings never waits for any of this, by construction: the job is queued after the
publish. A failed narrate job writes nothing; Neura shows "Summary unavailable". Narrate jobs
read and write no session and run in their own claim lane (``ReviewJobsRepository.claim``).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

import structlog

from neura.db.models.review import NARRATE_KIND, NewReviewJob
from neura.reviews.handlers import JobResult
from neura.reviews.runner_bridge import sandbox_labels
from neura.reviews.validation import narrative_errors

logger = structlog.get_logger(__name__)

REPOS_ENV = "REVIEW_NARRATE_REPOS"
NARRATED_RUN_STATUSES = frozenset({"completed", "degraded"})
MAX_ATTEMPTS = 2


def enabled_repos() -> frozenset[str]:
    raw = os.environ.get(REPOS_ENV, "")
    return frozenset(r.strip().lower() for r in raw.split(",") if r.strip())


def narrate_enabled(repo: str) -> bool:
    return repo.lower() in enabled_repos()


def dedupe_key(repo: str, pr_number: int, head_sha: str, run_id: str) -> str:
    return f"narrate:{repo.lower()}#{pr_number}@{head_sha}:{run_id}"


def narrator_spec() -> Any:
    """The ``[narrator]`` model of neura-review's model map, or None when it has none."""
    from neura_review.router.model_map import default_model_map

    return default_model_map().narrator


def _fallback_reasons() -> frozenset[str]:
    """Narrate failures that the fallback narrator is worth one run for (neura-review A7.1)."""
    from neura_review.router.model_map import NARRATOR_FALLBACK_REASONS

    return NARRATOR_FALLBACK_REASONS


async def _launcher_supports_narrate(runner: Any) -> bool:
    probe = getattr(runner, "supports_capability", None)
    if not callable(probe):
        return False
    try:
        return bool(await probe(NARRATE_KIND))
    except Exception:
        logger.warning("review.narrate.caps_unknown", exc_info=True)
        return False


async def maybe_enqueue(ctx: Any, *, run_id: str, status: str | None) -> dict[str, Any] | None:
    """Queue the narrate job for a just-published run, or return None when it does not apply.

    Never raises: the review job that calls this has already posted its findings.
    """
    job = ctx.job
    repo, pr, head = str(job["repo"]), int(job["pr_number"]), str(job["head_sha"])
    if status not in NARRATED_RUN_STATUSES or not narrate_enabled(repo) or not ctx.posting:
        return None
    try:
        if narrator_spec() is None or not await _launcher_supports_narrate(ctx.runner):
            logger.info("review.narrate.unavailable", repo=repo, pr=pr, run_id=run_id)
            return None
        key = dedupe_key(repo, pr, head, run_id)
        # Every pending narrate job of an older run is superseded by this newer one (A7.1),
        # same head included (a re-review). A live job for this very run is kept (enqueue then
        # returns it), so a repeated call never supersedes the job it would queue.
        if not await ctx.jobs_repo.has_live_key(key, tenant_id=ctx.tenant_id):
            await ctx.jobs_repo.supersede_pending(
                repo, pr, NARRATE_KIND, keep_head=None, tenant_id=ctx.tenant_id
            )
        result = await ctx.jobs_repo.enqueue(
            NewReviewJob(
                kind=NARRATE_KIND,
                repo=repo,
                pr_number=pr,
                head_sha=head,
                run_id=run_id,
                dedupe_key=key,
                max_attempts=MAX_ATTEMPTS,
            ),
            tenant_id=ctx.tenant_id,
        )
    except Exception:
        logger.warning(
            "review.narrate.enqueue_failed", repo=repo, pr=pr, run_id=run_id, exc_info=True
        )
        return None
    queued = getattr(result, "job", None)
    logger.info(
        "review.narrate.queued",
        repo=repo,
        pr=pr,
        run_id=run_id,
        created=getattr(result, "created", None),
    )
    return dict(queued) if isinstance(queued, Mapping) else None


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _usage(result: Any) -> dict[str, Any] | None:
    usage = _get(result, "usage")
    if usage is None:
        return None
    to_dict = getattr(usage, "to_dict", None)
    return (
        dict(to_dict())
        if callable(to_dict)
        else dict(usage)
        if isinstance(usage, Mapping)
        else None
    )


async def _review_doc(ctx: Any, run_id: str) -> dict[str, Any] | None:
    getter = getattr(ctx.review_repo, "get_review_doc", None)
    if not callable(getter):
        return None
    try:
        doc = await getter(run_id, tenant_id=ctx.tenant_id)
    except Exception:
        logger.warning("review.narrate.review_doc_unreadable", run_id=run_id, exc_info=True)
        return None
    return doc if isinstance(doc, Mapping) else None


def _findings_of_run(
    findings: list[Mapping[str, Any]], run_id: str, doc: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    """This run's final findings, without bodies.

    Read from the run's own review document, which never changes: the PR's finding rows hold the
    latest content and ``last_run_id``, so once a newer review ingests they no longer say which
    findings this run had. Each finding's current status comes from its row, through
    ``rebase.doc_statuses`` so a fingerprint the ingest reconciled onto another row reads that
    row's status. Without a document, the rows this run saw last.
    """
    listed = doc.get("findings") if isinstance(doc, Mapping) else None
    if isinstance(listed, list):
        from neura.reviews.rebase import doc_statuses

        status = doc_statuses({"findings": [f for f in listed if isinstance(f, Mapping)]}, findings)
        out = []
        for f in listed:
            if not isinstance(f, Mapping):
                continue
            anchor = f.get("anchor") if isinstance(f.get("anchor"), Mapping) else {}
            out.append(
                {
                    "fingerprint": f.get("fingerprint"),
                    "severity": f.get("severity"),
                    "category": f.get("category"),
                    "taxonomy_class": f.get("taxonomy_class"),
                    "title": f.get("title"),
                    "path": anchor.get("path"),
                    "start_line": anchor.get("start_line"),
                    "end_line": anchor.get("end_line"),
                    "status": status.get(str(f.get("fingerprint"))) or "open",
                }
            )
        return out
    keep = (
        "fingerprint",
        "severity",
        "category",
        "taxonomy_class",
        "title",
        "path",
        "start_line",
        "end_line",
        "status",
    )
    return [{k: f.get(k) for k in keep} for f in findings if str(f.get("last_run_id")) == run_id]


async def handle(ctx: Any) -> JobResult:
    """Registered as job kind ``narrate`` (``neura.reviews.handlers`` imports this lazily)."""
    job = ctx.job
    run = ctx.run if isinstance(ctx.run, Mapping) else None
    run_id = str(job.get("run_id") or "")
    if run is None or not run_id:
        return JobResult(status="skipped", reason="no_run")
    if run.get("status") not in NARRATED_RUN_STATUSES:
        return JobResult(status="skipped", reason="run_not_reviewed")
    installation_id = getattr(ctx, "installation_id", None)
    if installation_id is None:
        return JobResult(status="skipped", reason="no_installation")
    spec_model = narrator_spec()
    if spec_model is None:
        return JobResult(status="skipped", reason="no_narrator")
    repo, pr, head = str(job["repo"]), int(job["pr_number"]), str(job["head_sha"])
    meta = await ctx.review_repo.get_pr_meta(repo=repo, pr_number=pr, tenant_id=ctx.tenant_id) or {}
    # Jobs store the repository lowercased; the narrative names it as the review document does,
    # because the sticky block is shown only for a narrative of the run's own repo and PR.
    doc = await _review_doc(ctx, run_id)
    doc_repo = str(((doc or {}).get("pr") or {}).get("repo") or "")
    # The narrative names its run as review.json does (narrative.schema.json `run_id`), which is
    # not the database id: that one keys storage, findings and the summary re-render.
    doc_run_id = str((doc or {}).get("run_id") or run_id)
    spec = {
        "repo": doc_repo if doc_repo.lower() == repo.lower() else repo,
        "pr_number": pr,
        # The review document's base: a retarget rewrites the run row's base_sha, and the sticky
        # block is shown only for a narrative of the document's own base.
        "base_sha": str((doc or {}).get("base_sha") or run["base_sha"]),
        "head_sha": head,
        "run_id": doc_run_id,
        "job_id": str(job["id"]),
        "agent": spec_model.agent,
        "model": spec_model.model,
        "effort": spec_model.effort,
        "title": meta.get("title") or "",
        "description": meta.get("body"),
        "findings": _findings_of_run(list(ctx.findings or ()), run_id, doc),
    }
    labels = sandbox_labels(repo, pr, str(job["id"]))
    result = await ctx.runner.run_narrate(spec, installation_id=installation_id, labels=labels)
    fallback = getattr(spec_model, "fallback", None)
    first_reason = str(_get(result, "reason") or "")
    if (
        fallback is not None
        and _get(result, "status") != "succeeded"
        and first_reason in _fallback_reasons()
    ):
        # The plan's usage limit or the login, not the PR: run the fallback narrator once.
        logger.info(
            "review.narrate.fallback",
            job_id=str(job["id"]),
            reason=first_reason,
            agent=fallback.agent,
            model=fallback.model,
        )
        spec = {**spec, "agent": fallback.agent, "model": fallback.model, "effort": fallback.effort}
        result = await ctx.runner.run_narrate(spec, installation_id=installation_id, labels=labels)
    usage = _usage(result)
    narrative = _get(result, "narrative")
    if _get(result, "status") != "succeeded" or not isinstance(narrative, Mapping):
        reason = str(_get(result, "reason") or "narrate_failed")
        logger.info("review.narrate.failed", job_id=str(job["id"]), reason=reason)
        return JobResult(status="failed", reason=reason, usage=usage)
    errors = narrative_errors(narrative)
    if errors:
        logger.warning("review.narrate.invalid", job_id=str(job["id"]), errors=errors[:3])
        return JobResult(status="failed", reason="narrative_invalid", usage=usage)
    if narrative.get("head_sha") != head or narrative.get("run_id") != doc_run_id:
        return JobResult(status="failed", reason="narrative_mismatch", usage=usage)
    stored = await ctx.review_repo.save_narrative(
        run_id=run_id,
        repo=repo,
        pr_number=pr,
        head_sha=head,
        status=str(narrative["status"]),
        doc=narrative,
        generator=dict(narrative.get("generator") or {}),
        tenant_id=ctx.tenant_id,
    )
    if not stored:
        return JobResult(status="failed", reason="narrative_not_stored", usage=usage)
    summary_id = 0
    summary_skipped = None
    if not ctx.posting:
        summary_skipped = "posting_disabled"
    elif not await _is_newest_reviewed_run(ctx, repo, pr, run_id):
        # A newer run posted while this job ran: re-rendering would put the older run's summary
        # back on the PR. The narrative stays stored and visible in Neura.
        summary_skipped = "newer_run"
    else:
        try:
            summary_id = await ctx.poster.update_summary(run_id)
        except Exception:
            logger.warning("review.narrate.summary_failed", run_id=run_id, exc_info=True)
            summary_skipped = "summary_failed"
        else:
            await _settle_summary(ctx, repo, pr, run_id)
    return JobResult(
        status="succeeded",
        usage=usage,
        result={
            "narrative_status": narrative["status"],
            "summary_comment_id": summary_id or None,
            "summary_skipped": summary_skipped,
        },
    )


async def _newest_reviewed_run(ctx: Any, repo: str, pr: int, run_id: str) -> str | None:
    """The id of the PR's newest completed or degraded run, or None when unknown."""
    lister = getattr(ctx.review_repo, "list_runs", None)
    if not callable(lister):
        return None
    try:
        runs = await lister(repo=repo, pr_number=pr, tenant_id=ctx.tenant_id)
    except Exception:
        logger.warning("review.narrate.runs_unreadable", run_id=run_id, exc_info=True)
        return None
    newest = next((r for r in runs if r.get("status") in NARRATED_RUN_STATUSES), None)
    return None if newest is None else str(newest.get("id"))


async def _is_newest_reviewed_run(ctx: Any, repo: str, pr: int, run_id: str) -> bool:
    """Whether ``run_id`` is still the PR's newest completed or degraded run (False when unsure)."""
    return await _newest_reviewed_run(ctx, repo, pr, run_id) == run_id


async def _settle_summary(ctx: Any, repo: str, pr: int, run_id: str) -> None:
    """Re-render the newest run's summary once this job's write has returned.

    Another summary writer can run alongside this job: a newer review posting, or a recheck
    changing this run's finding statuses. Its write may land before this job's, whose body was
    rendered from what it read earlier. Both read their state before writing, so by the time this
    job's write returns, whatever such a writer changed is in the database; rendering once more
    leaves the sticky on the newest run and its current statuses whichever write landed last.
    """
    newest = await _newest_reviewed_run(ctx, repo, pr, run_id)
    if newest is None:
        return
    if newest != run_id:
        logger.info("review.narrate.newer_run_restored", run_id=run_id, newest=newest)
    try:
        await ctx.poster.update_summary(newest)
    except Exception:
        logger.warning("review.narrate.restore_failed", run_id=newest, exc_info=True)
