"""REST API router for browser testing CRUD, run management, and artifact serving."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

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
    timeout_seconds: int = 120
    viewport_width: int = 1280
    viewport_height: int = 720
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
# In-memory stores (will be replaced by DB repositories in production)
# ---------------------------------------------------------------------------

_tests: dict[str, dict[str, Any]] = {}
_runs: dict[str, dict[str, Any]] = {}
_credentials: dict[str, dict[str, Any]] = {}


def _parse_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []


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


# ---------------------------------------------------------------------------
# Credential endpoints (must be before /{test_id} to avoid route shadowing)
# ---------------------------------------------------------------------------


@browser_test_router.post("/credentials", response_model=CredentialResponse, status_code=201)
async def create_credential(body: CredentialCreateRequest) -> CredentialResponse:
    """Create an encrypted credential entry."""
    from neura.browser.crypto import encrypt

    cred_id = uuid.uuid4().hex[:12]
    now = datetime.now(UTC)
    cred = {
        "id": cred_id,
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
    _credentials[cred_id] = cred
    logger.info("browser_test.credential_created", cred_id=cred_id, domain=body.domain)
    return CredentialResponse(
        id=cred_id, name=body.name, domain=body.domain, created_at=now
    )


@browser_test_router.get("/credentials", response_model=CredentialListResponse)
async def list_credentials() -> CredentialListResponse:
    """List credentials (name + domain only, no secrets)."""
    creds = [
        CredentialResponse(
            id=c["id"],
            name=c["name"],
            domain=c["domain"],
            created_by=c.get("created_by", ""),
            created_at=c.get("created_at", datetime.now(UTC)),
        )
        for c in _credentials.values()
    ]
    return CredentialListResponse(credentials=creds, count=len(creds))


@browser_test_router.delete("/credentials/{cred_id}", status_code=204)
async def delete_credential(cred_id: str) -> None:
    """Delete a credential entry."""
    if cred_id not in _credentials:
        raise HTTPException(status_code=404, detail="Credential not found")
    del _credentials[cred_id]
    logger.info("browser_test.credential_deleted", cred_id=cred_id)


# ---------------------------------------------------------------------------
# Run endpoints (static /runs/* before dynamic /{test_id})
# ---------------------------------------------------------------------------


@browser_test_router.get("/runs/{run_id}", response_model=BrowserTestRunResponse)
async def get_browser_test_run(run_id: str) -> BrowserTestRunResponse:
    """Get a single test run."""
    run = _runs.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Browser test run not found")
    return _run_to_response(run)


@browser_test_router.post("/runs/{run_id}/cancel", status_code=200)
async def cancel_browser_test_run(run_id: str) -> dict[str, str]:
    """Cancel a running test."""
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
async def get_browser_test_video(run_id: str) -> FileResponse:
    """Serve the video recording for a test run."""
    run = _runs.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Browser test run not found")
    video_path = run.get("video_path", "")
    if not video_path or not Path(video_path).is_file():
        raise HTTPException(status_code=404, detail="Video not found")
    return FileResponse(video_path, media_type="video/webm")


@browser_test_router.get("/runs/{run_id}/screenshots/{idx}")
async def get_browser_test_screenshot(run_id: str, idx: int) -> FileResponse:
    """Serve a screenshot from a test run by index."""
    run = _runs.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Browser test run not found")
    screenshots = _parse_json_list(run.get("screenshots_json"))
    if idx < 0 or idx >= len(screenshots):
        raise HTTPException(status_code=404, detail="Screenshot not found")
    path = screenshots[idx]
    if not Path(path).is_file():
        raise HTTPException(status_code=404, detail="Screenshot file not found")
    return FileResponse(path, media_type="image/png")


# ---------------------------------------------------------------------------
# Webhook trigger endpoint
# ---------------------------------------------------------------------------


@browser_test_router.post("/webhook/trigger", status_code=200)
async def webhook_trigger(body: WebhookTriggerRequest) -> dict[str, Any]:
    """Trigger browser tests matching a domain from a deployment webhook."""
    matching = [
        t for t in _tests.values()
        if body.domain in t.get("target_url", "")
    ]
    triggered: list[str] = []
    now = datetime.now(UTC)
    for test in matching:
        run_id = uuid.uuid4().hex[:12]
        run = {
            "id": run_id,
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
        _runs[run_id] = run
        triggered.append(run_id)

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
async def create_browser_test(body: BrowserTestCreateRequest) -> BrowserTestResponse:
    """Create a new browser test definition."""
    test_id = uuid.uuid4().hex[:12]
    now = datetime.now(UTC)
    test = {
        "id": test_id,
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
    _tests[test_id] = test
    logger.info("browser_test.created", test_id=test_id, name=body.name)
    return _test_to_response(test)


@browser_test_router.get("", response_model=list[BrowserTestResponse])
async def list_browser_tests(
    tag: str | None = Query(default=None),
) -> list[BrowserTestResponse]:
    """List all browser test definitions."""
    tests = list(_tests.values())
    if tag:
        tests = [t for t in tests if tag in _parse_json_list(t.get("tags_json"))]
    return [_test_to_response(t) for t in tests]


@browser_test_router.get("/{test_id}", response_model=BrowserTestResponse)
async def get_browser_test(test_id: str) -> BrowserTestResponse:
    """Get a single browser test definition."""
    test = _tests.get(test_id)
    if not test:
        raise HTTPException(status_code=404, detail="Browser test not found")
    return _test_to_response(test)


@browser_test_router.put("/{test_id}", response_model=BrowserTestResponse)
async def update_browser_test(
    test_id: str, body: BrowserTestCreateRequest
) -> BrowserTestResponse:
    """Update a browser test definition."""
    test = _tests.get(test_id)
    if not test:
        raise HTTPException(status_code=404, detail="Browser test not found")
    now = datetime.now(UTC)
    test.update({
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
    })
    logger.info("browser_test.updated", test_id=test_id)
    return _test_to_response(test)


@browser_test_router.delete("/{test_id}", status_code=204)
async def delete_browser_test(test_id: str) -> None:
    """Delete a browser test definition."""
    if test_id not in _tests:
        raise HTTPException(status_code=404, detail="Browser test not found")
    del _tests[test_id]
    logger.info("browser_test.deleted", test_id=test_id)


@browser_test_router.post(
    "/{test_id}/run", response_model=BrowserTestRunResponse, status_code=201
)
async def trigger_browser_test_run(test_id: str) -> BrowserTestRunResponse:
    """Trigger a new run for a browser test."""
    test = _tests.get(test_id)
    if not test:
        raise HTTPException(status_code=404, detail="Browser test not found")

    run_id = uuid.uuid4().hex[:12]
    now = datetime.now(UTC)
    run = {
        "id": run_id,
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
    _runs[run_id] = run
    logger.info("browser_test.run_triggered", test_id=test_id, run_id=run_id)
    return _run_to_response(run)


@browser_test_router.get(
    "/{test_id}/runs", response_model=BrowserTestRunListResponse
)
async def list_browser_test_runs(test_id: str) -> BrowserTestRunListResponse:
    """List run history for a browser test."""
    runs = [r for r in _runs.values() if r["test_id"] == test_id]
    runs.sort(key=lambda r: r.get("created_at", datetime.min), reverse=True)
    responses = [_run_to_response(r) for r in runs[:50]]
    return BrowserTestRunListResponse(runs=responses, count=len(responses))
