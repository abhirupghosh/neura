"""Employee session REST boundary; register employee_sessions_router on the main app.

Native bodies are streamed and bounded BEFORE JSON/base64 parsing. Discovery and
prepare never return native bytes. REST and MCP use employee_sessions_service.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    require_verified_identity,
    verify_api_token,
)
from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope_var
from neura.sessions.models import SessionRecord, SessionSnapshot
from neura.sessions.security import SnapshotError
from neura.sessions.service import EmployeeSessionService, SessionServiceError, _run_snapshot_work

MAX_REQUEST_BYTES = 6 * 1024 * 1024

employee_sessions_router = APIRouter(
    prefix="/api/employee/sessions",
    tags=["employee-sessions"],
    dependencies=[Depends(rate_limit_dependency)],
)


async def _actor(request: Request, authenticated: str = Depends(api_auth_dependency)) -> str:
    require_verified_identity(request)
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and verify_api_token(token.strip()):
        raise HTTPException(403, "A personal employee token is required.")
    user = getattr(request.state, "user", None)
    user_id = user.get("id") if isinstance(user, dict) else getattr(user, "id", None)
    if not user_id or str(user_id) != authenticated:
        raise HTTPException(403, "A verified employee identity is required.")
    return str(user_id)


def _service(request: Request) -> EmployeeSessionService:
    ctx = getattr(request.app.state, "ctx", None)
    service = getattr(ctx, "employee_sessions_service", None)
    if service is None:
        raise HTTPException(503, "Employee session storage is unavailable.")
    return service


async def _invoke(
    actor: str,
    operation: Callable[[], Awaitable[Any]],
) -> Any:
    # This scope is created only after personal bearer auth; never from headers/body IDs.
    scope_token = current_scope_var.set({SCOPE_KEY_AUTH: {"kind": "user", "user_id": actor}})
    try:
        return await operation()
    except SessionServiceError as exc:
        raise HTTPException(exc.status_code, {"code": exc.code, "message": exc.message}) from None
    except SnapshotError as exc:
        status = {
            "payload_too_large": 413,
            "encryption_unavailable": 503,
            "invalid_ciphertext": 409,
            "integrity_mismatch": 409,
        }.get(exc.code, 422)
        raise HTTPException(status, {"code": exc.code, "message": exc.message}) from None
    except Exception:
        # Never log exception arguments, Pydantic inputs, SQL parameters or native bytes.
        raise HTTPException(503, "Employee session storage is unavailable.") from None
    finally:
        current_scope_var.reset(scope_token)


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _decode_snapshot_body(body: bytearray) -> dict[str, Any]:
    try:
        raw = json.loads(body, object_pairs_hook=_object)
        if not isinstance(raw, dict):
            raise ValueError
        return raw
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(422, "Invalid session snapshot JSON.") from None


async def _snapshot_body(request: Request) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(415, "Session snapshots require application/json.")
    if request.headers.get("content-encoding", "identity").lower() != "identity":
        raise HTTPException(415, "Encoded session snapshot bodies are not supported.")
    length = request.headers.get("content-length")
    if length is not None:
        try:
            size = int(length)
        except ValueError:
            raise HTTPException(400, "Invalid request length.") from None
        if size < 0:
            raise HTTPException(400, "Invalid request length.")
        if size > MAX_REQUEST_BYTES:
            raise HTTPException(413, "Session snapshot body is too large.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST_BYTES:
            raise HTTPException(413, "Session snapshot body is too large.")
        body.extend(chunk)
    limiter = getattr(request.app.state, "employee_session_body_workers", None)
    if limiter is None:
        limiter = asyncio.Semaphore(2)
        request.app.state.employee_session_body_workers = limiter
    return await _run_snapshot_work(lambda: _decode_snapshot_body(body), limiter)


def _snapshot_schema() -> dict[str, Any]:
    schema = SessionSnapshot.model_json_schema()
    definitions = schema.pop("$defs", {})

    def inline(value: Any) -> Any:
        if isinstance(value, dict):
            if "$ref" in value:
                definition = definitions[value["$ref"].removeprefix("#/$defs/")]
                return inline(
                    definition | {key: item for key, item in value.items() if key != "$ref"}
                )
            return {key: inline(item) for key, item in value.items()}
        if isinstance(value, list):
            return [inline(item) for item in value]
        return value

    return inline(schema)


@employee_sessions_router.post(
    "/snapshots",
    response_model=SessionRecord,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": _snapshot_schema()},
            },
        }
    },
)
async def upload_snapshot(request: Request, actor: str = Depends(_actor)) -> Any:
    service = _service(request)
    raw = await _snapshot_body(request)
    return await _invoke(actor, lambda: service.upload(actor, raw))


@employee_sessions_router.get("")
async def list_sessions(request: Request, actor: str = Depends(_actor)) -> Any:
    allowed = {"repository", "provider", "owner_user_id", "text", "limit", "cursor"}
    filters: dict[str, Any] = dict(request.query_params)
    if set(filters) - allowed or len(request.query_params.multi_items()) != len(filters):
        raise HTTPException(422, "Invalid session discovery filters.")
    if "limit" in filters:
        try:
            filters["limit"] = int(filters["limit"])
        except ValueError:
            raise HTTPException(422, "Invalid session page size.") from None
    service = _service(request)
    return await _invoke(actor, lambda: service.list_sessions(actor, **filters))


@employee_sessions_router.get("/{session_id}", response_model=SessionRecord)
async def get_session(request: Request, session_id: str, actor: str = Depends(_actor)) -> Any:
    service = _service(request)
    return await _invoke(actor, lambda: service.get_session(actor, session_id))


@employee_sessions_router.post("/{session_id}/pull")
async def pull_session(request: Request, session_id: str, actor: str = Depends(_actor)) -> Any:
    service = _service(request)
    return await _invoke(actor, lambda: service.pull(actor, session_id))


@employee_sessions_router.post("/{session_id}/prepare")
async def prepare_session(request: Request, session_id: str, actor: str = Depends(_actor)) -> Any:
    service = _service(request)
    return await _invoke(actor, lambda: service.prepare(actor, session_id))


# ----------------------------------------------------------------------------
# Version-two object transport. Native bytes never cross these endpoints: the
# CLI PUTs/GETs client-side-encrypted artifacts through short-lived presigned
# URLs and the server verifies every artifact hash before finalizing.
# ----------------------------------------------------------------------------

MAX_MANIFEST_BYTES = 4 * 1024 * 1024


async def _manifest_body(request: Request) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(415, "Session manifests require application/json.")
    if request.headers.get("content-encoding", "identity").lower() != "identity":
        raise HTTPException(415, "Encoded session manifest bodies are not supported.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_MANIFEST_BYTES:
            raise HTTPException(413, "Session manifest body is too large.")
        body.extend(chunk)
    return _decode_snapshot_body(body)


def _index(value: str) -> int:
    if not value.isdecimal() or len(value) > 4:
        raise HTTPException(404, "Artifact not found.")
    return int(value)


@employee_sessions_router.post("/v2/uploads")
async def begin_object_upload(request: Request, actor: str = Depends(_actor)) -> Any:
    service = _service(request)
    raw = await _manifest_body(request)
    return await _invoke(actor, lambda: service.begin_upload(actor, raw))


@employee_sessions_router.post("/v2/uploads/{upload_id}/artifacts/{index}/presign")
async def presign_object_upload(
    request: Request, upload_id: str, index: str, actor: str = Depends(_actor)
) -> Any:
    service = _service(request)
    position = _index(index)
    return await _invoke(actor, lambda: service.presign_artifact_upload(actor, upload_id, position))


@employee_sessions_router.post("/v2/uploads/{upload_id}/artifacts/{index}/complete")
async def complete_object_upload(
    request: Request, upload_id: str, index: str, actor: str = Depends(_actor)
) -> Any:
    service = _service(request)
    position = _index(index)
    return await _invoke(actor, lambda: service.complete_artifact(actor, upload_id, position))


@employee_sessions_router.post("/v2/uploads/{upload_id}/finalize")
async def finalize_object_upload(
    request: Request, upload_id: str, actor: str = Depends(_actor)
) -> Any:
    """Idempotent finalize request: 202 while the worker verifies, 200 with the outcome."""
    service = _service(request)
    payload = await _invoke(actor, lambda: service.request_finalize(actor, upload_id))
    return JSONResponse(
        jsonable_encoder(payload), status_code=202 if payload["status"] == "finalizing" else 200
    )


@employee_sessions_router.get("/v2/uploads/{upload_id}/finalize")
async def finalize_object_status(
    request: Request, upload_id: str, actor: str = Depends(_actor)
) -> Any:
    """Owner-only finalize progress: pending, finalizing, finalized (+record) or failed."""
    service = _service(request)
    return await _invoke(actor, lambda: service.finalize_status(actor, upload_id))


@employee_sessions_router.post("/v2/{session_id}/pull")
async def pull_session_objects(
    request: Request, session_id: str, actor: str = Depends(_actor)
) -> Any:
    service = _service(request)
    return await _invoke(actor, lambda: service.pull_objects(actor, session_id))


@employee_sessions_router.post("/v2/{session_id}/artifacts/{index}/download")
async def presign_object_download(
    request: Request, session_id: str, index: str, actor: str = Depends(_actor)
) -> Any:
    service = _service(request)
    position = _index(index)
    return await _invoke(
        actor, lambda: service.presign_artifact_download(actor, session_id, position)
    )
