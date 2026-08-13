"""Unit tests for :mod:`neura.agent_workbench.storage`.

Drives :class:`AgentWorkbenchStorage` with the :class:`FakeS3Storage`
from :mod:`conftest`. Exercises:

- The key template (``agents/{repo}/{pr}/{agent}/{kind}/<uuid>-<filename>``)
- Filename sanitization (path traversal, weird chars, length cap)
- The 25 MB decoded-byte upload cap
- Public vs private URL behaviour
- ``presign_get`` TTL passthrough
- Best-effort delete swallowing failures
"""

from __future__ import annotations

import base64

import pytest

from neura.agent_workbench.storage import (
    AgentWorkbenchStorage,
    _build_key,
    _sanitize_filename,
    build_storage_from_settings,
    committed_evidence_key,
    derived_mp4_key,
    is_derived_mp4_key,
    is_private_r2_api_url,
)
from neura.server.mcp_auth import MCPToolError

from .conftest import FakeS3Storage

# ---------------------------------------------------------------------------
# _sanitize_filename
# ---------------------------------------------------------------------------


class TestSanitizeFilename:
    def test_strips_dot_dot(self) -> None:
        assert _sanitize_filename("../etc/passwd") == "etcpasswd"

    def test_drops_unsafe_chars(self) -> None:
        # space + ! + @ + # are all stripped; the period is preserved.
        assert _sanitize_filename("weird chars!@#.png") == "weirdchars.png"

    def test_keeps_underscore_dot_dash(self) -> None:
        assert _sanitize_filename("my_file-1.png") == "my_file-1.png"

    def test_truncates_at_200_chars(self) -> None:
        very_long = "a" * 1000 + ".png"
        out = _sanitize_filename(very_long)
        assert len(out) == 200

    def test_empty_falls_back_to_file(self) -> None:
        assert _sanitize_filename("") == "file"

    def test_pure_dots_falls_back_to_file(self) -> None:
        # "..." → strip ".." → "." → strip(".") → "" → "file"
        assert _sanitize_filename("...") == "file"

    def test_unicode_dropped(self) -> None:
        # Unicode chars outside [A-Za-z0-9._-] are stripped entirely.
        # After dropping ファイル we have ".png" which then has its
        # leading dot stripped → "png".
        assert _sanitize_filename("ファイル.png") == "png"

    def test_only_unicode_falls_back_to_file(self) -> None:
        assert _sanitize_filename("ファイル") == "file"


# ---------------------------------------------------------------------------
# _build_key
# ---------------------------------------------------------------------------


class TestBuildKey:
    def test_template_shape(self) -> None:
        key = _build_key(
            repo="abhirupghosh/neura",
            pr_number=42,
            agent_id="claude-test",
            kind="screenshot",
            filename="login.png",
        )
        # Repo slash preserved; uuid prefix is 12 hex chars
        prefix = "agents/abhirupghosh/neura/42/claude-test/screenshot/"
        assert key.startswith(prefix)
        rest = key[len(prefix) :]
        # "<uuid12>-<filename>"
        uid, _, filename = rest.partition("-")
        assert len(uid) == 12
        int(uid, 16)  # raises if non-hex
        assert filename == "login.png"


