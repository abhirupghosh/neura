"""Application entry point."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import dotenv
import structlog
from fastapi import Depends, FastAPI

from neura.agent_orchestrator.pool import close_pool as close_agent_orchestrator_pool
from neura.agent_workbench.pool import close_pool as close_agent_workbench_pool
from neura.db.telemetry_pool import (
    TelemetryNotConfiguredError,
    close_telemetry_pool,
    get_telemetry_pool,
)
from neura.db.telemetry_pool import (
    is_configured as telemetry_is_configured,
)
from neura.deployment_plane.api import deployment_plane_router
from neura.deployment_plane.settings import DeploymentPlaneSettings
from neura.documents.mcp import register_docs_mcp
from neura.reviews_mcp import register_reviews_mcp
from neura.sales_mcp import register_sales_mcp
from neura.security_headers import SecurityHeadersMiddleware
from neura.server.api import api_router
from neura.server.api_agent_mesh import agent_mesh_router
from neura.server.api_agent_mesh_messages import agent_mesh_messages_router
from neura.server.api_agent_orchestrator import agent_orchestrator_router
from neura.server.api_artifacts import artifact_router
from neura.server.api_auth import (
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.server.api_automations import automations_tick_router
from neura.server.api_chats import chat_router
from neura.server.api_codex_credentials import codex_credentials_router
from neura.server.api_database_views import database_view_router
from neura.server.api_documents import document_router
from neura.server.api_employee_sessions import employee_sessions_router
from neura.server.api_evidence import evidence_router
from neura.server.api_files import file_router
from neura.server.api_github import github_project_router, github_router
from neura.server.api_github_app import github_app_public_router, github_app_router
from neura.server.api_github_user import github_user_public_router, github_user_router
from neura.server.api_identities import identities_public_router, identities_router
from neura.server.api_leads import leads_router
from neura.server.api_me import register_api_me
from neura.server.api_notion import notion_router
from neura.server.api_productivity import productivity_router
from neura.server.api_productivity_insights import insights_router
from neura.server.api_projects import project_router
from neura.server.api_projects_members import project_members_router
from neura.server.api_prompt_coach import prompt_coach_router
from neura.server.api_repos import repos_router
from neura.server.api_review_mcp_feedback import review_mcp_feedback_router
from neura.server.api_reviews import reviews_router
from neura.server.api_reviews_launcher import launcher_router as review_launcher_router
from neura.server.api_reviews_panel import reviews_panel_router
from neura.server.api_sales import build_sales_router
from neura.server.api_slack import slack_router
from neura.server.api_telemetry import telemetry_read_router, telemetry_router
from neura.server.api_telemetry_export import telemetry_export_router
from neura.server.api_todos import register_todos_api
from neura.server.api_website_inquiries import (
    website_inquiries_router,
    website_inquiry_router,
)
from neura.server.app import router as webhook_router
from neura.server.auth_routes import auth_router
from neura.server.middleware import (
    GzipRequestMiddleware,
    HMACMiddleware,
    IPAllowlistMiddleware,
    RateLimitMiddleware,
    RequestBodyLimitMiddleware,
    TenantContextMiddleware,
)
from neura.todo.todo_mcp import register_todo_mcp
from neura.workbench.workbench_mcp import register_agent_workbench_mcp

# Load .env into os.environ so that MCP config resolvers (which use
# os.environ.get) can access API keys like GREPTILE_API_KEY, etc.
# Must happen after stdlib/third-party imports but before app creation.
dotenv.load_dotenv()

logger = structlog.get_logger(__name__)

_BASE_SLACK_FLOW_CONTEXT_ATTRS: tuple[tuple[str, str], ...] = (
    ("slack_client", "slack_client"),
    ("conversation_repo", "conversation_repo"),
    ("project_integration_repo", "project_integration_repo"),
    ("artifact_repo", "artifact_repo"),
    ("mcp_manager", "mcp_manager"),
    ("llm_usage_repo", "llm_usage_repo"),
    ("graph_grounding_service", "graph_grounding_service"),
    ("user_repo", "user_repo"),
    ("ingest_event_repo", "ingest_event_repo"),
    ("automation_repo", "automation_repo"),
    ("automation_run_repo", "automation_run_repo"),
    ("queue_manager", "queue_manager"),
    ("todo_repo", "todo_repo"),
    ("user_identity_link_repo", "user_identity_link_repo"),
)


def _slack_flow_context(ctx: Any) -> dict[str, Any]:
    """Return the live app dependencies available to Slack-routed flows."""

    return {key: getattr(ctx, attr, None) for key, attr in _BASE_SLACK_FLOW_CONTEXT_ATTRS}


async def _execute_slack_event(
    ctx: Any,
    event: object,
    *,
    slack_context: dict[str, Any] | None = None,
) -> None:
    """Route one normalized Slack event through the live flow system."""
    from neura.flows.base import NormalizedEvent

    if not isinstance(event, NormalizedEvent):
        logger.warning("slack.unexpected_event_type", type=type(event).__name__)
        return

    flow = ctx.event_router.route(event)
    if flow is None:
        if _is_slack_slash_command_event(event):
            await _respond_to_slack_command(
                slack_context,
                "Neura Slack control is not enabled in this environment.",
            )
            logger.info("slack.slash_command_unmatched", event_type=event.event_type)
            return
        _schedule_slack_ingest_event(ctx, event)
        logger.info("slack.no_matching_flow", event_type=event.event_type)
        return

    _schedule_slack_ingest_event(ctx, event)
    flow_context = _slack_flow_context(ctx)
    result = await flow.execute(event, flow_context)
    logger.info(
        "slack.flow_executed",
        flow=flow.name,
        success=result.success,
        duration=result.duration_seconds,
    )


def _is_slack_slash_command_event(event: object) -> bool:
    from neura.flows.base import NormalizedEvent

    return (
        isinstance(event, NormalizedEvent)
        and event.source == "slack"
        and bool(event.payload.get("is_slash_command"))
    )


async def _respond_to_slack_command(
    slack_context: dict[str, Any] | None,
    text: str,
) -> None:
    respond = (slack_context or {}).get("respond")
    if not callable(respond):
        return
    result = respond(text=text, response_type="ephemeral")
    if inspect.isawaitable(result):
        await result


def create_app() -> FastAPI:
    """Build the FastAPI application with security middleware.

    Middleware executes in reverse registration order (last added = first to run):
    1. SecurityHeadersMiddleware — HSTS/nosniff/Referrer-Policy/frame protection
       on every response, including rejections from the layers below
    2. TenantContextMiddleware — resolve the request's tenant for RLS
    3. IPAllowlistMiddleware — block non-GitHub IPs from webhook routes
    4. RateLimitMiddleware — prevent abuse (60 req/min per IP)
    5. GzipRequestMiddleware — inflate gzip request bodies
    6. HMACMiddleware — verify webhook payload signatures

    /docs, /redoc and /openapi.json are served only when
    NEURA_API_DOCS_ENABLED is set (off by default, so deployed envs don't
    publish the schema).

    When SLACK_BOT_TOKEN and SLACK_SIGNING_SECRET are set, the Slack Bolt app
    is created and mounted at /slack/events.
    """
    from neura.bootstrap import create_app_context
    from neura.config import get_settings
    from neura.logging_config import setup_logging

    settings = get_settings()
    setup_logging(settings.LOG_LEVEL)

    # Lifespan is constructed AFTER the rest of create_app() finishes
    # registering routers and on_event handlers, then attached to the
    # FastAPI app via app.router.lifespan_context below. This lets us
    # invoke every startup/shutdown handler that was registered with the
    # legacy on_event decorator — FastAPI silently ignores those when a
    # lifespan is passed to the constructor (NEURA-539). We work around it
    # by walking the app's startup/shutdown handler lists ourselves, in
    # the same task that enters the MCP session managers.

    docs_enabled = settings.NEURA_API_DOCS_ENABLED
    application = FastAPI(
        title="Neura",
        version="0.1.0",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    application.state.mcp_session_starters = []

    # Middleware stack (last registered = outermost = runs first)
    application.add_middleware(
        HMACMiddleware,
        secret=settings.GITHUB_WEBHOOK_SECRET,
        hookdeck_secret=settings.HOOKDECK_SIGNATURE_SECRET,
    )
    application.add_middleware(GzipRequestMiddleware)
    # Registered AFTER the gzip middleware, so it runs OUTSIDE it and sees the
    # compressed wire bytes before anything inflates them. Ordering is
    # load-bearing: flip these two lines and the byte cap only ever sees the
    # already-inflated body, which is exactly what a zip bomb wants.
    application.add_middleware(
        RequestBodyLimitMiddleware,
        max_bytes=settings.TELEMETRY_MAX_REQUEST_BYTES,
    )
    application.add_middleware(RateLimitMiddleware, max_requests=60, window_seconds=60)
    application.add_middleware(
        IPAllowlistMiddleware,
        allowed_ips=settings.ALLOWED_IPS,
        hookdeck_secret=settings.HOOKDECK_SIGNATURE_SECRET,
    )
    application.add_middleware(TenantContextMiddleware)
    # Outermost: decorates every response, including 401/403/429 rejections
    # the middleware above returns without reaching a route. Pure ASGI, so
    # SSE / Streamable-HTTP MCP bodies are never buffered.
    application.add_middleware(SecurityHeadersMiddleware)

    application.include_router(webhook_router)
    application.include_router(api_router)
    application.include_router(artifact_router)
    application.include_router(file_router)
    application.include_router(document_router)
    application.include_router(chat_router)
    application.include_router(codex_credentials_router)
    application.include_router(employee_sessions_router)
    application.include_router(database_view_router)
    application.include_router(auth_router)
    application.include_router(slack_router)
    application.include_router(github_app_router)
    application.include_router(github_app_public_router)
    application.include_router(github_user_router)
    application.include_router(github_user_public_router)
    # Automations tick only (project 014). Management ``/api/automations``
    # is product-unmounted (deployment-plane PR3); package + worker stay
    # flag-off for intelligence / todo_daily_brief hard deps. Re-mount
    # automations_router from api_automations if the product UI returns.
    application.include_router(automations_tick_router)
    # Website inquiry ingest (project 030, ADR-0028). HMAC-auth sink for
    # the marketing site's demo / contact forms, mounted on /webhook/*
    # so it inherits the IP-agnostic, rate-limited webhook plane.
    # HMACMiddleware only resolves a secret for /webhook/github, so this
    # path passes through to the router untouched — asserted in
    # tests/test_website_inquiries_ingest.py against the assembled app.
    application.include_router(website_inquiry_router)
    # Bearer-auth read surface behind the same feature (project 030) —
    # backs the dashboard's inquiries table via the Next /api/proxy shim.
    application.include_router(website_inquiries_router)
    # Shared outreach leads. Any active company account; no owner-row filter.
    application.include_router(leads_router)
    # Generic evidence player (browser-video uploads PR 1). Bearer-auth
    # JSON + media stream so the dashboard never redirects to private R2.
    application.include_router(evidence_router)
    # Laptop-telemetry ingestion (NEURA-644). Bearer-auth surface that
    # backs the code-telemetry daemon's POST batches and the
    # /transcripts UI's read paths. NEURA-654 splits the surface into two
    # routers so the dashboard's read-heavy SWR burst (3-7 hooks per
    # preset × 20-30 req/5s on preset switches) doesn't trip the strict
    # write limiter: ``telemetry_router`` keeps the 100/60s window for
    # POST writes, ``telemetry_read_router`` runs on a relaxed 500/60s
    # window for the GET endpoints.
    application.include_router(telemetry_router)
    application.include_router(prompt_coach_router)
    application.include_router(telemetry_read_router)
    application.include_router(agent_mesh_router)
    application.include_router(agent_mesh_messages_router)
    # Session-digest export for the knowledge-base collector (telemetry 027).
    # Its own service bearer (TELEMETRY_EXPORT_TOKEN_HASH), deliberately not
    # api_auth_dependency: neither the shared token nor a person's API token
    # may read it. 503 until the hash is set.
    application.include_router(telemetry_export_router)
    # Productivity dashboard (project 032): bearer-auth reads over the
    # derived productivity facts, relaxed read limiter like the telemetry reads.
    application.include_router(productivity_router)
    application.include_router(insights_router)
    # User identity links (project 014, Phase 4a — NEURA-615). Bearer-auth
    # surface that backs the Notion identity-link UI; the fan-out
    # resolver landing in Phase 4b consumes the rows this writes.
    application.include_router(identities_public_router)
    application.include_router(identities_router)
    application.include_router(github_project_router)
    application.include_router(github_router)
    application.include_router(repos_router)
    # neura-review shadow seam (DESIGN 4.3): review.json ingest and the
    # per-PR read. Admin-gated until the review-bot auth kind exists; nothing
    # here posts to GitHub.
    application.include_router(reviews_router)
    application.include_router(review_launcher_router)
    # Read-only PR Companion review panel (live contract 3.7).
    application.include_router(reviews_panel_router)
    application.include_router(review_mcp_feedback_router)
    application.include_router(project_router)
    application.include_router(deployment_plane_router)
    application.state.deployment_plane_settings = DeploymentPlaneSettings()
    application.include_router(notion_router)
    application.include_router(project_members_router)
    application.include_router(agent_orchestrator_router)
    # Gate the sales surface behind the API auth token (injected by the Next
    # proxy) + rate limiting. Both limiter deps transitively require
    # api_auth_dependency, so auth is enforced on every route. Reads (roster +
    # run-event polling, which the enrich popup hits once per run per second) use
    # the relaxed read limiter — the strict one trips on a normal multi-run
    # enrichment; the (paid, Temporal-triggering) writes keep the strict limiter.
    # build_sales_router stays dependency-free by default so unit tests mount it
    # directly without auth.
    application.include_router(
        build_sales_router(
            read_dependencies=[Depends(read_rate_limit_dependency)],
            write_dependencies=[Depends(rate_limit_dependency)],
        )
    )
    register_api_me(application)
    register_todos_api(application)

    # Bootstrap all services
    ctx = create_app_context(settings)
    application.state.ctx = ctx

    # NEURA-617: MCP server registration MUST happen AFTER
    # ``application.state.ctx = ctx`` because the orchestrator-MCP
    # registration helper resolves fan-out dependencies
    # (``slack_client``, ``user_identity_link_repo``) off the ctx.
    # The fan-out path now reads ``app.state.ctx`` lazily on every
    # call (see :func:`neura.agent_orchestrator.fanout._get_fanout_deps`),
    # but doing the registration AFTER the ctx is attached is the
    # belt-and-suspenders defense: it makes the dependency direction
    # explicit and prevents the "ctx is None at snapshot time → silent
    # null deps for the life of the process" footgun from coming back
    # if anyone ever switches the resolution back to eager.

    # Consolidated agent-workbench MCP. Legacy servers
    # (/mcp/pr-evidence, /mcp/agent-memory, /mcp/agent-orchestrator)
    # are deleted; Slack/GitHub fan-out lives in
    # neura.agent_orchestrator.fanout. See
    # docs/decisions/0021-agent-workbench-mcp-consolidation.md.
    register_agent_workbench_mcp(application)

    # To-do MCP server — owner-scoped commitment write surface (project
    # 016). Mounted at /mcp/todo with the same shared bearer-auth gate.
    # Unlike the workbench/orchestrator servers it opens no pool of its
    # own: the to-do tables live in the main app database, so each tool
    # reuses ``app.state.ctx.db_pool`` at call time. These tools double as
    # the brief reply-to-act grants (spec §Brief = Automation).
    register_todo_mcp(application)

    # Hosted-documents MCP server — upload/list/flip/delete markdown & HTML
    # docs tied to a repo/project, with shareable links. Mounted at /mcp/docs
    # with the shared bearer-auth gate; reuses app.state.ctx (main DB +
    # s3_storage + project RBAC) at call time, no pool of its own. The
    # agent-native twin of the dashboard Docs tab + the public share service.
    register_docs_mcp(application)

    # Sales leads MCP. Personal tokens only — the shared service token is
    # rejected. Tools call the /api/leads routes, so they cannot do more
    # than the dashboard. Mounted at /mcp/neura.
    register_sales_mcp(application)

    # Review MCP for coding agents (neura-review LIVE-CONTRACT A6.3). Personal tokens
    # only; reads reviews and acts on findings inside Neura, never on GitHub. Mounted at
    # /mcp/reviews; reuses app.state.ctx (main DB) at call time.
    register_reviews_mcp(application)

    # Slack event callback — defined here so it captures the ``ctx`` closure.
    # The actual Bolt app is created lazily in ``_init_slack_bolt`` after the
    # DB pool is connected and workspace tokens have been loaded.
    async def _on_slack_event(event: object, context: dict) -> None:
        """Route Slack events through the flow system."""
        await _execute_slack_event(ctx, event, slack_context=context)

    async def _on_slack_reaction(event: dict, context: dict) -> None:
        """Record Slack thumbs reactions against persisted chat responses."""
        if context.get("action") != "reaction_added":
            return
        if ctx.conversation_repo is None:
            logger.info("slack.feedback_skipped", reason="conversation_repo_unavailable")
            return
        try:
            from neura.slack.feedback import record_slack_reaction_feedback

            await record_slack_reaction_feedback(
                event=event,
                conversation_repo=ctx.conversation_repo,
            )
        except Exception:
            logger.warning("slack.feedback_record_failed", exc_info=True)

    @application.on_event("startup")
    async def _connect_db_pool() -> None:
        # Railway PR-preview envs DO get a per-PR Postgres (via ``${{ Postgres.* }}``
        # reference vars), but it provisions in parallel with neura-api — so at
        # boot ``postgres.railway.internal`` often isn't resolvable yet and
        # ``asyncpg.create_pool`` raises ``socket.gaierror``. ``connect()`` now
        # retries with backoff (``DB_CONNECT_MAX_ATTEMPTS``) to ride out that
        # race. ``NEURA_SKIP_DB_LIFESPAN=1`` remains the hard fallback (skip the
        # connect entirely); DB-touching routes then degrade via their own
        # ``db_pool is None`` guards.
        if settings.NEURA_SKIP_DB_LIFESPAN:
            logger.warning(
                "lifespan.db_skipped",
                reason="NEURA_SKIP_DB_LIFESPAN=1 (preview env)",
            )
            return
        if ctx.db_pool:
            await ctx.db_pool.connect()

    @application.on_event("startup")
    async def _connect_telemetry_pool() -> None:
        # Telemetry lives in its own Timescale instance
        # (``neura-telemetry-db.railway.internal:5432``); see ADR 0023.
        # ``NEURA_SKIP_DB_LIFESPAN=1`` short-circuits this exactly like the
        # main DB pool — preview envs without provisioned telemetry DBs
        # stay bootable. Missing ``TELEMETRY_DATABASE_URL`` degrades to a
        # warning rather than a startup failure so a partial deploy (e.g.
        # the env hasn't been promoted to ``prod`` yet) doesn't take the
        # whole API down — the ``/api/telemetry/*`` routes 503 instead.
        if settings.NEURA_SKIP_DB_LIFESPAN:
            return
        if not telemetry_is_configured():
            logger.info(
                "lifespan.telemetry_db_skipped",
                reason="TELEMETRY_DATABASE_URL not set",
            )
            return
        try:
            await get_telemetry_pool()
        except TelemetryNotConfiguredError:
            # Belt-and-suspenders: the ``is_configured`` check above
            # already filtered this, but the pool helper raises on its
            # own contract too. Keep degrading gracefully.
            logger.warning("lifespan.telemetry_db_unconfigured")
        except Exception as exc:  # noqa: BLE001 - telemetry is optional at app boot
            logger.warning(
                "lifespan.telemetry_db_connect_failed",
                error_type=type(exc).__name__,
                error=str(exc),
            )

    @application.on_event("startup")
    async def _start_chat_mcp_servers() -> None:
        if ctx.mcp_manager and ctx.mcp_configs:
            await ctx.mcp_manager.start_all(ctx.mcp_configs)

    @application.on_event("startup")
    async def _init_slack_bolt() -> None:
        """Create and mount the Slack Bolt app using org-wide env tokens."""
        from neura.server.slack import create_slack_bolt_app, mount_slack, start_socket_mode

        bot_token = settings.SLACK_BOT_TOKEN
        signing_secret = settings.SLACK_SIGNING_SECRET
        app_token = settings.SLACK_APP_TOKEN

        if not bot_token or not signing_secret:
            logger.info(
                "slack.disabled",
                reason="SLACK_BOT_TOKEN or SLACK_SIGNING_SECRET not set",
            )
            return

        bolt = create_slack_bolt_app(
            bot_token=bot_token,
            signing_secret=signing_secret,
            event_callback=_on_slack_event,
            reaction_callback=_on_slack_reaction,
            command_callback=_on_slack_event,
        )

        mount_slack(application, bolt)

        # NEU-5: mount the Slack interactivity webhook
        # (``/webhooks/slack/interactivity``) using the same signing
        # secret. Required to receive ``ask_user_question`` button +
        # modal callbacks from Slack.
        from neura.server.slack_interactivity import register_slack_interactivity

        register_slack_interactivity(application, signing_secret)

        # Project 016: mount the to-do confirm-loop interactivity webhook
        # (``/slack/interactivity``) under the same signing secret. Receives
        # the Add / Edit due / Dismiss Block Kit callbacks from capture DMs.
        from neura.server.todo_confirm import register_todo_confirm

        register_todo_confirm(application, signing_secret)

        if app_token:
            await start_socket_mode(bolt, app_token)
            logger.info("slack.enabled", mode="socket+http")
        else:
            logger.info("slack.enabled", mode="http")

    @application.on_event("startup")
    async def _start_orchestrator_background_tasks() -> None:
        """NEU-5: start the stale-claim reaper and unanswered-question
        reminder cron. Both gated by per-deployment env flags so a
        multi-instance deploy does not run N reapers / N reminder
        senders in parallel.
        """
        import os

        from neura.agent_orchestrator.pool import get_pool as get_orchestrator_pool
        from neura.agent_orchestrator.reaper import (
            DEFAULT_REAPER_INTERVAL_SECONDS,
            run_reaper,
        )
        from neura.agent_orchestrator.reminder_cron import (
            DEFAULT_REMINDER_INTERVAL_SECONDS,
            run_reminder_cron,
        )

        application.state.orchestrator_tasks = []

        if os.environ.get("ORCHESTRATOR_REAPER_ENABLED", "").lower() in ("1", "true", "yes", "on"):
            try:
                pool = await get_orchestrator_pool()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "orchestrator.reaper_start_skipped",
                    error=f"{type(exc).__name__}: {exc}",
                )
            else:
                task = asyncio.create_task(
                    run_reaper(pool, interval_seconds=DEFAULT_REAPER_INTERVAL_SECONDS)
                )
                application.state.orchestrator_tasks.append(task)
                logger.info("orchestrator.reaper_started")

        if os.environ.get("ORCHESTRATOR_REMINDER_ENABLED", "").lower() in (
            "1",
            "true",
            "yes",
            "on",
        ):
            try:
                pool = await get_orchestrator_pool()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "orchestrator.reminder_start_skipped",
                    error=f"{type(exc).__name__}: {exc}",
                )
            else:
                task = asyncio.create_task(
                    run_reminder_cron(
                        pool,
                        slack_client=getattr(ctx, "slack_client", None),
                        interval_seconds=DEFAULT_REMINDER_INTERVAL_SECONDS,
                    )
                )
                application.state.orchestrator_tasks.append(task)
                logger.info("orchestrator.reminder_cron_started")

        if settings.AGENT_MESH_ENABLED:
            from neura.db.repositories.agent_mesh_message_repo import (
                AgentMeshMessageRepository,
            )
            from neura.db.repositories.user_repo import UserRepository
            from neura.mesh.escalation import run_escalation_cron

            pool = getattr(ctx, "db_pool", None)
            mesh_slack = getattr(ctx, "slack_client", None)
            if (
                settings.NEURA_SKIP_DB_LIFESPAN
                or pool is None
                or getattr(pool, "pool", None) is None
                or mesh_slack is None
            ):
                logger.warning(
                    "agent_mesh.escalation_start_skipped",
                    reason=(
                        "db_skipped"
                        if settings.NEURA_SKIP_DB_LIFESPAN
                        else "no_db_pool"
                        if pool is None or getattr(pool, "pool", None) is None
                        else "no_slack_client"
                    ),
                )
            else:
                users = getattr(ctx, "user_repo", None) or UserRepository(pool)
                task = asyncio.create_task(
                    run_escalation_cron(
                        AgentMeshMessageRepository(pool),
                        users,
                        mesh_slack,
                    )
                )
                application.state.orchestrator_tasks.append(task)
                logger.info("agent_mesh.escalation_cron_started")

    @application.on_event("shutdown")
    async def _stop_slack_socket_mode() -> None:
        from neura.server.slack import stop_socket_mode

        await stop_socket_mode()

    @application.on_event("shutdown")
    async def _stop_orchestrator_background_tasks() -> None:
        """Cancel the NEU-5 reaper and reminder cron."""
        import contextlib

        tasks = getattr(application.state, "orchestrator_tasks", [])
        for task in tasks:
            if not task.done():
                task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    @application.on_event("shutdown")
    async def _disconnect_db_pool() -> None:
        # NEURA-562: mirror ``_connect_db_pool``'s skip so we don't call
        # ``disconnect`` on an un-connected pool in preview envs. The pool
        # itself short-circuits when ``_pool is None``, but skipping is
        # clearer in the logs and avoids any future side-effects.
        if settings.NEURA_SKIP_DB_LIFESPAN:
            return
        if ctx.db_pool:
            await ctx.db_pool.disconnect()

    @application.on_event("shutdown")
    async def _stop_chat_mcp_servers() -> None:
        if ctx.mcp_manager:
            await ctx.mcp_manager.stop_all()

    @application.on_event("shutdown")
    async def _close_telemetry_pool_handler() -> None:
        await close_telemetry_pool()

    @application.on_event("shutdown")
    async def _close_agent_workbench_pool_handler() -> None:
        await close_agent_workbench_pool()

    @application.on_event("shutdown")
    async def _close_agent_orchestrator_pool_handler() -> None:
        await close_agent_orchestrator_pool()

    @application.on_event("shutdown")
    async def _shutdown_github_client() -> None:
        if ctx.github_client:
            await ctx.github_client.close()

    @application.get("/health")
    async def health() -> dict:
        # Liveness stays 200/"ok" whatever a component reports: native-session
        # readiness is informational, never a reason to restart the API.
        body: dict = {"status": "ok"}
        readiness = getattr(ctx, "native_session_readiness", None)
        if readiness is not None:
            body["components"] = {"native_sessions": readiness.health()}
        return body

    # NEURA-539: install a lifespan that explicitly invokes every on_event
    # handler registered above. FastAPI silently ignores on_event handlers
    # when a lifespan is attached, but we still need the MCP session
    # managers to enter inside the same task as their exits — so we walk
    # the app's startup/shutdown handler lists ourselves.
    startup_handlers = list(application.router.on_startup)
    shutdown_handlers = list(application.router.on_shutdown)
    application.router.on_startup = []
    application.router.on_shutdown = []

    @asynccontextmanager
    async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Run on_event startup handlers, enter MCP session managers, yield,
        run shutdown handlers in reverse on exit.
        """
        # Phase 1: run all startup handlers in registration order
        for handler in startup_handlers:
            try:
                await handler()
            except Exception:
                logger.exception("lifespan.startup_handler_failed", handler=repr(handler))
                raise

        # Phase 2: enter every registered MCP session manager
        starters = getattr(app.state, "mcp_session_starters", [])
        async with AsyncExitStack() as stack:
            for start_fn in starters:
                await stack.enter_async_context(start_fn())
                name = getattr(start_fn, "__qualname__", repr(start_fn))
                logger.info("mcp.session_manager.started", starter=name)

            yield

        # Phase 3: run shutdown handlers in reverse registration order
        for handler in reversed(shutdown_handlers):
            try:
                await handler()
            except Exception:
                logger.exception("lifespan.shutdown_handler_failed", handler=repr(handler))

    application.router.lifespan_context = _lifespan

    return application


def _schedule_slack_ingest_event(ctx: object, event: object) -> None:
    """Persist Slack signals without blocking Slack's acknowledgement path."""
    from neura.events.normalized import NormalizedEvent
    from neura.server.adapters.slack import build_slack_ingest_event
    from neura.server.app import _get_ingest_repository

    if not isinstance(event, NormalizedEvent):
        return
    repository = _get_ingest_repository(ctx)
    if repository is None:
        return
    raw_event = event.payload if isinstance(event.payload, dict) else {}
    ingest_event = build_slack_ingest_event(raw_event, normalized=event)
    task = asyncio.create_task(repository.enqueue_event(ingest_event))

    def _log_result(done: asyncio.Task[object]) -> None:
        try:
            done.result()
        except Exception:
            logger.warning(
                "slack.ingest_enqueue_failed",
                source=event.source,
                event_type=event.event_type,
                exc_info=True,
            )

    task.add_done_callback(_log_result)


# Built eagerly on import for `uvicorn neura.main:app`
app = create_app()


def main() -> None:
    """Run the application."""
    import uvicorn

    from neura.config import get_settings

    settings = get_settings()
    uvicorn.run(app, host="0.0.0.0", port=settings.PORT, log_level=settings.LOG_LEVEL.lower())
