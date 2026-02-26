"""Application entry point."""

from __future__ import annotations

from fastapi import FastAPI

from runners.server.app import router as webhook_router
from runners.server.middleware import HMACMiddleware, IPAllowlistMiddleware, RateLimitMiddleware


def create_app() -> FastAPI:
    """Build the FastAPI application with security middleware.

    Middleware executes in reverse registration order (last added = first to run):
    1. IPAllowlistMiddleware — block non-GitHub IPs from webhook routes
    2. RateLimitMiddleware — prevent abuse (60 req/min per IP)
    3. HMACMiddleware — verify webhook payload signatures
    """
    from runners.config import get_settings

    settings = get_settings()
    application = FastAPI(title="Neura Runners", version="0.1.0")

    # Middleware stack (last registered = outermost = runs first)
    application.add_middleware(HMACMiddleware, secret=settings.GITHUB_WEBHOOK_SECRET)
    application.add_middleware(RateLimitMiddleware, max_requests=60, window_seconds=60)
    application.add_middleware(IPAllowlistMiddleware, allowed_ips=settings.ALLOWED_IPS)

    application.include_router(webhook_router)

    @application.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    return application


# Built eagerly on import for `uvicorn runners.main:app`
app = create_app()


def main() -> None:
    """Run the application."""
    import uvicorn

    from runners.config import get_settings

    settings = get_settings()
    uvicorn.run(app, host="0.0.0.0", port=settings.PORT, log_level=settings.LOG_LEVEL.lower())
