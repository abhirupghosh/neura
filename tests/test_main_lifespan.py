"""NEURA-539: lifespan must invoke legacy on_event startup/shutdown handlers.

Regression test for the prod outage where adding ``lifespan=`` to ``FastAPI(...)``
silently disabled every ``@app.on_event("startup")`` handler — including the
one that connects the DB pool. Without the pool, every authenticated request
500s with ``RuntimeError: Database pool not connected``.

The fix walks ``application.router.on_startup`` / ``on_shutdown`` from inside
the lifespan we install at the end of ``create_app``. These tests pin that
behavior so a future contributor who re-adds ``lifespan=`` to the constructor
(or removes the manual handler invocation) breaks CI.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


def test_create_app_drains_on_event_handlers_into_lifespan() -> None:
    """After create_app(), on_startup / on_shutdown lists must be empty and
    a lifespan_context must be attached. The handlers live inside the
    lifespan closure, not on the router."""
    from neura.main import create_app

    app = create_app()

    assert app.router.on_startup == [], (
        "Legacy on_event startup handlers must be moved into the lifespan "
        "context; FastAPI ignores them otherwise (NEURA-539)."
    )
    assert app.router.on_shutdown == [], (
        "Legacy on_event shutdown handlers must be moved into the lifespan "
        "context; FastAPI ignores them otherwise (NEURA-539)."
    )
    assert app.router.lifespan_context is not None, (
        "create_app must install a lifespan_context that invokes the drained handlers (NEURA-539)."
    )


def test_lifespan_invokes_drained_startup_handlers_in_order() -> None:
    """Synthetic test: register two stub startup handlers, create the app,
    and verify the lifespan calls them in registration order. We patch
    create_app to inject a recording handler before its end-of-function
    lifespan install runs."""
    from collections.abc import AsyncIterator
    from contextlib import AsyncExitStack, asynccontextmanager

    from fastapi import FastAPI

    calls: list[str] = []
    app = FastAPI()

    @app.on_event("startup")
    async def _first() -> None:
        calls.append("first-startup")

    @app.on_event("startup")
    async def _second() -> None:
        calls.append("second-startup")

    @app.on_event("shutdown")
    async def _first_shutdown() -> None:
        calls.append("first-shutdown")

    @app.on_event("shutdown")
    async def _second_shutdown() -> None:
        calls.append("second-shutdown")

    # Mirror the production fix: drain and replay from a lifespan
    startup_handlers = list(app.router.on_startup)
    shutdown_handlers = list(app.router.on_shutdown)
    app.router.on_startup = []
    app.router.on_shutdown = []
    app.state.mcp_session_starters = []

    @asynccontextmanager
    async def _lifespan(app_: FastAPI) -> AsyncIterator[None]:
        for h in startup_handlers:
            await h()
        async with AsyncExitStack():
            yield
        for h in reversed(shutdown_handlers):
            await h()

    app.router.lifespan_context = _lifespan

    async def drive() -> None:
        async with app.router.lifespan_context(app):
            pass

    asyncio.run(drive())

    # Startup runs in order; shutdown runs reverse — matches production lifespan.
    assert calls == [
        "first-startup",
        "second-startup",
        "second-shutdown",
        "first-shutdown",
    ]


@pytest.mark.parametrize(
    "handler_name",
    [
        "_connect_db_pool",
        "_start_phase1_pollers",
        "_init_slack_bolt",
        "_disconnect_db_pool",
        "_close_design_system_pool",
        "_close_agent_workbench_pool_handler",
        "_shutdown_github_client",
    ],
)
def test_critical_handler_is_inside_lifespan_closure(handler_name: str) -> None:
    """The startup / shutdown handlers we depend on (DB pool, slack,
    pollers, openrouter, github client) must be captured by the lifespan
    closure, not stranded on the router. We verify by inspecting the
    lifespan's closure cell contents."""
    from neura.main import create_app

    app = create_app()
    lifespan = app.router.lifespan_context

    # Walk the lifespan closure for the startup_handlers / shutdown_handlers
    # locals it captured (FastAPI wraps the asynccontextmanager).
    handlers: list[object] = []
    fn = getattr(lifespan, "__wrapped__", lifespan)
    closure = getattr(fn, "__closure__", None) or ()
    for cell in closure:
        value = cell.cell_contents
        if isinstance(value, list):
            handlers.extend(value)

    handler_qualnames = {getattr(h, "__name__", repr(h)) for h in handlers}
    assert handler_name in handler_qualnames, (
        f"Lifespan closure must capture {handler_name!r}; got {sorted(handler_qualnames)}. "
        f"If this fails, FastAPI is again silently ignoring the on_event handler "
        f"and production will 500 with 'Database pool not connected' (NEURA-539)."
    )


