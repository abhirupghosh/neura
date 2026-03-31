"""Application entry point."""

from __future__ import annotations

import dotenv
import structlog
from fastapi import FastAPI

from neura.server.api import api_router
from neura.server.api_browser_tests import browser_test_router
from neura.server.api_linear import linear_public_router, linear_router
from neura.server.api_projects import project_router
from neura.server.api_slack_oauth import slack_oauth_public_router, slack_oauth_router
from neura.server.app import router as webhook_router
from neura.server.auth_routes import auth_router
from neura.server.middleware import HMACMiddleware, IPAllowlistMiddleware, RateLimitMiddleware

# Load .env into os.environ so that MCP config resolvers (which use
# os.environ.get) can access API keys like LINEAR_API_KEY, GREPTILE_API_KEY, etc.
# Must happen after stdlib/third-party imports but before app creation.
dotenv.load_dotenv()

logger = structlog.get_logger(__name__)


def create_app() -> FastAPI:
    """Build the FastAPI application with security middleware.

    Middleware executes in reverse registration order (last added = first to run):
    1. IPAllowlistMiddleware — block non-GitHub IPs from webhook routes
    2. RateLimitMiddleware — prevent abuse (60 req/min per IP)
    3. HMACMiddleware — verify webhook payload signatures

    When SLACK_BOT_TOKEN and SLACK_SIGNING_SECRET are set, the Slack Bolt app
    is created and mounted at /slack/events.
    """
    from neura.bootstrap import create_app_context
    from neura.config import get_settings
    from neura.logging_config import setup_logging

    settings = get_settings()
    setup_logging(settings.LOG_LEVEL)

    application = FastAPI(title="Neura", version="0.1.0")

    # Middleware stack (last registered = outermost = runs first)
    application.add_middleware(
        HMACMiddleware,
        secret=settings.GITHUB_WEBHOOK_SECRET,
        linear_secret=settings.LINEAR_WEBHOOK_SECRET or None,
    )
    application.add_middleware(RateLimitMiddleware, max_requests=60, window_seconds=60)
    application.add_middleware(IPAllowlistMiddleware, allowed_ips=settings.ALLOWED_IPS)

    application.include_router(webhook_router)
    application.include_router(api_router)
    application.include_router(browser_test_router)
    application.include_router(auth_router)
    application.include_router(linear_router)
    application.include_router(linear_public_router)
    application.include_router(slack_oauth_router)
    application.include_router(slack_oauth_public_router)
    application.include_router(project_router)

    # Bootstrap all services
    ctx = create_app_context(settings)
    application.state.ctx = ctx

    # Conditionally enable Slack when configured.
    # NOTE: Bolt uses SLACK_SIGNING_SECRET from env for request verification.
    # The signing_secret stored in slack_oauth_config (admin UI) is for the
    # OAuth flow only — it does NOT replace Bolt's env-based verification.
    # Both must be configured for full functionality.
    if settings.SLACK_BOT_TOKEN and settings.SLACK_SIGNING_SECRET:
        from neura.server.slack import create_slack_bolt_app, mount_slack, start_socket_mode

        async def _on_slack_event(event: object, context: dict) -> None:
            """Route Slack events through the flow system."""
            from neura.flows.base import NormalizedEvent

            if not isinstance(event, NormalizedEvent):
                logger.warning("slack.unexpected_event_type", type=type(event).__name__)
                return

            flow = ctx.event_router.route(event)
            if flow is None:
                logger.info("slack.no_matching_flow", event_type=event.event_type)
                return

            flow_context: dict = {
                "slack_client": ctx.slack_client,
                "lifecycle_manager": ctx.lifecycle_manager,
                "work_dir": str(settings.WORK_DIR),
            }

            result = await flow.execute(event, flow_context)
            logger.info(
                "slack.flow_executed",
                flow=flow.name,
                success=result.success,
                duration=result.duration_seconds,
            )

        bolt = create_slack_bolt_app(
            bot_token=settings.SLACK_BOT_TOKEN,
            signing_secret=settings.SLACK_SIGNING_SECRET,
            event_callback=_on_slack_event,
        )

        # Always mount HTTP endpoint
        mount_slack(application, bolt)

        # Also start Socket Mode if app token is available
        if settings.SLACK_APP_TOKEN:

            @application.on_event("startup")
            async def _start_slack_socket_mode() -> None:
                await start_socket_mode(bolt, settings.SLACK_APP_TOKEN)

            logger.info("slack.enabled", mode="socket+http")
        else:
            logger.info("slack.enabled", mode="http")
    else:
        logger.info("slack.disabled", reason="SLACK_BOT_TOKEN or SLACK_SIGNING_SECRET not set")

    @application.on_event("startup")
    async def _connect_db_pool() -> None:
        if ctx.db_pool:
            await ctx.db_pool.connect()

    @application.on_event("shutdown")
    async def _disconnect_db_pool() -> None:
        if ctx.db_pool:
            await ctx.db_pool.disconnect()

    @application.on_event("shutdown")
    async def _shutdown_openrouter_proxy() -> None:
        from neura.agents.claude_agent_sdk_backend import ClaudeAgentSDKBackend

        await ClaudeAgentSDKBackend.shutdown_proxy()

    @application.on_event("shutdown")
    async def _shutdown_github_client() -> None:
        if ctx.github_client:
            await ctx.github_client.close()

    @application.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    return application


# Built eagerly on import for `uvicorn neura.main:app`
app = create_app()


def main() -> None:
    """Run the application."""
    import uvicorn

    from neura.config import get_settings

    settings = get_settings()
    uvicorn.run(app, host="0.0.0.0", port=settings.PORT, log_level=settings.LOG_LEVEL.lower())
