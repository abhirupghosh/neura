"""Browser test execution job for the arq worker."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog

from neura.agents.providers.base import CodingTask
from neura.agents.providers.browser_test_provider import BrowserTestProvider
from neura.config import get_settings
from neura.errors import BrowserTestError, CredentialDecryptionError
from neura.llm_usage import LLMUsage
from neura.observability.langfuse import (
    cost_details_from_llm_usage,
    end_langfuse_observation,
    get_langfuse_client,
    start_langfuse_observation,
    update_langfuse_observation,
    usage_details_from_llm_usage,
)

logger = structlog.get_logger(__name__)


def _credential_owner_id(credential: dict[str, Any]) -> str:
    return str(credential.get("user_id") or credential.get("created_by") or "")


def _credential_belongs_to_test(credential: dict[str, Any], test_config: dict[str, Any]) -> bool:
    test_owner_id = str(test_config.get("created_by") or test_config.get("user_id") or "")
    return bool(test_owner_id and _credential_owner_id(credential) == test_owner_id)


def _build_translation_prompt(
    target_url: str,
    credentials: dict[str, str] | None = None,
) -> str:
    """Build the system prompt that teaches the LLM about agent-browser CLI commands."""
    cred_note = ""
    if credentials:
        cred_note = (
            "\nCredentials are handled automatically — do NOT include "
            "fill commands for username/password login fields."
        )

    return f"""\
You are a browser test automation translator. Convert natural-language
instructions into agent-browser CLI commands (one per line).

The browser is already open at: {target_url}{cred_note}

Available commands:
  open <url>              — navigate to URL
  click <selector>        — click an element (CSS selector or text match)
  fill <selector> <value> — type into an input field
  press Enter             — press a keyboard key
  wait <ms>               — wait for milliseconds
  snapshot                — capture page accessibility tree
  screenshot <path>       — save screenshot
  scroll down/up          — scroll the page
  back / forward          — browser navigation
  reload                  — refresh page
  hover <selector>        — hover over element
  select <selector> <val> — select dropdown option

Selector tips:
  - Use text content: click "Sign In", click "Submit"
  - Use CSS: fill input[name=email] user@test.com
  - Use placeholder: fill [placeholder="Search"] query

Rules:
  - Output ONLY valid CLI commands, one per line
  - No explanations, no comments, no markdown fencing
  - Use wait 2000 between navigation actions
  - For clicking links/buttons, use their visible text
"""


async def _translate_instructions(
    instructions: str,
    target_url: str,
    credentials: dict[str, str] | None = None,
) -> str:
    """Translate natural-language browser test instructions into agent-browser CLI commands."""
    settings = get_settings()
    api_key = settings.OPENROUTER_API_KEY
    model = settings.DEFAULT_AGENT_MODEL

    if not api_key:
        logger.warning("browser_test.no_api_key_for_translation")
        return instructions

    system_prompt = _build_translation_prompt(target_url, credentials)
    observation = start_langfuse_observation(
        get_langfuse_client(),
        name="neura.browser_test.translate_instructions",
        as_type="generation",
        input={
            "system": system_prompt,
            "instructions": instructions,
            "target_url": target_url,
            "has_credentials": credentials is not None,
        },
        model=model,
        model_parameters={"temperature": 0.0},
        metadata={"source": "browser_test"},
    )

    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            resp = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": instructions},
                    ],
                    "temperature": 0.0,
                },
                headers={"Authorization": f"Bearer {api_key}"},
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            update_langfuse_observation(
                observation,
                level="ERROR",
                status_message=str(exc),
                output={"error": str(exc)},
            )
            end_langfuse_observation(observation)
            raise

    translated = data["choices"][0]["message"]["content"].strip()
    # Strip markdown fencing if the LLM wraps in ```
    if translated.startswith("```"):
        lines = translated.split("\n")
        translated = "\n".join(line for line in lines if not line.startswith("```"))

    logger.info(
        "browser_test.instructions_translated",
        original=instructions[:200],
        translated=translated[:200],
    )
    usage = LLMUsage.from_openrouter_response(data)
    update_langfuse_observation(
        observation,
        output={"translated": translated, "response": data},
        usage_details=usage_details_from_llm_usage(usage),
        cost_details=cost_details_from_llm_usage(usage),
    )
    end_langfuse_observation(observation)
    return translated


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
            loaded = await cred_repo.get(test_config["credential_id"])
            if loaded and _credential_belongs_to_test(loaded, test_config):
                credential_data = loaded
            elif loaded:
                logger.warning(
                    "browser_test.credential_owner_mismatch",
                    credential_id=test_config["credential_id"],
                    created_by=test_config.get("created_by", ""),
                )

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

    # Translate NL instructions → CLI commands
    raw_instructions = test_config.get("instructions", "")
    try:
        translated_instructions = await _translate_instructions(
            raw_instructions,
            target_url=test_config.get("target_url", "about:blank"),
            credentials=credentials,
        )
    except Exception:
        logger.warning("browser_test.translation_failed", run_id=run_id)
        translated_instructions = raw_instructions

    # Build the task config as JSON for the provider
    task_desc = json.dumps(
        {
            "target_url": test_config.get("target_url", "about:blank"),
            "instructions": translated_instructions,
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