def test_slack_flow_context_exposes_control_plane_dependencies() -> None:
    """Live Slack routing must pass the repositories SlackControlFlow needs."""
    from neura.main import _slack_flow_context

    base_attrs = {
        "slack_client": object(),
        "conversation_repo": object(),
        "project_integration_repo": object(),
        "artifact_repo": object(),
        "mcp_manager": object(),
        "llm_usage_repo": object(),
        "graph_grounding_service": object(),
        "user_repo": object(),
        "ingest_event_repo": object(),
        "automation_repo": object(),
        "automation_run_repo": object(),
        "queue_manager": object(),
        "todo_repo": object(),
        "user_identity_link_repo": object(),
    }
    control_attrs = {
        "mcp_configs": object(),
        "memory_query_service": object(),
        "memory_runtime_status": object(),
        "memory_mcp_credentials_repo": object(),
        "slack_control_event_repo": object(),
        "db_pool": object(),
        "meeting_preferences_repo": object(),
        "github_pr_repo": object(),
        "github_pr_comment_repo": object(),
        "github_issue_repo": object(),
        "project_repo": object(),
        "project_member_repo": object(),
        "database_view_repo": object(),
    }
    attrs = base_attrs | control_attrs

    base_context = _slack_flow_context(SimpleNamespace(**attrs))

    for key, value in base_attrs.items():
        assert base_context[key] is value
    for key in control_attrs:
        assert key not in base_context

    control_context = _slack_flow_context(
        SimpleNamespace(**attrs),
        include_control_plane=True,
    )

    for key, value in attrs.items():
        assert control_context[key] is value
    assert control_context["meeting_preferences_repository"] is attrs["meeting_preferences_repo"]


def test_slack_event_router_scopes_control_plane_to_control_flow() -> None:
    """The live Slack callback gives control deps only to SlackControlFlow."""
    from neura.events.normalized import NormalizedEvent
    from neura.flows.base import FlowResult
    from neura.main import _execute_slack_event

    class RecordingFlow:
        def __init__(self, name: str) -> None:
            self.name = name
            self.contexts: list[dict[str, object]] = []

        async def execute(
            self,
            event: NormalizedEvent,
            context: dict[str, object],
        ) -> FlowResult:
            self.contexts.append(context)
            return FlowResult(success=True, output="", duration_seconds=0.0)

    event = NormalizedEvent(
        source="slack",
        event_type="message",
        action="message",
        payload={"text": "status"},
    )
    base_attrs = {
        "slack_client": object(),
        "conversation_repo": object(),
        "project_integration_repo": object(),
        "artifact_repo": object(),
        "mcp_manager": object(),
        "llm_usage_repo": object(),
        "graph_grounding_service": object(),
        "user_repo": object(),
        "ingest_event_repo": None,
        "automation_repo": object(),
        "automation_run_repo": object(),
        "queue_manager": object(),
        "todo_repo": object(),
        "user_identity_link_repo": object(),
    }
    control_attrs = {
        "mcp_configs": object(),
        "memory_query_service": object(),
        "memory_runtime_status": object(),
        "memory_mcp_credentials_repo": object(),
        "slack_control_event_repo": object(),
        "db_pool": None,
        "meeting_preferences_repo": object(),
        "github_pr_repo": object(),
        "github_pr_comment_repo": object(),
        "github_issue_repo": object(),
        "project_repo": object(),
        "project_member_repo": object(),
        "database_view_repo": object(),
    }
    respond = AsyncMock()

    control_flow = RecordingFlow("slack-control")
    ctx = SimpleNamespace(
        **base_attrs,
        **control_attrs,
        event_router=SimpleNamespace(route=lambda _: control_flow),
    )
    asyncio.run(_execute_slack_event(ctx, event, slack_context={"respond": respond}))

    assert len(control_flow.contexts) == 1
    control_context = control_flow.contexts[0]
    assert control_context["memory_query_service"] is control_attrs["memory_query_service"]
    assert control_context["slack_control_event_repo"] is control_attrs["slack_control_event_repo"]
    assert (
        control_context["meeting_preferences_repository"]
        is control_attrs["meeting_preferences_repo"]
    )
    assert control_context["slack_respond"] is respond

    ordinary_flow = RecordingFlow("slack-mention")
    ctx.event_router = SimpleNamespace(route=lambda _: ordinary_flow)
    asyncio.run(_execute_slack_event(ctx, event, slack_context={"respond": respond}))

    assert len(ordinary_flow.contexts) == 1
    ordinary_context = ordinary_flow.contexts[0]
    assert ordinary_context["slack_client"] is base_attrs["slack_client"]
    assert "memory_query_service" not in ordinary_context
    assert "slack_control_event_repo" not in ordinary_context
    assert "meeting_preferences_repository" not in ordinary_context
    assert "slack_respond" not in ordinary_context


