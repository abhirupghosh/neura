"""Startup readiness of native-session finalize/cleanup: logged once, never fatal."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from structlog.testing import capture_logs

from neura.sessions import readiness

KEY = Fernet.generate_key().decode("ascii")
R2 = {
    "R2_ENDPOINT_URL": "https://r2.example.test",
    "R2_ACCESS_KEY_ID": "synthetic-access",
    "R2_SECRET_ACCESS_KEY": "synthetic-secret",
}


def settings(**overrides):
    values = {
        "SESSION_STATE_ENCRYPTION_KEY": KEY,
        "SESSION_FINALIZE_ASYNC": True,
        "SESSION_OBJECT_CLEANUP_ENABLED": True,
        **R2,
        **overrides,
    }
    return SimpleNamespace(**values)


@pytest.fixture(autouse=True)
def fresh_reports(monkeypatch):
    monkeypatch.setattr(readiness, "_REPORTED", {})


@pytest.mark.parametrize(
    "overrides,problems",
    [
        ({}, []),
        ({"SESSION_STATE_ENCRYPTION_KEY": ""}, ["session_state_key_missing"]),
        ({"SESSION_STATE_ENCRYPTION_KEY": "not-a-fernet-key"}, ["session_state_key_invalid"]),
        ({"R2_SECRET_ACCESS_KEY": ""}, ["object_storage_unconfigured"]),
        (
            {"SESSION_STATE_ENCRYPTION_KEY": "", "R2_ENDPOINT_URL": ""},
            ["session_state_key_missing", "object_storage_unconfigured"],
        ),
    ],
)
def test_check_reports_constant_problem_codes(overrides, problems) -> None:
    result = readiness.check_native_session_readiness(settings(**overrides), process="api")
    assert list(result.problems) == problems
    assert result.health() == {"status": "degraded" if problems else "ok", "problems": problems}


def test_database_unavailable_is_a_problem() -> None:
    result = readiness.check_native_session_readiness(
        settings(), process="worker", database_ready=False
    )
    assert result.problems == ("database_unavailable",)


def test_degraded_logs_one_error_event_without_key_material() -> None:
    with capture_logs() as logs:
        first = readiness.report_native_session_readiness(
            settings(SESSION_STATE_ENCRYPTION_KEY=""), process="worker"
        )
        again = readiness.report_native_session_readiness(
            settings(SESSION_STATE_ENCRYPTION_KEY=""), process="worker"
        )
    assert first == again and first.status == "degraded"
    assert [entry["event"] for entry in logs] == ["native_session.readiness.degraded"]
    assert logs[0]["log_level"] == "error"
    assert logs[0]["problems"] == ["session_state_key_missing"]
    assert readiness.reported_readiness("worker") == first


def test_ready_logs_a_fingerprint_never_the_key() -> None:
    with capture_logs() as logs:
        result = readiness.report_native_session_readiness(settings(), process="api")
    assert result.status == "ok"
    assert logs[0]["event"] == "native_session.readiness.ok"
    fingerprint = logs[0]["key_fingerprint"]
    assert fingerprint == readiness.key_fingerprint(KEY) and len(fingerprint) == 12
    assert KEY not in json.dumps(logs) and KEY[:12] not in json.dumps(logs)
    # Same key on API and worker -> same fingerprint; a different key differs.
    other = Fernet.generate_key().decode("ascii")
    assert readiness.key_fingerprint(other) != fingerprint
    # The public health body carries no fingerprint, bucket or endpoint.
    assert "fingerprint" not in json.dumps(result.health())


def test_report_never_raises(monkeypatch) -> None:
    def broken(*_args, **_kwargs):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(readiness, "check_native_session_readiness", broken)
    with capture_logs() as logs:
        assert readiness.report_native_session_readiness(settings(), process="api") is None
    assert logs[0]["event"] == "native_session.readiness.check_failed"


async def test_worker_startup_reports_and_never_fails(monkeypatch) -> None:
    from neura.queue import worker

    monkeypatch.setattr(worker, "get_settings", lambda: settings(SESSION_STATE_ENCRYPTION_KEY=""))
    monkeypatch.setattr(worker, "_is_database_configured", lambda _settings: False)
    ctx: dict = {}
    await worker._on_startup(ctx)
    result = readiness.reported_readiness("worker")
    assert result is not None
    assert set(result.problems) == {"session_state_key_missing", "database_unavailable"}

    def broken(*_args, **_kwargs):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(readiness, "report_native_session_readiness", broken)
    await worker._on_startup({})  # still never raises


def test_worker_health_stays_ok_and_carries_the_component() -> None:
    from neura.queue import run_worker

    assert json.loads(run_worker._health_body()) == {"status": "ok"}
    readiness.report_native_session_readiness(
        settings(SESSION_STATE_ENCRYPTION_KEY=""), process="worker"
    )
    assert json.loads(run_worker._health_body()) == {
        "status": "ok",
        "components": {
            "native_sessions": {
                "status": "degraded",
                "problems": ["session_state_key_missing"],
            }
        },
    }


def test_api_health_stays_200_ok_with_a_degraded_component() -> None:
    from fastapi.testclient import TestClient

    from neura.main import app

    http = TestClient(app)
    ctx = app.state.ctx
    previous = getattr(ctx, "native_session_readiness", None)
    try:
        ctx.native_session_readiness = readiness.check_native_session_readiness(
            settings(SESSION_STATE_ENCRYPTION_KEY="", R2_ENDPOINT_URL=""), process="api"
        )
        response = http.get("/health")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "components": {
                "native_sessions": {
                    "status": "degraded",
                    "problems": ["session_state_key_missing", "object_storage_unconfigured"],
                }
            },
        }
    finally:
        ctx.native_session_readiness = previous


def test_bootstrap_records_api_readiness_without_failing(monkeypatch) -> None:
    """The API builds its readiness from the same Settings the service uses."""
    from neura import bootstrap
    from neura.config import Settings

    calls = []

    def fake_report(settings_obj, *, process, database_ready):
        calls.append((process, settings_obj.SESSION_STATE_ENCRYPTION_KEY, database_ready))
        return "readiness-sentinel"

    monkeypatch.setattr(readiness, "report_native_session_readiness", fake_report)
    monkeypatch.setattr(bootstrap, "_is_database_configured", lambda _settings: True)
    config = Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="ci-test-secret",
        SESSION_STATE_ENCRYPTION_KEY=KEY,
        POSTGRES_HOST="127.0.0.1",
        POSTGRES_PORT=1,
        DB_CONNECT_MAX_ATTEMPTS=1,
    )
    ctx = bootstrap.create_app_context(config)
    assert ctx.native_session_readiness == "readiness-sentinel"
    assert calls == [("api", KEY, ctx.employee_sessions_service is not None)]
