"""Unit tests for :mod:`neura.agent_workbench.media`.

Covers the five renderable formats (PNG, JPEG, WebP, WebM, MP4),
extension / alias mapping, transcode metadata seeding, and rejection of
mismatched magic bytes.
"""

from __future__ import annotations

import pytest

from neura.agent_workbench.media import (
    normalize_evidence_content_type,
    renderable_media_metadata,
    validate_renderable_media_bytes,
)
from neura.server.mcp_auth import MCPToolError

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 8
_WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 4
_WEBM = b"\x1aE\xdf\xa3" + b"\x00" * 8
_MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 8
_GARBAGE = b"not-a-media-file"


class TestNormalizeContentType:
    def test_png_and_webm_passthrough(self) -> None:
        assert normalize_evidence_content_type("image/png", "x.bin") == "image/png"
        assert normalize_evidence_content_type("video/webm", "x.bin") == "video/webm"

    def test_jpeg_aliases_and_extensions(self) -> None:
        assert normalize_evidence_content_type("image/jpeg", "x.bin") == "image/jpeg"
        assert normalize_evidence_content_type("image/jpg", "x.bin") == "image/jpeg"
        assert normalize_evidence_content_type("application/octet-stream", "shot.jpg") == (
            "image/jpeg"
        )
        assert normalize_evidence_content_type("application/octet-stream", "shot.jpeg") == (
            "image/jpeg"
        )

    def test_webp_and_mp4_extensions(self) -> None:
        assert normalize_evidence_content_type("image/webp", "x.bin") == "image/webp"
        assert normalize_evidence_content_type("video/mp4", "x.bin") == "video/mp4"
        assert normalize_evidence_content_type("application/octet-stream", "a.webp") == (
            "image/webp"
        )
        assert normalize_evidence_content_type("application/octet-stream", "a.mp4") == "video/mp4"

    def test_unknown_falls_back_to_declared_or_octet(self) -> None:
        assert normalize_evidence_content_type("text/plain", "trace.log") == "text/plain"
        assert normalize_evidence_content_type("", "") == "application/octet-stream"


class TestRenderableMetadata:
    def test_png_seeds_image_fields_without_transcode(self) -> None:
        meta = renderable_media_metadata(
            filename="login.png",
            content_type="image/png",
            kind="screenshot",
            metadata={"viewport": "390x844"},
        )
        assert meta["renderable"] is True
        assert meta["media_kind"] == "image"
        assert meta["media_format"] == "png"
        assert meta["preview_kind"] == "image"
        assert meta["artifact_role"] == "screenshot"
        assert meta["viewport"] == "390x844"
        assert "transcode" not in meta

    def test_jpeg_and_webp_are_images_without_transcode(self) -> None:
        jpeg = renderable_media_metadata(
            filename="shot.jpg",
            content_type="image/jpg",
            kind="screenshot",
            metadata=None,
        )
        assert jpeg["media_format"] == "jpeg"
        assert jpeg["media_kind"] == "image"
        assert "transcode" not in jpeg

        webp = renderable_media_metadata(
            filename="shot.webp",
            content_type="image/webp",
            kind="screenshot",
            metadata=None,
        )
        assert webp["media_format"] == "webp"
        assert "transcode" not in webp

    def test_webm_seeds_pending_transcode(self) -> None:
        meta = renderable_media_metadata(
            filename="rec.webm",
            content_type="video/webm",
            kind="video",
            metadata=None,
        )
        assert meta["media_format"] == "webm"
        assert meta["preview_kind"] == "video"
        assert meta["artifact_role"] == "recording"
        assert meta["transcode"] == {"status": "pending"}
        assert "mp4_r2_key" not in meta["transcode"]

    def test_mp4_seeds_ready_transcode_without_derived_key(self) -> None:
        meta = renderable_media_metadata(
            filename="rec.mp4",
            content_type="video/mp4",
            kind="video",
            metadata=None,
        )
        assert meta["media_format"] == "mp4"
        assert meta["transcode"] == {"status": "ready"}
        assert "mp4_r2_key" not in meta["transcode"]

    def test_non_renderable_leaves_metadata_untouched(self) -> None:
        meta = renderable_media_metadata(
            filename="trace.log",
            content_type="text/plain",
            kind="log",
            metadata={"n": 1},
        )
        assert meta == {"n": 1}

    def test_client_transcode_key_is_stripped(self) -> None:
        meta = renderable_media_metadata(
            filename="shot.png",
            content_type="image/png",
            kind="screenshot",
            metadata={"transcode": {"status": "ready", "mp4_r2_key": "agents/stolen"}},
        )
        assert "transcode" not in meta
        log_meta = renderable_media_metadata(
            filename="trace.log",
            content_type="text/plain",
            kind="log",
            metadata={"transcode": {"status": "ready", "mp4_r2_key": "agents/stolen"}},
        )
        assert "transcode" not in log_meta


class TestValidateRenderableBytes:
    @pytest.mark.parametrize(
        ("data", "content_type", "filename"),
        [
            (_PNG, "image/png", "a.png"),
            (_JPEG, "image/jpeg", "a.jpg"),
            (_JPEG, "image/jpg", "a.jpeg"),
            (_WEBP, "image/webp", "a.webp"),
            (_WEBM, "video/webm", "a.webm"),
            (_MP4, "video/mp4", "a.mp4"),
        ],
    )
    def test_matching_magic_accepted(self, data: bytes, content_type: str, filename: str) -> None:
        validate_renderable_media_bytes(data, content_type=content_type, filename=filename)

    @pytest.mark.parametrize(
        ("data", "content_type", "filename"),
        [
            (_GARBAGE, "image/png", "a.png"),
            (_GARBAGE, "image/jpeg", "a.jpg"),
            (_GARBAGE, "image/jpg", "a.jpeg"),
            (_GARBAGE, "image/webp", "a.webp"),
            (_GARBAGE, "video/webm", "a.webm"),
            (_GARBAGE, "video/mp4", "a.mp4"),
            (_PNG, "image/jpeg", "a.jpg"),
            (_JPEG, "image/png", "a.png"),
            (_WEBM, "video/mp4", "a.mp4"),
            (_MP4, "video/webm", "a.webm"),
            (b"RIFF\x10\x00\x00\x00XXXX", "image/webp", "a.webp"),
            (b"\x00\x00\x00\x18mdat", "video/mp4", "a.mp4"),
        ],
    )
    def test_mismatched_magic_rejected(self, data: bytes, content_type: str, filename: str) -> None:
        with pytest.raises(MCPToolError) as ei:
            validate_renderable_media_bytes(data, content_type=content_type, filename=filename)
        assert ei.value.category == "client"
        assert ei.value.code == "invalid_media"

    def test_extension_drives_validation_when_type_is_octet(self) -> None:
        with pytest.raises(MCPToolError) as ei:
            validate_renderable_media_bytes(
                _GARBAGE, content_type="application/octet-stream", filename="shot.webp"
            )
        assert ei.value.code == "invalid_media"
        validate_renderable_media_bytes(
            _WEBP, content_type="application/octet-stream", filename="shot.webp"
        )

    def test_non_renderable_bytes_are_not_inspected(self) -> None:
        validate_renderable_media_bytes(_GARBAGE, content_type="text/plain", filename="trace.log")
