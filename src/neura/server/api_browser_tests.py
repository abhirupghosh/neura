"""REST API router for browser testing CRUD, run management, and artifact serving."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from neura.server.api_auth import rate_limit_dependency

logger = structlog.get_logger(__name__)

browser_test_router = APIRouter(
    prefix="/api/browser-tests",
    tags=["browser-tests"],
    dependencies=[Depends(rate_limit_dependency)],
)


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class BrowserTestCreateRequest(BaseModel):
    """Request body for creating a browser test definition."""

    name: str
    target_url: str
    instructions: str
    description: str = ""
    assertions: list[str] = Field(default_factory=list)
    credential_id: str | None = None
    timeout_seconds: int = Field(default=120, ge=1, le=600)
    viewport_width: int = 1280
    viewport_height: int = 720

    @field_validator("target_url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        parsed = urlparse(v)
        if parsed.scheme not in ("http", "https"):
            raise ValueError("target_url must start with http:// or https://")
        if not parsed.hostname:
            raise ValueError("target_url must include a valid hostname")
        return v

    tags: list[str] = Field(default_factory=list)


class BrowserTestResponse(BaseModel):
    """A single browser test definition."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str = ""
    target_url: str
    instructions: str
    assertions: list[str] = Field(default_factory=list)
    credential_id: str | None = None
    timeout_seconds: int = 120
    viewport_width: int = 1280
    viewport_height: int = 720
    tags: list[str] = Field(default_factory=list)
    created_by: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class BrowserTestRunResponse(BaseModel):
    """A single browser test run."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    test_id: str
    status: str = "pending"
    trigger: str = "manual"
    trigger_source: str = ""
    video_path: str = ""
    screenshots: list[str] = Field(default_factory=list)
    report: dict[str, Any] = Field(default_factory=dict)
    error_message: str = ""
    duration_ms: int | None = None
    session_id: str = ""
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class BrowserTestRunListResponse(BaseModel):
    """List of test runs."""

    runs: list[BrowserTestRunResponse]
    count: int


class CredentialCreateRequest(BaseModel):
    """Request body for creating a browser test credential."""

    name: str
    domain: str
    username: str
    password: str
    extra_fields: dict[str, str] = Field(default_factory=dict)


class CredentialResponse(BaseModel):
    """A credential entry (secrets excluded)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    domain: str
    created_by: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class CredentialListResponse(BaseModel):
    """List of credentials."""

    credentials: list[CredentialResponse]
    count: int


class WebhookTriggerRequest(BaseModel):
    """Request body for deployment webhook trigger."""

    domain: str
    source: str = "webhook"


# ---------------------------------------------------------------------------
# In-memory stores (fallback when DB repositories are not configured)
# ---------------------------------------------------------------------------

_tests: dict[str, dict[str, Any]] = {}
_runs: dict[str, dict[str, Any]] = {}
_credentials: dict[str, dict[str, Any]] = {}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []


def _sync_run_result_from_redis(run_id: str, run: dict[str, Any]) -> None:
    """Check Redis for a completed ArQ job result and update the in-memory run."""
    try:
        import pickle

        import redis as redis_lib

        from neura.config import get_settings

        settings = get_settings()
        r = redis_lib.Redis.from_url(str(settings.REDIS_URL))
        raw = r.get(f"arq:result:{run_id}")
        if not raw:
            return
        data = pickle.loads(raw)
        result = data.get("r") if isinstance(data, dict) else None
        if not result or not isinstance(result, dict):
            return
        _complete_run(run_id, result)
    except Exception:
        logger.debug("browser_test.redis_sync_failed", run_id=run_id, exc_info=True)


def _validate_artifact_path(file_path: str) -> None:
    """Ensure the file path is within the expected artifacts directory."""
    from neura.config import get_settings

    artifacts_dir = get_settings().BROWSER_TEST_ARTIFACTS_DIR.resolve()
    resolved = Path(file_path).resolve()
    if not resolved.is_relative_to(artifacts_dir):
        raise HTTPException(
            status_code=403, detail="Access denied: path outside artifacts directory"
        )


def _get_app_ctx(request: Request) -> Any | None:
    """Return the AppContext from ``request.app.state.ctx``, or ``None``."""
    state = getattr(request.app, "state", None)
    if state is None:
        return None
    return getattr(state, "ctx", None)


