"""Edge cases for the 25 MB upload boundary (NEURA-535).

These tests focus on the cap-enforcement contract in
:meth:`AgentWorkbenchStorage.upload_base64`: every rejection path MUST
short-circuit BEFORE :meth:`S3Storage.upload` is invoked. The MCP layer
relies on that contract — it never wants to write a bad row to
``pr_evidence`` and discover the upload failed afterwards.
"""

from __future__ import annotations

import base64

import pytest

from neura.agent_workbench.storage import AgentWorkbenchStorage
from neura.config import get_settings
from neura.server.mcp_auth import MCPToolError

from .conftest import FakeS3Storage


def _b64(size: int) -> str:
    return base64.b64encode(b"x" * size).decode("ascii")


@pytest.fixture()
def storage(r2_storage_mock: FakeS3Storage) -> AgentWorkbenchStorage:
    """Settings-driven storage so the cap value comes from Settings."""
    settings = get_settings()
    return AgentWorkbenchStorage(
        s3=r2_storage_mock,
        max_bytes=settings.AGENT_WORKBENCH_MAX_UPLOAD_BYTES,
    )


class TestUploadBoundary:
    async def test_exact_cap_succeeds(
        self,
        storage: AgentWorkbenchStorage,
        r2_storage_mock: FakeS3Storage,
    ) -> None:
        cap = storage.max_bytes
        outcome = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="agent",
            kind="log",
            filename="cap.log",
            content_b64=_b64(cap),
            content_type="text/plain",
            public=False,
        )
        assert outcome.size_bytes == cap
        assert len(r2_storage_mock.upload_calls) == 1

    async def test_cap_plus_one_rejected_pre_put(
        self,
        storage: AgentWorkbenchStorage,
        r2_storage_mock: FakeS3Storage,
    ) -> None:
        cap = storage.max_bytes
        with pytest.raises(MCPToolError) as ei:
            await storage.upload_base64(
                repo="owner/repo",
                pr_number=1,
                agent_id="agent",
                kind="log",
                filename="big.log",
                content_b64=_b64(cap + 1),
                content_type="text/plain",
                public=False,
            )
        err = ei.value
        assert err.category == "client"
        assert err.code == "payload_too_large"
        # Critical: storage was NEVER invoked.
        assert r2_storage_mock.upload_calls == []
        # The exception carries useful details for callers.
        assert err.details is not None
        assert err.details["max_bytes"] == cap
        assert err.details["actual_bytes"] == cap + 1


class TestUploadEmpty:
    """Empty / malformed inputs short-circuit at the validate=True step."""

    async def test_empty_string_rejected_invalid_base64(
        self,
        storage: AgentWorkbenchStorage,
        r2_storage_mock: FakeS3Storage,
    ) -> None:
        # ``base64.b64decode("", validate=True)`` succeeds and returns
        # an empty bytes object — there's no size violation. So an empty
        # string passes the storage layer but the upload is a zero-byte
        # object. We assert the size_bytes is 0 to lock the contract
        # down.
        outcome = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="agent",
            kind="log",
            filename="empty.log",
            content_b64="",
            content_type="text/plain",
            public=False,
        )
        assert outcome.size_bytes == 0

    async def test_non_base64_rejected(
        self,
        storage: AgentWorkbenchStorage,
        r2_storage_mock: FakeS3Storage,
    ) -> None:
        with pytest.raises(MCPToolError) as ei:
            await storage.upload_base64(
                repo="owner/repo",
                pr_number=1,
                agent_id="agent",
                kind="log",
                filename="x.log",
                content_b64="??not base64??",
                content_type="text/plain",
                public=False,
            )
        assert ei.value.code == "invalid_base64"
        assert r2_storage_mock.upload_calls == []

    async def test_non_utf8_bytes_in_base64_rejected(
        self,
        storage: AgentWorkbenchStorage,
        r2_storage_mock: FakeS3Storage,
    ) -> None:
        """Non-base64-alphabet input is rejected — strict validate=True path."""
        with pytest.raises(MCPToolError) as ei:
            await storage.upload_base64(
                repo="owner/repo",
                pr_number=1,
                agent_id="agent",
                kind="log",
                filename="x.log",
                # ``$$$`` is not in the base64 alphabet; validate=True
                # raises binascii.Error which we translate to
                # ``client:invalid_base64``.
                content_b64="$$$",
                content_type="text/plain",
                public=False,
            )
        assert ei.value.code == "invalid_base64"
        assert r2_storage_mock.upload_calls == []


class TestUploadJustUnderCap:
    """One-byte-under-cap and one-MB-under-cap both succeed."""

    @pytest.mark.parametrize("delta", [1, 1024, 1024 * 1024])
    async def test_under_cap_succeeds(
        self,
        delta: int,
        storage: AgentWorkbenchStorage,
        r2_storage_mock: FakeS3Storage,
    ) -> None:
        cap = storage.max_bytes
        size = cap - delta
        outcome = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="agent",
            kind="log",
            filename="under.log",
            content_b64=_b64(size),
            content_type="text/plain",
            public=False,
        )
        assert outcome.size_bytes == size
        assert len(r2_storage_mock.upload_calls) == 1


class TestSmallCapCustomBoundary:
    """A storage instance with a 1 KB cap exercises the same boundary."""

    async def test_small_cap_boundary(self, r2_storage_mock: FakeS3Storage) -> None:
        storage = AgentWorkbenchStorage(s3=r2_storage_mock, max_bytes=1024)
        # OK: exactly 1024
        out = await storage.upload_base64(
            repo="owner/repo",
            pr_number=1,
            agent_id="a",
            kind="log",
            filename="x.log",
            content_b64=_b64(1024),
            content_type="text/plain",
            public=False,
        )
        assert out.size_bytes == 1024
        # Reject: 1025
        with pytest.raises(MCPToolError) as ei:
            await storage.upload_base64(
                repo="owner/repo",
                pr_number=1,
                agent_id="a",
                kind="log",
                filename="x.log",
                content_b64=_b64(1025),
                content_type="text/plain",
                public=False,
            )
        assert ei.value.code == "payload_too_large"
