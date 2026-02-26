"""Application entry point."""

from fastapi import FastAPI

app = FastAPI(title="Neura Runners", version="0.1.0")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


def main() -> None:
    """Run the application."""
    import uvicorn

    from runners.config import get_settings

    settings = get_settings()
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level=settings.LOG_LEVEL.lower())