def _test_to_response(t: dict[str, Any]) -> BrowserTestResponse:
    return BrowserTestResponse(
        id=t["id"],
        name=t["name"],
        description=t.get("description", ""),
        target_url=t["target_url"],
        instructions=t["instructions"],
        assertions=_parse_json_list(t.get("assertions_json")),
        credential_id=t.get("credential_id"),
        timeout_seconds=t.get("timeout_seconds", 120),
        viewport_width=t.get("viewport_width", 1280),
        viewport_height=t.get("viewport_height", 720),
        tags=_parse_json_list(t.get("tags_json")),
        created_by=t.get("created_by", ""),
        created_at=t.get("created_at", datetime.now(UTC)),
        updated_at=t.get("updated_at", datetime.now(UTC)),
    )


def _run_to_response(r: dict[str, Any]) -> BrowserTestRunResponse:
    return BrowserTestRunResponse(
        id=r["id"],
        test_id=r["test_id"],
        status=r.get("status", "pending"),
        trigger=r.get("trigger", "manual"),
        trigger_source=r.get("trigger_source", ""),
        video_path=r.get("video_path", ""),
        screenshots=_parse_json_list(r.get("screenshots_json")),
        report=json.loads(r["report_json"]) if r.get("report_json") else {},
        error_message=r.get("error_message", ""),
        duration_ms=r.get("duration_ms"),
        session_id=r.get("session_id", ""),
        started_at=r.get("started_at"),
        completed_at=r.get("completed_at"),
        created_at=r.get("created_at", datetime.now(UTC)),
    )