class TestEvidenceKeys:
    def test_committed_and_derived_keys(self) -> None:
        eid = "11111111-1111-1111-1111-111111111111"
        assert committed_evidence_key(eid, "clip.webm") == (f"evidence/{eid}/committed/clip.webm")
        assert committed_evidence_key(eid, "clip.webm", checksum="abc123def4567890ffff") == (
            f"evidence/{eid}/committed/abc123def4567890-clip.webm"
        )
        assert derived_mp4_key(eid) == f"evidence/{eid}/derived.mp4"
        assert is_derived_mp4_key(eid, derived_mp4_key(eid))
        assert not is_derived_mp4_key(eid, "agents/other/derived.mp4")

    async def test_base64_evidence_avoids_derived_mp4_alias(
        self, r2_storage_mock: FakeS3Storage
    ) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=25 * 1024 * 1024)
        eid = "11111111-1111-1111-1111-111111111111"
        outcome = await storage.upload_base64_for_evidence(
            evidence_id=eid,
            filename="derived.mp4",
            content_b64=_webm_payload(32),
            content_type="video/webm",
            public=False,
        )
        assert outcome.r2_key == f"evidence/{eid}/committed/derived.mp4"
        assert not is_derived_mp4_key(eid, outcome.r2_key)
        assert outcome.r2_key != derived_mp4_key(eid)

    def test_unique_per_call(self) -> None:
        k1 = _build_key(repo="a/b", pr_number=1, agent_id="a", kind="log", filename="x.png")
        k2 = _build_key(repo="a/b", pr_number=1, agent_id="a", kind="log", filename="x.png")
        assert k1 != k2

    def test_sanitizes_filename_in_key(self) -> None:
        key = _build_key(
            repo="a/b",
            pr_number=1,
            agent_id="agent",
            kind="other",
            filename="../etc/passwd",
        )
        assert key.endswith("-etcpasswd")
        assert ".." not in key


# ---------------------------------------------------------------------------
# upload_base64
# ---------------------------------------------------------------------------


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_WEBM_EBML_SIGNATURE = b"\x1aE\xdf\xa3"


def _payload(size: int) -> str:
    return base64.b64encode(b"a" * size).decode("ascii")


