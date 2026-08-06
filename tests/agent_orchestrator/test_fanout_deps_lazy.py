"""NEURA-617 regression: fan-out deps must resolve lazily off ``app.state.ctx``.

Phase D: Linear issue repo removed from :class:`FanoutDeps`. Only Slack
mirror deps + ``user_identity_link_repo`` remain.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from neura.agent_orchestrator import orchestrator_mcp


@pytest.fixture(autouse=True)
def _restore_module_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reset both module-level fan-out slots between tests."""
    monkeypatch.setattr(orchestrator_mcp, "_FANOUT_APP", None)
    monkeypatch.setattr(orchestrator_mcp, "_FANOUT_DEPS_OVERRIDE", None)


def test_deps_resolve_from_ctx_when_attached_before_registration() -> None:
    """Happy path: ctx attached BEFORE registration → deps resolve."""
    sentinel_slack = object()
    sentinel_identity_repo = object()

    app = FastAPI()
    app.state.ctx = SimpleNamespace(
        slack_client=sentinel_slack,
        user_identity_link_repo=sentinel_identity_repo,
    )
    orchestrator_mcp.register_agent_orchestrator_mcp(app)

    deps = orchestrator_mcp._get_fanout_deps()
    assert deps.slack_client is sentinel_slack
    assert deps.user_identity_link_repo is sentinel_identity_repo


def test_deps_resolve_lazily_when_ctx_attached_after_registration() -> None:
    """NEURA-617 regression: ctx attached AFTER registration must still resolve."""
    app = FastAPI()
    orchestrator_mcp.register_agent_orchestrator_mcp(app)

    pre_deps = orchestrator_mcp._get_fanout_deps()
    assert pre_deps.slack_client is None
    assert pre_deps.user_identity_link_repo is None

    sentinel_slack = object()
    sentinel_identity_repo = object()
    app.state.ctx = SimpleNamespace(
        slack_client=sentinel_slack,
        user_identity_link_repo=sentinel_identity_repo,
    )

    post_deps = orchestrator_mcp._get_fanout_deps()
    assert post_deps.slack_client is sentinel_slack
    assert post_deps.user_identity_link_repo is sentinel_identity_repo


def test_override_wins_over_lazy_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests can inject hand-built FanoutDeps via ``_FANOUT_DEPS_OVERRIDE``."""
    ctx_slack = object()
    app = FastAPI()
    app.state.ctx = SimpleNamespace(
        slack_client=ctx_slack,
        user_identity_link_repo=object(),
    )
    orchestrator_mcp.register_agent_orchestrator_mcp(app)

    override_slack = object()
    override = orchestrator_mcp.FanoutDeps(slack_client=override_slack)
    monkeypatch.setattr(orchestrator_mcp, "_FANOUT_DEPS_OVERRIDE", override)

    deps = orchestrator_mcp._get_fanout_deps()
    assert deps.slack_client is override_slack
    assert deps.slack_client is not ctx_slack


def test_deps_collapse_to_empty_when_no_app_registered() -> None:
    """Outside of a registered app, the lazy lookup returns an empty FanoutDeps."""
    deps = orchestrator_mcp._get_fanout_deps()
    assert deps.slack_client is None
    assert deps.user_identity_link_repo is None


def test_register_stashes_app_reference() -> None:
    """Registration must populate ``_FANOUT_APP`` with the exact app instance."""
    app = FastAPI()
    orchestrator_mcp.register_agent_orchestrator_mcp(app)
    assert orchestrator_mcp._FANOUT_APP is app


def test_ctx_swap_at_runtime_reflects_in_next_lookup() -> None:
    """A live ctx swap (e.g. a graceful reload) is reflected on the next call."""
    app = FastAPI()
    first_slack = object()
    app.state.ctx = SimpleNamespace(
        slack_client=first_slack,
        user_identity_link_repo=None,
    )
    orchestrator_mcp.register_agent_orchestrator_mcp(app)

    assert orchestrator_mcp._get_fanout_deps().slack_client is first_slack

    second_slack = object()
    app.state.ctx = SimpleNamespace(
        slack_client=second_slack,
        user_identity_link_repo=None,
    )
    assert orchestrator_mcp._get_fanout_deps().slack_client is second_slack
