"""Tests for CursorProvider stub — all methods raise NotImplementedError."""

from __future__ import annotations

import pytest

from neura.agents.providers.base import (
    CodingTask,
    SessionHandle,
)
from neura.agents.providers.cursor_provider import CursorProvider


@pytest.fixture
def provider() -> CursorProvider:
    return CursorProvider()


@pytest.fixture
def dummy_handle() -> SessionHandle:
    return SessionHandle(session_id="s-1", provider="cursor")


@pytest.fixture
def dummy_task() -> CodingTask:
    return CodingTask(task_id="t-1", title="Fix something")


class TestCursorProviderName:
    def test_name(self, provider: CursorProvider) -> None:
        assert provider.name == "cursor"


class TestCursorProviderStartSession:
    async def test_start_session_raises_not_implemented(
        self, provider: CursorProvider, dummy_task: CodingTask
    ) -> None:
        with pytest.raises(NotImplementedError):
            await provider.start_session(dummy_task, "/tmp")


class TestCursorProviderSendFollowup:
    async def test_send_followup_raises_not_implemented(
        self, provider: CursorProvider, dummy_handle: SessionHandle
    ) -> None:
        with pytest.raises(NotImplementedError):
            await provider.send_followup(dummy_handle, "message")


class TestCursorProviderStop:
    async def test_stop_raises_not_implemented(
        self, provider: CursorProvider, dummy_handle: SessionHandle
    ) -> None:
        with pytest.raises(NotImplementedError):
            await provider.stop(dummy_handle)


class TestCursorProviderGetStatus:
    async def test_get_status_raises_not_implemented(
        self, provider: CursorProvider, dummy_handle: SessionHandle
    ) -> None:
        with pytest.raises(NotImplementedError):
            await provider.get_status(dummy_handle)


class TestCursorProviderIsConcreteSubclass:
    def test_can_be_instantiated(self) -> None:
        """CursorProvider is a concrete class (all abstract methods are implemented)."""
        provider = CursorProvider()
        assert provider is not None

    def test_is_coding_agent_provider(self) -> None:
        from neura.agents.providers.base import CodingAgentProvider

        assert isinstance(CursorProvider(), CodingAgentProvider)