def _build_test_config(
    test: dict[str, Any],
    credential: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an executor-ready config from a test definition.

    If *credential* is provided it is attached directly; otherwise the
    in-memory ``_credentials`` store is checked as a fallback.
    """
    config = dict(test)
    if credential:
        config["credential"] = credential
    else:
        cred_id = test.get("credential_id")
        if cred_id and cred_id in _credentials:
            config["credential"] = _credentials[cred_id]
    return config


def _complete_run(run_id: str, result: dict[str, Any]) -> None:
    """Update an in-memory run record with executor results.

    Called by the ArQ worker callback or directly in tests to close the
    loop after :func:`execute_browser_test` returns.
    """
    run = _runs.get(run_id)
    if not run:
        return
    run["status"] = result.get("status", "errored")
    run["duration_ms"] = result.get("duration_ms")
    run["video_path"] = result.get("video_path", "")
    run["screenshots_json"] = json.dumps(result.get("screenshots", []))
    run["report_json"] = json.dumps(result.get("report", {}))
    run["error_message"] = result.get("error", "")
    run["completed_at"] = datetime.now(UTC)


# ---------------------------------------------------------------------------
# Credential endpoints (must be before /{test_id} to avoid route shadowing)
# ---------------------------------------------------------------------------


@browser_test_router.post("/credentials", response_model=CredentialResponse, status_code=201)
async def create_credential(body: CredentialCreateRequest, request: Request) -> CredentialResponse:
    """Create an encrypted credential entry."""
    from neura.browser.crypto import encrypt
    from neura.errors import CredentialDecryptionError

    cred_id = uuid.uuid4().hex[:12]
    now = datetime.now(UTC)

    try:
        cred_data = {
            "name": body.name,
            "domain": body.domain,
            "username_encrypted": encrypt(body.username),
            "password_encrypted": encrypt(body.password),
            "extra_fields_encrypted": (
                encrypt(json.dumps(body.extra_fields)) if body.extra_fields else None
            ),
            "created_by": "",
            "created_at": now,
            "updated_at": now,
        }
    except CredentialDecryptionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_credential_repo:
        await ctx.browser_test_credential_repo.create(cred_id, **cred_data)
    else:
        _credentials[cred_id] = {"id": cred_id, **cred_data}

    logger.info("browser_test.credential_created", cred_id=cred_id, domain=body.domain)
    return CredentialResponse(id=cred_id, name=body.name, domain=body.domain, created_at=now)


@browser_test_router.get("/credentials", response_model=CredentialListResponse)
async def list_credentials(request: Request) -> CredentialListResponse:
    """List credentials (name + domain only, no secrets)."""
    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_credential_repo:
        rows = await ctx.browser_test_credential_repo.list_all()
    else:
        rows = list(_credentials.values())

    creds = [
        CredentialResponse(
            id=c["id"],
            name=c["name"],
            domain=c["domain"],
            created_by=c.get("created_by", ""),
            created_at=c.get("created_at", datetime.now(UTC)),
        )
        for c in rows
    ]
    return CredentialListResponse(credentials=creds, count=len(creds))


@browser_test_router.delete("/credentials/{cred_id}", status_code=204)
async def delete_credential(cred_id: str, request: Request) -> None:
    """Delete a credential entry."""
    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_credential_repo:
        existing = await ctx.browser_test_credential_repo.get(cred_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Credential not found")
        await ctx.browser_test_credential_repo.delete(cred_id)
    else:
        if cred_id not in _credentials:
            raise HTTPException(status_code=404, detail="Credential not found")
        del _credentials[cred_id]

    logger.info("browser_test.credential_deleted", cred_id=cred_id)


# ---------------------------------------------------------------------------
# Run endpoints (static /runs/* before dynamic /{test_id})
# ---------------------------------------------------------------------------


@browser_test_router.get("/runs/{run_id}", response_model=BrowserTestRunResponse)
async def get_browser_test_run(run_id: str, request: Request) -> BrowserTestRunResponse:
    """Get a single test run."""
    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_run_repo:
        run = await ctx.browser_test_run_repo.get(run_id)
    else:
        run = _runs.get(run_id)

    if not run:
        raise HTTPException(status_code=404, detail="Browser test run not found")

    # When using in-memory storage, sync completed results from Redis (ArQ)
    if run.get("status") in ("pending", "running") and not (ctx and ctx.browser_test_run_repo):
        _sync_run_result_from_redis(run_id, run)

    return _run_to_response(run)


@browser_test_router.post("/runs/{run_id}/cancel", status_code=200)
async def cancel_browser_test_run(run_id: str, request: Request) -> dict[str, str]:
    """Cancel a running test."""
    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_run_repo:
        run = await ctx.browser_test_run_repo.get(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Browser test run not found")
        if run["status"] not in ("pending", "running"):
            raise HTTPException(status_code=400, detail="Run is not cancellable")
        await ctx.browser_test_run_repo.update_status(
            run_id, "cancelled", completed_at=datetime.now(UTC)
        )
    else:
        run = _runs.get(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Browser test run not found")
        if run["status"] not in ("pending", "running"):
            raise HTTPException(status_code=400, detail="Run is not cancellable")
        run["status"] = "cancelled"
        run["completed_at"] = datetime.now(UTC)

    logger.info("browser_test.run_cancelled", run_id=run_id)
    return {"status": "cancelled"}


@browser_test_router.get("/runs/{run_id}/video")
async def get_browser_test_video(run_id: str, request: Request) -> FileResponse:
    """Serve the video recording for a test run."""
    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_run_repo:
        run = await ctx.browser_test_run_repo.get(run_id)
    else:
        run = _runs.get(run_id)

    if not run:
        raise HTTPException(status_code=404, detail="Browser test run not found")
    video_path = run.get("video_path", "")
    if not video_path:
        raise HTTPException(status_code=404, detail="Video not found")
    _validate_artifact_path(video_path)
    if not Path(video_path).is_file():
        raise HTTPException(status_code=404, detail="Video not found")
    return FileResponse(video_path, media_type="video/webm")


@browser_test_router.get("/runs/{run_id}/screenshots/{idx}")
async def get_browser_test_screenshot(run_id: str, idx: int, request: Request) -> FileResponse:
    """Serve a screenshot from a test run by index."""
    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_run_repo:
        run = await ctx.browser_test_run_repo.get(run_id)
    else:
        run = _runs.get(run_id)

    if not run:
        raise HTTPException(status_code=404, detail="Browser test run not found")
    screenshots = _parse_json_list(run.get("screenshots_json"))
    if idx < 0 or idx >= len(screenshots):
        raise HTTPException(status_code=404, detail="Screenshot not found")
    path = screenshots[idx]
    _validate_artifact_path(path)
    if not Path(path).is_file():
        raise HTTPException(status_code=404, detail="Screenshot file not found")
    return FileResponse(path, media_type="image/png")


# ---------------------------------------------------------------------------
# Webhook trigger endpoint
# ---------------------------------------------------------------------------


@browser_test_router.post("/webhook/trigger", status_code=200)
async def webhook_trigger(body: WebhookTriggerRequest, request: Request) -> dict[str, Any]:
    """Trigger browser tests matching a domain from a deployment webhook."""
    ctx = _get_app_ctx(request)

    # Find matching tests
    if ctx and ctx.browser_test_repo:
        all_tests = await ctx.browser_test_repo.list_all()
    else:
        all_tests = list(_tests.values())

    matching = [t for t in all_tests if urlparse(t.get("target_url", "")).hostname == body.domain]
    triggered: list[str] = []
    now = datetime.now(UTC)
    queue_manager = getattr(ctx, "queue_manager", None) if ctx else None

    for test in matching:
        run_id = uuid.uuid4().hex[:12]
        run_data = {
            "test_id": test["id"],
            "status": "pending",
            "trigger": "webhook",
            "trigger_source": body.source,
            "video_path": "",
            "screenshots_json": "[]",
            "report_json": "",
            "error_message": "",
            "duration_ms": None,
            "session_id": "",
            "started_at": None,
            "completed_at": None,
            "created_at": now,
        }

        if ctx and ctx.browser_test_run_repo:
            await ctx.browser_test_run_repo.create(run_id, **run_data)
        else:
            _runs[run_id] = {"id": run_id, **run_data}

        triggered.append(run_id)

        # Resolve credential for dispatch
        credential = None
        cred_id = test.get("credential_id")
        if cred_id:
            if ctx and ctx.browser_test_credential_repo:
                credential = await ctx.browser_test_credential_repo.get(cred_id)
            elif cred_id in _credentials:
                credential = _credentials[cred_id]

        test_config = _build_test_config(test, credential)
        if queue_manager:
            await queue_manager.enqueue_job(
                "execute_browser_test",
                job_id=run_id,
                run_id=run_id,
                test_config=test_config,
            )

    logger.info(
        "browser_test.webhook_triggered",
        domain=body.domain,
        matched=len(matching),
        runs=triggered,
    )
    return {"triggered_runs": triggered, "matched_tests": len(matching)}


# ---------------------------------------------------------------------------
# Test CRUD endpoints (/{test_id} routes last to avoid shadowing static paths)
# ---------------------------------------------------------------------------


@browser_test_router.post("", response_model=BrowserTestResponse, status_code=201)
async def create_browser_test(
    body: BrowserTestCreateRequest, request: Request
) -> BrowserTestResponse:
    """Create a new browser test definition."""
    # Validate credential_id exists if provided
    if body.credential_id:
        ctx_check = _get_app_ctx(request)
        if ctx_check and ctx_check.browser_test_credential_repo:
            cred = await ctx_check.browser_test_credential_repo.get(body.credential_id)
        else:
            cred = _credentials.get(body.credential_id)
        if not cred:
            raise HTTPException(status_code=400, detail="credential_id does not exist")

    test_id = uuid.uuid4().hex[:12]
    now = datetime.now(UTC)
    test_data = {
        "name": body.name,
        "description": body.description,
        "target_url": body.target_url,
        "instructions": body.instructions,
        "assertions_json": json.dumps(body.assertions),
        "credential_id": body.credential_id,
        "timeout_seconds": body.timeout_seconds,
        "viewport_width": body.viewport_width,
        "viewport_height": body.viewport_height,
        "tags_json": json.dumps(body.tags),
        "created_by": "",
        "created_at": now,
        "updated_at": now,
    }

    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_repo:
        await ctx.browser_test_repo.create(test_id, **test_data)
    else:
        _tests[test_id] = {"id": test_id, **test_data}

    test = {"id": test_id, **test_data}
    logger.info("browser_test.created", test_id=test_id, name=body.name)
    return _test_to_response(test)


@browser_test_router.get("", response_model=list[BrowserTestResponse])
async def list_browser_tests(
    request: Request,
    tag: str | None = Query(default=None),
) -> list[BrowserTestResponse]:
    """List all browser test definitions."""
    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_repo:
        tests = await ctx.browser_test_repo.list_all(tag=tag)
    else:
        tests = list(_tests.values())
        if tag:
            tests = [t for t in tests if tag in _parse_json_list(t.get("tags_json"))]
    return [_test_to_response(t) for t in tests]


@browser_test_router.get("/{test_id}", response_model=BrowserTestResponse)
async def get_browser_test(test_id: str, request: Request) -> BrowserTestResponse:
    """Get a single browser test definition."""
    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_repo:
        test = await ctx.browser_test_repo.get(test_id)
    else:
        test = _tests.get(test_id)

    if not test:
        raise HTTPException(status_code=404, detail="Browser test not found")
    return _test_to_response(test)


@browser_test_router.put("/{test_id}", response_model=BrowserTestResponse)
async def update_browser_test(
    test_id: str, body: BrowserTestCreateRequest, request: Request
) -> BrowserTestResponse:
    """Update a browser test definition."""
    # Validate credential_id exists if provided
    if body.credential_id:
        ctx_check = _get_app_ctx(request)
        if ctx_check and ctx_check.browser_test_credential_repo:
            cred = await ctx_check.browser_test_credential_repo.get(body.credential_id)
        else:
            cred = _credentials.get(body.credential_id)
        if not cred:
            raise HTTPException(status_code=400, detail="credential_id does not exist")

    now = datetime.now(UTC)
    update_data = {
        "name": body.name,
        "description": body.description,
        "target_url": body.target_url,
        "instructions": body.instructions,
        "assertions_json": json.dumps(body.assertions),
        "credential_id": body.credential_id,
        "timeout_seconds": body.timeout_seconds,
        "viewport_width": body.viewport_width,
        "viewport_height": body.viewport_height,
        "tags_json": json.dumps(body.tags),
        "updated_at": now,
    }

    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_repo:
        existing = await ctx.browser_test_repo.get(test_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Browser test not found")
        await ctx.browser_test_repo.update(test_id, **update_data)
        test = {**existing, **update_data}
    else:
        test = _tests.get(test_id)
        if not test:
            raise HTTPException(status_code=404, detail="Browser test not found")
        test.update(update_data)

    logger.info("browser_test.updated", test_id=test_id)
    return _test_to_response(test)


@browser_test_router.delete("/{test_id}", status_code=204)
async def delete_browser_test(test_id: str, request: Request) -> None:
    """Delete a browser test definition."""
    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_repo:
        existing = await ctx.browser_test_repo.get(test_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Browser test not found")
        await ctx.browser_test_repo.delete(test_id)
    else:
        if test_id not in _tests:
            raise HTTPException(status_code=404, detail="Browser test not found")
        del _tests[test_id]

    logger.info("browser_test.deleted", test_id=test_id)


@browser_test_router.post("/{test_id}/run", response_model=BrowserTestRunResponse, status_code=201)
async def trigger_browser_test_run(test_id: str, request: Request) -> BrowserTestRunResponse:
    """Trigger a new run for a browser test.

    Creates a pending run record and enqueues an ArQ job to execute it.
    If no ArQ pool is available the run is left in ``pending`` state
    (useful for development and testing).
    """
    ctx = _get_app_ctx(request)

    # Fetch the test definition
    if ctx and ctx.browser_test_repo:
        test = await ctx.browser_test_repo.get(test_id)
    else:
        test = _tests.get(test_id)

    if not test:
        raise HTTPException(status_code=404, detail="Browser test not found")

    run_id = uuid.uuid4().hex[:12]
    now = datetime.now(UTC)
    run_data = {
        "test_id": test_id,
        "status": "pending",
        "trigger": "manual",
        "trigger_source": "",
        "video_path": "",
        "screenshots_json": "[]",
        "report_json": "",
        "error_message": "",
        "duration_ms": None,
        "session_id": "",
        "started_at": None,
        "completed_at": None,
        "created_at": now,
    }

    if ctx and ctx.browser_test_run_repo:
        await ctx.browser_test_run_repo.create(run_id, **run_data)
    else:
        _runs[run_id] = {"id": run_id, **run_data}

    run = {"id": run_id, **run_data}

    # Resolve credential for dispatch
    credential = None
    cred_id = test.get("credential_id")
    if cred_id:
        if ctx and ctx.browser_test_credential_repo:
            credential = await ctx.browser_test_credential_repo.get(cred_id)
        elif cred_id in _credentials:
            credential = _credentials[cred_id]

    test_config = _build_test_config(test, credential)

    # Dispatch via ArQ if available
    queue_manager = getattr(ctx, "queue_manager", None) if ctx else None
    if queue_manager:
        await queue_manager.enqueue_job(
            "execute_browser_test",
            job_id=run_id,
            run_id=run_id,
            test_config=test_config,
        )

    logger.info("browser_test.run_triggered", test_id=test_id, run_id=run_id)
    return _run_to_response(run)


@browser_test_router.get("/{test_id}/runs", response_model=BrowserTestRunListResponse)
async def list_browser_test_runs(test_id: str, request: Request) -> BrowserTestRunListResponse:
    """List run history for a browser test."""
    ctx = _get_app_ctx(request)
    if ctx and ctx.browser_test_run_repo:
        runs = await ctx.browser_test_run_repo.list_by_test(test_id)
    else:
        runs = [r for r in _runs.values() if r["test_id"] == test_id]
        runs.sort(
            key=lambda r: r.get("created_at", datetime.min.replace(tzinfo=UTC)),
            reverse=True,
        )
        runs = runs[:50]

    responses = [_run_to_response(r) for r in runs]
    return BrowserTestRunListResponse(runs=responses, count=len(responses))
