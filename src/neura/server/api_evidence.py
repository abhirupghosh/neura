"""Bearer-auth player API for generic workbench evidence.

``GET /api/evidence/{id}`` returns JSON metadata for the dashboard
player. ``GET /api/evidence/{id}/media`` streams the original bytes (or
the derived MP4 when ``transcode.status=ready`` and ``mp4_r2_key`` is
set) through this process so the browser never follows a redirect to
R2. HTTP Range is honored with 206.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from neura.agent_workbench.pool import (
    AgentWorkbenchNotConfiguredError,
)
from neura.agent_workbench.pool import (
    get_pool as get_workbench_pool,
)
from neura.agent_workbench.storage import (
    AgentWorkbenchStorage,
    build_storage_from_settings,
)
from neura.config import get_settings
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.workbench.evidence_repo import EvidenceRepo, evidence_player_url
from neura.workbench.models import Evidence

log = structlog.get_logger(__name__)

evidence_router = APIRouter(
    prefix="/api/evidence",
    tags=["evidence"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

_RANGE_RE = re.compile(r"bytes\s*=\s*(\d*)-(\d*)\s*$", re.IGNORECASE)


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


def _playback_target(row: Evidence) -> tuple[str, str]:
    """Return (r2_key, content_type) for the player stream.

    When ffmpeg has produced a derived MP4 (PR 2), serve that. Native
    MP4 uploads seed ``transcode.status=ready`` without ``mp4_r2_key``
    and play from the original object.
    """
    transcode = _transcode_block(row) or {}
    mp4_key = transcode.get("mp4_r2_key")
    if transcode.get("status") == "ready" and mp4_key:
        return str(mp4_key), "video/mp4"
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


def _content_disposition(filename: str) -> str:
    safe = filename.replace("\\", "_").replace('"', "_")
    return f'inline; filename="{safe}"'


async def _load_row(evidence_id: str) -> Evidence:
    row_id = _parse_uuid(evidence_id)
    repo = await _repo()
    row = await repo.get(row_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Evidence not found")
    return row


@evidence_router.get("/{evidence_id}/media")
async def get_evidence_media(evidence_id: str, request: Request) -> Response:
    row = await _load_row(evidence_id)
    key, content_type = _playback_target(row)
    storage = _storage()
    parsed = _parse_range_header(request.headers.get("range"))
    try:
        if parsed is None:
            data = await storage.download(key)
            return Response(
                content=data,
                media_type=content_type,
                headers={
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(len(data)),
                    "Content-Disposition": _content_disposition(row.filename),
                    "Cache-Control": "private, max-age=3600",
                },
            )
        kind, start, end, suffix = parsed
        if kind == "suffix":
            ranged = await storage.get_range(key, suffix=suffix)
        else:
            ranged = await storage.get_range(key, start, end)
    except Exception as exc:  # noqa: BLE001 -- map storage failures
        log.warning(
            "api.evidence.media_read_failed",
            evidence_id=row.id,
            r2_key=key,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        raise HTTPException(status_code=502, detail="Failed to read evidence bytes") from exc

    return Response(
        content=ranged.data,
        status_code=206,
        media_type=content_type,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Length": str(len(ranged.data)),
            "Content-Range": (f"bytes {ranged.start}-{ranged.end}/{ranged.total_size}"),
            "Content-Disposition": _content_disposition(row.filename),
            "Cache-Control": "private, max-age=3600",
        },
    )


@evidence_router.get("/{evidence_id}", response_model=EvidenceDetailResponse)
async def get_evidence_metadata(evidence_id: str) -> EvidenceDetailResponse:
    row = await _load_row(evidence_id)
    repo = await _repo()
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


__all__ = [
    "EvidenceDetailResponse",
    "evidence_router",
]
