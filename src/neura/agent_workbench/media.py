"""Media helpers for PR-evidence uploads.

The PR-evidence MCP accepts arbitrary artifacts, but only a small subset is
safe and useful to render inline on the PR Companion page. Keep that policy
central here so the legacy and consolidated MCP servers stay in sync.
"""

from __future__ import annotations

from pathlib import PurePath
from typing import Any, Literal

from neura.server.mcp_auth import MCPToolError

RenderableMediaKind = Literal["image", "video"]

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_WEBM_EBML_SIGNATURE = b"\x1aE\xdf\xa3"

_RENDERABLE_BY_CONTENT_TYPE: dict[str, tuple[RenderableMediaKind, str]] = {
    "image/png": ("image", "png"),
    "video/webm": ("video", "webm"),
}

_CONTENT_TYPE_BY_EXTENSION = {
    ".png": "image/png",
    ".webm": "video/webm",
}


def normalize_evidence_content_type(content_type: str, filename: str) -> str:
    """Return the canonical content type for known renderable evidence."""
    ctype = (content_type or "").split(";", 1)[0].strip().lower()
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
    """Attach authoritative render metadata for PNG screenshots and WebM videos."""
    enriched = dict(metadata or {})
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
    return enriched


def validate_renderable_media_bytes(
    data: bytes,
    *,
    content_type: str,
    filename: str,
) -> None:
    """Reject claimed PNG/WebM evidence when the bytes are clearly not that media."""
    normalized = normalize_evidence_content_type(content_type, filename)
    if normalized == "image/png" and not data.startswith(_PNG_SIGNATURE):
        raise MCPToolError(
            category="client",
            code="invalid_media",
            message="PNG evidence must start with a valid PNG signature.",
        )
    if normalized == "video/webm" and not data.startswith(_WEBM_EBML_SIGNATURE):
        raise MCPToolError(
            category="client",
            code="invalid_media",
            message="WebM evidence must start with a valid EBML/WebM signature.",
        )


__all__ = [
    "normalize_evidence_content_type",
    "renderable_media_metadata",
    "validate_renderable_media_bytes",
]
