"""NEURA-617 regression: fan-out deps must resolve lazily off ``app.state.ctx``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from neura.agent_orchestrator import fanout


@pytest.fixture(autouse=True)
def _restore_module_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fanout, "_FANOUT_APP", None)
    monkeypatch.setattr(fanout, "_FANOUT_DEPS_OVERRIDE", None)


def test_deps_resolve_from_ctx_when_app_is_set() -> None:
    sentinel_slack = object()
    sentinel_identity_repo = object()
    app = FastAPI()
    app.state.ctx = SimpleNamespace(
        slack_client=sentinel_slack,
        user_identity_link_repo=sentinel_identity_repo,
    )
    fanout._FANOUT_APP = app
    deps = fanout._get_fanout_deps()
    assert deps.slack_client is sentinel_slack
    assert deps.user_identity_link_repo is sentinel_identity_repo


def test_deps_resolve_lazily_when_ctx_attached_after_app() -> None:
    app = FastAPI()
    fanout._FANOUT_APP = app
    pre_deps = fanout._get_fanout_deps()
    assert pre_deps.slack_client is None
    sentinel_slack = object()
    app.state.ctx = SimpleNamespace(
        slack_client=sentinel_slack,
        user_identity_link_repo=object(),
    )
    post_deps = fanout._get_fanout_deps()
    assert post_deps.slack_client is sentinel_slack


def test_override_wins_over_lazy_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx_slack = object()
    app = FastAPI()
    app.state.ctx = SimpleNamespace(slack_client=ctx_slack, user_identity_link_repo=object())
    fanout._FANOUT_APP = app
    override_slack = object()
    monkeypatch.setattr(
        fanout,
        "_FANOUT_DEPS_OVERRIDE",
        fanout.FanoutDeps(slack_client=override_slack),
    )
    deps = fanout._get_fanout_deps()
    assert deps.slack_client is override_slack


def test_deps_collapse_to_empty_when_no_app_registered() -> None:
    deps = fanout._get_fanout_deps()
    assert deps.slack_client is None
    assert deps.user_identity_link_repo is None


def test_ctx_swap_at_runtime_reflects_in_next_lookup() -> None:
    app = FastAPI()
    first_slack = object()
    app.state.ctx = SimpleNamespace(slack_client=first_slack, user_identity_link_repo=None)
    fanout._FANOUT_APP = app
    assert fanout._get_fanout_deps().slack_client is first_slack
    second_slack = object()
    app.state.ctx = SimpleNamespace(slack_client=second_slack, user_identity_link_repo=None)
    assert fanout._get_fanout_deps().slack_client is second_slack
