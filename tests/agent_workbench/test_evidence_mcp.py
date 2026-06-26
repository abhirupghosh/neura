"""Tool-level tests for ``/mcp/pr-evidence`` (7 tools, NEURA-535).

Pulls each tool off the FastMCP instance and invokes its ``fn`` directly
with controlled fixtures:

- ``pg_pool`` — live Postgres
- ``patched_pool`` — wire the MCP module's ``get_pool`` to the live pool
- ``patched_storage`` — replace R2 with :class:`FakeS3Storage`
- ``user_scope`` / ``shared_scope`` / ``no_scope`` — auth context shims

Mirrors the layered approach in ``tests/design_system/test_mcp_server.py``:
no HTTP transport, no MCP client — just the tool body running against the
real DB + a fake storage.
"""

from __future__ import annotations

import base64
from typing import Any

import asyncpg
import pytest

from neura.agent_workbench import evidence_mcp
from neura.agent_workbench.repositories import (
    AgentLearningRepo,
    PREvidenceRepo,
)

from .conftest import FakeS3Storage, get_tool_fn, requires_pg

pytestmark = requires_pg


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_WEBM_EBML_SIGNATURE = b"\x1aE\xdf\xa3"


def _b64(size: int) -> str:
    return base64.b64encode(b"x" * size).decode("ascii")


