"""Background health monitoring for MCP servers."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import structlog

from neura.mcp.client_manager import MCPClientManager
from neura.redis_keys import mcp_health_key

logger = structlog.get_logger(__name__)

# Default health check interval: 30 seconds
DEFAULT_CHECK_INTERVAL = 30
# Max restart attempts
MAX_RESTARTS = 3


class MCPHealthMonitor:
    """Background task for periodic MCP server health checks."""

    def __init__(
        self,
        client_manager: MCPClientManager,
        redis: Any | None = None,
        check_interval: int = DEFAULT_CHECK_INTERVAL,
    ) -> None:
        self._manager = client_manager
        self._redis = redis
        self._check_interval = check_interval
        self._restart_counts: dict[str, int] = {}
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        """Start the background health check loop."""
        self._running = True
        self._task = asyncio.create_task(self._health_loop())
        logger.info("mcp.health_monitor.started", interval=self._check_interval)

    async def stop(self) -> None:
        """Stop the health check loop."""
        self._running = False
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        logger.info("mcp.health_monitor.stopped")

    async def _health_loop(self) -> None:
        """Periodically check health of all MCP servers."""
        while self._running:
            try:
                await self._check_all()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("mcp.health_check_error", error=str(e))
            await asyncio.sleep(self._check_interval)

    async def _check_all(self) -> None:
        """Check health of all connected servers."""
        for server_name in self._manager.list_servers():
            healthy = await self._manager.health_check(server_name)

            # Store health status in Redis
            if self._redis:
                cache_key = mcp_health_key(server_name)
                with contextlib.suppress(Exception):
                    await self._redis.set(
                        cache_key,
                        "healthy" if healthy else "unhealthy",
                        ex=self._check_interval * 2,
                    )

            if not healthy:
                logger.warning("mcp.server_unhealthy", server=server_name)
                await self._try_restart(server_name)

    async def _try_restart(self, server_name: str) -> None:
        """Try to restart an unhealthy server."""
        count = self._restart_counts.get(server_name, 0)
        if count >= MAX_RESTARTS:
            logger.error("mcp.max_restarts_reached", server=server_name, count=count)
            return

        config = self._manager.get_config(server_name)
        if not config:
            return

        try:
            # Stop existing transport
            transport = self._manager._transports.get(server_name)
            if transport:
                await transport.stop()

            # Restart
            await self._manager.start_server(config)
            self._restart_counts[server_name] = count + 1
            logger.info("mcp.server_restarted", server=server_name, attempt=count + 1)
        except Exception as e:
            self._restart_counts[server_name] = count + 1
            logger.error("mcp.restart_failed", server=server_name, error=str(e))

    def get_restart_count(self, server_name: str) -> int:
        """Get the restart count for a server."""
        return self._restart_counts.get(server_name, 0)

    def reset_restart_count(self, server_name: str) -> None:
        """Reset the restart counter for a server."""
        self._restart_counts.pop(server_name, None)
