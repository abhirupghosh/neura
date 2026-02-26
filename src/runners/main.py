"""Application entry point."""

from fastapi import FastAPI

from runners.server.app import router as webhook_router
from runners.server.middleware import HMACMiddleware

app = FastAPI(title="Neura Runners", version="0.1.0")
app.include_router(webhook_router)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


def main() -> None:
    """Run the application."""
    import uvicorn

    from runners.config import get_settings

    settings = get_settings()
    app.add_middleware(HMACMiddleware, secret=settings.GITHUB_WEBHOOK_SECRET)
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level=settings.LOG_LEVEL.lower())
