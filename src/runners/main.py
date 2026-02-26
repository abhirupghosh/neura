"""Application entry point."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from runners.server.app import router as webhook_router
from runners.server.middleware import HMACMiddleware


def create_app() -> FastAPI:
    """Build the FastAPI application with middleware properly configured."""
    from runners.config import get_settings

    settings = get_settings()
    application = FastAPI(title="Neura Runners", version="0.1.0")
    application.add_middleware(HMACMiddleware, secret=settings.GITHUB_WEBHOOK_SECRET)
    application.include_router(webhook_router)

    @application.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    return application


# When imported directly (e.g. `uvicorn runners.main:app`), build the app eagerly.
# Tests that import `app` from server sub-modules won't trigger this.
app = create_app()


def main() -> None:
    """Run the application."""
    import uvicorn

    from runners.config import get_settings

    uvicorn.run(app, host="0.0.0.0", port=8000, log_level=get_settings().LOG_LEVEL.lower())
