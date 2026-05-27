"""Tests for Slack Socket Mode supervision."""

from __future__ import annotations

import asyncio

import pytest

from neura.server import slack as slack_server


class _FakeSocketClient:
    def __init__(self) -> None:
        self.on_close_listeners = []
        self.on_error_listeners = []
        self.connected = False
        self.reconnect_calls = 0
        self.closed = False

    async def is_connected(self) -> bool:
        return self.connected

    async def connect_to_new_endpoint(self, *, force: bool = False) -> None:
        self.reconnect_calls += 1
        self.connected = True


class _FakeSocketHandler:
    def __init__(self, _bolt: object, _app_token: str) -> None:
        self.client = _FakeSocketClient()
        self.closed = False

    async def start_async(self) -> None:
        await asyncio.sleep(float("inf"))

    async def close_async(self) -> None:
        self.closed = True
        self.client.closed = True


@pytest.fixture(autouse=True)
async def _stop_socket_mode_after_test() -> None:
    yield
    await slack_server.stop_socket_mode()


async def test_start_socket_mode_registers_supervision(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slack_server, "AsyncSocketModeHandler", _FakeSocketHandler)

    handler = await slack_server.start_socket_mode(
        object(),  # type: ignore[arg-type]
        "xapp-test",
        watchdog_interval_seconds=10,
    )

    assert handler.client.on_close_listeners == [slack_server._log_socket_close]
    assert handler.client.on_error_listeners == [slack_server._log_socket_error]
    assert slack_server._socket_task is not None
    assert slack_server._socket_watchdog_task is not None


async def test_socket_mode_watchdog_reconnects_when_disconnected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(slack_server, "AsyncSocketModeHandler", _FakeSocketHandler)

    handler = await slack_server.start_socket_mode(
        object(),  # type: ignore[arg-type]
        "xapp-test",
        watchdog_interval_seconds=0.01,
    )

    await asyncio.sleep(0.05)

    assert handler.client.reconnect_calls >= 1
    assert handler.client.connected is True


async def test_stop_socket_mode_closes_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slack_server, "AsyncSocketModeHandler", _FakeSocketHandler)
    handler = await slack_server.start_socket_mode(
        object(),  # type: ignore[arg-type]
        "xapp-test",
        watchdog_interval_seconds=10,
    )

    await slack_server.stop_socket_mode()

    assert handler.closed is True
    assert slack_server._socket_handler is None
    assert slack_server._socket_task is None
    assert slack_server._socket_watchdog_task is None


async def test_socket_mode_close_and_error_listeners_do_not_raise() -> None:
    class Message:
        type = "CLOSE"
        extra = {"reason": "test"}

    await slack_server._log_socket_close(Message())
    await slack_server._log_socket_error(Message())
