"""``POST /api/telemetry/coach/prompt`` — real-time prompt coach (project 033).

Called by the ``UserPromptSubmit`` hook shipped in agent-skills, once per human prompt. The server
scores the prompt with jev (:data:`neura.telemetry.prompt_coach.COACH_QUESTIONS`) under a hard
``COACH_BUDGET_MS`` budget and logs one ``telemetry_prompt_coach_events`` row per call — prompt
hash + length only, never the text.

Response contract:

* ``COACH_MODE=log_only`` (default): ``{"logged": bool, "mode": "log_only", "evaluated": bool}``.
  Never carries ``additional_context``, so the hook cannot change agent behaviour.
* ``COACH_MODE=nudge`` (disabled): may add ``additional_context`` built from missing criteria.

Trivial prompts (slash commands, <= 3 words) are logged as ``skipped`` without calling jev. A jev
timeout or failure is logged as ``timeout`` / ``error`` and answered ``evaluated: false``.
"""

from __future__ import annotations

import asyncio
from time import perf_counter
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from neura.config import get_settings
from neura.db.repositories.telemetry_prompt_coach_repo import CoachEventInput
from neura.server.api_auth import _rate_limit_key, api_auth_dependency, get_rate_limiter
from neura.server.api_telemetry import _ctx, _user_id
from neura.telemetry.jev import JevClient, JevResult, safe_error
from neura.telemetry.jev_questions import spec_score
from neura.telemetry.prompt_coach import (
    COACH_QUESTIONS,
    build_nudge,
    prompt_hash,
    skip_reason,
)

log = structlog.get_logger(__name__)

#: Time kept back from the jev call for the log write and response.
_LOG_RESERVE_S = 0.15
_MIN_LOG_S = 0.05


async def coach_rate_limit_dependency(
    request: Request, token: str = Depends(api_auth_dependency)
) -> str:
    """Same per-user window as the strict limiter, but its own bucket.

    The coach hook fires on every prompt; sharing the bucket with daemon event uploads would let a
    catch-up upload starve coach calls (and vice versa).
    """
    key = f"coach:{_rate_limit_key(request, token)}"
    if not get_rate_limiter().is_allowed(key):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    return token


prompt_coach_router = APIRouter(
    prefix="/api/telemetry/coach",
    tags=["telemetry"],
    dependencies=[Depends(coach_rate_limit_dependency), Depends(api_auth_dependency)],
)


class CoachPromptRequest(BaseModel):
    tool: str = Field(..., min_length=1, max_length=32)
    session_external_id: str | None = Field(None, max_length=255)
    cwd: str | None = Field(None, max_length=4096)
    repo: str | None = Field(None, max_length=255)
    prompt_text: str = Field(..., max_length=200_000)
    client_ts: str | None = Field(None, max_length=64)
    hook_version: str | None = Field(None, max_length=64)


class CoachPromptResponse(BaseModel):
    logged: bool
    mode: str
    evaluated: bool
    additional_context: str | None = None


def _coach_jev(request: Request) -> JevClient | None:
    """A single-attempt jev client sized for the coach budget, cached on the app."""
    override = getattr(_ctx(request), "coach_jev_client", None)
    if override is not None:
        return override
    state = request.app.state
    if hasattr(state, "coach_jev_client"):
        return state.coach_jev_client
    settings = get_settings()
    client: JevClient | None = None
    if settings.JEV_ENABLED and settings.AI_GATEWAY_API_KEY:
        client = JevClient(
            settings.AI_GATEWAY_API_KEY,
            model=settings.JEV_MODEL,
            timeout=settings.COACH_JEV_TIMEOUT_MS / 1000,
            max_attempts=1,
        )
    state.coach_jev_client = client
    return client


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) else None


@prompt_coach_router.post(
    "/prompt",
    response_model=CoachPromptResponse,
    response_model_exclude_none=True,
    summary="Score one human prompt with jev and log it (log-only by default).",
)
async def coach_prompt(body: CoachPromptRequest, request: Request) -> CoachPromptResponse:
    started = perf_counter()
    user_id = _user_id(request)
    settings = get_settings()
    mode = settings.COACH_MODE
    budget_s = settings.COACH_BUDGET_MS / 1000

    ev = CoachEventInput(
        user_id=user_id,
        tool=body.tool,
        session_external_id=body.session_external_id,
        repo=body.repo,
        prompt_hash=prompt_hash(body.prompt_text),
        prompt_chars=len(body.prompt_text),
        status="skipped",
        mode=mode,
        hook_version=body.hook_version,
    )
    evaluated = False
    nudge: str | None = None

    reason = skip_reason(body.prompt_text)
    jev = None if reason else _coach_jev(request)
    if reason:
        ev.answers = {"skip_reason": reason}
    elif jev is None:
        ev.status = "disabled"
    else:
        ev.question_set = COACH_QUESTIONS.key
        jev_timeout = min(settings.COACH_JEV_TIMEOUT_MS / 1000, budget_s - _LOG_RESERVE_S)
        try:
            result: JevResult = await asyncio.wait_for(
                jev.evaluate(body.prompt_text, COACH_QUESTIONS), timeout=max(jev_timeout, 0.01)
            )
        except TimeoutError:
            ev.status = "timeout"
        except Exception as exc:  # noqa: BLE001 — the coach must never fail the hook
            ev.status = "error"
            log.warning("prompt_coach.jev_failed", error=safe_error(exc))
        else:
            evaluated = True
            ev.status = "evaluated"
            ev.answers = result.answers
            ev.spec_score = spec_score(result.answers)
            ev.vague_p = _num(result.probability("vague"))
            ev.task_type = result.choice("task_type")
            if mode == "nudge":
                nudge = build_nudge(result.answers)
                ev.nudge_text = nudge

    ev.latency_ms = int((perf_counter() - started) * 1000)
    logged = False
    repo = getattr(_ctx(request), "telemetry_prompt_coach_repo", None)
    if repo is not None:
        remaining = max(budget_s - (perf_counter() - started), _MIN_LOG_S)
        try:
            await asyncio.wait_for(repo.record(ev), timeout=remaining)
            logged = True
        except Exception as exc:  # noqa: BLE001
            log.warning("prompt_coach.log_failed", error=safe_error(exc))
    log.info(
        "prompt_coach.prompt",
        status=ev.status,
        mode=mode,
        latency_ms=ev.latency_ms,
        spec_score=ev.spec_score,
        logged=logged,
    )
    return CoachPromptResponse(
        logged=logged,
        mode=mode,
        evaluated=evaluated,
        additional_context=nudge if mode == "nudge" else None,
    )