def _payload_bytes(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _png_payload(size: int) -> str:
    assert size >= len(_PNG_SIGNATURE)
    return _payload_bytes(_PNG_SIGNATURE + (b"a" * (size - len(_PNG_SIGNATURE))))


def _webm_payload(size: int) -> str:
    assert size >= len(_WEBM_EBML_SIGNATURE)
    return _payload_bytes(_WEBM_EBML_SIGNATURE + (b"\x00" * (size - len(_WEBM_EBML_SIGNATURE))))


class TestUploadBase64:
    async def test_happy_path(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=25 * 1024 * 1024)
        outcome = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="agent",
            kind="screenshot",
            filename="login.png",
            content_b64=_png_payload(64),
            content_type="image/png",
            public=False,
        )
        assert outcome.size_bytes == 64
        assert outcome.r2_key.endswith("login.png")
        assert outcome.public_url is None
        assert outcome.content_type == "image/png"
        # The fake recorded exactly one upload with the matching size.
        assert len(r2_storage_mock.upload_calls) == 1
        call = r2_storage_mock.upload_calls[0]
        assert call["size"] == 64
        assert call["content_type"] == "image/png"
        assert call["public"] is False

    async def test_webm_happy_path(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=25 * 1024 * 1024)
        outcome = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="agent",
            kind="video",
            filename="recording.webm",
            content_b64=_webm_payload(32),
            content_type="video/webm",
            public=True,
        )
        assert outcome.size_bytes == 32
        assert outcome.public_url is not None
        assert outcome.content_type == "video/webm"
        assert r2_storage_mock.upload_calls[0]["content_type"] == "video/webm"

    async def test_invalid_png_rejected_pre_put(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        with pytest.raises(MCPToolError) as ei:
            await storage.upload_base64(
                repo="owner/repo",
                pr_number=1,
                agent_id="agent",
                kind="screenshot",
                filename="login.png",
                content_b64=_payload(64),
                content_type="image/png",
                public=False,
            )
        assert ei.value.category == "client"
        assert ei.value.code == "invalid_media"
        assert r2_storage_mock.upload_calls == []

    async def test_invalid_webm_extension_rejected_pre_put(
        self, r2_storage_mock: FakeS3Storage
    ) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        with pytest.raises(MCPToolError) as ei:
            await storage.upload_base64(
                repo="owner/repo",
                pr_number=1,
                agent_id="agent",
                kind="video",
                filename="recording.webm",
                content_b64=_payload(64),
                content_type="application/octet-stream",
                public=False,
            )
        assert ei.value.category == "client"
        assert ei.value.code == "invalid_media"
        assert r2_storage_mock.upload_calls == []

    async def test_public_returns_public_url(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=25 * 1024 * 1024)
        outcome = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="agent",
            kind="log",
            filename="trace.log",
            content_b64=_payload(10),
            content_type="text/plain",
            public=True,
        )
        assert outcome.public_url is not None
        assert outcome.public_url.startswith("https://r2-public.test/")
        assert outcome.public_url.endswith("trace.log")

    async def test_public_without_base_url_returns_none(self) -> None:
        """If the fake S3 reports no public_base_url, ``public_url`` is None."""
        fake = FakeS3Storage(public_base_url="")
        storage = AgentWorkbenchStorage(s3=fake, max_bytes=25 * 1024 * 1024)
        outcome = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="agent",
            kind="log",
            filename="trace.log",
            content_b64=_payload(8),
            content_type="text/plain",
            public=True,
        )
        assert outcome.public_url is None

    async def test_size_cap_rejects_pre_put(self, r2_storage_mock: FakeS3Storage) -> None:
        """A payload over the cap raises BEFORE any put_object call."""
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        with pytest.raises(MCPToolError) as ei:
            await storage.upload_base64(
                repo="owner/repo",
                pr_number=1,
                agent_id="agent",
                kind="log",
                filename="big.log",
                content_b64=_payload(1025),
                content_type="text/plain",
                public=False,
            )
        err = ei.value
        assert err.category == "client"
        assert err.code == "payload_too_large"
        assert err.details == {"max_bytes": 1024, "actual_bytes": 1025}
        # Critically — the underlying upload was never called.
        assert r2_storage_mock.upload_calls == []

    async def test_size_cap_exact_boundary_succeeds(self, r2_storage_mock: FakeS3Storage) -> None:
        """At the boundary the upload is accepted."""
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        outcome = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="agent",
            kind="log",
            filename="ok.log",
            content_b64=_payload(1024),
            content_type="text/plain",
            public=False,
        )
        assert outcome.size_bytes == 1024
        assert len(r2_storage_mock.upload_calls) == 1

    async def test_invalid_base64_raises(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        with pytest.raises(MCPToolError) as ei:
            await storage.upload_base64(
                repo="owner/repo",
                pr_number=1,
                agent_id="agent",
                kind="log",
                filename="x.log",
                content_b64="!!!not base64 at all!!!",
                content_type="text/plain",
                public=False,
            )
        err = ei.value
        assert err.category == "client"
        assert err.code == "invalid_base64"
        assert r2_storage_mock.upload_calls == []

    async def test_storage_failure_surfaces_as_external_error(
        self, r2_storage_mock: FakeS3Storage
    ) -> None:
        r2_storage_mock.upload_should_raise = True
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        with pytest.raises(MCPToolError) as ei:
            await storage.upload_base64(
                repo="owner/repo",
                pr_number=1,
                agent_id="agent",
                kind="log",
                filename="x.log",
                content_b64=_payload(10),
                content_type="text/plain",
                public=False,
            )
        err = ei.value
        assert err.category == "external"
        assert err.code == "storage_unavailable"
        assert err.retry_after_s == 5

    async def test_max_bytes_property(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=12345)
        assert storage.max_bytes == 12345


# ---------------------------------------------------------------------------
# presign_get / delete
# ---------------------------------------------------------------------------


class TestPresignAndDelete:
    async def test_presign_passes_ttl(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        url = await storage.presign_get("some/key", ttl_seconds=900)
        assert "ttl=900" in url
        assert r2_storage_mock.presign_calls == [("some/key", 900)]

    async def test_presign_put_passes_ttl_and_type(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        url = await storage.presign_put(
            "evidence/id/clip.webm",
            ttl_seconds=600,
            content_type="video/webm",
        )
        assert url.startswith("https://r2.test/put/")
        assert r2_storage_mock.presign_put_calls == [("evidence/id/clip.webm", 600, "video/webm")]

    async def test_presign_post_forwards_content_length_range(
        self, r2_storage_mock: FakeS3Storage
    ) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        posted = await storage.presign_post(
            "evidence/id/clip.webm",
            ttl_seconds=600,
            content_type="video/webm",
            max_bytes=100 * 1024 * 1024,
        )
        assert posted["url"].endswith("&max=104857600")
        assert posted["fields"]["key"] == "evidence/id/clip.webm"

    async def test_head_returns_size(self, r2_storage_mock: FakeS3Storage) -> None:
        r2_storage_mock.objects["k"] = b"webm-bytes"
        r2_storage_mock.content_types["k"] = "video/webm"
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        head = await storage.head("k")
        assert head.size_bytes == len(b"webm-bytes")
        assert head.content_type == "video/webm"
        assert r2_storage_mock.head_calls == ["k"]

    async def test_delete_returns_true_on_success(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        deleted = await storage.delete("some/key")
        assert deleted is True
        assert r2_storage_mock.delete_calls == ["some/key"]

    async def test_delete_returns_false_on_failure_no_raise(
        self, r2_storage_mock: FakeS3Storage
    ) -> None:
        r2_storage_mock.delete_should_raise = True
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        # Best-effort: swallow exception, return False.
        deleted_2 = await storage.delete("dead/key")
        assert deleted_2 is False


# ---------------------------------------------------------------------------
# build_storage_from_settings
# ---------------------------------------------------------------------------


class _FakeSettings:
    """Stand-in for the Pydantic Settings object."""

    R2_ENDPOINT_URL = "https://r2.example.com"
    R2_ACCESS_KEY_ID = "key"
    R2_SECRET_ACCESS_KEY = "secret"
    R2_BUCKET = "test-bucket"
    R2_REGION = "auto"
    R2_PUBLIC_BASE_URL = "https://public.example.com"
    AGENT_WORKBENCH_MAX_UPLOAD_BYTES = 12345


class TestBuildStorageFromSettings:
    def test_wires_max_bytes(self) -> None:
        storage = build_storage_from_settings(_FakeSettings())
        assert storage.max_bytes == 12345

    def test_uses_defaults_when_unset(self) -> None:
        class _Empty:
            pass

        storage = build_storage_from_settings(_Empty())
        # Falls back to 25 MB default.
        assert storage.max_bytes == 25 * 1024 * 1024

    def test_returns_agent_workbench_storage(self) -> None:
        storage = build_storage_from_settings(_FakeSettings())
        assert isinstance(storage, AgentWorkbenchStorage)

    def test_unset_public_base_does_not_fallback_to_r2_api_endpoint(self) -> None:
        class _NoPublicBase(_FakeSettings):
            R2_PUBLIC_BASE_URL = ""

        storage = build_storage_from_settings(_NoPublicBase())

        assert storage._s3._public_base == ""  # noqa: SLF001

    def test_ignores_r2_api_endpoint_as_public_base(self) -> None:
        class _BadPublicBase(_FakeSettings):
            R2_ENDPOINT_URL = "https://account-id.r2.cloudflarestorage.com"
            R2_PUBLIC_BASE_URL = "https://account-id.r2.cloudflarestorage.com/test-bucket"

        storage = build_storage_from_settings(_BadPublicBase())

        assert storage._s3._public_base == ""  # noqa: SLF001

    def test_detects_private_r2_api_urls(self) -> None:
        assert is_private_r2_api_url("https://account-id.r2.cloudflarestorage.com/b/key")
        assert not is_private_r2_api_url("https://pub-abcd.r2.dev/b/key")


# ---------------------------------------------------------------------------
# Misc: outcome dataclass / immutability
# ---------------------------------------------------------------------------


class TestUploadOutcome:
    async def test_outcome_fields(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        out = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="agent",
            kind="log",
            filename="x.log",
            content_b64=_payload(4),
            content_type="application/json",
            public=False,
        )
        assert out.size_bytes == 4
        # frozen dataclass — assignment must fail.
        with pytest.raises(Exception):  # noqa: B017,PT011
            out.size_bytes = 99  # type: ignore[misc]

    async def test_outcome_checksum_deterministic(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        b64 = base64.b64encode(b"hello").decode()
        out1 = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="a",
            kind="log",
            filename="x.log",
            content_b64=b64,
            content_type="text/plain",
            public=False,
        )
        out2 = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="a",
            kind="log",
            filename="x.log",
            content_b64=b64,
            content_type="text/plain",
            public=False,
        )
        # Same bytes → same sha256
        assert out1.checksum_sha256 == out2.checksum_sha256
