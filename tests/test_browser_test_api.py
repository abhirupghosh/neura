"""Tests for browser test API endpoints."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from neura.server.api_browser_tests import (
    _build_test_config,
    _complete_run,
    _credentials,
    _runs,
    _tests,
    browser_test_router,
)


@pytest.fixture(autouse=True)
def _clear_stores() -> None:
    """Reset in-memory stores between tests."""
    from neura.server.api_auth import get_rate_limiter

    _tests.clear()
    _runs.clear()
    _credentials.clear()
    get_rate_limiter().reset()
    yield
    _tests.clear()
    _runs.clear()
    _credentials.clear()
    get_rate_limiter().reset()


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client() -> TestClient:
    return _authed_browser_test_client()


def _plain_browser_test_client() -> TestClient:
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(browser_test_router)
    return TestClient(app)


def _authed_browser_test_client(user_id: str = "user-1") -> TestClient:
    from fastapi import FastAPI

    from neura.server.api_auth import rate_limit_dependency

    app = FastAPI()

    async def add_user(request: Request) -> str:
        request.state.user = SimpleNamespace(id=user_id)
        return ""

    app.dependency_overrides[rate_limit_dependency] = add_user
    app.include_router(browser_test_router)
    return TestClient(app)


class TestBrowserTestCRUD:
    def test_create_test_without_user_returns_401(self) -> None:
        resp = _plain_browser_test_client().post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )

        assert resp.status_code == 401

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

    def test_list_tests_filters_to_authenticated_user(self) -> None:
        user_1 = _authed_browser_test_client("user-1")
        user_2 = _authed_browser_test_client("user-2")
        user_1.post(
            "/api/browser-tests",
            json={"name": "User 1", "target_url": "https://a.com", "instructions": "go"},
        )
        user_2.post(
            "/api/browser-tests",
            json={"name": "User 2", "target_url": "https://b.com", "instructions": "go"},
        )

        resp = user_1.get("/api/browser-tests")

        assert resp.status_code == 200
        assert [item["name"] for item in resp.json()] == ["User 1"]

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

    def test_get_test_rejects_non_owner(self) -> None:
        owner = _authed_browser_test_client("user-1")
        other = _authed_browser_test_client("user-2")
        create = owner.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )

        resp = other.get(f"/api/browser-tests/{create.json()['id']}")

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

    def test_delete_test_rejects_non_owner(self) -> None:
        owner = _authed_browser_test_client("user-1")
        other = _authed_browser_test_client("user-2")
        create = owner.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )

        resp = other.delete(f"/api/browser-tests/{create.json()['id']}")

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

    def test_trigger_run_copies_existing_test_project_id(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        _tests[test_id]["project_id"] = "project-1"

        resp = client.post(f"/api/browser-tests/{test_id}/run")

        assert resp.status_code == 201
        data = resp.json()
        assert data["project_id"] == "project-1"
        assert _runs[data["id"]]["project_id"] == "project-1"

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

    def test_get_run_rejects_non_owner(self) -> None:
        owner = _authed_browser_test_client("user-1")
        other = _authed_browser_test_client("user-2")
        create = owner.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        run_resp = owner.post(f"/api/browser-tests/{create.json()['id']}/run")

        resp = other.get(f"/api/browser-tests/runs/{run_resp.json()['id']}")

        assert resp.status_code == 404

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

    def test_artifact_routes_reject_non_owner(self) -> None:
        owner = _authed_browser_test_client("user-1")
        other = _authed_browser_test_client("user-2")
        create = owner.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        run_resp = owner.post(f"/api/browser-tests/{create.json()['id']}/run")
        run_id = run_resp.json()["id"]
        _runs[run_id]["video_path"] = "/tmp/browser-artifacts/recording.webm"
        _runs[run_id]["screenshots_json"] = json.dumps(["/tmp/browser-artifacts/final.png"])

        video = other.get(f"/api/browser-tests/runs/{run_id}/video")
        screenshot = other.get(f"/api/browser-tests/runs/{run_id}/screenshots/0")

        assert video.status_code == 404
        assert screenshot.status_code == 404


class TestBrowserTestCredentials:
    def test_create_credential(self, client: TestClient) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        authed_client = _authed_browser_test_client()
        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            resp = authed_client.post(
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

    def test_create_credential_tracks_authenticated_user(self) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        authed_client = _authed_browser_test_client()
        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            resp = authed_client.post(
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
        assert data["created_by"] == "user-1"
        assert _credentials[data["id"]]["user_id"] == "user-1"
        assert _credentials[data["id"]]["created_by"] == "user-1"

    def test_create_credential_without_user_returns_401(self, client: TestClient) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        unauth_client = _plain_browser_test_client()
        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            resp = unauth_client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Test Cred",
                    "domain": "example.com",
                    "username": "user@test.com",
                    "password": "secret",
                },
            )
        assert resp.status_code == 401

    def test_create_credential_without_key_returns_400(self, client: TestClient) -> None:
        from neura.config import Settings

        authed_client = _authed_browser_test_client()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY="",
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            resp = authed_client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Cred",
                    "domain": "example.com",
                    "username": "u",
                    "password": "p",
                },
            )
        assert resp.status_code == 400
        assert "not configured" in resp.json()["detail"].lower()

    def test_list_credentials(self, client: TestClient) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        authed_client = _authed_browser_test_client()
        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            authed_client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Cred1",
                    "domain": "a.com",
                    "username": "u",
                    "password": "p",
                },
            )
            authed_client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Cred2",
                    "domain": "b.com",
                    "username": "u",
                    "password": "p",
                },
            )
        resp = authed_client.get("/api/browser-tests/credentials")
        assert resp.status_code == 200
        assert resp.json()["count"] == 2

    def test_list_credentials_filters_to_authenticated_user(self) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        user_1 = _authed_browser_test_client("user-1")
        user_2 = _authed_browser_test_client("user-2")
        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            user_1.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "User 1",
                    "domain": "a.com",
                    "username": "u",
                    "password": "p",
                },
            )
            user_2.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "User 2",
                    "domain": "b.com",
                    "username": "u",
                    "password": "p",
                },
            )

        resp = user_1.get("/api/browser-tests/credentials")
        assert resp.status_code == 200
        assert resp.json()["count"] == 1
        assert resp.json()["credentials"][0]["name"] == "User 1"

    def test_delete_credential(self, client: TestClient) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        authed_client = _authed_browser_test_client()
        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            create = authed_client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Cred1",
                    "domain": "a.com",
                    "username": "u",
                    "password": "p",
                },
            )
        cred_id = create.json()["id"]
        resp = authed_client.delete(f"/api/browser-tests/credentials/{cred_id}")
        assert resp.status_code == 204

    def test_delete_credential_not_found(self, client: TestClient) -> None:
        resp = _authed_browser_test_client().delete("/api/browser-tests/credentials/nonexistent")
        assert resp.status_code == 404

    def test_delete_credential_rejects_non_owner(self) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        owner_client = _authed_browser_test_client("user-1")
        other_client = _authed_browser_test_client("user-2")
        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            create = owner_client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Cred1",
                    "domain": "a.com",
                    "username": "u",
                    "password": "p",
                },
            )
        cred_id = create.json()["id"]

        resp = other_client.delete(f"/api/browser-tests/credentials/{cred_id}")
        assert resp.status_code == 404

    def test_create_test_rejects_other_users_credential(self) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        owner_client = _authed_browser_test_client("user-1")
        other_client = _authed_browser_test_client("user-2")
        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            create = owner_client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Cred1",
                    "domain": "a.com",
                    "username": "u",
                    "password": "p",
                },
            )
        cred_id = create.json()["id"]

        resp = other_client.post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://a.com",
                "instructions": "go",
                "credential_id": cred_id,
            },
        )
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

    def test_webhook_trigger_requires_authenticated_user(self) -> None:
        _tests["test-1"] = {
            "id": "test-1",
            "name": "T1",
            "target_url": "https://app.example.com/dashboard",
            "instructions": "go",
            "created_by": "user-1",
            "tags_json": "[]",
        }

        resp = _plain_browser_test_client().post(
            "/api/browser-tests/webhook/trigger",
            json={"domain": "app.example.com", "source": "vercel"},
        )

        assert resp.status_code == 401

    def test_webhook_trigger_filters_to_authenticated_user(self) -> None:
        user_1 = _authed_browser_test_client("user-1")
        user_2 = _authed_browser_test_client("user-2")
        user_1.post(
            "/api/browser-tests",
            json={
                "name": "User 1",
                "target_url": "https://app.example.com/dashboard",
                "instructions": "go",
            },
        )
        user_2.post(
            "/api/browser-tests",
            json={
                "name": "User 2",
                "target_url": "https://app.example.com/settings",
                "instructions": "go",
            },
        )

        resp = user_1.post(
            "/api/browser-tests/webhook/trigger",
            json={"domain": "app.example.com", "source": "vercel"},
        )

        assert resp.status_code == 200
        assert resp.json()["matched_tests"] == 1
        run_id = resp.json()["triggered_runs"][0]
        assert _runs[run_id]["test_id"] == next(
            test_id for test_id, test in _tests.items() if test["name"] == "User 1"
        )

    def test_webhook_trigger_copies_existing_test_project_id(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://app.example.com/dashboard",
                "instructions": "go",
            },
        )
        test_id = create.json()["id"]
        _tests[test_id]["project_id"] = "project-1"

        resp = client.post(
            "/api/browser-tests/webhook/trigger",
            json={"domain": "app.example.com", "source": "vercel"},
        )

        assert resp.status_code == 200
        run_id = resp.json()["triggered_runs"][0]
        assert _runs[run_id]["project_id"] == "project-1"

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


class TestArqDispatch:
    """Tests verifying that trigger endpoints enqueue ArQ jobs when a queue is available."""

    @pytest.fixture
    def queue_client(self) -> TestClient:
        """Client with a mocked QueueManager in app state."""
        from dataclasses import dataclass

        from fastapi import FastAPI

        from neura.server.api_auth import rate_limit_dependency

        @dataclass
        class FakeCtx:
            queue_manager: AsyncMock
            browser_test_repo: None = None
            browser_test_run_repo: None = None
            browser_test_credential_repo: None = None

        app = FastAPI()

        async def add_user(request: Request) -> str:
            request.state.user = SimpleNamespace(id="user-1")
            return ""

        app.dependency_overrides[rate_limit_dependency] = add_user
        app.include_router(browser_test_router)
        app.state.ctx = FakeCtx(queue_manager=AsyncMock())
        app.state.ctx.queue_manager.enqueue_job = AsyncMock(return_value="job-1")
        return TestClient(app)

    def test_trigger_run_enqueues_job(self, queue_client: TestClient) -> None:
        create = queue_client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        resp = queue_client.post(f"/api/browser-tests/{test_id}/run")
        assert resp.status_code == 201

        qm = queue_client.app.state.ctx.queue_manager
        qm.enqueue_job.assert_called_once()
        call_kwargs = qm.enqueue_job.call_args
        assert call_kwargs[0][0] == "execute_browser_test"
        assert call_kwargs[1]["run_id"] == resp.json()["id"]
        assert "test_config" in call_kwargs[1]

    def test_trigger_run_includes_credentials_in_config(self, queue_client: TestClient) -> None:
        from cryptography.fernet import Fernet

        from neura.config import Settings

        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
        )
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            cred_resp = queue_client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "Cred1",
                    "domain": "a.com",
                    "username": "u",
                    "password": "p",
                },
            )
        cred_id = cred_resp.json()["id"]

        create = queue_client.post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://a.com",
                "instructions": "go",
                "credential_id": cred_id,
            },
        )
        test_id = create.json()["id"]
        queue_client.post(f"/api/browser-tests/{test_id}/run")

        qm = queue_client.app.state.ctx.queue_manager
        test_config = qm.enqueue_job.call_args[1]["test_config"]
        assert "credential" in test_config
        assert "username_encrypted" in test_config["credential"]

    def test_webhook_trigger_enqueues_jobs(self, queue_client: TestClient) -> None:
        queue_client.post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://app.example.com/dash",
                "instructions": "go",
            },
        )
        resp = queue_client.post(
            "/api/browser-tests/webhook/trigger",
            json={"domain": "app.example.com", "source": "vercel"},
        )
        assert resp.status_code == 200
        assert resp.json()["matched_tests"] == 1

        qm = queue_client.app.state.ctx.queue_manager
        qm.enqueue_job.assert_called_once()
        assert qm.enqueue_job.call_args[0][0] == "execute_browser_test"

    def test_webhook_trigger_strips_unowned_credential_id(
        self,
        queue_client: TestClient,
    ) -> None:
        _credentials["cred-other"] = {
            "id": "cred-other",
            "user_id": "user-2",
            "created_by": "user-2",
            "username_encrypted": "enc_u",
            "password_encrypted": "enc_p",
        }
        _tests["legacy-test"] = {
            "id": "legacy-test",
            "name": "Legacy Test",
            "target_url": "https://app.example.com/dash",
            "instructions": "go",
            "credential_id": "cred-other",
            "created_by": "user-1",
            "tags_json": "[]",
            "status": "active",
            "created_at": None,
            "updated_at": None,
        }

        resp = queue_client.post(
            "/api/browser-tests/webhook/trigger",
            json={"domain": "app.example.com", "source": "vercel"},
        )

        assert resp.status_code == 200
        qm = queue_client.app.state.ctx.queue_manager
        test_config = qm.enqueue_job.call_args[1]["test_config"]
        assert "credential_id" not in test_config
        assert "credential" not in test_config


class TestBuildTestConfig:
    """Tests for _build_test_config helper."""

    def test_no_credential(self) -> None:
        test = {"id": "t1", "name": "T1", "target_url": "https://a.com"}
        config = _build_test_config(test)
        assert "credential" not in config

    def test_with_credential(self) -> None:
        _credentials["c1"] = {
            "id": "c1",
            "username_encrypted": "enc_u",
            "password_encrypted": "enc_p",
        }
        test = {
            "id": "t1",
            "name": "T1",
            "target_url": "https://a.com",
            "credential_id": "c1",
        }
        config = _build_test_config(test)
        assert config["credential"]["id"] == "c1"

    def test_missing_credential(self) -> None:
        test = {
            "id": "t1",
            "name": "T1",
            "target_url": "https://a.com",
            "credential_id": "nonexistent",
        }
        config = _build_test_config(test)
        assert "credential" not in config


class TestCompleteRun:
    """Tests for _complete_run helper."""

    def test_updates_run_record(self) -> None:
        _runs["r1"] = {"id": "r1", "test_id": "t1", "status": "pending"}
        result = {
            "status": "passed",
            "duration_ms": 1234,
            "video_path": "/tmp/v.webm",
            "screenshots": ["/tmp/s1.png"],
            "report": {"result": "passed"},
        }
        _complete_run("r1", result)

        assert _runs["r1"]["status"] == "passed"
        assert _runs["r1"]["duration_ms"] == 1234
        assert _runs["r1"]["video_path"] == "/tmp/v.webm"
        assert json.loads(_runs["r1"]["screenshots_json"]) == ["/tmp/s1.png"]
        assert json.loads(_runs["r1"]["report_json"])["result"] == "passed"
        assert _runs["r1"]["completed_at"] is not None

    def test_handles_errored_result(self) -> None:
        _runs["r2"] = {"id": "r2", "test_id": "t1", "status": "pending"}
        result = {"status": "errored", "error": "browser crashed"}
        _complete_run("r2", result)

        assert _runs["r2"]["status"] == "errored"
        assert _runs["r2"]["error_message"] == "browser crashed"

    def test_noop_for_missing_run(self) -> None:
        # Should not raise
        _complete_run("nonexistent", {"status": "passed"})


class TestEndToEnd:
    """End-to-end tests: create test → trigger run → execute → verify results."""

    def test_full_flow_without_credentials(self, client: TestClient) -> None:
        """Create test, trigger run, simulate execution, verify results via API."""
        from neura.agents.providers.base import SessionHandle, SessionStatus

        # 1. Create a test
        create_resp = client.post(
            "/api/browser-tests",
            json={
                "name": "Dashboard Check",
                "target_url": "https://app.example.com",
                "instructions": "Navigate to dashboard\nCheck status widget",
                "assertions": ['contains "Welcome"', 'url contains "/dashboard"'],
                "tags": ["smoke"],
            },
        )
        assert create_resp.status_code == 201
        test_id = create_resp.json()["id"]

        # 2. Trigger a run
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        assert run_resp.status_code == 201
        run_id = run_resp.json()["id"]
        assert run_resp.json()["status"] == "pending"

        # 3. Simulate executor (what the ArQ worker would do)
        handle = SessionHandle(
            session_id=run_id,
            provider="browser-test",
            status=SessionStatus.COMPLETED,
            metadata={
                "video_path": "/tmp/browser-artifacts/recording.webm",
                "screenshots": ["/tmp/browser-artifacts/final.png"],
                "report": {
                    "result": "passed",
                    "target_url": "https://app.example.com",
                    "assertions": [
                        {"assertion": 'contains "Welcome"', "passed": True},
                        {"assertion": 'url contains "/dashboard"', "passed": True},
                    ],
                },
            },
        )
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(return_value=handle)

        from neura.browser.executor import execute_browser_test
        from neura.config import Settings

        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            AGENT_BROWSER_PATH="/usr/bin/agent-browser",
        )

        test_config = _build_test_config(_tests[test_id])

        import asyncio

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch(
                "neura.browser.executor.BrowserTestProvider",
                return_value=mock_provider,
            ),
        ):
            result = asyncio.run(execute_browser_test({}, run_id=run_id, test_config=test_config))

        # 4. Apply results (what the worker callback does)
        _complete_run(run_id, result)

        # 5. Verify via API
        get_resp = client.get(f"/api/browser-tests/runs/{run_id}")
        assert get_resp.status_code == 200
        data = get_resp.json()
        assert data["status"] == "passed"
        assert data["duration_ms"] is not None
        assert data["video_path"] == "/tmp/browser-artifacts/recording.webm"
        assert data["screenshots"] == ["/tmp/browser-artifacts/final.png"]
        assert data["report"]["result"] == "passed"
        assert len(data["report"]["assertions"]) == 2

        # Verify in run history
        history_resp = client.get(f"/api/browser-tests/{test_id}/runs")
        assert history_resp.json()["count"] == 1
        assert history_resp.json()["runs"][0]["status"] == "passed"

    def test_full_flow_with_credentials(self, client: TestClient) -> None:
        """Create credential, create test with credential, trigger, execute, verify."""
        from cryptography.fernet import Fernet

        from neura.agents.providers.base import SessionHandle, SessionStatus
        from neura.browser.executor import execute_browser_test
        from neura.config import Settings

        key = Fernet.generate_key().decode()
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            BROWSER_TEST_ENCRYPTION_KEY=key,
            AGENT_BROWSER_PATH="/usr/bin/agent-browser",
        )
        authed_client = _authed_browser_test_client()

        # 1. Create credential
        with patch("neura.browser.crypto.get_settings", return_value=settings):
            cred_resp = authed_client.post(
                "/api/browser-tests/credentials",
                json={
                    "name": "App Login",
                    "domain": "app.example.com",
                    "username": "admin@example.com",
                    "password": "s3cret!",
                },
            )
        assert cred_resp.status_code == 201
        cred_id = cred_resp.json()["id"]

        # 2. Create test with credential
        create_resp = authed_client.post(
            "/api/browser-tests",
            json={
                "name": "Authenticated Flow",
                "target_url": "https://app.example.com/admin",
                "instructions": "Navigate to admin panel",
                "assertions": ['contains "Admin Dashboard"'],
                "credential_id": cred_id,
            },
        )
        test_id = create_resp.json()["id"]

        # 3. Trigger run
        run_resp = authed_client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]

        # 4. Build config and verify credential is included
        test_config = _build_test_config(_tests[test_id])
        assert "credential" in test_config
        assert "username_encrypted" in test_config["credential"]

        # 5. Execute with mocked provider
        handle = SessionHandle(
            session_id=run_id,
            provider="browser-test",
            status=SessionStatus.COMPLETED,
            metadata={
                "video_path": "",
                "screenshots": [],
                "report": {"result": "passed"},
            },
        )
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(return_value=handle)

        import asyncio

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.crypto.get_settings", return_value=settings),
            patch(
                "neura.browser.executor.BrowserTestProvider",
                return_value=mock_provider,
            ),
        ):
            result = asyncio.run(execute_browser_test({}, run_id=run_id, test_config=test_config))

        assert result["status"] == "passed"

        # Verify credentials were decrypted and passed to provider
        call_args = mock_provider.start_session.call_args
        task = call_args[0][0]
        desc = json.loads(task.description)
        assert desc["credentials"]["username"] == "admin@example.com"
        assert desc["credentials"]["password"] == "s3cret!"

        # 6. Complete and verify
        _complete_run(run_id, result)
        get_resp = client.get(f"/api/browser-tests/runs/{run_id}")
        assert get_resp.json()["status"] == "passed"

    def test_full_flow_with_execution_error(self, client: TestClient) -> None:
        """Verify errored runs are properly stored and retrievable."""
        from neura.browser.executor import execute_browser_test
        from neura.config import Settings
        from neura.errors import BrowserTestError

        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test",
            AGENT_BROWSER_PATH="/usr/bin/agent-browser",
        )

        # 1. Create test and trigger run
        create_resp = client.post(
            "/api/browser-tests",
            json={
                "name": "Failing Test",
                "target_url": "https://broken.example.com",
                "instructions": "Try to load page",
            },
        )
        test_id = create_resp.json()["id"]
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]

        # 2. Execute — provider throws BrowserTestError
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(side_effect=BrowserTestError("Page failed to load"))

        import asyncio

        test_config = _build_test_config(_tests[test_id])
        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch(
                "neura.browser.executor.BrowserTestProvider",
                return_value=mock_provider,
            ),
        ):
            result = asyncio.run(execute_browser_test({}, run_id=run_id, test_config=test_config))

        assert result["status"] == "errored"

        # 3. Complete and verify
        _complete_run(run_id, result)
        get_resp = client.get(f"/api/browser-tests/runs/{run_id}")
        data = get_resp.json()
        assert data["status"] == "errored"
        assert "Page failed to load" in data["error_message"]
        assert data["duration_ms"] is not None

    def test_webhook_trigger_creates_dispatchable_runs(self, client: TestClient) -> None:
        """Webhook creates runs that can be executed and completed."""
        # 1. Create tests for a domain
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
            json={
                "name": "T2",
                "target_url": "https://app.example.com/settings",
                "instructions": "go",
            },
        )

        # 2. Trigger via webhook
        resp = client.post(
            "/api/browser-tests/webhook/trigger",
            json={"domain": "app.example.com", "source": "vercel"},
        )
        assert resp.json()["matched_tests"] == 2
        run_ids = resp.json()["triggered_runs"]
        assert len(run_ids) == 2

        # 3. Complete each run with results
        for run_id in run_ids:
            _complete_run(
                run_id,
                {
                    "status": "passed",
                    "duration_ms": 500,
                    "report": {"result": "passed"},
                },
            )

        # 4. Verify all runs are completed
        for run_id in run_ids:
            get_resp = client.get(f"/api/browser-tests/runs/{run_id}")
            assert get_resp.json()["status"] == "passed"
            assert get_resp.json()["trigger"] == "webhook"
            assert get_resp.json()["trigger_source"] == "vercel"


class TestValidationEdgeCases:
    """Tests for input validation and security checks."""

    @pytest.fixture
    def client(self) -> TestClient:
        return _authed_browser_test_client()

    def test_invalid_url_scheme_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "ftp://bad.com", "instructions": "go"},
        )
        assert resp.status_code == 422

    def test_url_without_hostname_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "http://", "instructions": "go"},
        )
        assert resp.status_code == 422

    def test_timeout_zero_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://a.com",
                "instructions": "go",
                "timeout_seconds": 0,
            },
        )
        assert resp.status_code == 422

    def test_timeout_negative_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://a.com",
                "instructions": "go",
                "timeout_seconds": -5,
            },
        )
        assert resp.status_code == 422

    def test_timeout_exceeds_max_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://a.com",
                "instructions": "go",
                "timeout_seconds": 601,
            },
        )
        assert resp.status_code == 422

    def test_timeout_max_accepted(self, client: TestClient) -> None:
        resp = client.post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://a.com",
                "instructions": "go",
                "timeout_seconds": 600,
            },
        )
        assert resp.status_code == 201

    def test_invalid_credential_id_on_create(self, client: TestClient) -> None:
        resp = _authed_browser_test_client().post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://a.com",
                "instructions": "go",
                "credential_id": "nonexistent",
            },
        )
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Credential not found"

    def test_invalid_credential_id_on_update(self, client: TestClient) -> None:
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        resp = _authed_browser_test_client().put(
            f"/api/browser-tests/{test_id}",
            json={
                "name": "T1",
                "target_url": "https://a.com",
                "instructions": "go",
                "credential_id": "nonexistent",
            },
        )
        assert resp.status_code == 404

    def test_webhook_exact_domain_no_substring_match(self, client: TestClient) -> None:
        """Webhook domain matching should NOT match substrings."""
        client.post(
            "/api/browser-tests",
            json={
                "name": "T1",
                "target_url": "https://myexample.com/dashboard",
                "instructions": "go",
            },
        )
        resp = client.post(
            "/api/browser-tests/webhook/trigger",
            json={"domain": "example.com"},
        )
        assert resp.json()["matched_tests"] == 0

    def test_path_traversal_blocked_for_video(self, client: TestClient) -> None:
        """Video endpoint should reject paths outside artifacts directory."""
        # Create a test and run with a crafted video_path
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]

        # Inject a malicious path into the run record
        _runs[run_id]["video_path"] = "/etc/passwd"
        resp = client.get(f"/api/browser-tests/runs/{run_id}/video")
        assert resp.status_code == 403

    def test_path_traversal_blocked_for_screenshot(self, client: TestClient) -> None:
        """Screenshot endpoint should reject paths outside artifacts directory."""
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]

        _runs[run_id]["screenshots_json"] = json.dumps(["/etc/shadow"])
        resp = client.get(f"/api/browser-tests/runs/{run_id}/screenshots/0")
        assert resp.status_code == 403

    def test_sibling_directory_attack_blocked(self, client: TestClient) -> None:
        """Path traversal via sibling directory name should be blocked."""
        create = client.post(
            "/api/browser-tests",
            json={"name": "T1", "target_url": "https://a.com", "instructions": "go"},
        )
        test_id = create.json()["id"]
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]

        # Sibling directory attack: browser-artifacts-evil shares prefix
        _runs[run_id]["video_path"] = "/tmp/neura-work/browser-artifacts-evil/secret"
        resp = client.get(f"/api/browser-tests/runs/{run_id}/video")
        assert resp.status_code == 403
