"""Webhook router for the FastAPI application."""

from __future__ import annotations

import importlib.util
import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, Request

from neura.events.normalized import NormalizedEvent
from neura.ingest.models import IngestEventDraft, IngestEventRecord
from neura.server.adapters.github import build_github_ingest_event, parse_github_event
from neura.server.webhook_fanout import fanout_webhook

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhook", tags=["webhooks"])


def _get_tenant_id(request: Request) -> str:
    return getattr(request.state, "tenant_id", "platform")


def _get_ingest_repository(ctx: Any) -> Any | None:
    repo = getattr(ctx, "ingest_event_repo", None)
    if repo is not None:
        return repo
    db_pool = getattr(ctx, "db_pool", None)
    if db_pool is None:
        return None
    from neura.ingest.repository import IngestEventRepository

    return IngestEventRepository(db_pool)


async def _safe_enqueue_ingest_event(
    repository: Any,
    event: IngestEventDraft,
    ctx: Any | None = None,
) -> None:
    try:
        stored_event = await repository.enqueue_event(event)
    except Exception:
        logger.warning(
            "ingest.enqueue_failed",
            extra={"source": event.source, "event_type": event.event_type},
            exc_info=True,
        )
        return

    db_pool = getattr(repository, "_db", None)
    if db_pool is None:
        return
    if not isinstance(stored_event, IngestEventRecord):
        return
    try:
        from neura.ingest.materializer import SourceEventMaterializer

        await SourceEventMaterializer(db_pool).materialize(stored_event)
    except Exception:
        logger.warning(
            "ingest.materialization_failed",
            extra={"source": event.source, "event_type": event.event_type},
            exc_info=True,
        )
        return

    if ctx is None:
        return

    from neura.config import get_settings

    if get_settings().OUTBOUND_DRY_RUN:
        logger.info(
            "outbound.dry_run",
            extra={
                "suppressed": "pr_companion_writebacks",
                "source": event.source,
                "event_type": event.event_type,
            },
        )
        return

    try:
        from neura.server.pr_companion_github_writeback import (
            process_pr_companion_github_writeback,
        )

        await process_pr_companion_github_writeback(ctx, stored_event)
    except Exception:
        logger.warning(
            "pr_companion.github_writeback_task_failed",
            extra={"source": event.source, "event_type": event.event_type},
            exc_info=True,
        )

    try:
        from neura.workbench.github_evidence_comment import process_pr_opened_evidence_bind

        await process_pr_opened_evidence_bind(stored_event)
    except Exception:
        logger.warning(
            "evidence.pr_bind_task_failed",
            extra={"source": event.source, "event_type": event.event_type},
            exc_info=True,
        )


def _schedule_ingest_event(
    request: Request,
    background_tasks: BackgroundTasks,
    event: IngestEventDraft,
) -> None:
    ctx = getattr(request.app.state, "ctx", None)
    if ctx is None:
        return
    repository = _get_ingest_repository(ctx)
    if repository is None:
        return
    background_tasks.add_task(_safe_enqueue_ingest_event, repository, event, ctx)


