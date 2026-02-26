"""Entry point for arq worker that handles Python 3.14+ event loop changes.

Python 3.14 removed the deprecated asyncio.get_event_loop() auto-creation.
arq 0.27 still relies on it, so we set up the loop before calling run_worker.

Additionally, WorkerSettings uses a lazy descriptor for redis_settings to avoid
import-time env var resolution. We resolve it here before handing off to arq.

Usage (PM2 / CLI):
    uv run python -m runners.queue.run_worker
"""

from __future__ import annotations

import asyncio

from arq.connections import RedisSettings
from arq.worker import run_worker

from runners.config import get_settings
from runners.queue.worker import WorkerSettings


def main() -> None:
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    # Resolve lazy redis_settings eagerly so arq's get_kwargs sees a real RedisSettings
    WorkerSettings.redis_settings = RedisSettings.from_dsn(get_settings().REDIS_URL)

    run_worker(WorkerSettings)


if __name__ == "__main__":
    main()
