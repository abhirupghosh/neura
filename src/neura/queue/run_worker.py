"""Entry point for arq worker that handles Python 3.14+ event loop changes.

Python 3.14 removed the deprecated asyncio.get_event_loop() auto-creation.
arq 0.27 still relies on it, so we set up the loop before calling run_worker.

Additionally, WorkerSettings uses a lazy descriptor for redis_settings to avoid
import-time env var resolution. We resolve it here before handing off to arq.

Usage (PM2 / CLI):
    uv run python -m neura.queue.run_worker
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from arq.connections import RedisSettings
from arq.worker import run_worker

from neura.config import get_settings
from neura.queue.worker import WorkerSettings


def _health_body() -> bytes:
    """Always ``status: ok`` (liveness); components are informational only."""
    body: dict[str, object] = {"status": "ok"}
    try:
        from neura.sessions.readiness import reported_readiness

        readiness = reported_readiness("worker")
        if readiness is not None:
            body["components"] = {"native_sessions": readiness.health()}
    except Exception:
        pass
    return json.dumps(body, separators=(",", ":")).encode("utf-8")


class _HealthHandler(BaseHTTPRequestHandler):
    """Minimal HTTP handler that responds 200 on /health for Railway."""

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(_health_body())
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass  # Suppress request logs


def _start_health_server() -> None:
    """Run a tiny HTTP health server in a daemon thread."""
    port = int(os.environ.get("PORT", "8080"))
    server = HTTPServer(("0.0.0.0", port), _HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()


def main() -> None:
    _start_health_server()

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    # Resolve lazy redis_settings eagerly so arq's get_kwargs sees a real RedisSettings
    WorkerSettings.redis_settings = RedisSettings.from_dsn(get_settings().REDIS_URL)

    run_worker(WorkerSettings)


if __name__ == "__main__":
    main()