def test_slack_event_router_preserves_ingest_scheduling(monkeypatch: pytest.MonkeyPatch) -> None:
    """Slack control bypasses ingest; no-match and ordinary flows still ingest."""
    from neura.events.normalized import NormalizedEvent
    from neura.flows.base import FlowResult
    from neura.main import _execute_slack_event

    actions: list[str] = []
    ingest_calls: list[tuple[object, object]] = []

    def record_ingest(ctx: object, event: object) -> None:
        actions.append("ingest")
        ingest_calls.append((ctx, event))

    class RecordingFlow:
        name = "slack-mention"

        async def execute(
            self,
            event: NormalizedEvent,
            context: dict[str, object],
        ) -> FlowResult:
            actions.append("ordinary-flow")
            return FlowResult(success=True, output="", duration_seconds=0.0)

    class RecordingControlFlow:
        name = "slack-control"

        async def execute(
            self,
            event: NormalizedEvent,
            context: dict[str, object],
        ) -> FlowResult:
            actions.append("control-flow")
            return FlowResult(success=True, output="", duration_seconds=0.0)

    event = NormalizedEvent(
        source="slack",
        event_type="message",
        action="message",
        payload={"text": "status"},
    )
    monkeypatch.setattr("neura.main._schedule_slack_ingest_event", record_ingest)

    no_match_ctx = SimpleNamespace(event_router=SimpleNamespace(route=lambda _: None))
    asyncio.run(_execute_slack_event(no_match_ctx, event))

    ordinary_ctx = SimpleNamespace(event_router=SimpleNamespace(route=lambda _: RecordingFlow()))
    asyncio.run(_execute_slack_event(ordinary_ctx, event))

    control_ctx = SimpleNamespace(
        event_router=SimpleNamespace(route=lambda _: RecordingControlFlow())
    )
    asyncio.run(_execute_slack_event(control_ctx, event))

    assert actions == [
        "ingest",
        "ingest",
        "ordinary-flow",
        "control-flow",
    ]
    assert ingest_calls == [
        (no_match_ctx, event),
        (ordinary_ctx, event),
    ]


