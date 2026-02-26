"""Tests for MCP health monitoring (NEURA-279)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from neura.mcp.client_manager import MCPClientManager
from neura.mcp.health import DEFAULT_CHECK_INTERVAL, MAX_RESTARTS, MCPHealthMonitor
from neura.mcp.server_config import MCPServerConfig


@pytest.fixture
def mock_manager() -> MCPClientManager:
    """Create a manager with a mock healthy transport."""
    mgr = MCPClientManager()
    config = MCPServerConfig(
        name="test-server", transport="http", url="https://mcp.test"
    )
    mgr._configs["test-server"] = config
    mock_transport = AsyncMock()
    mock_transport.is_alive = AsyncMock(return_value=True)
    mgr._transports["test-server"] = mock_transport
    return mgr


class TestMCPHealthMonitor:
    def test_init_defaults(self) -> None:
        """Monitor initialises with correct defaults."""
        mgr = MCPClientManager()
        monitor = MCPHealthMonitor(mgr)
        assert monitor._check_interval == DEFAULT_CHECK_INTERVAL
        assert monitor._restart_counts == {}
        assert monitor._running is False
        assert monitor._task is None

    @pytest.mark.asyncio
    async def test_start_and_stop(self, mock_manager: MCPClientManager) -> None:
        """Monitor can be started and stopped cleanly."""
        monitor = MCPHealthMonitor(mock_manager, check_interval=1)
        await monitor.start()
        assert monitor._running is True
        assert monitor._task is not None

        await monitor.stop()
        assert monitor._running is False
        assert monitor._task is None

    @pytest.mark.asyncio
    async def test_check_all_healthy(self, mock_manager: MCPClientManager) -> None:
        """Healthy servers do not trigger restart."""
        monitor = MCPHealthMonitor(mock_manager)
        await monitor._check_all()
        assert monitor.get_restart_count("test-server") == 0

    @pytest.mark.asyncio
    async def test_check_all_unhealthy_triggers_restart(self) -> None:
        """Unhealthy server triggers restart attempt."""
        mgr = MCPClientManager()
        config = MCPServerConfig(
            name="sick", transport="http", url="https://mcp.test"
        )
        mgr._configs["sick"] = config

        mock_transport = AsyncMock()
        mock_transport.is_alive = AsyncMock(return_value=False)
        mock_transport.stop = AsyncMock()
        mock_transport.start = AsyncMock()
        mgr._transports["sick"] = mock_transport

        # Patch start_server so restart succeeds
        mgr.start_server = AsyncMock()  # type: ignore[method-assign]

        monitor = MCPHealthMonitor(mgr)
        await monitor._check_all()
        assert monitor.get_restart_count("sick") == 1

    @pytest.mark.asyncio
    async def test_max_restarts_respected(self) -> None:
        """After MAX_RESTARTS, no more restarts are attempted."""
        mgr = MCPClientManager()
        config = MCPServerConfig(
            name="flaky", transport="http", url="https://mcp.test"
        )
        mgr._configs["flaky"] = config

        mock_transport = AsyncMock()
        mock_transport.is_alive = AsyncMock(return_value=False)
        mock_transport.stop = AsyncMock()
        mgr._transports["flaky"] = mock_transport

        mgr.start_server = AsyncMock()  # type: ignore[method-assign]

        monitor = MCPHealthMonitor(mgr)
        monitor._restart_counts["flaky"] = MAX_RESTARTS

        await monitor._try_restart("flaky")
        # Should not attempt restart
        mgr.start_server.assert_not_called()
        assert monitor.get_restart_count("flaky") == MAX_RESTARTS

    @pytest.mark.asyncio
    async def test_restart_failure_increments_count(self) -> None:
        """Failed restart still increments the counter."""
        mgr = MCPClientManager()
        config = MCPServerConfig(
            name="broken", transport="http", url="https://mcp.test"
        )
        mgr._configs["broken"] = config

        mock_transport = AsyncMock()
        mock_transport.stop = AsyncMock()
        mgr._transports["broken"] = mock_transport

        mgr.start_server = AsyncMock(side_effect=Exception("Start failed"))  # type: ignore[method-assign]

        monitor = MCPHealthMonitor(mgr)
        await monitor._try_restart("broken")
        assert monitor.get_restart_count("broken") == 1

    @pytest.mark.asyncio
    async def test_try_restart_no_config(self) -> None:
        """Restart does nothing when config is missing."""
        mgr = MCPClientManager()
        monitor = MCPHealthMonitor(mgr)
        # Should not raise
        await monitor._try_restart("nonexistent")
        assert monitor.get_restart_count("nonexistent") == 0

    @pytest.mark.asyncio
    async def test_redis_health_status_written(self) -> None:
        """Health status is written to Redis."""
        mgr = MCPClientManager()
        config = MCPServerConfig(
            name="srv", transport="http", url="https://mcp.test"
        )
        mgr._configs["srv"] = config

        mock_transport = AsyncMock()
        mock_transport.is_alive = AsyncMock(return_value=True)
        mgr._transports["srv"] = mock_transport

        mock_redis = AsyncMock()
        monitor = MCPHealthMonitor(mgr, redis=mock_redis, check_interval=30)
        await monitor._check_all()

        mock_redis.set.assert_called_once_with(
            "mcp:srv:health", "healthy", ex=60
        )

    @pytest.mark.asyncio
    async def test_redis_failure_ignored(self) -> None:
        """Redis failures during health check are silently ignored."""
        mgr = MCPClientManager()
        config = MCPServerConfig(
            name="srv", transport="http", url="https://mcp.test"
        )
        mgr._configs["srv"] = config

        mock_transport = AsyncMock()
        mock_transport.is_alive = AsyncMock(return_value=True)
        mgr._transports["srv"] = mock_transport

        mock_redis = AsyncMock()
        mock_redis.set = AsyncMock(side_effect=Exception("Redis down"))

        monitor = MCPHealthMonitor(mgr, redis=mock_redis)
        # Should not raise
        await monitor._check_all()

    def test_reset_restart_count(self) -> None:
        """reset_restart_count clears the counter for a server."""
        mgr = MCPClientManager()
        monitor = MCPHealthMonitor(mgr)
        monitor._restart_counts["srv"] = 2
        monitor.reset_restart_count("srv")
        assert monitor.get_restart_count("srv") == 0

    def test_get_restart_count_default(self) -> None:
        """get_restart_count returns 0 for unknown server."""
        mgr = MCPClientManager()
        monitor = MCPHealthMonitor(mgr)
        assert monitor.get_restart_count("unknown") == 0

    @pytest.mark.asyncio
    async def test_health_loop_runs_check(self, mock_manager: MCPClientManager) -> None:
        """Health loop calls _check_all periodically."""
        monitor = MCPHealthMonitor(mock_manager, check_interval=0)
        monitor._check_all = AsyncMock()  # type: ignore[method-assign]

        await monitor.start()
        # Give the loop a moment to run
        await asyncio.sleep(0.05)
        await monitor.stop()

        assert monitor._check_all.call_count >= 1
