"""Browser test execution job for the arq worker."""

from __future__ import annotations

import json
import time
from typing import Any

import structlog

from neura.agents.providers.base import CodingTask
from neura.agents.providers.browser_test_provider import BrowserTestProvider
from neura.config import get_settings
from neura.errors import BrowserTestError, CredentialDecryptionError

logger = structlog.get_logger(__name__)


async def execute_browser_test(
    ctx: dict[str, Any],
    *,
    run_id: str,
    test_config: dict[str, Any],
) -> dict[str, Any]:
    """ArQ job function: execute a single browser test run.

    Args:
        ctx: arq worker context.
        run_id: UUID of the browser_test_runs row.
        test_config: Dict with keys matching the browser_tests table columns,
            plus an optional ``credential`` dict with encrypted fields.
    """
    settings = get_settings()
    provider = BrowserTestProvider(
        browser_path=settings.AGENT_BROWSER_PATH,
        artifacts_dir=str(settings.BROWSER_TEST_ARTIFACTS_DIR),
    )

    # Decrypt credentials if present
    credentials: dict[str, str] | None = None
    credential_data = test_config.get("credential")
    if credential_data:
        try:
            from neura.browser.crypto import decrypt

            credentials = {
                "username": decrypt(credential_data["username_encrypted"]),
                "password": decrypt(credential_data["password_encrypted"]),
            }
        except CredentialDecryptionError:
            logger.error("browser_test.credential_decrypt_failed", run_id=run_id)
            return {
                "run_id": run_id,
                "status": "errored",
                "error": "Failed to decrypt credentials",
            }

    # Build the task config as JSON for the provider
    task_desc = json.dumps({
        "target_url": test_config.get("target_url", "about:blank"),
        "instructions": test_config.get("instructions", ""),
        "assertions": json.loads(test_config.get("assertions_json", "[]") or "[]"),
        "credentials": credentials,
        "timeout_seconds": test_config.get("timeout_seconds", 120),
        "viewport_width": test_config.get("viewport_width", 1280),
        "viewport_height": test_config.get("viewport_height", 720),
    })

    task = CodingTask(
        task_id=run_id,
        title=test_config.get("name", "Browser Test"),
        description=task_desc,
    )

    start_time = time.monotonic()
    try:
        handle = await provider.start_session(task, str(settings.BROWSER_TEST_ARTIFACTS_DIR))

        duration_ms = int((time.monotonic() - start_time) * 1000)
        report = handle.metadata.get("report", {})
        status = "passed" if report.get("result") == "passed" else "failed"

        return {
            "run_id": run_id,
            "status": status,
            "duration_ms": duration_ms,
            "video_path": handle.metadata.get("video_path", ""),
            "screenshots": handle.metadata.get("screenshots", []),
            "report": report,
        }

    except BrowserTestError as exc:
        duration_ms = int((time.monotonic() - start_time) * 1000)
        logger.error("browser_test.execution_failed", run_id=run_id, error=str(exc))
        return {
            "run_id": run_id,
            "status": "errored",
            "duration_ms": duration_ms,
            "error": str(exc),
        }
    except Exception as exc:
        duration_ms = int((time.monotonic() - start_time) * 1000)
        logger.exception("browser_test.unexpected_error", run_id=run_id)
        return {
            "run_id": run_id,
            "status": "errored",
            "duration_ms": duration_ms,
            "error": f"Unexpected error: {exc}",
        }
