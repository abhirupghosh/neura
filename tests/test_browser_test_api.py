"""Tests for browser test API endpoints."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from neura.server.api_browser_tests import (
    _credentials,
    _runs,
    _tests,
    browser_test_router,
)


@pytest.fixture(autouse=True)
def _clear_stores() -> None:
    """Reset in-memory stores between tests."""
    _tests.clear()
    _runs.clear()
    _credentials.clear()
    yield
    _tests.clear()
    _runs.clear()
    _credentials.clear()


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client() -> TestClient:
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(browser_test_router)
    return TestClient(app)


class TestBrowserTestCRUD:
    def test_create_test(self, client: TestClient) -> None:
        resp = client.post(
            "/api/browser-tests",
            json={
                "name": "Login Test",
                "target_url": "https://example.com/login",
                "instructions": "Click login\nEnter credentials",
                "assertions": ['contains "Dashboard"'],
                "tags": ["smoke"],
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["name"] == "Login Test"
        assert data["target_url"] == "https://example.com/login"
        assert data["assertions"] == ['contains "Dashboard"']
        assert data["tags"] == ["smoke"]

    def test_list_tests(self, client: TestClient) -> None:
        client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        client.post(
            "/api/browser-tests",
            json={"name": "T2", "target_url": "https://b.com", "instructions": "go"},
        )
        resp = client.get("/api/browser-tests")
        assert resp.status_code == 200
        assert len(resp.json()) == 2

    def test_list_tests_filter_by_tag(self, client: TestClient) -> None:
        client.post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://a.com",
                "instructions": "go",
                "tags": ["smoke"],
            },
        )
        client.post(
            "/api/browser-tests",
            json={"name": "T2", "target_url": "https://b.com", "instructions": "go"},
        )
        resp = client.get("/api/browser-tests?tag=smoke")
        assert len(resp.json()) == 1
        assert resp.json()[0]["name"] == "T1"

    def test_get_test(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        resp = client.get(f"/api/browser-tests/{test_id}")
        assert resp.status_code == 200
        assert resp.json()["name"] == "T1"

    def test_get_test_not_found(self, client: TestClient) -> None:
        resp = client.get("/api/browser-tests/nonexistent")
        assert resp.status_code == 404

    def test_update_test(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        resp = client.put(
            f"/api/browser-tests/{test_id}",
            json={"name": "T1 Updated", "target_url": "https://b.com", "instructions": "stop"},
        )
        assert resp.status_code == 200
        assert resp.json()["name"] == "T1 Updated"
        assert resp.json()["target_url"] == "https://b.com"

    def test_delete_test(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        resp = client.delete(f"/api/browser-tests/{test_id}")
        assert resp.status_code == 204
        assert client.get(f"/api/browser-tests/{test_id}").status_code == 404

    def test_delete_test_not_found(self, client: TestClient) -> None:
        resp = client.delete("/api/browser-tests/nonexistent")
        assert resp.status_code == 404


class TestBrowserTestRuns:
    def test_trigger_run(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        resp = client.post(f"/api/browser-tests/{test_id}/run")
        assert resp.status_code == 201
        data = resp.json()
        assert data["test_id"] == test_id
        assert data["status"] == "pending"
        assert data["trigger"] == "manual"

    def test_trigger_run_not_found(self, client: TestClient) -> None:
        resp = client.post("/api/browser-tests/nonexistent/run")
        assert resp.status_code == 404

    def test_list_runs(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        client.post(f"/api/browser-tests/{test_id}/run")
        client.post(f"/api/browser-tests/{test_id}/run")
        resp = client.get(f"/api/browser-tests/{test_id}/runs")
        assert resp.status_code == 200
        assert resp.json()["count"] == 2

    def test_get_run(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]
        resp = client.get(f"/api/browser-tests/runs/{run_id}")
        assert resp.status_code == 200
        assert resp.json()["id"] == run_id

    def test_cancel_run(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]
        resp = client.post(f"/api/browser-tests/runs/{run_id}/cancel")
        assert resp.status_code == 200
        assert resp.json()["status"] == "cancelled"

    def test_cancel_run_already_completed(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]
        # Manually set status to passed
        _runs[run_id]["status"] = "passed"
        resp = client.post(f"/api/browser-tests/runs/{run_id}/cancel")
        assert resp.status_code == 400

    def test_video_not_found(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]
        resp = client.get(f"/api/browser-tests/runs/{run_id}/video")
        assert resp.status_code == 404

    def test_screenshot_not_found(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]
        resp = client.get(f"/api/browser-tests/runs/{run_id}/screenshots/0")
        assert resp.status_code == 404


class TestBrowserTestCredentials:
    def test_create_credential(self, client: TestClient) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            resp = client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Test Cred",
                    "domain": "example.com",
                    "username": "user@test.com",
                    "password": "secret",
                },
            )
        assert resp.status_code == 201
        data = resp.json()
        assert data["name"] == "Test Cred"
        assert data["domain"] == "example.com"
        # No secrets in response
        assert "username" not in data
        assert "password" not in data

    def test_list_credentials(self, client: TestClient) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Cred1",
                    "domain": "a.com",
                    "username": "u",
                    "password": "p",
                },
            )
            client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Cred2",
                    "domain": "b.com",
                    "username": "u",
                    "password": "p",
                },
            )
        resp = client.get("/api/browser-tests/credentials")
        assert resp.status_code == 200
        assert resp.json()["count"] == 2

    def test_delete_credential(self, client: TestClient) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            create = client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Cred1",
                    "domain": "a.com",
                    "username": "u",
                    "password": "p",
                },
            )
        cred_id = create.json()["id"]
        resp = client.delete(f"/api/browser-tests/credentials/{cred_id}")
        assert resp.status_code == 204

    def test_delete_credential_not_found(self, client: TestClient) -> None:
        resp = client.delete("/api/browser-tests/credentials/nonexistent")
        assert resp.status_code == 404


class TestWebhookTrigger:
    def test_webhook_triggers_matching_tests(self, client: TestClient) -> None:
        client.post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://app.example.com/dashboard",
                "instructions": "go",
            },
        )
        client.post(
            "/api/browser-tests",
            json={"name": "T2", "target_url": "https://other.com", "instructions": "go"},
        )
        resp = client.post(
            "/api/browser-tests/webhook/trigger",
            json={"domain": "app.example.com", "source": "vercel"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["matched_tests"] == 1
        assert len(data["triggered_runs"]) == 1

    def test_webhook_no_matches(self, client: TestClient) -> None:
        client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://other.com", "instructions": "go"},
        )
        resp = client.post(
            "/api/browser-tests/webhook/trigger",
            json={"domain": "app.example.com"},
        )
        assert resp.status_code == 200
        assert resp.json()["matched_tests"] == 0
