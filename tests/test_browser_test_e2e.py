"""End-to-end tests for browser testing flow.

These tests require:
- agent-browser CLI installed and on PATH (or AGENT_BROWSER_PATH set)
- Redis running at localhost:6379
- Network access to https://example.com

Run with:  uv run pytest tests/test_browser_test_e2e.py -v
Skip with: uv run pytest -m "not e2e"
"""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
import redis
from starlette.testclient import TestClient

# Skip entire module if agent-browser is not available
AGENT_BROWSER_PATH = os.environ.get(
    "AGENT_BROWSER_PATH",
    os.path.expanduser("~/bin/agent-browser"),
)
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379")

_skip_reason = ""
if not shutil.which(AGENT_BROWSER_PATH) and not Path(AGENT_BROWSER_PATH).is_file():
    _skip_reason = f"agent-browser not found at {AGENT_BROWSER_PATH}"
else:
    try:
        _r = redis.Redis.from_url(REDIS_URL)
        _r.ping()
    except Exception:
        _skip_reason = f"Redis not reachable at {REDIS_URL}"

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(bool(_skip_reason), reason=_skip_reason),
]


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Set required env vars for the test."""
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("REDIS_URL", REDIS_URL)
    monkeypatch.setenv("AGENT_BROWSER_PATH", AGENT_BROWSER_PATH)
    monkeypatch.setenv("BROWSER_TEST_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("WORK_DIR", str(tmp_path))
    monkeypatch.setenv("BARE_CLONE_PATH", str(tmp_path / "bare"))
    monkeypatch.setenv("WORKTREES_PATH", str(tmp_path / "worktrees"))
    monkeypatch.setenv("MYSQL_PASSWORD", "")
    (tmp_path / "artifacts").mkdir()


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    """Create a test client with the browser test router."""
    from fastapi import FastAPI

    from neura.server.api_auth import get_rate_limiter
    from neura.server.api_browser_tests import (
        _credentials,
        _runs,
        _tests,
        browser_test_router,
    )

    # Clear shared in-memory stores and rate limiter to avoid cross-test pollution
    _tests.clear()
    _runs.clear()
    _credentials.clear()
    get_rate_limiter().reset()

    app = FastAPI()
    app.include_router(browser_test_router)
    with TestClient(app) as c:
        yield c


def _run_executor(run_id: str, test_config: dict[str, Any]) -> dict[str, Any]:
    """Run the browser test executor directly (bypasses ArQ queue)."""
    from neura.browser.executor import execute_browser_test

    return asyncio.run(execute_browser_test({}, run_id=run_id, test_config=test_config))


class TestBrowserTestE2E:
    """Full end-to-end browser test lifecycle."""

    def test_create_run_and_execute_pass(self, client: TestClient) -> None:
        """Create test, trigger run, execute directly, verify passed."""
        # 1. Create test
        create_resp = client.post(
            "/api/browser-tests",
            json={
                "name": "E2E example.com",
                "target_url": "https://example.com",
                "instructions": "snapshot",
                "assertions": [
                    "contains:Example Domain",
                    "url contains:example.com",
                ],
                "timeout_seconds": 60,
            },
        )
        assert create_resp.status_code == 201
        test_data = create_resp.json()
        test_id = test_data["id"]
        assert test_data["name"] == "E2E example.com"
        assert test_data["target_url"] == "https://example.com"

        # 2. Trigger run via API
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        assert run_resp.status_code == 201
        run_data = run_resp.json()
        run_id = run_data["id"]
        assert run_data["status"] == "pending"

        # 3. Execute directly (simulates what the ArQ worker does)
        test_config = {
            "id": test_id,
            "name": test_data["name"],
            "target_url": test_data["target_url"],
            "instructions": test_data["instructions"],
            "assertions_json": '["contains:Example Domain", "url contains:example.com"]',
            "timeout_seconds": 60,
        }
        result = _run_executor(run_id, test_config)

        # 4. Verify result
        assert result["status"] == "passed", f"Expected passed, got: {result}"
        assert result["run_id"] == run_id
        assert result.get("duration_ms", 0) > 0

        # 5. Verify artifacts
        assert result.get("video_path", "").endswith("recording.webm")
        assert Path(result["video_path"]).is_file()
        screenshots = result.get("screenshots", [])
        assert len(screenshots) >= 1
        for s in screenshots:
            assert Path(s).is_file()

        # 6. Verify report
        report = result.get("report", {})
        assert report["target_url"] == "https://example.com"
        assert len(report["assertions"]) == 2
        assert all(a["passed"] for a in report["assertions"])

    def test_failed_assertion(self, client: TestClient) -> None:
        """A test with a false assertion should return status=failed."""
        create_resp = client.post(
            "/api/browser-tests",
            json={
                "name": "E2E fail check",
                "target_url": "https://example.com",
                "instructions": "snapshot",
                "assertions": ["contains:This text does not exist on example.com"],
                "timeout_seconds": 60,
            },
        )
        assert create_resp.status_code == 201
        test_data = create_resp.json()
        test_id = test_data["id"]

        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]

        result = _run_executor(
            run_id,
            {
                "id": test_id,
                "name": "E2E fail check",
                "target_url": "https://example.com",
                "instructions": "snapshot",
                "assertions_json": '["contains:This text does not exist on example.com"]',
                "timeout_seconds": 60,
            },
        )

        assert result["status"] == "failed"
        report = result.get("report", {})
        assert report["assertions"][0]["passed"] is False

    def test_list_and_get_test(self, client: TestClient) -> None:
        """CRUD: create, list, get by ID, delete."""
        create_resp = client.post(
            "/api/browser-tests",
            json={
                "name": "CRUD test",
                "target_url": "https://example.com",
                "instructions": "snapshot",
                "timeout_seconds": 30,
            },
        )
        test_id = create_resp.json()["id"]

        # List
        list_resp = client.get("/api/browser-tests")
        assert list_resp.status_code == 200
        ids = [t["id"] for t in list_resp.json()]
        assert test_id in ids

        # Get
        get_resp = client.get(f"/api/browser-tests/{test_id}")
        assert get_resp.status_code == 200
        assert get_resp.json()["name"] == "CRUD test"

        # Delete
        del_resp = client.delete(f"/api/browser-tests/{test_id}")
        assert del_resp.status_code == 204

        # Verify deleted
        get_resp2 = client.get(f"/api/browser-tests/{test_id}")
        assert get_resp2.status_code == 404

    def test_credential_lifecycle(self, client: TestClient) -> None:
        """Create, list, and delete a credential."""
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        os.environ["BROWSER_TEST_ENCRYPTION_KEY"] = key

        create_resp = client.post(
            "/api/browser-tests/credentials",
            json={
                "name": "test-cred",
                "domain": "example.com",
                "username": "user@test.com",
                "password": "secret123",
            },
        )
        assert create_resp.status_code == 201
        cred = create_resp.json()
        cred_id = cred["id"]
        assert cred["name"] == "test-cred"
        assert cred["domain"] == "example.com"
        assert "password" not in cred
        assert "password_encrypted" not in cred

        # List
        list_resp = client.get("/api/browser-tests/credentials")
        assert list_resp.status_code == 200
        assert list_resp.json()["count"] >= 1

        # Delete
        del_resp = client.delete(f"/api/browser-tests/credentials/{cred_id}")
        assert del_resp.status_code == 204

    def test_run_history(self, client: TestClient) -> None:
        """Verify run history endpoint returns runs."""
        create_resp = client.post(
            "/api/browser-tests",
            json={
                "name": "History test",
                "target_url": "https://example.com",
                "instructions": "snapshot",
                "timeout_seconds": 30,
            },
        )
        test_id = create_resp.json()["id"]

        # Trigger a run
        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        assert run_resp.status_code == 201
        run_id = run_resp.json()["id"]

        # Check run history
        history_resp = client.get(f"/api/browser-tests/{test_id}/runs")
        assert history_resp.status_code == 200
        history = history_resp.json()
        assert history["count"] >= 1
        run_ids = [r["id"] for r in history["runs"]]
        assert run_id in run_ids

    def test_video_and_screenshot_serving(self, client: TestClient) -> None:
        """Verify video and screenshot artifact endpoints serve files."""
        from neura.server.api_browser_tests import _complete_run

        create_resp = client.post(
            "/api/browser-tests",
            json={
                "name": "Artifact test",
                "target_url": "https://example.com",
                "instructions": "snapshot",
                "timeout_seconds": 60,
            },
        )
        test_id = create_resp.json()["id"]

        run_resp = client.post(f"/api/browser-tests/{test_id}/run")
        run_id = run_resp.json()["id"]

        # Execute directly
        result = _run_executor(
            run_id,
            {
                "id": test_id,
                "name": "Artifact test",
                "target_url": "https://example.com",
                "instructions": "snapshot",
                "assertions_json": "[]",
                "timeout_seconds": 60,
            },
        )

        # Update in-memory run with results
        _complete_run(run_id, result)

        # Video endpoint
        video_resp = client.get(f"/api/browser-tests/runs/{run_id}/video")
        assert video_resp.status_code == 200
        assert video_resp.headers["content-type"] == "video/webm"
        assert len(video_resp.content) > 0

        # Screenshot endpoint
        screenshots = result.get("screenshots", [])
        if screenshots:
            ss_resp = client.get(f"/api/browser-tests/runs/{run_id}/screenshots/0")
            assert ss_resp.status_code == 200
            assert ss_resp.headers["content-type"] == "image/png"
            assert len(ss_resp.content) > 0
