"""Tests for the ``POST /automations/tick`` endpoint (HMAC-auth)."""

from __future__ import annotations

import hashlib
import hmac
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.config import get_settings
from neura.server.api_automations import automations_tick_router


def _signature(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _build_app(
    *,
    automation_repo: object,
    run_repo: object,
    queue_manager: object,
) -> FastAPI:
    app = FastAPI()
    app.include_router(automations_tick_router)
    app.state.ctx = SimpleNamespace(
        automation_repo=automation_repo,
        automation_run_repo=run_repo,
        queue_manager=queue_manager,
    )
    return app


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def _enable_automations(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_TICK_SECRET", "tick-secret")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class TestTickFeatureFlag:
    def test_503_when_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AUTOMATIONS_ENABLED", "false")
        monkeypatch.setenv("AUTOMATIONS_TICK_SECRET", "tick-secret")
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        get_settings.cache_clear()

        app = _build_app(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
        )
        client = TestClient(app)
        resp = client.post(
            "/automations/tick",
            content=b"",
            headers={"X-Automations-Tick-Signature": _signature(b"", "tick-secret")},
        )
        assert resp.status_code == 503

    def test_503_when_secret_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
        monkeypatch.setenv("AUTOMATIONS_TICK_SECRET", "")
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        get_settings.cache_clear()

        app = _build_app(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
        )
        client = TestClient(app)
        resp = client.post(
            "/automations/tick",
            content=b"",
            headers={"X-Automations-Tick-Signature": "sha256=anything"},
        )
        assert resp.status_code == 503


class TestTickAuth:
    def test_missing_signature_returns_401(self, _enable_automations) -> None:
        app = _build_app(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
        )
        client = TestClient(app)
        resp = client.post("/automations/tick", content=b"")
        assert resp.status_code == 401
        assert "Missing tick signature" in resp.text

    def test_wrong_signature_returns_401(self, _enable_automations) -> None:
        app = _build_app(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
        )
        client = TestClient(app)
        resp = client.post(
            "/automations/tick",
            content=b"",
            headers={"X-Automations-Tick-Signature": "sha256=deadbeef"},
        )
        assert resp.status_code == 401
        assert "Invalid tick signature" in resp.text

    def test_signature_must_have_sha256_prefix(self, _enable_automations) -> None:
        body = b""
        # Send the bare hex without the ``sha256=`` prefix.
        bare = hmac.new(b"tick-secret", body, hashlib.sha256).hexdigest()
        app = _build_app(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
        )
        client = TestClient(app)
        resp = client.post(
            "/automations/tick",
            content=body,
            headers={"X-Automations-Tick-Signature": bare},
        )
        assert resp.status_code == 401


def _fake_claim(rows: list[dict]) -> AsyncMock:
    """Return an AsyncMock simulating ``claim_due_and_advance``.

    The real repo invokes ``advance_fn`` on each row in a transaction;
    rows whose advance raises are skipped. The fake mimics that
    behaviour against the in-memory ``rows`` list.
    """

    async def _impl(now, advance_fn, limit=100):  # noqa: ARG001
        claimed: list[dict] = []
        for row in rows:
            try:
                advance_fn(row)
            except Exception:  # noqa: BLE001 - mirrors real repo per-row tolerance
                continue
            claimed.append(row)
        return claimed

    mock = AsyncMock(side_effect=_impl)
    return mock


class TestTickSuccess:
    def test_no_due_rows_returns_zero_counts(self, _enable_automations) -> None:
        auto_repo = AsyncMock()
        auto_repo.claim_due_and_advance = _fake_claim([])
        run_repo = AsyncMock()
        queue = AsyncMock()
        app = _build_app(automation_repo=auto_repo, run_repo=run_repo, queue_manager=queue)
        client = TestClient(app)
        body = b""
        resp = client.post(
            "/automations/tick",
            content=body,
            headers={"X-Automations-Tick-Signature": _signature(body, "tick-secret")},
        )
        assert resp.status_code == 200
        assert resp.json() == {"enqueued": 0, "skipped_conflict": 0, "fan_out_parents": 0}

    def test_enqueues_due_rows(self, _enable_automations) -> None:
        auto_repo = AsyncMock()
        due_row = {
            "id": "auto-1",
            "schedule_cron": "0 9 * * *",
            "schedule_tz": "UTC",
            "inputs": {"repos": ["a/b"]},
        }
        auto_repo.claim_due_and_advance = _fake_claim([due_row])
        run_repo = AsyncMock()
        run_repo.create = AsyncMock(return_value={"id": "run-1"})
        queue = AsyncMock()
        queue.enqueue_automation_run = AsyncMock(return_value="job-1")
        app = _build_app(automation_repo=auto_repo, run_repo=run_repo, queue_manager=queue)
        client = TestClient(app)
        body = b""
        resp = client.post(
            "/automations/tick",
            content=body,
            headers={"X-Automations-Tick-Signature": _signature(body, "tick-secret")},
        )
        assert resp.status_code == 200
        payload = resp.json()
        assert payload == {"enqueued": 1, "skipped_conflict": 0, "fan_out_parents": 0}
        queue.enqueue_automation_run.assert_awaited_once_with("run-1")
        auto_repo.claim_due_and_advance.assert_awaited_once()

    def test_conflict_run_reports_skipped(self, _enable_automations) -> None:
        """A duplicate-row tick (ON CONFLICT DO NOTHING) is counted as skipped, not error."""
        auto_repo = AsyncMock()
        due_row = {
            "id": "auto-2",
            "schedule_cron": "0 9 * * *",
            "schedule_tz": "UTC",
            "inputs": {},
        }
        auto_repo.claim_due_and_advance = _fake_claim([due_row])
        run_repo = AsyncMock()
        # Conflict → create returns None.
        run_repo.create = AsyncMock(return_value=None)
        queue = AsyncMock()
        queue.enqueue_automation_run = AsyncMock()
        app = _build_app(automation_repo=auto_repo, run_repo=run_repo, queue_manager=queue)
        client = TestClient(app)
        body = b""
        resp = client.post(
            "/automations/tick",
            content=body,
            headers={"X-Automations-Tick-Signature": _signature(body, "tick-secret")},
        )
        assert resp.status_code == 200
        assert resp.json() == {"enqueued": 0, "skipped_conflict": 1, "fan_out_parents": 0}
        queue.enqueue_automation_run.assert_not_awaited()

    def test_bad_schedule_skipped_per_row(self, _enable_automations) -> None:
        """A single row with an invalid cron must not poison the whole tick."""
        auto_repo = AsyncMock()
        rows = [
            {
                "id": "auto-bad",
                "schedule_cron": "not a cron",
                "schedule_tz": "UTC",
                "inputs": {},
            },
            {
                "id": "auto-good",
                "schedule_cron": "0 9 * * *",
                "schedule_tz": "UTC",
                "inputs": {},
            },
        ]
        auto_repo.claim_due_and_advance = _fake_claim(rows)
        run_repo = AsyncMock()
        run_repo.create = AsyncMock(return_value={"id": "run-good"})
        queue = AsyncMock()
        queue.enqueue_automation_run = AsyncMock(return_value="j")
        app = _build_app(automation_repo=auto_repo, run_repo=run_repo, queue_manager=queue)
        client = TestClient(app)
        body = b""
        resp = client.post(
            "/automations/tick",
            content=body,
            headers={"X-Automations-Tick-Signature": _signature(body, "tick-secret")},
        )
        assert resp.status_code == 200
        # Only the good row gets enqueued.
        assert resp.json()["enqueued"] == 1

    def test_signature_validated_against_full_body(self, _enable_automations) -> None:
        """The body content participates in the HMAC — different bodies fail differently."""
        auto_repo = AsyncMock()
        auto_repo.claim_due_and_advance = _fake_claim([])
        run_repo = AsyncMock()
        queue = AsyncMock()
        app = _build_app(automation_repo=auto_repo, run_repo=run_repo, queue_manager=queue)
        client = TestClient(app)

        # Signature for an empty body, sent with a non-empty body → 401.
        body = b'{"unexpected": "payload"}'
        wrong_sig = _signature(b"", "tick-secret")
        resp = client.post(
            "/automations/tick",
            content=body,
            headers={"X-Automations-Tick-Signature": wrong_sig},
        )
        assert resp.status_code == 401

        # Correct signature for the same body → 200.
        right_sig = _signature(body, "tick-secret")
        resp = client.post(
            "/automations/tick",
            content=body,
            headers={"X-Automations-Tick-Signature": right_sig},
        )
        assert resp.status_code == 200