@router.post("/github")
async def github_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_github_event: str = Header(default="unknown"),
    x_github_delivery: str | None = Header(default=None),
) -> dict:
    """Receive a GitHub webhook delivery.

    Returns 200 immediately. Downstream processing (via job queue) is
    handled asynchronously in a later phase. Fan-out to agent slots
    runs as a background task after the response is sent.
    """
    body = await request.body()
    payload: dict = await request.json()

    headers = {
        "x-github-event": x_github_event,
        "x-github-delivery": x_github_delivery or "",
    }

    event: NormalizedEvent = parse_github_event(headers, payload)
    ingest_event = build_github_ingest_event(
        headers,
        payload,
        normalized=event,
        tenant_id=_get_tenant_id(request),
    )
    _schedule_ingest_event(request, background_tasks, ingest_event)

    logger.info(
        "Received GitHub event: type=%s action=%s repo=%s/%s pr=%s sender=%s",
        event.event_type,
        event.action,
        event.repo_owner,
        event.repo_name,
        event.pr_number,
        event.sender,
    )

    # Fan-out to agent slots (fire-and-forget background task)
    from neura.config import get_settings

    settings = get_settings()
    background_tasks.add_task(
        fanout_webhook,
        path="/webhook/github",
        body=body,
        headers={k.lower(): v for k, v in request.headers.items()},
        source="github",
        event_type=x_github_event,
        agent_slot=settings.AGENT_SLOT,
        fanout_enabled=settings.WEBHOOK_FANOUT_ENABLED,
        github_secret=settings.GITHUB_WEBHOOK_SECRET,
    )

    if getattr(request.state, "hmac_verified", False):
        ctx = getattr(request.app.state, "ctx", None)
        if ctx is not None:
            if x_github_event == "installation":
                installations_repo = getattr(ctx, "github_app_installations_repo", None)
                if installations_repo is not None:
                    from neura.github.installation_webhook import process_installation_event

                    background_tasks.add_task(
                        process_installation_event, payload, installations_repo
                    )
            elif x_github_event == "installation_repositories":
                from neura.github.installation_webhook import (
                    process_installation_repositories_event,
                )

                background_tasks.add_task(process_installation_repositories_event, payload)

            # neura-review intake: record a queued review run for an
            # allowlisted repo's PR head and hand it to the dispatch seam
            # (noop in shadow, the review_jobs queue when live). Live mode also
            # routes review comments/threads into review_inbox. Signed only.
            review_repos = f"{settings.REVIEW_SHADOW_REPOS},{settings.REVIEW_LIVE_REPOS}"
            if x_github_event == "pull_request" and review_repos.strip(", "):
                _schedule_review_intake(
                    ctx,
                    background_tasks,
                    payload,
                    settings,
                    delivery_id=x_github_delivery,
                    tenant_id=_get_tenant_id(request),
                )
            if settings.REVIEW_DISPATCHER == "queue" and review_repos.strip(", "):
                _schedule_review_events(
                    ctx,
                    background_tasks,
                    x_github_event,
                    payload,
                    settings,
                    delivery_id=x_github_delivery,
                    tenant_id=_get_tenant_id(request),
                )

            # PR + Issues cache update. The processor resolves
            # `repository.full_name` to one or more linked projects,
            # upserts the PR/issue (fetching the PR via the GitHub client
            # when the payload only carries an issue stub), upserts
            # comments, then recounts. Plain Issues (Linear replacement)
            # share this path via ``issues`` / plain ``issue_comment``.
            if x_github_event in (
                "pull_request",
                "issue_comment",
                "pull_request_review",
                "pull_request_review_comment",
                "issues",
                "sub_issues",
            ):
                pr_repo = getattr(ctx, "github_pr_repo", None)
                comment_repo = getattr(ctx, "github_pr_comment_repo", None)
                int_repo = getattr(ctx, "project_integration_repo", None)
                issue_repo = getattr(ctx, "github_issue_repo", None)
                issue_comment_repo = getattr(ctx, "github_issue_comment_repo", None)
                if pr_repo and comment_repo and int_repo:
                    from neura.github.webhook_processor import GitHubWebhookProcessor

                    processor = GitHubWebhookProcessor(
                        pr_repo=pr_repo,
                        comment_repo=comment_repo,
                        project_integration_repo=int_repo,
                        client=_resolve_github_client_for_payload(payload),
                        issue_repo=issue_repo,
                        issue_comment_repo=issue_comment_repo,
                        commit_repo=getattr(ctx, "github_pr_commit_repo", None),
                    )
                    background_tasks.add_task(processor.process, x_github_event, payload)

                slack_client = getattr(ctx, "slack_client", None)
                if slack_client is not None:
                    if settings.OUTBOUND_DRY_RUN:
                        logger.info(
                            "outbound.dry_run",
                            extra={
                                "suppressed": "slack_merge_ready_notification",
                                "event_type": x_github_event,
                            },
                        )
                    else:
                        from neura.server.pr_merge_notifications import (
                            maybe_notify_greptile_merge_ready,
                        )

                        background_tasks.add_task(
                            maybe_notify_greptile_merge_ready,
                            event_type=x_github_event,
                            payload=payload,
                            slack_client=slack_client,
                        )

    # TODO: enqueue event for async processing via arq job queue
    return {"status": "accepted", "event_type": event.event_type, "action": event.action}


