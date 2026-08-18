"""Bearer-auth player API for generic workbench evidence.

``POST /api/evidence`` accepts a multipart file plus a per-user write
token (shared ``API_AUTH_TOKEN`` alone is rejected). Use this when MCP
``upload_evidence`` cannot carry the bytes. ``GET /api/evidence/{id}``
returns JSON metadata for the dashboard player. ``GET
/api/evidence/{id}/media`` streams the original bytes (or the derived
MP4 when ``transcode.status=ready`` and ``mp4_r2_key`` is set) through
this process so the browser never follows a redirect to R2. HTTP Range
is honored with 206.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from neura.agent_workbench.config import get_agent_workbench_settings
from neura.agent_workbench.media import (
    normalize_evidence_content_type,
    renderable_media_metadata,
    validate_renderable_media_bytes,
)
from neura.agent_workbench.pool import (
    AgentWorkbenchNotConfiguredError,
)
from neura.agent_workbench.pool import (
    get_pool as get_workbench_pool,
)
from neura.agent_workbench.storage import (
    AgentWorkbenchStorage,
    build_storage_from_settings,
    committed_evidence_key,
    derived_mp4_key,
)
from neura.config import get_settings
from neura.server.api_auth import (
    api_auth_dependency,
    media_rate_limit_dependency,
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.server.dependencies import get_current_user_id
from neura.server.mcp_auth import MCPToolError
from neura.workbench.evidence_repo import EvidenceRepo, evidence_player_url, new_evidence_id
from neura.workbench.models import Evidence, EvidenceInput, _validate_repo

log = structlog.get_logger(__name__)

evidence_router = APIRouter(
    prefix="/api/evidence",
    tags=["evidence"],
    dependencies=[Depends(api_auth_dependency)],
)

_ORIGINAL_VERSIONS = frozenset({"pending", "original", "webm", "failed"})

_RANGE_RE = re.compile(r"bytes\s*=\s*(\d*)-(\d*)\s*$", re.IGNORECASE)
_INLINE_MEDIA_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "video/webm",
        "video/mp4",
    }
)


class EvidenceDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    status: str
    title: str | None = None
    filename: str
    content_type: str
    size_bytes: int
    metadata: dict[str, Any] = Field(default_factory=dict)
    player_url: str
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    transcode: dict[str, Any] | None = None
    created_at: datetime


async def _repo() -> EvidenceRepo:
    try:
        return EvidenceRepo(await get_workbench_pool())
    except AgentWorkbenchNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail="Evidence store is not configured") from exc


def _storage() -> AgentWorkbenchStorage:
    return build_storage_from_settings(get_settings())


def _parse_uuid(evidence_id: str) -> str:
    try:
        return str(uuid.UUID(evidence_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Evidence not found") from exc


def _transcode_block(row: Evidence) -> dict[str, Any] | None:
    metadata = row.metadata if isinstance(row.metadata, dict) else {}
    transcode = metadata.get("transcode")
    return transcode if isinstance(transcode, dict) else None


def _playback_target(row: Evidence, version: str | None = None) -> tuple[str, str]:
    """Return (r2_key, content_type) for the player stream.

    Derived MP4 is served only when ffmpeg wrote ``evidence/{id}/derived.mp4``.
    Client-supplied ``metadata.transcode.mp4_r2_key`` is ignored. Native MP4
    uploads seed ``transcode.status=ready`` without ``mp4_r2_key`` and play
    from the original object.

    ``version`` pins the object so in-flight Range GETs against
    ``?v=pending`` keep the original WebM after transcode flips to ready.
    """
    transcode = _transcode_block(row) or {}
    mp4_key = transcode.get("mp4_r2_key")
    declared = (row.content_type or "").split(";", 1)[0].strip().lower()
    can_mp4 = (
        transcode.get("status") == "ready"
        and isinstance(mp4_key, str)
        and mp4_key == derived_mp4_key(row.id)
        and declared == "video/webm"
    )
    want_original = (version or "").strip().lower() in _ORIGINAL_VERSIONS
    if can_mp4 and not want_original:
        return mp4_key, "video/mp4"
    return row.r2_key, row.content_type


def _parse_range_header(
    header: str | None,
) -> tuple[str, int | None, int | None, int | None] | None:
    """Return ('span', start, end, suffix) or None if the header is absent/ignored."""
    if not header:
        return None
    # Only the first range is honored (video players send a single span).
    first = header.split(",", 1)[0].strip()
    match = _RANGE_RE.fullmatch(first)
    if match is None:
        return None
    start_raw, end_raw = match.group(1), match.group(2)
    if start_raw == "" and end_raw == "":
        return None
    if start_raw == "":
        return ("suffix", None, None, int(end_raw))
    start = int(start_raw)
    end = int(end_raw) if end_raw != "" else None
    return ("span", start, end, None)


def _content_disposition(filename: str, *, inline: bool) -> str:
    safe = filename.replace("\\", "_").replace('"', "_")
    disposition = "inline" if inline else "attachment"
    return f'{disposition}; filename="{safe}"'


def _response_content_type(playback_type: str) -> tuple[str, bool]:
    """Return (content_type, inline) for the media response.

    Only the five renderable types are served inline. HTML/SVG/other
    caller-controlled types become ``application/octet-stream`` attachments
    so the dashboard origin cannot execute stored XSS.
    """
    ctype = (playback_type or "").split(";", 1)[0].strip().lower()
    if ctype == "image/jpg":
        ctype = "image/jpeg"
    if ctype in _INLINE_MEDIA_TYPES:
        return ctype, True
    return "application/octet-stream", False


def _media_cache_control(row: Evidence, *, playback_key: str) -> str:
    """Do not cache a URL whose body can still flip from WebM to MP4."""
    transcode = _transcode_block(row) or {}
    if transcode.get("status") == "pending" and playback_key == row.r2_key:
        return "private, no-store"
    return "private, max-age=3600"


def _satisfiable_range(
    parsed: tuple[str, int | None, int | None, int | None],
    size: int,
) -> tuple[int, int] | None:
    """Return inclusive (start, end) or ``None`` when the range cannot be met."""
    kind, start, end, suffix = parsed
    if size <= 0:
        return None
    if kind == "suffix":
        if suffix is None or suffix <= 0:
            return None
        start_i = max(0, size - suffix)
        return start_i, size - 1
    if start is None or start >= size:
        return None
    end_i = (size - 1) if end is None else min(end, size - 1)
    if end_i < start:
        return None
    return start, end_i


def _require_signed_in_user(request: Request) -> str:
    """Reject the shared service token when no Neura user is on the request."""
    return get_current_user_id(request)


def _media_headers(
    *,
    row: Evidence,
    playback_type: str,
    playback_key: str,
    content_length: int,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    content_type, inline = _response_content_type(playback_type)
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_length),
        "Content-Disposition": _content_disposition(row.filename, inline=inline),
        "Cache-Control": _media_cache_control(row, playback_key=playback_key),
        "X-Content-Type-Options": "nosniff",
        "Content-Type": content_type,
        "ETag": f'"{playback_key}"',
    }
    if extra:
        headers.update(extra)
    return headers


async def _load_row(evidence_id: str) -> Evidence:
    row_id = _parse_uuid(evidence_id)
    repo = await _repo()
    row = await repo.get(row_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Evidence not found")
    return row


def _media_candidates(row: Evidence, version: str | None) -> list[tuple[str, str]]:
    """Preferred object first, then the original WebM if that is different."""
    primary_key, primary_type = _playback_target(row, version)
    candidates = [(primary_key, primary_type)]
    if primary_key != row.r2_key:
        candidates.append((row.r2_key, row.content_type))
    return candidates


async def _resolve_media_object(
    row: Evidence,
    version: str | None,
    storage: AgentWorkbenchStorage,
    max_bytes: int,
) -> tuple[str, str, Any]:
    """HEAD the derived MP4 when ready, else fall back to the original.

    A missing or oversize ``derived.mp4`` must not 502/413 a playable WebM.
    """
    last_exc: Exception | None = None
    saw_oversize = False
    for key, playback_type in _media_candidates(row, version):
        try:
            head = await storage.head(key)
        except Exception as exc:  # noqa: BLE001 -- try original next
            last_exc = exc
            log.warning(
                "api.evidence.media_head_failed",
                evidence_id=row.id,
                r2_key=key,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            continue
        if head.size_bytes > max_bytes:
            saw_oversize = True
            log.warning(
                "api.evidence.media_oversize",
                evidence_id=row.id,
                r2_key=key,
                size_bytes=head.size_bytes,
                max_bytes=max_bytes,
            )
            continue
        return key, playback_type, head
    if last_exc is not None and not saw_oversize:
        raise HTTPException(status_code=502, detail="Failed to read evidence bytes") from last_exc
    raise HTTPException(status_code=413, detail="Evidence exceeds playback size cap")


async def _read_media_bytes(
    storage: AgentWorkbenchStorage,
    key: str,
    parsed: tuple[str, int | None, int | None, int | None] | None,
    head_size: int,
) -> tuple[bytes, int | None, int | None, int]:
    """Return (data, start, end, total) — start/end set only for Range."""
    if parsed is None:
        data = await storage.download(key)
        return data, None, None, len(data)
    if parsed[0] == "suffix":
        ranged = await storage.get_range(key, suffix=parsed[3])
    else:
        bounds = _satisfiable_range(parsed, head_size)
        if bounds is None:
            raise LookupError("unsatisfiable")
        ranged = await storage.get_range(key, bounds[0], bounds[1])
    return ranged.data, ranged.start, ranged.end, ranged.total_size


@evidence_router.get(
    "/{evidence_id}/media",
    dependencies=[Depends(media_rate_limit_dependency)],
)
async def get_evidence_media(evidence_id: str, request: Request) -> Response:
    _require_signed_in_user(request)
    row = await _load_row(evidence_id)
    if row.status != "ready":
        raise HTTPException(status_code=409, detail="Evidence is not ready")
    version = request.query_params.get("v")
    storage = _storage()
    max_bytes = get_agent_workbench_settings().max_presign_bytes
    key, playback_type, head = await _resolve_media_object(row, version, storage, max_bytes)
    parsed = _parse_range_header(request.headers.get("range"))
    if parsed is not None and _satisfiable_range(parsed, head.size_bytes) is None:
        safe_type, _inline = _response_content_type(playback_type)
        return Response(
            status_code=416,
            media_type=safe_type,
            headers=_media_headers(
                row=row,
                playback_type=playback_type,
                playback_key=key,
                content_length=0,
                extra={"Content-Range": f"bytes */{head.size_bytes}"},
            ),
        )
    try:
        data, start, end, total = await _read_media_bytes(storage, key, parsed, head.size_bytes)
    except LookupError:
        safe_type, _inline = _response_content_type(playback_type)
        return Response(
            status_code=416,
            media_type=safe_type,
            headers=_media_headers(
                row=row,
                playback_type=playback_type,
                playback_key=key,
                content_length=0,
                extra={"Content-Range": f"bytes */{head.size_bytes}"},
            ),
        )
    except Exception as exc:  # noqa: BLE001 -- derived may be gone after HEAD
        if key == row.r2_key:
            log.warning(
                "api.evidence.media_read_failed",
                evidence_id=row.id,
                r2_key=key,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            raise HTTPException(status_code=502, detail="Failed to read evidence bytes") from exc
        log.warning(
            "api.evidence.media_derived_read_failed",
            evidence_id=row.id,
            r2_key=key,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        # Range was computed against derived.mp4. Replaying it on WebM
        # returns the wrong codec at MP4 offsets as 206 on ?v=ready and
        # caches that body for an hour. Full GET may still fall back.
        if parsed is not None:
            raise HTTPException(status_code=502, detail="Failed to read evidence bytes") from exc
        key, playback_type, head = await _resolve_media_object(row, "original", storage, max_bytes)
        try:
            data, start, end, total = await _read_media_bytes(storage, key, parsed, head.size_bytes)
        except LookupError:
            safe_type, _inline = _response_content_type(playback_type)
            return Response(
                status_code=416,
                media_type=safe_type,
                headers=_media_headers(
                    row=row,
                    playback_type=playback_type,
                    playback_key=key,
                    content_length=0,
                    extra={"Content-Range": f"bytes */{head.size_bytes}"},
                ),
            )
        except Exception as fallback_exc:  # noqa: BLE001
            log.warning(
                "api.evidence.media_read_failed",
                evidence_id=row.id,
                r2_key=key,
                error=str(fallback_exc),
                error_type=type(fallback_exc).__name__,
            )
            raise HTTPException(
                status_code=502, detail="Failed to read evidence bytes"
            ) from fallback_exc

    safe_type, _inline = _response_content_type(playback_type)
    if parsed is None:
        return Response(
            content=data,
            media_type=safe_type,
            headers=_media_headers(
                row=row,
                playback_type=playback_type,
                playback_key=key,
                content_length=len(data),
            ),
        )
    return Response(
        content=data,
        status_code=206,
        media_type=safe_type,
        headers=_media_headers(
            row=row,
            playback_type=playback_type,
            playback_key=key,
            content_length=len(data),
            extra={"Content-Range": f"bytes {start}-{end}/{total}"},
        ),
    )


@evidence_router.get(
    "/{evidence_id}",
    response_model=EvidenceDetailResponse,
    dependencies=[Depends(read_rate_limit_dependency)],
)
async def get_evidence_metadata(evidence_id: str, request: Request) -> EvidenceDetailResponse:
    _require_signed_in_user(request)
    row = await _load_row(evidence_id)
    repo = await _repo()
    from neura.workbench.workbench_mcp import _maybe_reenqueue_pending_transcode

    row = await _maybe_reenqueue_pending_transcode(row, repo)
    links = await repo.list_links(row.id)
    return EvidenceDetailResponse(
        id=row.id,
        kind=row.kind,
        status=row.status,
        title=row.title,
        filename=row.filename,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
        metadata=row.metadata,
        player_url=evidence_player_url(row.id),
        attachments=[link.model_dump(mode="json") for link in links],
        transcode=_transcode_block(row),
        created_at=row.created_at,
    )


_EVIDENCE_KINDS = frozenset(
    {"screenshot", "video", "log", "json", "html", "other"},
)
_READ_CHUNK = 1024 * 1024


def _user_email(request: Request) -> str | None:
    user = getattr(request.state, "user", None)
    if user is None:
        return None
    email = user.get("email") if isinstance(user, dict) else getattr(user, "email", None)
    if isinstance(email, str) and email.strip():
        return email.strip()
    return None


def _parse_tags(raw: str | None) -> list[str]:
    if not raw or not raw.strip():
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


async def _read_upload_capped(upload: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds the {max_bytes}-byte HTTP cap. "
                "Use create_evidence_upload + curl_command for files up to 100 MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _optional_http_pr_scope(
    repo: str | None,
    pr_number: int | None,
) -> tuple[str, int] | None:
    repo_value = repo.strip() if isinstance(repo, str) else None
    has_repo = bool(repo_value)
    has_pr = pr_number is not None
    if has_repo != has_pr:
        raise HTTPException(
            status_code=422,
            detail=(
                "repo and pr_number must be provided together (omit both for unscoped evidence)."
            ),
        )
    if not has_repo:
        return None
    if pr_number is not None and pr_number < 1:
        raise HTTPException(status_code=422, detail="pr_number must be >= 1.")
    try:
        _validate_repo(repo_value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    assert repo_value is not None and pr_number is not None  # noqa: S101
    return repo_value, pr_number


@evidence_router.post(
    "",
    response_model=EvidenceDetailResponse,
    status_code=201,
    dependencies=[Depends(rate_limit_dependency)],
)
@evidence_router.post(
    "/",
    response_model=EvidenceDetailResponse,
    status_code=201,
    dependencies=[Depends(rate_limit_dependency)],
    include_in_schema=False,
)
async def create_evidence(
    request: Request,
    file: Annotated[UploadFile, File()],
    kind: Annotated[str, Form()],
    filename: Annotated[str | None, Form()] = None,
    content_type: Annotated[str | None, Form()] = None,
    title: Annotated[str | None, Form()] = None,
    description: Annotated[str | None, Form()] = None,
    tags: Annotated[str | None, Form()] = None,
    repo: Annotated[str | None, Form()] = None,
    pr_number: Annotated[int | None, Form()] = None,
    agent_id: Annotated[str | None, Form()] = None,
) -> EvidenceDetailResponse:
    """One-shot evidence upload for agents that cannot send base64 over MCP.

    Requires a signed-in Neura user (per-user bearer or proxy identity).
    The shared service token alone is 401. Cap is the 25 MB HTTP upload
    limit; larger files must use the presigned MCP curl path.
    """
    user_id = _require_signed_in_user(request)
    if kind not in _EVIDENCE_KINDS:
        raise HTTPException(
            status_code=422,
            detail=f"kind must be one of {sorted(_EVIDENCE_KINDS)}.",
        )
    pr_scope = _optional_http_pr_scope(repo, pr_number)
    safe_name = (filename or file.filename or "upload.bin").strip() or "upload.bin"
    declared_type = (content_type or file.content_type or "application/octet-stream").strip()
    normalized_content_type = normalize_evidence_content_type(declared_type, safe_name)
    max_bytes = get_agent_workbench_settings().max_upload_bytes
    data = await _read_upload_capped(file, max_bytes)
    if not data:
        raise HTTPException(status_code=422, detail="file is empty")
    try:
        validate_renderable_media_bytes(
            data,
            content_type=normalized_content_type,
            filename=safe_name,
        )
    except MCPToolError as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc
    email = _user_email(request)
    resolved_agent = (agent_id or "").strip() or email or user_id
    evidence_id = new_evidence_id()
    try:
        input_ = EvidenceInput(
            id=evidence_id,
            agent_id=resolved_agent,
            kind=kind,  # type: ignore[arg-type]
            title=title,
            description=description,
            filename=safe_name,
            content_type=normalized_content_type,
            tags=_parse_tags(tags),
            metadata=renderable_media_metadata(
                filename=safe_name,
                content_type=normalized_content_type,
                kind=kind,
                metadata={},
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    storage = _storage()
    key = committed_evidence_key(evidence_id, safe_name)
    try:
        outcome = await storage.upload_bytes(
            key=key,
            data=data,
            content_type=normalized_content_type,
            public=False,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "api.evidence.upload_failed",
            evidence_id=evidence_id,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        raise HTTPException(status_code=502, detail="Failed to store evidence bytes") from exc
    repo_store = await _repo()
    row = await repo_store.insert(
        input_,
        r2_key=outcome.r2_key,
        public_url=outcome.public_url,
        size_bytes=outcome.size_bytes,
        checksum_sha256=outcome.checksum_sha256,
        created_by=email,
        evidence_id=evidence_id,
    )
    if pr_scope is not None:
        await repo_store.attach_link(
            row.id,
            kind="github_pr",
            repo=pr_scope[0],
            pr_number=pr_scope[1],
        )
    from neura.workbench.workbench_mcp import _maybe_enqueue_transcode

    await _maybe_enqueue_transcode(row.content_type, row.id, repo_store)
    links = await repo_store.list_links(row.id)
    return EvidenceDetailResponse(
        id=row.id,
        kind=row.kind,
        status=row.status,
        title=row.title,
        filename=row.filename,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
        metadata=row.metadata,
        player_url=evidence_player_url(row.id),
        attachments=[link.model_dump(mode="json") for link in links],
        transcode=_transcode_block(row),
        created_at=row.created_at,
    )


__all__ = [
    "EvidenceDetailResponse",
    "evidence_router",
]
