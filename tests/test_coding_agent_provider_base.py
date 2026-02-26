"""Tests for CodingAgentProvider ABC and data models."""

from __future__ import annotations

import pytest

from neura.agents.providers.base import (
    CodingAgentProvider,
    CodingTask,
    SessionHandle,
    SessionStatus,
)


class TestCodingTask:
    def test_construction(self) -> None:
        task = CodingTask(
            task_id="t-1",
            title="Fix bug",
            description="Fix the login bug",
            repo_owner="org",
            repo_name="repo",
        )
        assert task.task_id == "t-1"
        assert task.title == "Fix bug"
        assert task.description == "Fix the login bug"
        assert task.repo_owner == "org"
        assert task.repo_name == "repo"

    def test_defaults(self) -> None:
        task = CodingTask(task_id="t-1", title="Test")
        assert task.description == ""
        assert task.repo_owner == ""
        assert task.repo_name == ""
        assert task.labels == []
        assert task.provider_hint is None

    def test_with_labels(self) -> None:
        task = CodingTask(task_id="t-1", title="Test", labels=["bug", "urgent"])
        assert task.labels == ["bug", "urgent"]

    def test_with_provider_hint(self) -> None:
        task = CodingTask(task_id="t-2", title="Test", provider_hint="codex")
        assert task.provider_hint == "codex"

    def test_labels_are_independent_per_instance(self) -> None:
        """Default mutable lists must not be shared between instances."""
        t1 = CodingTask(task_id="t-1", title="a")
        t2 = CodingTask(task_id="t-2", title="b")
        t1.labels.append("x")
        assert t2.labels == []

    def test_all_fields_set(self) -> None:
        task = CodingTask(
            task_id="t-99",
            title="Full task",
            description="Detailed description",
            repo_owner="abhirupghosh",
            repo_name="platform",
            labels=["enhancement", "backend"],
            provider_hint="cursor",
        )
        assert task.task_id == "t-99"
        assert task.labels == ["enhancement", "backend"]
        assert task.provider_hint == "cursor"


class TestSessionHandle:
    def test_construction(self) -> None:
        handle = SessionHandle(session_id="s-1", provider="claude-sdk")
        assert handle.session_id == "s-1"
        assert handle.provider == "claude-sdk"
        assert handle.status == SessionStatus.PENDING

    def test_default_metadata_is_empty(self) -> None:
        handle = SessionHandle(session_id="s-1", provider="codex")
        assert handle.metadata == {}

    def test_with_metadata(self) -> None:
        handle = SessionHandle(
            session_id="s-1",
            provider="codex",
            status=SessionStatus.RUNNING,
            metadata={"pr_number": 42},
        )
        assert handle.status == SessionStatus.RUNNING
        assert handle.metadata["pr_number"] == 42

    def test_metadata_are_independent_per_instance(self) -> None:
        """Default mutable dicts must not be shared between instances."""
        h1 = SessionHandle(session_id="s-1", provider="p")
        h2 = SessionHandle(session_id="s-2", provider="p")
        h1.metadata["key"] = "value"
        assert "key" not in h2.metadata

    def test_status_can_be_mutated(self) -> None:
        handle = SessionHandle(session_id="s-1", provider="claude-sdk")
        assert handle.status == SessionStatus.PENDING
        handle.status = SessionStatus.COMPLETED
        assert handle.status == SessionStatus.COMPLETED


class TestSessionStatus:
    def test_values(self) -> None:
        assert SessionStatus.PENDING == "pending"
        assert SessionStatus.RUNNING == "running"
        assert SessionStatus.COMPLETED == "completed"
        assert SessionStatus.FAILED == "failed"
        assert SessionStatus.STOPPED == "stopped"

    def test_is_str_enum(self) -> None:
        """SessionStatus members should compare equal to plain strings."""
        assert SessionStatus.PENDING == "pending"
        assert isinstance(SessionStatus.RUNNING, str)

    def test_all_statuses_exist(self) -> None:
        names = {s.value for s in SessionStatus}
        assert names == {"pending", "running", "waiting", "completed", "failed", "stopped"}


class TestCodingAgentProvider:
    def test_abstract(self) -> None:
        """CodingAgentProvider cannot be instantiated directly."""
        with pytest.raises(TypeError):
            CodingAgentProvider()  # type: ignore[abstract]

    def test_incomplete_subclass_raises(self) -> None:
        """A subclass that doesn't implement all abstract methods cannot be instantiated."""

        class PartialProvider(CodingAgentProvider):
            @property
            def name(self) -> str:
                return "partial"

        with pytest.raises(TypeError):
            PartialProvider()  # type: ignore[abstract]

    def test_complete_subclass_can_be_instantiated(self) -> None:
        """A fully-implemented subclass can be instantiated."""

        class DummyProvider(CodingAgentProvider):
            @property
            def name(self) -> str:
                return "dummy"

            async def start_session(self, task: CodingTask) -> SessionHandle:
                return SessionHandle(session_id="s", provider=self.name)

            async def send_followup(self, handle: SessionHandle, message: str) -> None:
                pass

            async def stop(self, handle: SessionHandle) -> None:
                pass

            async def get_status(self, handle: SessionHandle) -> SessionStatus:
                return SessionStatus.RUNNING

        provider = DummyProvider()
        assert provider.name == "dummy"
