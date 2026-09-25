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

**Budget.** The ``COACH_BUDGET_MS`` deadline starts when the route begins handling the request
(:class:`_CoachRoute`, before body parsing and dependencies), and the remaining time is carried
through authentication, the jev call and the log write; ``latency_ms`` is measured from that
start. Authentication is itself bounded: if it cannot finish inside the budget (e.g. a slow
per-user token lookup) the hook still gets an immediate ``{"logged": false, "evaluated": false}``
— nothing is evaluated or logged for an unauthenticated caller, and the hook is never blocked.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from time import perf_counter
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

from neura.config import get_settings
from neura.db.repositories.telemetry_prompt_coach_repo import CoachEventInput
from neura.server.api_auth import (
    _bearer_scheme,
    _rate_limit_key,
    api_auth_dependency,
    get_rate_limiter,
)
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


class _CoachRoute(APIRoute):
    """Stamps the request start before FastAPI parses the body or resolves dependencies."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def timed(request: Request) -> Response:
            request.state.coach_started = perf_counter()
            return await handler(request)

        return timed


def _started(request: Request) -> float:
    started = getattr(request.state, "coach_started", None)
    if started is None:
        started = request.state.coach_started = perf_counter()
    return started


def _remaining_s(request: Request) -> float:
    """Seconds left in the ``COACH_BUDGET_MS`` budget for this request."""
    return get_settings().COACH_BUDGET_MS / 1000 - (perf_counter() - _started(request))


async def coach_auth_dependency(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),  # noqa: B008
) -> str | None:
    """The normal bearer auth, bounded by what is left of the budget.

    Returns ``None`` (and marks the request) when auth could not finish in time; the handler then
    answers ``evaluated: false`` without touching jev or the log. Auth *failures* still raise 401.
    """
    budget = max(_remaining_s(request) - _LOG_RESERVE_S, 0.01)
    try:
        return await asyncio.wait_for(api_auth_dependency(request, credentials), timeout=budget)
    except TimeoutError:
        request.state.coach_auth_timed_out = True
        log.warning("prompt_coach.auth_timeout", budget_ms=int(budget * 1000))
        return None


async def coach_rate_limit_dependency(
    request: Request, token: str | None = Depends(coach_auth_dependency)
) -> str | None:
    """Same per-user window as the strict limiter, but its own bucket.

    The coach hook fires on every prompt; sharing the bucket with daemon event uploads would let a
    catch-up upload starve coach calls (and vice versa).
    """
    if token is None:  # auth timed out: nothing will be evaluated or logged
        return None
    key = f"coach:{_rate_limit_key(request, token)}"
    if not get_rate_limiter().is_allowed(key):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    return token


prompt_coach_router = APIRouter(
    prefix="/api/telemetry/coach",
    tags=["telemetry"],
    dependencies=[Depends(coach_rate_limit_dependency)],
    route_class=_CoachRoute,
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
    started = _started(request)
    settings = get_settings()
    mode = settings.COACH_MODE
    if getattr(request.state, "coach_auth_timed_out", False):
        log.info(
            "prompt_coach.prompt",
            status="auth_timeout",
            mode=mode,
            latency_ms=int((perf_counter() - started) * 1000),
            logged=False,
        )
        return CoachPromptResponse(logged=False, mode=mode, evaluated=False)
    user_id = _user_id(request)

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
        jev_timeout = min(
            settings.COACH_JEV_TIMEOUT_MS / 1000, _remaining_s(request) - _LOG_RESERVE_S
        )
        try:
            if jev_timeout <= 0:  # auth / parsing already spent the budget
                raise TimeoutError
            result: JevResult = await asyncio.wait_for(
                jev.evaluate(body.prompt_text, COACH_QUESTIONS), timeout=jev_timeout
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
        remaining = max(_remaining_s(request), _MIN_LOG_S)
        try:
            await asyncio.wait_for(repo.record(ev), timeout=remaining)
            logged = True
        except Exception as exc:  # noqa: BLE001
            log.warning("prompt_coach.log_failed", error=safe_error(exc))
    log.info(
        "prompt_coach.prompt",
        status=ev.status,
        mode=mode,
        latency_ms=int((perf_counter() - started) * 1000),
        spec_score=ev.spec_score,
        logged=logged,
    )
    return CoachPromptResponse(
        logged=logged,
        mode=mode,
        evaluated=evaluated,
        additional_context=nudge if mode == "nudge" else None,
    )
