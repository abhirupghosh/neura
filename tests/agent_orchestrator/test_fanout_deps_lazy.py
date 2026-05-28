"""NEURA-617 regression: fan-out deps must resolve lazily off ``app.state.ctx``.

The pre-fix implementation snapshotted ``app.state.ctx`` into a
module-level :class:`FanoutDeps` at
:func:`register_agent_orchestrator_mcp` time. But ``main.py`` mounts the
four ``register_*_mcp(application)`` calls BEFORE attaching
``application.state.ctx = ctx`` — so the snapshot was always an empty
:class:`FanoutDeps`. The downstream tools (``ask_user_question``,
``post_progress``, ``claim_ticket``) silently collapsed every fan-out
to ``mirror_status='skipped'`` for the lifetime of the process.

These tests live in a standalone file (NOT
``test_orchestrator_mcp.py``) because that file is gated on a live
test Postgres via ``pytestmark = requires_pg``. The lazy-deps lookup
doesn't touch SQL, so we let these tests run in every CI matrix —
including ones without a Postgres service — so the regression bites
loudly the moment someone reintroduces the eager snapshot.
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
    sentinel_token_repo = object()
    sentinel_config_repo = object()
    sentinel_issue_repo = object()

    app = FastAPI()
    app.state.ctx = SimpleNamespace(
        slack_client=sentinel_slack,
        user_linear_tokens_repo=sentinel_token_repo,
        linear_oauth_config_repo=sentinel_config_repo,
        linear_issue_repo=sentinel_issue_repo,
    )
    orchestrator_mcp.register_agent_orchestrator_mcp(app)

    deps = orchestrator_mcp._get_fanout_deps()
    assert deps.slack_client is sentinel_slack
    assert deps.user_linear_tokens_repo is sentinel_token_repo
    assert deps.linear_oauth_config_repo is sentinel_config_repo
    assert deps.linear_issue_repo is sentinel_issue_repo


def test_deps_resolve_lazily_when_ctx_attached_after_registration() -> None:
    """NEURA-617 regression: ctx attached AFTER registration must still resolve.

    Replicates the exact ``main.py`` ordering bug pre-fix: the
    registration helper runs first, then ``app.state.ctx`` is attached.
    The lazy lookup must still surface the real deps the first time a
    tool reads them — without a second call to
    :func:`register_agent_orchestrator_mcp`.
    """
    app = FastAPI()
    # Registration BEFORE ctx is attached — this is what ``main.py``
    # used to do (and is now belt-and-suspenders forbidden by the
    # reordering in ``main.py``, but the lazy path must still work).
    orchestrator_mcp.register_agent_orchestrator_mcp(app)

    # Before ctx is attached, the lookup returns an empty FanoutDeps
    # (every mirror collapses to ``skipped``). The tool stays functional
    # — its primary DB write succeeds; only the fan-out is degraded.
    pre_deps = orchestrator_mcp._get_fanout_deps()
    assert pre_deps.slack_client is None
    assert pre_deps.user_linear_tokens_repo is None
    assert pre_deps.linear_oauth_config_repo is None
    assert pre_deps.linear_issue_repo is None

    # Now attach ctx — exactly mirroring the pre-NEURA-617 main.py order
    # where ctx landed after registration.
    sentinel_slack = object()
    sentinel_token_repo = object()
    sentinel_config_repo = object()
    sentinel_issue_repo = object()
    app.state.ctx = SimpleNamespace(
        slack_client=sentinel_slack,
        user_linear_tokens_repo=sentinel_token_repo,
        linear_oauth_config_repo=sentinel_config_repo,
        linear_issue_repo=sentinel_issue_repo,
    )

    # The next read must surface the real deps. This is the assertion
    # that fails if anyone reintroduces the eager snapshot.
    post_deps = orchestrator_mcp._get_fanout_deps()
    assert post_deps.slack_client is sentinel_slack
    assert post_deps.user_linear_tokens_repo is sentinel_token_repo
    assert post_deps.linear_oauth_config_repo is sentinel_config_repo
    assert post_deps.linear_issue_repo is sentinel_issue_repo


def test_override_wins_over_lazy_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests can inject hand-built FanoutDeps via ``_FANOUT_DEPS_OVERRIDE``."""
    # Set up an app with real ctx (the lazy path WOULD resolve to this).
    ctx_slack = object()
    app = FastAPI()
    app.state.ctx = SimpleNamespace(
        slack_client=ctx_slack,
        user_linear_tokens_repo=object(),
        linear_oauth_config_repo=object(),
        linear_issue_repo=object(),
    )
    orchestrator_mcp.register_agent_orchestrator_mcp(app)

    # Now install an override — it must win.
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
    assert deps.user_linear_tokens_repo is None
    assert deps.linear_oauth_config_repo is None
    assert deps.linear_issue_repo is None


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
        user_linear_tokens_repo=None,
        linear_oauth_config_repo=None,
        linear_issue_repo=None,
    )
    orchestrator_mcp.register_agent_orchestrator_mcp(app)

    assert orchestrator_mcp._get_fanout_deps().slack_client is first_slack

    # Swap ctx — every subsequent fan-out call must read the NEW client.
    second_slack = object()
    app.state.ctx = SimpleNamespace(
        slack_client=second_slack,
        user_linear_tokens_repo=None,
        linear_oauth_config_repo=None,
        linear_issue_repo=None,
    )
    assert orchestrator_mcp._get_fanout_deps().slack_client is second_slack
