"""Browser test execution job for the arq worker."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

import structlog

from neura.agents.providers.base import CodingTask
from neura.agents.providers.browser_test_provider import BrowserTestProvider
from neura.config import get_settings
from neura.errors import BrowserTestError, CredentialDecryptionError

logger = structlog.get_logger(__name__)


async def _resolve_credentials(
    ctx: dict[str, Any],
    test_config: dict[str, Any],
) -> dict[str, str] | None:
    """Resolve and decrypt credentials for a browser test.

    Checks ``test_config["credential"]`` first (pre-fetched encrypted data).
    Falls back to looking up ``test_config["credential_id"]`` from the
    credential repository in *ctx* if available.
    """
    from neura.browser.crypto import decrypt

    credential_data = test_config.get("credential")

    # If no inline credential, look up by credential_id from DB repo
    if not credential_data and test_config.get("credential_id"):
        cred_repo = ctx.get("browser_test_credential_repo")
        if cred_repo:
            credential_data = await cred_repo.get(test_config["credential_id"])

    if not credential_data:
        return None

    return {
        "username": decrypt(credential_data["username_encrypted"]),
        "password": decrypt(credential_data["password_encrypted"]),
    }


async def _persist_result(
    ctx: dict[str, Any],
    run_id: str,
    result: dict[str, Any],
) -> None:
    """Persist execution results to the run repository if available in *ctx*."""
    run_repo = ctx.get("browser_test_run_repo")
    if not run_repo:
        return

    await run_repo.update_status(
        run_id,
        result["status"],
        duration_ms=result.get("duration_ms"),
        video_path=result.get("video_path", ""),
        screenshots_json=json.dumps(result.get("screenshots", [])),
        report_json=json.dumps(result.get("report", {})),
        error_message=result.get("error", ""),
        completed_at=datetime.now(UTC),
    )


async def execute_browser_test(
    ctx: dict[str, Any],
    *,
    run_id: str,
    test_config: dict[str, Any],
) -> dict[str, Any]:
    """ArQ job function: execute a single browser test run.

    Args:
        ctx: arq worker context.  May contain ``browser_test_run_repo`` and
            ``browser_test_credential_repo`` for DB persistence / lookup.
        run_id: UUID of the browser_test_runs row.
        test_config: Dict with keys matching the browser_tests table columns,
            plus an optional ``credential`` dict with encrypted fields.
    """
    settings = get_settings()
    provider = BrowserTestProvider(
        browser_path=settings.AGENT_BROWSER_PATH,
        artifacts_dir=str(settings.BROWSER_TEST_ARTIFACTS_DIR),
    )

    # Mark as running if repo available
    run_repo = ctx.get("browser_test_run_repo")
    if run_repo:
        await run_repo.update_status(run_id, "running", started_at=datetime.now(UTC))

    # Decrypt credentials if present (inline or via credential_id lookup)
    credentials: dict[str, str] | None = None
    try:
        credentials = await _resolve_credentials(ctx, test_config)
    except CredentialDecryptionError:
        logger.error("browser_test.credential_decrypt_failed", run_id=run_id)
        result: dict[str, Any] = {
            "run_id": run_id,
            "status": "errored",
            "error": "Failed to decrypt credentials",
        }
        await _persist_result(ctx, run_id, result)
        return result

    # Build the task config as JSON for the provider
    task_desc = json.dumps(
        {
            "target_url": test_config.get("target_url", "about:blank"),
            "instructions": test_config.get("instructions", ""),
            "assertions": json.loads(test_config.get("assertions_json", "[]") or "[]"),
            "credentials": credentials,
            "timeout_seconds": test_config.get("timeout_seconds", 120),
            "viewport_width": test_config.get("viewport_width", 1280),
            "viewport_height": test_config.get("viewport_height", 720),
        }
    )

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

        result = {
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
        result = {
            "run_id": run_id,
            "status": "errored",
            "duration_ms": duration_ms,
            "error": str(exc),
        }
    except Exception as exc:
        duration_ms = int((time.monotonic() - start_time) * 1000)
        logger.exception("browser_test.unexpected_error", run_id=run_id)
        result = {
            "run_id": run_id,
            "status": "errored",
            "duration_ms": duration_ms,
            "error": f"Unexpected error: {exc}",
        }

    await _persist_result(ctx, run_id, result)
    return result
