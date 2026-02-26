"""Tests for agent base classes — AgentResult, AgentStatus, AgentBackend."""

from __future__ import annotations

from pathlib import Path

import pytest

from runners.agents.base import AgentBackend, AgentResult, AgentStatus


class TestAgentStatus:
    def test_all_statuses_exist(self) -> None:
        assert AgentStatus.IDLE.value == "idle"
        assert AgentStatus.RUNNING.value == "running"
        assert AgentStatus.COMPLETED.value == "completed"
        assert AgentStatus.FAILED.value == "failed"
        assert AgentStatus.STOPPED.value == "stopped"

    def test_status_count(self) -> None:
        assert len(AgentStatus) == 5


class TestAgentResult:
    def test_successful_result(self) -> None:
        result = AgentResult(
            output="hello world",
            exit_code=0,
            duration_seconds=1.5,
            backend="test",
        )
        assert result.success is True
        assert result.output == "hello world"
        assert result.exit_code == 0
        assert result.duration_seconds == 1.5
        assert result.backend == "test"
        assert result.error is None

    def test_failed_result_nonzero_exit(self) -> None:
        result = AgentResult(
            output="",
            exit_code=1,
            duration_seconds=0.5,
            backend="test",
            error="something went wrong",
        )
        assert result.success is False
        assert result.error == "something went wrong"

    def test_failed_result_with_error_string(self) -> None:
        result = AgentResult(
            output="partial",
            exit_code=0,
            duration_seconds=2.0,
            backend="test",
            error="timeout",
        )
        assert result.success is False

    def test_result_defaults(self) -> None:
        result = AgentResult(output="", exit_code=0, duration_seconds=0.0, backend="b")
        assert result.error is None
        assert result.success is True


class TestAgentBackendABC:
    def test_cannot_instantiate_directly(self) -> None:
        with pytest.raises(TypeError):
            AgentBackend()  # type: ignore[abstract]

    def test_subclass_must_implement_methods(self) -> None:
        class IncompleteBackend(AgentBackend):
            pass

        with pytest.raises(TypeError):
            IncompleteBackend()  # type: ignore[abstract]

    def test_complete_subclass(self) -> None:
        class DummyBackend(AgentBackend):
            @property
            def name(self) -> str:
                return "dummy"

            async def run(self, prompt: str, working_dir: Path, **kwargs: object) -> AgentResult:
                return AgentResult(
                    output=prompt, exit_code=0, duration_seconds=0.0, backend=self.name
                )

            async def stop(self) -> None:
                pass

        backend = DummyBackend()
        assert backend.name == "dummy"