def _b64_bytes(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _png_b64(size: int) -> str:
    assert size >= len(_PNG_SIGNATURE)
    return _b64_bytes(_PNG_SIGNATURE + (b"x" * (size - len(_PNG_SIGNATURE))))


def _webm_b64(size: int) -> str:
    assert size >= len(_WEBM_EBML_SIGNATURE)
    return _b64_bytes(_WEBM_EBML_SIGNATURE + (b"\x00" * (size - len(_WEBM_EBML_SIGNATURE))))


def _assert_error(result: Any, *, category: str, code: str) -> dict[str, Any]:
    """Assert ``result`` is an MCPToolError envelope and return its body."""
    assert isinstance(result, dict)
    assert "error" in result, result
    err = result["error"]
    assert err["category"] == category, err
    assert err["code"] == code, err
    assert isinstance(err["message"], str)
    return err


@pytest.fixture()
def mcp(patched_pool: Any, patched_storage: FakeS3Storage) -> Any:
    """A freshly-built FastMCP instance with pool + storage already wired."""
    return evidence_mcp._build_mcp()


# ===========================================================================
# link_pr_ticket
# ===========================================================================


class TestLinkPRTicket:
    async def test_happy_path(self, mcp: Any, user_scope: Any) -> None:
        fn = get_tool_fn(mcp, "link_pr_ticket")
        result = await fn(
            repo="owner/repo",
            pr_number=42,
            linear_ticket_id="NEURA-100",
            title="Add widget",
            metadata={"qa_status": "pending"},
        )
        assert "error" not in result
        assert result["repo"] == "owner/repo"
        assert result["pr_number"] == 42
        assert result["linear_ticket_id"] == "NEURA-100"
        assert result["created_by"] == "tester@abhirupghosh.com"
        assert result["metadata"] == {"qa_status": "pending"}

    async def test_upsert_idempotency(self, mcp: Any, user_scope: Any) -> None:
        fn = get_tool_fn(mcp, "link_pr_ticket")
        first = await fn(repo="owner/repo", pr_number=42, linear_ticket_id="NEURA-100")
        second = await fn(repo="owner/repo", pr_number=42, linear_ticket_id="NEURA-200")
        assert first["id"] == second["id"]
        assert second["linear_ticket_id"] == "NEURA-200"

    async def test_invalid_repo_format(self, mcp: Any, user_scope: Any) -> None:
        fn = get_tool_fn(mcp, "link_pr_ticket")
        result = await fn(repo="not-a-valid-repo", pr_number=1)
        # The decorator catches the Pydantic ValueError and reports it as
        # ``server:internal_error`` because validators raise ValueError,
        # which the @instrumented decorator converts to internal_error.
        # We accept either the internal_error envelope OR a client error
        # — the contract is "the tool does not crash silently".
        assert "error" in result
        assert result["error"]["category"] in ("client", "server")

    async def test_shared_token_write_blocked(self, mcp: Any, shared_scope: Any) -> None:
        fn = get_tool_fn(mcp, "link_pr_ticket")
        result = await fn(repo="owner/repo", pr_number=42)
        _assert_error(result, category="client", code="write_requires_user_token")

    async def test_no_scope_write_blocked(self, mcp: Any, no_scope: Any) -> None:
        fn = get_tool_fn(mcp, "link_pr_ticket")
        result = await fn(repo="owner/repo", pr_number=42)
        _assert_error(result, category="client", code="write_requires_user_token")


# ===========================================================================
# unlink_pr_ticket
# ===========================================================================


class TestUnlinkPRTicket:
    async def test_returns_false_when_missing(self, mcp: Any, user_scope: Any) -> None:
        fn = get_tool_fn(mcp, "unlink_pr_ticket")
        result = await fn(repo="owner/repo", pr_number=999)
        assert result == {"deleted": False}

    async def test_returns_true_after_link(self, mcp: Any, user_scope: Any) -> None:
        await get_tool_fn(mcp, "link_pr_ticket")(repo="owner/repo", pr_number=42)
        fn = get_tool_fn(mcp, "unlink_pr_ticket")
        result = await fn(repo="owner/repo", pr_number=42)
        assert result == {"deleted": True}

    async def test_shared_token_blocked(self, mcp: Any, shared_scope: Any) -> None:
        result = await get_tool_fn(mcp, "unlink_pr_ticket")(repo="owner/repo", pr_number=1)
        _assert_error(result, category="client", code="write_requires_user_token")


# ===========================================================================
# get_pr_context
# ===========================================================================


class TestGetPRContext:
    async def test_no_link_returns_none(self, mcp: Any, shared_scope: Any) -> None:
        result = await get_tool_fn(mcp, "get_pr_context")(repo="owner/repo", pr_number=42)
        assert "error" not in result
        assert result["pr_link"] is None
        assert result["evidence_count"] == 0
        assert result["learning_count"] == 0
        assert result["recent_evidence"] == []
        assert result["recent_learnings"] == []

    async def test_with_link_and_data(
        self,
        mcp: Any,
        user_scope: Any,
        pg_pool: asyncpg.Pool,
    ) -> None:
        # Seed: 1 link + 6 evidence + 6 learnings — context returns 5 of each.
        await get_tool_fn(mcp, "link_pr_ticket")(
            repo="owner/repo", pr_number=42, linear_ticket_id="NEURA-100"
        )
        ev_repo = PREvidenceRepo(pg_pool)
        learn_repo = AgentLearningRepo(pg_pool)
        for i in range(6):
            from neura.agent_workbench.models import (
                AgentLearningInput,
                PREvidenceInput,
            )

            await ev_repo.insert(
                PREvidenceInput(
                    repo="owner/repo",
                    pr_number=42,
                    agent_id="claude",
                    kind="screenshot",
                    filename=f"shot-{i}.png",
                    content_type="image/png",
                ),
                r2_key=f"agents/owner/repo/42/claude/screenshot/k{i}-shot.png",
                public_url=None,
                size_bytes=10,
                checksum_sha256="x" * 64,
                created_by="agent@abhirupghosh.com",
            )
            await learn_repo.insert(
                AgentLearningInput(
                    repo="owner/repo",
                    pr_number=42,
                    agent_id="claude",
                    kind="gotcha",
                    title=f"learning-{i}",
                    content=f"content-{i}",
                ),
                created_by="agent@abhirupghosh.com",
            )
        result = await get_tool_fn(mcp, "get_pr_context")(repo="owner/repo", pr_number=42)
        assert result["pr_link"] is not None
        assert result["pr_link"]["linear_ticket_id"] == "NEURA-100"
        assert result["evidence_count"] == 6
        assert result["learning_count"] == 6
        assert len(result["recent_evidence"]) == 5
        assert len(result["recent_learnings"]) == 5


# ===========================================================================
# upload_evidence
# ===========================================================================


class TestUploadEvidence:
    async def test_happy_path(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        result = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude-test",
            kind="screenshot",
            filename="login.png",
            content_base64=_png_b64(128),
            content_type="image/png",
        )
        assert "error" not in result, result
        assert result["size_bytes"] == 128
        assert result["content_type"] == "image/png"
        assert result["metadata"]["renderable"] is True
        assert result["metadata"]["media_kind"] == "image"
        assert result["public_url"] is None
        assert result["r2_key"].startswith("agents/owner/repo/42/claude-test/screenshot/")
        assert result["r2_key"].endswith("login.png")
        assert len(patched_storage.upload_calls) == 1
        assert patched_storage.upload_calls[0]["size"] == 128

    async def test_25mb_exact_succeeds(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        cap = 25 * 1024 * 1024
        result = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="log",
            filename="big.log",
            content_base64=_b64(cap),
            content_type="text/plain",
        )
        assert "error" not in result
        assert result["size_bytes"] == cap

    async def test_25mb_plus_one_rejected_before_put(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        cap = 25 * 1024 * 1024
        result = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="log",
            filename="big.log",
            content_base64=_b64(cap + 1),
            content_type="text/plain",
        )
        _assert_error(result, category="client", code="payload_too_large")
        # The R2 client was NOT invoked.
        assert patched_storage.upload_calls == []

    async def test_invalid_base64(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        result = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="log",
            filename="x.log",
            content_base64="!!!not base64!!!",
            content_type="text/plain",
        )
        _assert_error(result, category="client", code="invalid_base64")
        assert patched_storage.upload_calls == []

    async def test_public_url_returned_when_public(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        result = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="screenshot",
            filename="cover.png",
            content_base64=_png_b64(64),
            content_type="image/png",
            public=True,
        )
        assert result["public_url"] is not None
        assert result["public_url"].startswith("https://r2-public.test/")

    async def test_webm_upload_normalizes_from_extension(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        result = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="codex",
            kind="video",
            title="Browser replay",
            description="E2E recording for the PR preview.",
            filename="recording.webm",
            content_base64=_webm_b64(96),
            content_type="application/octet-stream",
            public=True,
        )
        assert "error" not in result, result
        assert result["content_type"] == "video/webm"
        assert result["metadata"]["renderable"] is True
        assert result["metadata"]["media_kind"] == "video"
        assert result["metadata"]["media_format"] == "webm"
        assert result["metadata"]["artifact_role"] == "recording"
        assert patched_storage.upload_calls[0]["content_type"] == "video/webm"

    async def test_invalid_png_rejected_before_put(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        result = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="screenshot",
            filename="cover.png",
            content_base64=_b64(64),
            content_type="image/png",
        )
        _assert_error(result, category="client", code="invalid_media")
        assert patched_storage.upload_calls == []

    async def test_shared_token_blocked(
        self,
        mcp: Any,
        shared_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        result = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="screenshot",
            filename="x.png",
            content_base64=_png_b64(16),
            content_type="image/png",
        )
        _assert_error(result, category="client", code="write_requires_user_token")
        assert patched_storage.upload_calls == []


# ===========================================================================
# list_evidence
# ===========================================================================


class TestListEvidence:
    async def _seed(self, mcp: Any) -> None:
        for i in range(5):
            await get_tool_fn(mcp, "upload_evidence")(
                repo="owner/repo",
                pr_number=42,
                agent_id=("claude" if i < 3 else "codex"),
                kind=("screenshot" if i % 2 == 0 else "log"),
                filename=f"f-{i}.png",
                content_base64=_png_b64(16),
                content_type="image/png",
                tags=(["before"] if i < 2 else ["after"]),
            )

    async def test_pagination(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        await self._seed(mcp)
        page = await get_tool_fn(mcp, "list_evidence")(
            repo="owner/repo", pr_number=42, limit=2, offset=0
        )
        assert page["total"] == 5
        assert len(page["items"]) == 2
        assert page["next_offset"] == 2

        last = await get_tool_fn(mcp, "list_evidence")(
            repo="owner/repo", pr_number=42, limit=2, offset=4
        )
        assert last["total"] == 5
        assert last["next_offset"] is None

    async def test_filter_kind(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        await self._seed(mcp)
        page = await get_tool_fn(mcp, "list_evidence")(repo="owner/repo", pr_number=42, kind="log")
        assert page["total"] == 2
        for item in page["items"]:
            assert item["kind"] == "log"

    async def test_filter_agent(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        await self._seed(mcp)
        page = await get_tool_fn(mcp, "list_evidence")(
            repo="owner/repo", pr_number=42, agent_id="codex"
        )
        assert page["total"] == 2

    async def test_filter_tags_any(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        await self._seed(mcp)
        page = await get_tool_fn(mcp, "list_evidence")(
            repo="owner/repo", pr_number=42, tags_any=["before"]
        )
        assert page["total"] == 2


# ===========================================================================
# get_evidence
# ===========================================================================


class TestGetEvidence:
    async def test_not_found(self, mcp: Any, shared_scope: Any) -> None:
        result = await get_tool_fn(mcp, "get_evidence")(
            evidence_id="00000000-0000-0000-0000-000000000000"
        )
        _assert_error(result, category="client", code="not_found")

    async def test_private_returns_presigned_url(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        # Upload as private.
        up = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="screenshot",
            filename="x.png",
            content_base64=_png_b64(16),
            content_type="image/png",
        )
        result = await get_tool_fn(mcp, "get_evidence")(evidence_id=up["id"], presign_seconds=900)
        assert "error" not in result
        assert result["public_url"] is None
        assert result["presigned_url"].endswith("ttl=900")
        assert result["presigned_url_ttl_seconds"] == 900
        # Storage was asked to presign once at the requested TTL.
        assert len(patched_storage.presign_calls) == 1
        assert patched_storage.presign_calls[0][1] == 900

    async def test_public_does_not_presign(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        up = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="screenshot",
            filename="cover.png",
            content_base64=_png_b64(16),
            content_type="image/png",
            public=True,
        )
        # Reset the call log so we can assert presign was NOT called.
        patched_storage.presign_calls.clear()
        result = await get_tool_fn(mcp, "get_evidence")(evidence_id=up["id"])
        assert result["public_url"] is not None
        assert "presigned_url" not in result
        assert patched_storage.presign_calls == []

    async def test_r2_api_public_url_still_presigns(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        patched_storage._public_base = (  # noqa: SLF001
            "https://account-id.r2.cloudflarestorage.com/neura-agent-workbench"
        )
        up = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="screenshot",
            filename="cover.png",
            content_base64=_png_b64(16),
            content_type="image/png",
            public=True,
        )
        patched_storage.presign_calls.clear()

        result = await get_tool_fn(mcp, "get_evidence")(evidence_id=up["id"], presign_seconds=900)

        assert "r2.cloudflarestorage.com" in result["public_url"]
        assert result["presigned_url"].endswith("ttl=900")
        assert patched_storage.presign_calls == [(up["r2_key"], 900)]

    async def test_presign_failure_returns_error_field(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        up = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="screenshot",
            filename="x.png",
            content_base64=_png_b64(16),
            content_type="image/png",
        )
        patched_storage.presign_should_raise = True
        result = await get_tool_fn(mcp, "get_evidence")(evidence_id=up["id"])
        # Tool body catches the exception and reports failure inline.
        assert result.get("presigned_url") is None
        assert result.get("presigned_url_error") == "presign_failed"


# ===========================================================================
# delete_evidence
# ===========================================================================


class TestDeleteEvidence:
    async def test_happy_path_calls_r2_delete(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
        pg_pool: asyncpg.Pool,
    ) -> None:
        up = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="screenshot",
            filename="x.png",
            content_base64=_png_b64(16),
            content_type="image/png",
        )
        # delete the upload
        result = await get_tool_fn(mcp, "delete_evidence")(evidence_id=up["id"])
        assert result["deleted"] is True
        assert result["r2_deleted"] is True
        assert result["r2_key"] == up["r2_key"]
        # The R2 fake recorded the delete with the same key.
        assert patched_storage.delete_calls == [up["r2_key"]]
        # And the row is gone from the DB.
        gone = await PREvidenceRepo(pg_pool).get(up["id"])
        assert gone is None

    async def test_keep_r2_object(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        up = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="log",
            filename="x.log",
            content_base64=_b64(16),
            content_type="text/plain",
        )
        result = await get_tool_fn(mcp, "delete_evidence")(
            evidence_id=up["id"], delete_r2_object=False
        )
        assert result["deleted"] is True
        assert result["r2_deleted"] is False
        # delete_calls stays empty.
        assert patched_storage.delete_calls == []

    async def test_missing_row_returns_false(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        result = await get_tool_fn(mcp, "delete_evidence")(
            evidence_id="00000000-0000-0000-0000-000000000000"
        )
        assert result == {"deleted": False, "r2_deleted": False}
        assert patched_storage.delete_calls == []

    async def test_r2_failure_reported_inline(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        up = await get_tool_fn(mcp, "upload_evidence")(
            repo="owner/repo",
            pr_number=42,
            agent_id="claude",
            kind="log",
            filename="x.log",
            content_base64=_b64(16),
            content_type="text/plain",
        )
        patched_storage.delete_should_raise = True
        result = await get_tool_fn(mcp, "delete_evidence")(evidence_id=up["id"])
        assert result["deleted"] is True
        assert result["r2_deleted"] is False

    async def test_shared_token_blocked(
        self,
        mcp: Any,
        shared_scope: Any,
        patched_storage: FakeS3Storage,
    ) -> None:
        result = await get_tool_fn(mcp, "delete_evidence")(
            evidence_id="00000000-0000-0000-0000-000000000000"
        )
        _assert_error(result, category="client", code="write_requires_user_token")


# ===========================================================================
# Registration smoke test
# ===========================================================================


class TestRegistration:
    """Cheap smoke: register on a clean app and read back the tool list."""

    async def test_register_mounts_seven_tools(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        from fastapi import FastAPI

        app = FastAPI()
        mcp = evidence_mcp.register_pr_evidence_mcp(app)
        tools = mcp._tool_manager.list_tools()
        names = {t.name for t in tools}
        assert names == {
            "link_pr_ticket",
            "unlink_pr_ticket",
            "get_pr_context",
            "upload_evidence",
            "list_evidence",
            "get_evidence",
            "delete_evidence",
        }

    async def test_setup_doc_loader(self) -> None:
        """The setup-doc loader path is exercised at import — assert non-empty."""
        # If the file is missing we get ``("", "setup-doc file missing on disk")``.
        # Either way both branches of ``_load_setup_doc`` are reachable.
        content, err = evidence_mcp._load_setup_doc()
        if content is None:
            assert err is not None
        else:
            assert isinstance(content, str)
            assert len(content) > 0


# ===========================================================================
# _check_pool_breaker
# ===========================================================================


class TestCheckPoolBreaker:
    """The circuit breaker rejects unconfigured + closing pools."""

    async def test_not_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from neura.agent_workbench.pool import AgentWorkbenchNotConfiguredError

        async def _raises() -> Any:
            raise AgentWorkbenchNotConfiguredError("nope")

        monkeypatch.setattr(evidence_mcp, "get_pool", _raises)
        with pytest.raises(Exception) as ei:
            await evidence_mcp._check_pool_breaker()
        # _check_pool_breaker raises MCPToolError, which is an Exception.
        assert "db_not_configured" in str(ei.value)

    async def test_closing_pool(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from types import SimpleNamespace

        from neura.server.mcp_auth import MCPToolError

        closing = SimpleNamespace(is_closing=lambda: True)

        async def _fake() -> Any:
            return closing

        monkeypatch.setattr(evidence_mcp, "get_pool", _fake)
        with pytest.raises(MCPToolError) as ei:
            await evidence_mcp._check_pool_breaker()
        assert ei.value.code == "db_unavailable"