def _review_allowlist(settings: Any) -> frozenset[str]:
    """Repos with PR review enabled; empty when the optional review engine is absent."""
    if importlib.util.find_spec("neura_review") is None:
        return frozenset()
    from neura.reviews.intake import parse_allowlist

    return parse_allowlist(f"{settings.REVIEW_SHADOW_REPOS},{settings.REVIEW_LIVE_REPOS}")


def _review_jobs_repo(ctx: Any) -> Any | None:
    repo = getattr(ctx, "review_jobs_repo", None)
    if repo is not None:
        return repo
    db_pool = getattr(ctx, "db_pool", None)
    if db_pool is None:
        return None
    from neura.db.repositories.review_jobs_repo import ReviewJobsRepository

    return ReviewJobsRepository(db_pool)


def _schedule_review_intake(
    ctx: Any,
    background_tasks: BackgroundTasks,
    payload: dict,
    settings: Any,
    *,
    delivery_id: str | None,
    tenant_id: str,
) -> None:
    """Schedule :func:`neura.reviews.intake.process_review_intake` when storage exists."""
    review_repo = getattr(ctx, "review_repo", None)
    if review_repo is None:
        return
    from neura.reviews.dispatch import build_review_dispatcher
    from neura.reviews.intake import default_installation_resolver, process_review_intake

    allowlist = _review_allowlist(settings)
    if not allowlist:
        return
    live = settings.REVIEW_DISPATCHER == "queue"
    jobs_repo = _review_jobs_repo(ctx) if live else None
    if live and jobs_repo is None:
        return
    background_tasks.add_task(
        process_review_intake,
        review_repo,
        build_review_dispatcher(settings.REVIEW_DISPATCHER, jobs_repo=jobs_repo),
        "pull_request",
        payload,
        allowlist,
        delivery_id=delivery_id,
        tenant_id=tenant_id,
        jobs_repo=jobs_repo,
        installation_resolver=default_installation_resolver() if live else None,
    )


def _schedule_review_events(
    ctx: Any,
    background_tasks: BackgroundTasks,
    event_type: str,
    payload: dict,
    settings: Any,
    *,
    delivery_id: str | None,
    tenant_id: str,
) -> None:
    """Schedule :class:`neura.reviews.events_router.EventsRouter` (live mode only)."""
    from neura.reviews.events_router import ROUTED_EVENTS, EventsRouter

    if event_type not in ROUTED_EVENTS:
        return
    jobs_repo = _review_jobs_repo(ctx)
    allowlist = _review_allowlist(settings)
    if jobs_repo is None or not allowlist:
        return
    from neura.db.repositories.review_sessions_repo import ReviewSessionsRepository
    from neura.reviews.intake import default_installation_resolver, github_fetchers

    db_pool = getattr(ctx, "db_pool", None)
    fetch_pr, fetch_comment = github_fetchers(default_installation_resolver())
    router = EventsRouter(
        jobs_repo=jobs_repo,
        sessions_repo=ReviewSessionsRepository(db_pool) if db_pool is not None else None,
        review_repo=getattr(ctx, "review_repo", None),
        fetch_pr=fetch_pr,
        fetch_comment=fetch_comment,
    )
    background_tasks.add_task(
        router.route,
        event_type,
        payload,
        allowlist,
        delivery_id=delivery_id,
        tenant_id=tenant_id,
    )


def _resolve_github_client_for_payload(payload: dict) -> Any | None:
    """Return a :class:`GitHubClient` bound to the payload's installation, or None.

    The processor uses the client only to enrich ``issue_comment``
    events (where the payload doesn't carry the full PR). When the
    install ID isn't on the payload (rare but possible for older
    deliveries), we return None and the processor falls back to the
    minimal ``issue`` object.
    """
    installation = payload.get("installation") or {}
    install_id = installation.get("id") if isinstance(installation, dict) else None
    if not install_id:
        return None
    try:
        from neura.github.client import GitHubClient

        return GitHubClient.from_installation(int(install_id))
    except Exception:  # noqa: BLE001 — fail open
        logger.warning(
            "github.webhook_client_resolve_failed",
            install_id=install_id,
            exc_info=True,
        )
        return None
