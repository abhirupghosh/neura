"""Webhook router for the FastAPI application."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from neura.events.normalized import NormalizedEvent
from neura.ingest.models import IngestEventDraft, IngestEventRecord
from neura.server.adapters.github import build_github_ingest_event, parse_github_event
from neura.server.adapters.linear import build_linear_ingest_event, parse_linear_webhook
from neura.server.adapters.outlook_calendar import (
    build_outlook_calendar_ingest_event,
    parse_outlook_calendar_notification,
)
from neura.server.adapters.outlook_mailbox import (
    build_outlook_mailbox_ingest_event,
    parse_outlook_mailbox_notification,
)
from neura.server.adapters.teams import build_teams_ingest_event, parse_teams_notification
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
        from neura.server.pr_companion_linear_writeback import (
            process_pr_companion_linear_writeback,
        )

        await process_pr_companion_linear_writeback(ctx, stored_event)
    except Exception:
        logger.warning(
            "pr_companion.linear_writeback_task_failed",
            extra={"source": event.source, "event_type": event.event_type},
            exc_info=True,
        )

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


def _verify_microsoft_graph_client_state(notifications: list[Any]) -> None:
    """Reject normal Microsoft Graph notifications without the subscription clientState."""
    from neura.config import get_settings

    if not notifications:
        raise HTTPException(status_code=400, detail="Microsoft Graph notifications are required")

    expected = get_settings().MICROSOFT_GRAPH_WEBHOOK_CLIENT_STATE
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Microsoft Graph webhook client state is not configured",
        )

    for notification in notifications:
        if not isinstance(notification, dict):
            raise HTTPException(status_code=400, detail="Invalid Microsoft Graph notification")
        if notification.get("clientState") != expected:
            raise HTTPException(status_code=401, detail="Invalid Microsoft Graph clientState")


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
        linear_secret=settings.LINEAR_WEBHOOK_SECRET,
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


@router.post("/linear")
async def linear_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict:
    """Receive a Linear webhook delivery.

    Returns 200 immediately. Downstream processing (via job queue) is
    handled asynchronously in a later phase. Fan-out to agent slots
    runs as a background task after the response is sent.
    """
    body = await request.body()
    payload: dict = await request.json()

    event = parse_linear_webhook(payload)
    ingest_event = build_linear_ingest_event(
        payload,
        normalized=event,
        tenant_id=_get_tenant_id(request),
    )
    _schedule_ingest_event(request, background_tasks, ingest_event)

    logger.info(
        "Received Linear event: type=%s action=%s team=%s title=%s",
        event.event_type,
        event.action,
        event.payload.get("team_key", ""),
        event.payload.get("title", ""),
    )

    # Fan-out to agent slots (fire-and-forget background task)
    from neura.config import get_settings

    settings = get_settings()
    linear_event_type = payload.get("type", "unknown")
    background_tasks.add_task(
        fanout_webhook,
        path="/webhook/linear",
        body=body,
        headers={k.lower(): v for k, v in request.headers.items()},
        source="linear",
        event_type=linear_event_type,
        agent_slot=settings.AGENT_SLOT,
        fanout_enabled=settings.WEBHOOK_FANOUT_ENABLED,
        github_secret=settings.GITHUB_WEBHOOK_SECRET,
        linear_secret=settings.LINEAR_WEBHOOK_SECRET,
    )

    # Update local cache only when HMAC verification succeeded.
    # HMACMiddleware sets request.state.hmac_verified = True after a successful check.
    hmac_verified = getattr(request.state, "hmac_verified", False)
    if hmac_verified:
        ctx = getattr(request.app.state, "ctx", None)
        issue_repo = getattr(ctx, "linear_issue_repo", None) if ctx else None
        if issue_repo:
            from neura.linear.webhook_processor import LinearWebhookProcessor

            processor = LinearWebhookProcessor(issue_repo=issue_repo)
            background_tasks.add_task(processor.process, payload)

    # Route the issue event through the flow system so an assigned /
    # labelled Linear issue can dispatch a background coding session
    # (project 015 / NEURA-636, P1). Gated by CODING_HARNESS_ENABLED (default
    # OFF) and by a verified HMAC signature — mirrors the cache-update
    # gating above. The flow's own ``matches()`` re-checks the flag, the
    # source/event_type/action, and the assignee/label trigger, so this is
    # a no-op unless every condition lines up.
    if settings.CODING_HARNESS_ENABLED and hmac_verified:
        background_tasks.add_task(
            _dispatch_linear_flow,
            ctx=getattr(request.app.state, "ctx", None),
            event=event,
        )

    return {"status": "accepted", "event_type": event.event_type, "action": event.action}


async def _dispatch_linear_flow(ctx: Any | None, event: NormalizedEvent) -> None:
    """Route a parsed Linear ``NormalizedEvent`` through the flow system.

    Mirrors ``main._on_slack_event``: resolve a matching flow via the app
    context's ``event_router`` and, if one matches, execute it with a
    ``flow_context`` carrying the services the flow needs. The only flow that
    matches Linear issue events today is ``CodingSessionFlow``, which requires
    ``code_session_repo`` + ``queue_manager``.

    Defensive: silently no-ops when the context, router, or required repo is
    missing so a misconfigured deploy degrades to "did nothing" rather than a
    500 on the (already-returned) webhook response.
    """
    if ctx is None:
        logger.warning("linear.flow_dispatch_skipped reason=ctx_unavailable")
        return
    event_router = getattr(ctx, "event_router", None)
    if event_router is None:
        logger.warning("linear.flow_dispatch_skipped reason=router_unavailable")
        return

    flow = event_router.route(event)
    if flow is None:
        logger.info(
            "linear.no_matching_flow event_type=%s action=%s",
            event.event_type,
            event.action,
        )
        return

    code_session_repo = getattr(ctx, "code_session_repo", None)
    queue_manager = getattr(ctx, "queue_manager", None)
    if code_session_repo is None or queue_manager is None:
        logger.warning(
            "linear.flow_dispatch_skipped reason=dependencies_unavailable flow=%s",
            flow.name,
        )
        return

    flow_context: dict[str, Any] = {
        "code_session_repo": code_session_repo,
        "queue_manager": queue_manager,
        # Optional: lets CodingSessionFlow resolve which linked repo to target
        # for the issue's project (multi-binding, ADR 0026).
        "project_repo": getattr(ctx, "project_repo", None),
        "project_integration_repo": getattr(ctx, "project_integration_repo", None),
    }

    try:
        result = await flow.execute(event, flow_context)
    except Exception:
        logger.warning("linear.flow_execute_failed flow=%s", flow.name, exc_info=True)
        return

    logger.info(
        "linear.flow_executed flow=%s success=%s duration=%s",
        flow.name,
        result.success,
        result.duration_seconds,
    )


# Notion webhook event types that trigger a page re-ingest. Matches the
# subscription's selected events (Notion UI); extending coverage later
# (page.created, comments, ...) is a checkbox there plus an entry here.
NOTION_INGEST_EVENT_TYPES = frozenset({"page.content_updated", "page.properties_updated"})


@router.post("/notion")
async def notion_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict:
    """Receive a Notion webhook delivery via the Hookdeck gateway.

    Notion signs deliveries with ``X-Notion-Signature``; that signature is
    verified at the Hookdeck edge (source auth), so in-app trust is the
    ``x-hookdeck-signature`` gateway check in ``HMACMiddleware``. Payloads
    are thin (event type + entity id) — the page itself is fetched via the
    ``NOTION_TOKEN`` integration before ingestion, which also bounds blast
    radius: events for pages the integration cannot see fail the fetch.

    The one-time subscription handshake POSTs a ``verification_token``; it
    is acknowledged here and captured from Hookdeck's request log
    (``scripts/hookdeck_gateway.py fish-token --provider notion``).
    """
    from neura.config import get_settings

    settings = get_settings()

    # With the gateway configured, only Hookdeck-signed deliveries may act.
    # Empty HOOKDECK_SIGNATURE_SECRET (dev) leaves the route open, matching
    # the provider-secret-absent posture of the other webhook routes.
    if settings.HOOKDECK_SIGNATURE_SECRET and not getattr(request.state, "hmac_verified", False):
        raise HTTPException(status_code=401, detail="Gateway signature required")

    payload: dict = await request.json()

    if "verification_token" in payload:
        # Never log the token value — it doubles as the subscription's
        # permanent signing secret.
        logger.info("notion.webhook_verification_handshake_received")
        return {"status": "verification_pending"}

    event_type = str(payload.get("type") or "")
    entity_raw = payload.get("entity")
    entity = entity_raw if isinstance(entity_raw, dict) else {}
    entity_id = str(entity.get("id") or "")
    workspace_id = str(payload.get("workspace_id") or "")

    if event_type not in NOTION_INGEST_EVENT_TYPES or not entity_id:
        logger.info("notion.webhook_ignored event_type=%s", event_type or "unknown")
        return {"status": "ignored", "event_type": event_type or "unknown"}

    if not settings.NOTION_TOKEN:
        logger.warning("notion.webhook_skipped reason=notion_token_missing")
        return {"status": "skipped", "event_type": event_type}

    ctx = getattr(request.app.state, "ctx", None)
    repository = _get_ingest_repository(ctx) if ctx is not None else None
    if repository is None:
        logger.warning("notion.webhook_skipped reason=ingest_repository_unavailable")
        return {"status": "skipped", "event_type": event_type}

    background_tasks.add_task(
        _ingest_notion_page,
        notion_token=settings.NOTION_TOKEN,
        repository=repository,
        page_id=entity_id,
        workspace_id=workspace_id,
        tenant_id=_get_tenant_id(request),
        provenance={
            "trigger": "notion_webhook",
            "webhook_event_id": str(payload.get("id") or ""),
            "webhook_event_type": event_type,
            "attempt_number": payload.get("attempt_number"),
        },
    )
    logger.info(
        "Received Notion event: type=%s page=%s workspace=%s",
        event_type,
        entity_id,
        workspace_id,
    )
    return {"status": "accepted", "event_type": event_type}


async def _ingest_notion_page(
    *,
    notion_token: str,
    repository: Any,
    page_id: str,
    workspace_id: str,
    tenant_id: str,
    provenance: dict[str, Any],
) -> None:
    """Fetch one Notion page and enqueue it for org-brain ingestion.

    Reuses the manual-refresh machinery (``ScopedNotionPageClient`` +
    ``NotionIngestionRunner``) so a webhook-triggered ingest is identical to
    a picker-driven refresh of the same page.
    """
    from neura.notion.ingestion import NotionIngestionRunner, ScopedNotionPageClient

    client = ScopedNotionPageClient(
        notion_token=notion_token,
        workspace_id=workspace_id,
        page_ids=[page_id],
    )
    try:
        runner = NotionIngestionRunner(client, repository)
        summary = await runner.run_once(tenant_id=tenant_id, provenance_extra=provenance)
        logger.info(
            "notion.webhook_page_ingested page=%s enqueued=%s",
            page_id,
            getattr(summary, "pages_enqueued", 0),
        )
    except Exception:
        logger.warning("notion.webhook_ingest_failed page=%s", page_id, exc_info=True)
    finally:
        await client.aclose()


@router.post("/teams", response_model=None)
async def teams_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    validation_token: str | None = Query(default=None, alias="validationToken"),
) -> dict[str, Any] | PlainTextResponse:
    """Receive Microsoft Graph Teams change notifications.

    Microsoft Graph validates webhook subscriptions by POSTing a
    ``validationToken`` query parameter and requiring the raw token in a 200
    text/plain response. Normal notifications are normalized and queued for
    the org-brain ingest worker.
    """
    if validation_token is not None:
        return PlainTextResponse(validation_token)

    payload: dict = await request.json()
    raw_notifications = payload.get("value", [])
    notifications = raw_notifications if isinstance(raw_notifications, list) else []
    _verify_microsoft_graph_client_state(notifications)

    tenant_id = _get_tenant_id(request)
    queued = 0
    event_types: list[str] = []
    for notification in notifications:
        if not isinstance(notification, dict):
            continue
        event = parse_teams_notification(notification)
        ingest_event = build_teams_ingest_event(
            notification,
            normalized=event,
            tenant_id=tenant_id,
        )
        _schedule_ingest_event(request, background_tasks, ingest_event)
        event_types.append(event.event_type)
        queued += 1

    logger.info("Received Teams notifications: count=%s event_types=%s", queued, event_types)
    return {"status": "accepted", "source": "teams", "queued": queued}


@router.post("/outlook/calendar", response_model=None)
async def outlook_calendar_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    validation_token: str | None = Query(default=None, alias="validationToken"),
) -> dict[str, Any] | PlainTextResponse:
    """Receive Microsoft Graph Outlook Calendar change notifications."""
    if validation_token is not None:
        return PlainTextResponse(validation_token)

    payload: dict = await request.json()
    raw_notifications = payload.get("value", [])
    notifications = raw_notifications if isinstance(raw_notifications, list) else []
    _verify_microsoft_graph_client_state(notifications)

    tenant_id = _get_tenant_id(request)
    queued = 0
    event_types: list[str] = []
    for notification in notifications:
        if not isinstance(notification, dict):
            continue
        event = parse_outlook_calendar_notification(notification)
        ingest_event = build_outlook_calendar_ingest_event(
            notification,
            normalized=event,
            tenant_id=tenant_id,
        )
        _schedule_ingest_event(request, background_tasks, ingest_event)
        event_types.append(event.event_type)
        queued += 1

    logger.info(
        "Received Outlook Calendar notifications: count=%s event_types=%s",
        queued,
        event_types,
    )
    return {"status": "accepted", "source": "outlook_calendar", "queued": queued}


@router.post("/outlook/mailbox", response_model=None)
async def outlook_mailbox_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    validation_token: str | None = Query(default=None, alias="validationToken"),
) -> dict[str, Any] | PlainTextResponse:
    """Receive Microsoft Graph Outlook mailbox change notifications."""
    if validation_token is not None:
        return PlainTextResponse(validation_token)

    payload: dict = await request.json()
    raw_notifications = payload.get("value", [])
    notifications = raw_notifications if isinstance(raw_notifications, list) else []
    _verify_microsoft_graph_client_state(notifications)

    tenant_id = _get_tenant_id(request)
    queued = 0
    event_types: list[str] = []
    for notification in notifications:
        if not isinstance(notification, dict):
            continue
        event = parse_outlook_mailbox_notification(notification)
        ingest_event = build_outlook_mailbox_ingest_event(
            notification,
            normalized=event,
            tenant_id=tenant_id,
        )
        _schedule_ingest_event(request, background_tasks, ingest_event)
        event_types.append(event.event_type)
        queued += 1

    logger.info(
        "Received Outlook Mailbox notifications: count=%s event_types=%s",
        queued,
        event_types,
    )
    return {"status": "accepted", "source": "outlook_mailbox", "queued": queued}
