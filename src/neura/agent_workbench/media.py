"""Media helpers for PR-evidence uploads.

The PR-evidence MCP accepts arbitrary artifacts, but only a small subset is
safe and useful to render inline on the PR Companion page. Keep that policy
central here so the legacy and consolidated MCP servers stay in sync.

Renderable video: WebM + MP4. Renderable images: PNG + JPEG + WebP.
"""

from __future__ import annotations

from pathlib import PurePath
from typing import Any, Literal

from neura.server.mcp_auth import MCPToolError

RenderableMediaKind = Literal["image", "video"]

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SIGNATURE = b"\xff\xd8\xff"
_WEBM_EBML_SIGNATURE = b"\x1aE\xdf\xa3"
_WEBP_RIFF = b"RIFF"
_WEBP_TAG = b"WEBP"
_MP4_FTYP = b"ftyp"

_RENDERABLE_BY_CONTENT_TYPE: dict[str, tuple[RenderableMediaKind, str]] = {
    "image/png": ("image", "png"),
    "image/jpeg": ("image", "jpeg"),
    "image/jpg": ("image", "jpeg"),
    "image/webp": ("image", "webp"),
    "video/webm": ("video", "webm"),
    "video/mp4": ("video", "mp4"),
}

_CONTENT_TYPE_ALIASES = {
    "image/jpg": "image/jpeg",
}

_CONTENT_TYPE_BY_EXTENSION = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".webm": "video/webm",
    ".mp4": "video/mp4",
}


def _looks_like_jpeg(data: bytes) -> bool:
    return data.startswith(_JPEG_SIGNATURE)


def _looks_like_webp(data: bytes) -> bool:
    return len(data) >= 12 and data.startswith(_WEBP_RIFF) and data[8:12] == _WEBP_TAG


def _looks_like_mp4(data: bytes) -> bool:
    return len(data) >= 8 and data[4:8] == _MP4_FTYP


def normalize_evidence_content_type(content_type: str, filename: str) -> str:
    """Return the canonical content type for known renderable evidence."""
    ctype = (content_type or "").split(";", 1)[0].strip().lower()
    ctype = _CONTENT_TYPE_ALIASES.get(ctype, ctype)
    if ctype in _RENDERABLE_BY_CONTENT_TYPE:
        return ctype
    ext = PurePath(filename or "").suffix.lower()
    return _CONTENT_TYPE_BY_EXTENSION.get(ext, content_type.strip() or "application/octet-stream")


def renderable_media_metadata(
    *,
    filename: str,
    content_type: str,
    kind: str,
    metadata: dict[str, Any] | None,
) -> dict[str, Any]:
    """Attach authoritative render metadata for the five renderable formats.

    Video WebM seeds ``transcode.status=pending`` (ffmpeg lands in PR 2).
    Video MP4 seeds ``transcode.status=ready`` with no ``mp4_r2_key`` —
    the original is already playable. Non-video omits ``transcode``.
    """
    enriched = dict(metadata or {})
    # Callers may plant metadata.transcode.mp4_r2_key. Never persist it —
    # playback only trusts a server-written derived key for this evidence id.
    enriched.pop("transcode", None)
    normalized = normalize_evidence_content_type(content_type, filename)
    media = _RENDERABLE_BY_CONTENT_TYPE.get(normalized)
    if media is None:
        return enriched

    media_kind, media_format = media
    enriched.update(
        {
            "renderable": True,
            "media_kind": media_kind,
            "media_format": media_format,
            "preview_kind": "image" if media_kind == "image" else "video",
        }
    )
    if kind == "screenshot" and media_kind == "image":
        enriched.setdefault("artifact_role", "screenshot")
    if kind == "video" and media_kind == "video":
        enriched.setdefault("artifact_role", "recording")
    if normalized == "video/webm":
        enriched["transcode"] = {"status": "pending"}
    elif normalized == "video/mp4":
        enriched["transcode"] = {"status": "ready"}
    return enriched


def validate_renderable_media_bytes(
    data: bytes,
    *,
    content_type: str,
    filename: str,
) -> None:
    """Reject claimed renderable evidence when the bytes are clearly not that media."""
    normalized = normalize_evidence_content_type(content_type, filename)
    if normalized == "image/png" and not data.startswith(_PNG_SIGNATURE):
        raise MCPToolError(
            category="client",
            code="invalid_media",
            message="PNG evidence must start with a valid PNG signature.",
        )
    if normalized in {"image/jpeg", "image/jpg"} and not _looks_like_jpeg(data):
        raise MCPToolError(
            category="client",
            code="invalid_media",
            message="JPEG evidence must start with a valid JPEG signature.",
        )
    if normalized == "image/webp" and not _looks_like_webp(data):
        raise MCPToolError(
            category="client",
            code="invalid_media",
            message="WebP evidence must start with a valid RIFF/WEBP signature.",
        )
    if normalized == "video/webm" and not data.startswith(_WEBM_EBML_SIGNATURE):
        raise MCPToolError(
            category="client",
            code="invalid_media",
            message="WebM evidence must start with a valid EBML/WebM signature.",
        )
    if normalized == "video/mp4" and not _looks_like_mp4(data):
        raise MCPToolError(
            category="client",
            code="invalid_media",
            message="MP4 evidence must contain an 'ftyp' box at offset 4.",
        )


__all__ = [
    "normalize_evidence_content_type",
    "renderable_media_metadata",
    "validate_renderable_media_bytes",
]
