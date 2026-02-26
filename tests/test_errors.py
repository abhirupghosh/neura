"""Tests for the Neura error hierarchy (NEURA-274)."""

from __future__ import annotations

import pytest

from neura.errors import (
    AgentError,
    ConfigError,
    MCPError,
    NeuraError,
    ProviderError,
    WorktreeError,
)


class TestNeuraError:
    def test_construction_with_message(self) -> None:
        """NeuraError can be constructed with just a message."""
        err = NeuraError("something went wrong")
        assert str(err) == "something went wrong"

    def test_construction_with_code(self) -> None:
        """NeuraError accepts an optional error code."""
        err = NeuraError("bad request", code="E400")
        assert err.code == "E400"

    def test_construction_with_details(self) -> None:
        """NeuraError accepts optional details dict."""
        details = {"field": "email", "reason": "invalid format"}
        err = NeuraError("validation failed", details=details)
        assert err.details == details

    def test_default_code_is_empty_string(self) -> None:
        """code defaults to empty string when not provided."""
        err = NeuraError("error")
        assert err.code == ""

    def test_default_details_is_empty_dict(self) -> None:
        """details defaults to empty dict when not provided."""
        err = NeuraError("error")
        assert err.details == {}

    def test_details_none_becomes_empty_dict(self) -> None:
        """Passing details=None produces an empty dict."""
        err = NeuraError("error", details=None)
        assert err.details == {}

    def test_is_exception(self) -> None:
        """NeuraError is an Exception subclass."""
        err = NeuraError("error")
        assert isinstance(err, Exception)

    def test_can_be_raised_and_caught(self) -> None:
        """NeuraError can be raised and caught."""
        with pytest.raises(NeuraError) as exc_info:
            raise NeuraError("test error", code="TEST")
        assert "test error" in str(exc_info.value)
        assert exc_info.value.code == "TEST"

    def test_full_construction(self) -> None:
        """NeuraError with all fields."""
        err = NeuraError("full error", code="E500", details={"key": "val"})
        assert str(err) == "full error"
        assert err.code == "E500"
        assert err.details == {"key": "val"}


class TestAgentError:
    def test_is_neura_error(self) -> None:
        """AgentError inherits from NeuraError."""
        err = AgentError("agent failed")
        assert isinstance(err, NeuraError)

    def test_is_exception(self) -> None:
        """AgentError is an Exception."""
        err = AgentError("agent failed")
        assert isinstance(err, Exception)

    def test_message(self) -> None:
        """AgentError preserves the message."""
        err = AgentError("agent crashed")
        assert str(err) == "agent crashed"

    def test_with_code_and_details(self) -> None:
        """AgentError accepts code and details."""
        err = AgentError("spawn failed", code="SPAWN_ERR", details={"agent": "neura"})
        assert err.code == "SPAWN_ERR"
        assert err.details == {"agent": "neura"}

    def test_can_be_raised_and_caught_as_neura_error(self) -> None:
        """AgentError can be caught as NeuraError."""
        with pytest.raises(NeuraError):
            raise AgentError("agent failed")


class TestProviderError:
    def test_is_neura_error(self) -> None:
        """ProviderError inherits from NeuraError."""
        err = ProviderError("provider failed")
        assert isinstance(err, NeuraError)

    def test_message(self) -> None:
        """ProviderError preserves the message."""
        err = ProviderError("openrouter timeout")
        assert str(err) == "openrouter timeout"

    def test_with_code(self) -> None:
        """ProviderError accepts a code."""
        err = ProviderError("rate limited", code="RATE_LIMIT")
        assert err.code == "RATE_LIMIT"


class TestMCPError:
    def test_is_neura_error(self) -> None:
        """MCPError inherits from NeuraError."""
        err = MCPError("mcp connection failed")
        assert isinstance(err, NeuraError)

    def test_message(self) -> None:
        """MCPError preserves the message."""
        err = MCPError("server not responding")
        assert str(err) == "server not responding"

    def test_with_details(self) -> None:
        """MCPError accepts details."""
        err = MCPError("tool call failed", details={"tool": "grep", "exit_code": 1})
        assert err.details["tool"] == "grep"


class TestWorktreeError:
    def test_is_neura_error(self) -> None:
        """WorktreeError inherits from NeuraError."""
        err = WorktreeError("worktree creation failed")
        assert isinstance(err, NeuraError)

    def test_message(self) -> None:
        """WorktreeError preserves the message."""
        err = WorktreeError("git worktree add failed")
        assert str(err) == "git worktree add failed"

    def test_can_be_raised(self) -> None:
        """WorktreeError can be raised and caught."""
        with pytest.raises(WorktreeError):
            raise WorktreeError("cleanup failed")


class TestConfigError:
    def test_is_neura_error(self) -> None:
        """ConfigError inherits from NeuraError."""
        err = ConfigError("missing required setting")
        assert isinstance(err, NeuraError)

    def test_message(self) -> None:
        """ConfigError preserves the message."""
        err = ConfigError("MYSQL_HOST not set")
        assert str(err) == "MYSQL_HOST not set"

    def test_with_code_and_details(self) -> None:
        """ConfigError accepts code and details."""
        err = ConfigError(
            "validation failed",
            code="CONFIG_INVALID",
            details={"field": "MYSQL_PORT"},
        )
        assert err.code == "CONFIG_INVALID"
        assert err.details["field"] == "MYSQL_PORT"


class TestErrorHierarchy:
    def test_all_subclasses_inherit_neura_error(self) -> None:
        """All error subclasses inherit from NeuraError."""
        subclasses = [AgentError, ProviderError, MCPError, WorktreeError, ConfigError]
        for cls in subclasses:
            assert issubclass(cls, NeuraError), f"{cls.__name__} must inherit from NeuraError"

    def test_all_subclasses_inherit_exception(self) -> None:
        """All error subclasses are Exceptions."""
        subclasses = [AgentError, ProviderError, MCPError, WorktreeError, ConfigError]
        for cls in subclasses:
            assert issubclass(cls, Exception), f"{cls.__name__} must be an Exception"

    def test_subclass_not_catchable_as_sibling(self) -> None:
        """AgentError is not caught as MCPError."""
        with pytest.raises(AgentError):
            try:
                raise AgentError("agent error")
            except MCPError:
                pass  # Should not be caught here