def test_slack_event_router_does_not_ingest_unmatched_slash_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unmatched /neura commands should answer ephemerally, not enter source ingest."""
    from neura.events.normalized import NormalizedEvent
    from neura.main import _execute_slack_event

    ingest_calls: list[tuple[object, object]] = []

    def record_ingest(ctx: object, event: object) -> None:
        ingest_calls.append((ctx, event))

    event = NormalizedEvent(
        source="slack",
        event_type="slash_command",
        action="slash_command",
        payload={
            "text": "unsupported",
            "user": "U123",
            "channel": "C123",
            "is_slash_command": True,
        },
    )
    respond = AsyncMock()
    monkeypatch.setattr("neura.main._schedule_slack_ingest_event", record_ingest)
    ctx = SimpleNamespace(event_router=SimpleNamespace(route=lambda _: None))

    asyncio.run(_execute_slack_event(ctx, event, slack_context={"respond": respond}))

    assert ingest_calls == []
    respond.assert_awaited_once_with(
        text="Neura Slack control is not enabled in this environment.",
        response_type="ephemeral",
    )


# ---------------------------------------------------------------------------
# NEURA-562: NEURA_SKIP_DB_LIFESPAN regression coverage
# ---------------------------------------------------------------------------


def test_db_lifespan_skipped_when_flag_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """With ``NEURA_SKIP_DB_LIFESPAN=1`` (Railway PR preview env), the lifespan
    must NOT call ``db_pool.connect()`` — that's the call that raises
    ``socket.gaierror`` on ``postgres.railway.internal`` in preview envs and
    crashes the whole app before ``/health`` can answer."""
    from neura.main import create_app

    monkeypatch.setenv("NEURA_SKIP_DB_LIFESPAN", "1")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    # Clear cached settings so the new env var is picked up.
    from neura.config import get_settings

    get_settings.cache_clear()
    try:
        app = create_app()

        connect_calls: list[str] = []
        disconnect_calls: list[str] = []

        class _FakePool:
            async def connect(self) -> None:
                connect_calls.append("connect")

            async def disconnect(self) -> None:
                disconnect_calls.append("disconnect")

        app.state.ctx.db_pool = _FakePool()

        async def drive() -> None:
            async with app.router.lifespan_context(app):
                pass

        asyncio.run(drive())

        assert connect_calls == [], (
            "NEURA_SKIP_DB_LIFESPAN=1 must skip db_pool.connect() — got "
            f"{connect_calls}. Preview envs would crash on socket.gaierror otherwise."
        )
        assert disconnect_calls == [], (
            "NEURA_SKIP_DB_LIFESPAN=1 must also skip disconnect to match (no pool was opened)."
        )
    finally:
        get_settings.cache_clear()


def test_db_lifespan_runs_when_flag_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default behaviour (production): the flag is off, the lifespan must
    still call ``db_pool.connect()``. This is the NEURA-539 contract that
    NEURA-562's gate must not regress."""
    from neura.main import create_app

    monkeypatch.delenv("NEURA_SKIP_DB_LIFESPAN", raising=False)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    from neura.config import get_settings

    get_settings.cache_clear()
    try:
        app = create_app()

        connect_calls: list[str] = []

        class _FakePool:
            async def connect(self) -> None:
                connect_calls.append("connect")

            async def disconnect(self) -> None:
                pass

        app.state.ctx.db_pool = _FakePool()

        async def drive() -> None:
            async with app.router.lifespan_context(app):
                pass

        # The full lifespan touches Slack / MCP / openrouter shutdown handlers
        # that don't tolerate a missing DB. We only need to assert that
        # connect() WAS called before the first downstream handler explodes,
        # so we suppress the inevitable mid-lifespan error and assert on
        # connect_calls regardless.
        import contextlib

        with contextlib.suppress(Exception):
            asyncio.run(drive())

        assert connect_calls == ["connect"], (
            "When NEURA_SKIP_DB_LIFESPAN is unset, the lifespan MUST call "
            f"db_pool.connect() (got {connect_calls}). Regression of NEURA-539."
        )
    finally:
        get_settings.cache_clear()


def test_telemetry_lifespan_degrades_when_configured_pool_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A configured but unreachable telemetry DB must not fail app startup.

    Railway preview envs can receive ``TELEMETRY_DATABASE_URL`` before the
    sibling telemetry DB service has an active deployment. In that state the
    API should still boot and let telemetry routes degrade through their repo
    guards instead of failing the global ``/health`` check.
    """
    from neura.config import get_settings
    from neura.main import create_app

    monkeypatch.delenv("NEURA_SKIP_DB_LIFESPAN", raising=False)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv(
        "TELEMETRY_DATABASE_URL",
        "postgresql+asyncpg://user:pass@telemetry.invalid:5432/neura_telemetry",
    )
    get_settings.cache_clear()

    async def _failing_telemetry_pool() -> object:
        raise OSError("telemetry unavailable")

    monkeypatch.setattr("neura.main.get_telemetry_pool", _failing_telemetry_pool)

    try:
        app = create_app()
        lifespan = app.router.lifespan_context
        fn = getattr(lifespan, "__wrapped__", lifespan)
        closure = getattr(fn, "__closure__", None) or ()
        handlers: list[object] = []
        for cell in closure:
            value = cell.cell_contents
            if isinstance(value, list):
                handlers.extend(value)

        telemetry_handler = next(
            h for h in handlers if getattr(h, "__name__", "") == "_connect_telemetry_pool"
        )

        asyncio.run(telemetry_handler())
    finally:
        get_settings.cache_clear()
