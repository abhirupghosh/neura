"""Tool-level tests for ``/mcp/agent-workbench`` (23 tools).

Same harness as the legacy agent_workbench / agent_orchestrator tests:
pull each tool off the MCPServer instance, invoke its ``fn`` against the
live test Postgres, assert on the structured envelopes.

Happy path + at least one edge per tool. Heavier negative cases live in
the legacy suites because the underlying claim / progress / question /
evidence repos are reused unchanged.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any

import pytest

from neura.workbench import workbench_mcp

from .conftest import get_tool_fn, requires_pg

pytestmark = requires_pg

_WEBM_EBML_SIGNATURE = b"\x1aE\xdf\xa3"


def _webm_b64(size: int) -> str:
    assert size >= len(_WEBM_EBML_SIGNATURE)
    data = _WEBM_EBML_SIGNATURE + (b"\x00" * (size - len(_WEBM_EBML_SIGNATURE)))
    return base64.b64encode(data).decode("ascii")


def _assert_error(result: Any, *, category: str, code: str) -> dict[str, Any]:
    assert isinstance(result, dict), result
    assert "error" in result, result
    err = result["error"]
    assert err["category"] == category, err
    assert err["code"] == code, err
    return err


@pytest.fixture()
def mcp(patched_pools: Any, _no_fanout: Any) -> Any:
    return workbench_mcp._build_mcp()


# ===========================================================================
# tool count
# ===========================================================================


def test_tool_surface_is_25(mcp: Any) -> None:
    names = sorted(t.name for t in mcp._tool_manager.list_tools())
    assert names == sorted(
        [
            "claim_ticket",
            "heartbeat",
            "release_ticket",
            "record_progress",
            "get_context",
            "link_ticket",
            "record_learning",
            "search_learnings",
            "upload_evidence",
            "create_evidence_upload",
            "complete_evidence_upload",
            "list_evidence",
            "list_agent_sessions",
            "send_agent_message",
            "read_agent_messages",
            "get_evidence",
            "ask_user",
            "wait_for_answer",
            "ask_neura_agent",
            "search_company_knowledge",
            "query_neura_context",
            "get_neura_page",
            "publish_artifact",
            "list_artifacts",
            "get_artifact",
            "search_transcripts",
            "get_session_digest",
            "list_native_sessions",
            "get_native_session",
            "publish_native_snapshot",
            "pull_native_session",
            "prepare_native_session",
        ]
    )


def test_tools_use_spec_annotations(mcp: Any) -> None:
    tools = {t.name: t for t in mcp._tool_manager.list_tools()}
    reads = {
        "get_context",
        "search_learnings",
        "list_evidence",
        "list_agent_sessions",
        "read_agent_messages",
        "get_evidence",
        "search_company_knowledge",
        "query_neura_context",
        "get_neura_page",
        "ask_neura_agent",
        "list_artifacts",
        "get_artifact",
        "search_transcripts",
        "get_session_digest",
        "list_native_sessions",
        "get_native_session",
    }
    for name, tool in tools.items():
        ann = tool.annotations
        assert ann is not None, name
        assert getattr(ann, "read_only_hint", None) is (name in reads)
        assert not isinstance(ann, dict) or "capabilities" not in ann


# ===========================================================================
# claim lifecycle
# ===========================================================================


class TestClaimLifecycle:
    async def test_claim_then_heartbeat_then_release(self, mcp: Any, user_scope: Any) -> None:
        claim_res = await get_tool_fn(mcp, "claim_ticket")(
            ticket_id="abhirupghosh/neura#9001", ttl_seconds=600
        )
        assert "error" not in claim_res
        assert claim_res["ticket_id"] == "abhirupghosh/neura#9001"
        assert claim_res["expires_in_seconds"] == 600
        token = claim_res["claim_token"]

        beat = await get_tool_fn(mcp, "heartbeat")(claim_token=token)
        assert "error" not in beat
        assert beat["claim_token"] == token

        release = await get_tool_fn(mcp, "release_ticket")(claim_token=token)
        assert "error" not in release
        assert release["released_at"] is not None
        assert release["released_reason"] == "manual_release"

    async def test_claim_conflict_surfaces_active_metadata(self, mcp: Any, user_scope: Any) -> None:
        await get_tool_fn(mcp, "claim_ticket")(ticket_id="abhirupghosh/neura#9002")
        claim_fn = get_tool_fn(mcp, "claim_ticket")
        result = await claim_fn(ticket_id="abhirupghosh/neura#9002")
        err = _assert_error(result, category="client", code="claim:conflict")
        # MCPToolError.to_response splats details directly onto error.
        assert "active_claim" in err

    async def test_heartbeat_unknown_token_404s(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "heartbeat")(
            claim_token="00000000-0000-0000-0000-000000000000"
        )
        _assert_error(result, category="client", code="claim:not_found")

    async def test_shared_token_blocked_on_claim(self, mcp: Any, shared_scope: Any) -> None:
        result = await get_tool_fn(mcp, "claim_ticket")(
            ticket_id="abhirupghosh/neura#9003"
        )
        _assert_error(result, category="client", code="write_requires_user_token")


# ===========================================================================
# record_progress
# ===========================================================================


class TestRecordProgress:
    async def test_happy_path_without_claim(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "record_progress")(
            ticket_id="abhirupghosh/neura#9100",
            summary="Phase 1 landed",
        )
        assert "error" not in result
        assert "progress_id" in result
        assert "created_at" in result

    async def test_empty_summary_rejected(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "record_progress")(
            ticket_id="abhirupghosh/neura#9101",
            summary="   ",
        )
        _assert_error(result, category="client", code="invalid_input")

    async def test_bad_claim_token_404s(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "record_progress")(
            ticket_id="abhirupghosh/neura#9102",
            summary="ok",
            claim_token="00000000-0000-0000-0000-000000000000",
        )
        _assert_error(result, category="client", code="claim:not_found")


# ===========================================================================
# link  (merges link_repo + link_pr_ticket)
# ===========================================================================


class TestLink:
    async def test_ticket_repo_link_idempotent(self, mcp: Any, user_scope: Any) -> None:
        first = await get_tool_fn(mcp, "link_ticket")(
            ticket_id="abhirupghosh/neura#9200",
            repo="abhirupghosh/neura",
        )
        assert first["pr_number"] is None
        second = await get_tool_fn(mcp, "link_ticket")(
            ticket_id="abhirupghosh/neura#9200",
            repo="abhirupghosh/neura",
        )
        # Same row (uniqueness on (linear_issue_id, repo) where pr_number IS NULL).
        assert second["id"] == first["id"]

    async def test_pr_link_carries_metadata(self, mcp: Any, user_scope: Any) -> None:
        out = await get_tool_fn(mcp, "link_ticket")(
            ticket_id="abhirupghosh/neura#9201",
            repo="abhirupghosh/neura",
            pr_number=42,
            title="feat: thing",
            branch="feat/thing",
            pr_url="https://github.com/abhirupghosh/neura/pull/42",
        )
        assert out["pr_number"] == 42
        assert out["title"] == "feat: thing"

    async def test_invalid_repo_rejected(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "link_ticket")(
            ticket_id="abhirupghosh/neura#9202",
            repo="not-a-slug",
        )
        # The Pydantic validator surfaces via the instrumentation envelope.
        assert "error" in result


# ===========================================================================
# record_learning + search_learnings
# ===========================================================================


class TestLearnings:
    async def test_record_then_search_by_query(self, mcp: Any, user_scope: Any) -> None:
        out = await get_tool_fn(mcp, "record_learning")(
            body="auth token expiry path needs await before publish",
            kind="gotcha",
            ticket_id="abhirupghosh/neura#9300",
            repo="abhirupghosh/neura",
            pr_number=99,
            title="auth gotcha",
            severity="warn",
            tags=["auth", "redis"],
        )
        assert "error" not in out
        assert out["kind"] == "gotcha"
        assert out["tags"] == ["auth", "redis"]

        search = await get_tool_fn(mcp, "search_learnings")(query="auth token")
        assert "error" not in search
        assert search["ranked_by"] == "ts_rank"
        assert search["total"] >= 1

        future = await get_tool_fn(mcp, "search_learnings")(
            query="auth token",
            since="2099-01-01T00:00:00Z",
        )
        assert "error" not in future
        assert future["total"] == 0

        bad_since = await get_tool_fn(mcp, "search_learnings")(since="not-a-date")
        _assert_error(bad_since, category="client", code="invalid_input")

    async def test_recency_fallback_when_no_query(self, mcp: Any, user_scope: Any) -> None:
        await get_tool_fn(mcp, "record_learning")(
            body="just a note",
            kind="reference",
            ticket_id="abhirupghosh/neura#9301",
            title="r1",
        )
        out = await get_tool_fn(mcp, "search_learnings")(
            ticket_id="abhirupghosh/neura#9301"
        )
        assert "error" not in out
        assert out["ranked_by"] == "recency"
        assert out["total"] == 1

    async def test_scope_required(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "record_learning")(
            body="body",
            kind="reference",
            title="no scope at all",
        )
        _assert_error(result, category="client", code="invalid_input")

    async def test_search_rejects_linear_ticket_id(self, mcp: Any, no_scope: Any) -> None:
        result = await get_tool_fn(mcp, "search_learnings")(ticket_id="NEURA-123")
        _assert_error(result, category="client", code="invalid_input")
        alias = await get_tool_fn(mcp, "search_learnings")(linear_issue_id="NEURA-123")
        _assert_error(alias, category="client", code="invalid_input")

    async def test_pr_number_requires_repo(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "record_learning")(
            body="body",
            kind="reference",
            pr_number=10,
            ticket_id="abhirupghosh/neura#9303",
            title="pr without repo",
        )
        _assert_error(result, category="client", code="invalid_input")


# ===========================================================================
# get_context (merged)
# ===========================================================================


class TestGetContext:
    async def test_ticket_only_path(self, mcp: Any, user_scope: Any) -> None:
        await get_tool_fn(mcp, "link_ticket")(
            ticket_id="abhirupghosh/neura#9400",
            repo="abhirupghosh/neura",
        )
        await get_tool_fn(mcp, "record_progress")(
            ticket_id="abhirupghosh/neura#9400",
            summary="kicked off",
        )
        out = await get_tool_fn(mcp, "get_context")(ticket_id="abhirupghosh/neura#9400")
        assert "error" not in out
        assert out["ticket_id"] == "abhirupghosh/neura#9400"
        assert out["repo"] is None
        assert len(out["links"]) == 1
        assert len(out["recent_progress"]) == 1

    async def test_pr_only_path_resolves_linked_ticket(self, mcp: Any, user_scope: Any) -> None:
        await get_tool_fn(mcp, "link_ticket")(
            ticket_id="abhirupghosh/neura#9401",
            repo="abhirupghosh/neura",
            pr_number=42,
        )
        out = await get_tool_fn(mcp, "get_context")(
            repo="abhirupghosh/neura", pr_number=42
        )
        assert "error" not in out
        # Linked ticket is hydrated from the link row.
        assert out["ticket_id"] == "abhirupghosh/neura#9401"
        assert out["repo"] == "abhirupghosh/neura"
        assert out["pr_number"] == 42

    async def test_both_scopes_rejected(self, mcp: Any, no_scope: Any) -> None:
        result = await get_tool_fn(mcp, "get_context")(
            ticket_id="abhirupghosh/neura#9402",
            repo="abhirupghosh/neura",
            pr_number=42,
        )
        _assert_error(result, category="client", code="invalid_input")

    async def test_no_scope_rejected(self, mcp: Any, no_scope: Any) -> None:
        result = await get_tool_fn(mcp, "get_context")()
        _assert_error(result, category="client", code="invalid_input")

    async def test_linear_ticket_id_rejected(self, mcp: Any, no_scope: Any) -> None:
        for kwargs in (
            {"ticket_id": "NEURA-123"},
            {"linear_issue_id": "NEURA-123"},
        ):
            result = await get_tool_fn(mcp, "get_context")(**kwargs)
            _assert_error(result, category="client", code="invalid_input")

    async def test_pr_path_does_not_adopt_linear_link_id(
        self, mcp: Any, patched_pools: Any
    ) -> None:
        from neura.workbench.models import LinkInput
        from neura.workbench.repositories import LinkRepo

        await LinkRepo(patched_pools).upsert(
            LinkInput(
                linear_issue_id="NEURA-9409",
                repo="abhirupghosh/neura",
                pr_number=77,
            ),
            created_by="tester@abhirupghosh.com",
        )
        out = await get_tool_fn(mcp, "get_context")(
            repo="abhirupghosh/neura", pr_number=77
        )
        assert "error" not in out
        assert out["ticket_id"] is None
        assert out["pr_number"] == 77
        assert out["claim"] is None
        assert out["recent_progress"] == []


# ===========================================================================
# evidence  (generic agent_workbench.evidence + optional github_pr link)
# ===========================================================================


class TestEvidence:
    async def test_upload_webm_public_preview_metadata(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        out = await get_tool_fn(mcp, "upload_evidence")(
            repo="abhirupghosh/neura",
            pr_number=42,
            agent_id="codex",
            kind="video",
            filename="qa-recording.webm",
            content_base64=_webm_b64(64),
            content_type="application/octet-stream",
            public=True,
        )
        assert "error" not in out, out
        assert out["content_type"] == "video/webm"
        assert out["public_url"] is not None
        assert out["metadata"]["media_kind"] == "video"
        assert out["metadata"]["renderable"] is True
        assert patched_storage.upload_calls[0]["content_type"] == "video/webm"
        assert patched_storage.upload_calls[0]["storage_key"].startswith("evidence/")

        fetched = await get_tool_fn(mcp, "get_evidence")(evidence_id=out["id"])
        assert "error" not in fetched, fetched
        assert fetched["player_url"].endswith(f"/evidence/{out['id']}")
        assert fetched["transcode"]["status"] == "pending"
        assert len(fetched["attachments"]) == 1
        assert fetched["attachments"][0]["kind"] == "github_pr"
        assert fetched["attachments"][0]["pr_number"] == 42

    async def test_upload_defaults_agent_id_from_bearer(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        out = await get_tool_fn(mcp, "upload_evidence")(
            kind="video",
            filename="from-bearer.webm",
            content_base64=_webm_b64(64),
            content_type="video/webm",
            public=True,
        )
        assert "error" not in out, out
        from neura.server import mcp_auth

        assert out["agent_id"] == user_scope[mcp_auth.SCOPE_KEY_AUTH]["email"]

    async def test_upload_without_pr(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        out = await get_tool_fn(mcp, "upload_evidence")(
            agent_id="codex",
            kind="video",
            filename="unscoped.webm",
            content_base64=_webm_b64(64),
            content_type="video/webm",
            public=True,
        )
        assert "error" not in out, out
        assert out["agent_id"] == "codex"
        assert out["r2_key"].startswith(f"evidence/{out['id']}/")
        listed = await get_tool_fn(mcp, "list_evidence")(agent_id="codex")
        assert "error" not in listed, listed
        assert listed["total"] == 1
        assert listed["items"][0]["id"] == out["id"]

    async def test_upload_partial_github_scope_rejected(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        only_repo = await get_tool_fn(mcp, "upload_evidence")(
            agent_id="codex",
            kind="video",
            filename="clip.webm",
            content_base64=_webm_b64(64),
            content_type="video/webm",
            repo="abhirupghosh/neura",
        )
        _assert_error(only_repo, category="client", code="invalid_input")
        only_pr = await get_tool_fn(mcp, "upload_evidence")(
            agent_id="codex",
            kind="video",
            filename="clip.webm",
            content_base64=_webm_b64(64),
            content_type="video/webm",
            pr_number=42,
        )
        _assert_error(only_pr, category="client", code="invalid_input")
        assert patched_storage.upload_calls == []

    async def test_get_evidence_missing_404s(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "get_evidence")(
            evidence_id="00000000-0000-0000-0000-000000000000"
        )
        _assert_error(result, category="client", code="not_found")

    async def test_list_evidence_empty(self, mcp: Any, user_scope: Any) -> None:
        out = await get_tool_fn(mcp, "list_evidence")(
            repo="abhirupghosh/neura",
            pr_number=999,
        )
        assert "error" not in out
        assert out["items"] == []
        assert out["total"] == 0
        assert out["next_offset"] is None

    async def test_list_unscoped_requires_agent_id(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "list_evidence")()
        _assert_error(result, category="client", code="invalid_input")

    async def test_create_and_complete_presign(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="big.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        assert "error" not in created, created
        assert created["status"] == "pending"
        assert created["upload_url"].startswith("https://r2.test/put/")
        assert created["upload_method"] == "PUT"
        assert created["upload_headers"] == {
            "Content-Length": str(len(_WEBM_EBML_SIGNATURE) + 64),
            "Content-Type": "video/webm",
        }
        assert created["max_bytes"] == 100 * 1024 * 1024
        assert created["curl_command"].startswith("curl -sS -f -X PUT ")
        assert created["r2_key"] in created["curl_command"]
        assert '--upload-file "${EVIDENCE_FILE}"' in created["curl_command"]
        assert "Bearer" not in created["curl_command"]
        assert created["token_file"] == "~/.config/neura/api-token"
        assert "complete_evidence_upload" in created["next_steps"]
        assert "$HOME/.config/neura/api-token" in created["http_curl_command"]
        key = created["r2_key"]
        payload = _WEBM_EBML_SIGNATURE + b"\x00" * 64
        patched_storage.objects[key] = payload
        patched_storage.content_types[key] = "video/webm"
        done = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        assert "error" not in done, done
        assert done["status"] == "ready"
        assert done["size_bytes"] == len(payload)
        assert done["checksum_sha256"] == hashlib.sha256(payload).hexdigest()
        assert "/committed/" in done["r2_key"]
        assert done["r2_key"].endswith(f"{done['checksum_sha256'][:16]}-big.webm")
        assert key not in patched_storage.objects
        assert done["player_url"].endswith(f"/evidence/{created['id']}")

    async def test_create_complete_attaches_pending_pr(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="screenshot",
            filename="after.png",
            content_type="image/png",
            size_bytes=len(b"\x89PNG\r\n\x1a\n") + 16,
            repo="abhirupghosh/neura",
            pr_number=345,
        )
        assert "error" not in created, created
        assert created["metadata"]["_pending_github_pr"] == {
            "repo": "abhirupghosh/neura",
            "pr_number": 345,
        }
        key = created["r2_key"]
        patched_storage.objects[key] = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        patched_storage.content_types[key] = "image/png"
        done = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        assert "error" not in done, done
        assert done["status"] == "ready"
        listed = await get_tool_fn(mcp, "list_evidence")(
            repo="abhirupghosh/neura",
            pr_number=345,
        )
        assert listed["total"] == 1
        assert listed["items"][0]["id"] == created["id"]

    async def test_complete_missing_object(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="missing.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        result = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        _assert_error(result, category="client", code="upload_incomplete")

    async def test_complete_download_after_head_keeps_pending(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="retry.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        key = created["r2_key"]
        patched_storage.objects[key] = _WEBM_EBML_SIGNATURE + b"\x00" * 64
        patched_storage.content_types[key] = "video/webm"
        original_download = patched_storage.download

        async def _download(storage_key: str) -> bytes:
            if storage_key == key:
                raise RuntimeError("r2 get failed")
            return await original_download(storage_key)

        patched_storage.download = _download
        result = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        _assert_error(result, category="client", code="upload_incomplete")
        assert key in patched_storage.objects
        row = await get_tool_fn(mcp, "get_evidence")(evidence_id=created["id"])
        assert row["status"] == "pending"

    async def test_complete_rejects_oversize(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from neura.agent_workbench.config import get_agent_workbench_settings

        monkeypatch.setenv("AGENT_WORKBENCH_MAX_PRESIGN_BYTES", "32")
        get_agent_workbench_settings.cache_clear()
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="huge.webm",
            content_type="video/webm",
            size_bytes=32,
        )
        key = created["r2_key"]
        patched_storage.objects[key] = _WEBM_EBML_SIGNATURE + b"\x00" * 64
        patched_storage.content_types[key] = "video/webm"
        result = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        _assert_error(result, category="client", code="payload_too_large")
        assert key not in patched_storage.objects
        row = await get_tool_fn(mcp, "get_evidence")(evidence_id=created["id"])
        assert row["status"] == "failed"

    async def test_complete_rejects_invalid_magic(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="bad.webm",
            content_type="video/webm",
            size_bytes=len(b"not-a-webm") + 16,
        )
        key = created["r2_key"]
        patched_storage.objects[key] = b"not-a-webm" + b"\x00" * 16
        patched_storage.content_types[key] = "video/webm"
        result = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        _assert_error(result, category="client", code="invalid_media")
        assert key not in patched_storage.objects
        row = await get_tool_fn(mcp, "get_evidence")(evidence_id=created["id"])
        assert row["status"] == "failed"

    async def test_complete_second_call_is_idempotent(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="once.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        key = created["r2_key"]
        patched_storage.objects[key] = _WEBM_EBML_SIGNATURE + b"\x00" * 64
        patched_storage.content_types[key] = "video/webm"
        first = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        assert first["status"] == "ready"
        committed = first["r2_key"]
        second = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        assert second["status"] == "ready"
        assert committed in patched_storage.objects

    async def test_complete_rejects_foreign_owner(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="owned.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        key = created["r2_key"]
        patched_storage.objects[key] = _WEBM_EBML_SIGNATURE + b"\x00" * 64
        patched_storage.content_types[key] = "video/webm"
        from neura.server import mcp_auth

        user_scope[mcp_auth.SCOPE_KEY_AUTH]["email"] = "other@abhirupghosh.com"
        result = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        _assert_error(result, category="client", code="forbidden")
        assert key in patched_storage.objects

    async def test_complete_enqueues_transcode(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        queued: list[tuple[str, dict[str, object]]] = []

        async def _try(job_name: str, **kwargs: object) -> tuple[str | None, str | None]:
            queued.append((job_name, kwargs))
            return "job-1", None

        monkeypatch.setattr(workbench_mcp, "_try_enqueue_job", _try)
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="queue.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        key = created["r2_key"]
        patched_storage.objects[key] = _WEBM_EBML_SIGNATURE + b"\x00" * 64
        patched_storage.content_types[key] = "video/webm"
        done = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        assert done["status"] == "ready"
        assert queued[0][0] == "process_evidence_transcode"
        assert queued[0][1]["evidence_id"] == created["id"]
        assert queued[0][1]["job_id"] == f"evidence_transcode:{created['id']}"

    async def test_upload_enqueues_transcode(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        queued: list[str] = []

        async def _try(job_name: str, **kwargs: object) -> tuple[str | None, str | None]:
            queued.append(job_name)
            return "job-1", None

        monkeypatch.setattr(workbench_mcp, "_try_enqueue_job", _try)
        up = await get_tool_fn(mcp, "upload_evidence")(
            agent_id="codex",
            kind="video",
            filename="direct.webm",
            content_base64=_webm_b64(64),
            content_type="video/webm",
        )
        assert "error" not in up, up
        assert "process_evidence_transcode" in queued
        assert up["r2_key"].endswith("/committed/direct.webm")

    async def test_concurrent_complete_does_not_delete_committed(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        import asyncio

        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="race.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        key = created["r2_key"]
        patched_storage.objects[key] = _WEBM_EBML_SIGNATURE + b"\x00" * 64
        patched_storage.content_types[key] = "video/webm"
        complete = get_tool_fn(mcp, "complete_evidence_upload")
        first, second = await asyncio.gather(
            complete(evidence_id=created["id"]),
            complete(evidence_id=created["id"]),
        )
        assert first["status"] == "ready"
        assert second["status"] == "ready"
        committed = first["r2_key"]
        assert committed in patched_storage.objects
        assert patched_storage.objects[committed].startswith(_WEBM_EBML_SIGNATURE)
        assert first["checksum_sha256"] == second["checksum_sha256"]

    async def test_concurrent_complete_different_bytes_keeps_winner(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        import asyncio

        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="race.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        key = created["r2_key"]
        first_bytes = _WEBM_EBML_SIGNATURE + b"\x00" * 64
        second_bytes = _WEBM_EBML_SIGNATURE + b"\x11" * 64
        payloads = [first_bytes, second_bytes]
        original_download = patched_storage.download

        async def _download(r2_key: str) -> bytes:
            if r2_key == key and payloads:
                return payloads.pop(0)
            return await original_download(r2_key)

        patched_storage.objects[key] = first_bytes
        patched_storage.content_types[key] = "video/webm"
        patched_storage.download = _download
        complete = get_tool_fn(mcp, "complete_evidence_upload")
        first, second = await asyncio.gather(
            complete(evidence_id=created["id"]),
            complete(evidence_id=created["id"]),
        )
        assert first["status"] == "ready"
        assert second["status"] == "ready"
        winner = first if first.get("checksum_sha256") else second
        winner_key = winner["r2_key"]
        winner_sum = winner["checksum_sha256"]
        assert winner_key in patched_storage.objects
        assert hashlib.sha256(patched_storage.objects[winner_key]).hexdigest() == winner_sum
        assert first["checksum_sha256"] == second["checksum_sha256"] == winner_sum

    async def test_complete_keeps_staging_if_mark_ready_raises(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from neura.workbench.evidence_repo import EvidenceRepo

        async def _boom(self: Any, *_a: object, **_k: object) -> None:
            del self
            raise RuntimeError("db down")

        monkeypatch.setattr(EvidenceRepo, "mark_ready", _boom)
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="keep.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        key = created["r2_key"]
        patched_storage.objects[key] = _WEBM_EBML_SIGNATURE + b"\x00" * 64
        patched_storage.content_types[key] = "video/webm"
        result = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        assert "error" in result or result.get("status") != "ready"
        assert key in patched_storage.objects

    async def test_create_ignores_client_transcode_key(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="log",
            filename="trace.log",
            content_type="text/plain",
            size_bytes=len(b"log-bytes"),
            metadata={"transcode": {"status": "ready", "mp4_r2_key": "agents/stolen"}},
        )
        assert "error" not in created, created
        assert "transcode" not in created["metadata"]
        key = created["r2_key"]
        patched_storage.objects[key] = b"log-bytes"
        patched_storage.content_types[key] = "text/plain"
        done = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        assert done["status"] == "ready"
        assert done["metadata"].get("transcode") is None

    async def test_attach_and_detach_branch(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        up = await get_tool_fn(mcp, "upload_evidence")(
            agent_id="codex",
            kind="video",
            filename="branch.webm",
            content_base64=_webm_b64(64),
            content_type="video/webm",
        )
        attached = await get_tool_fn(mcp, "attach_evidence")(
            evidence_id=up["id"],
            kind="github_branch",
            repo="abhirupghosh/neura",
            branch="feat/video",
        )
        assert "error" not in attached, attached
        assert attached["kind"] == "github_branch"
        listed = await get_tool_fn(mcp, "list_evidence")(
            repo="abhirupghosh/neura",
            branch="feat/video",
        )
        assert listed["total"] == 1
        detached = await get_tool_fn(mcp, "detach_evidence")(
            evidence_id=up["id"],
            kind="github_branch",
            repo="abhirupghosh/neura",
            branch="feat/video",
        )
        assert detached["detached"] is True
        listed_after = await get_tool_fn(mcp, "list_evidence")(
            repo="abhirupghosh/neura",
            branch="feat/video",
        )
        assert listed_after["total"] == 0

    async def test_attach_rejects_pending(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="pending.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        result = await get_tool_fn(mcp, "attach_evidence")(
            evidence_id=created["id"],
            kind="github_pr",
            repo="abhirupghosh/neura",
            pr_number=12,
        )
        _assert_error(result, category="client", code="invalid_input")

    async def test_attach_rejects_foreign_owner(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
    ) -> None:
        up = await get_tool_fn(mcp, "upload_evidence")(
            agent_id="codex",
            kind="video",
            filename="owned.webm",
            content_base64=_webm_b64(64),
            content_type="video/webm",
        )
        from neura.server import mcp_auth

        user_scope[mcp_auth.SCOPE_KEY_AUTH]["email"] = "other@abhirupghosh.com"
        result = await get_tool_fn(mcp, "attach_evidence")(
            evidence_id=up["id"],
            kind="github_branch",
            repo="abhirupghosh/neura",
            branch="feat/x",
        )
        _assert_error(result, category="client", code="forbidden")

    async def test_complete_ready_retry_skips_already_ready_transcode(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
        patched_pools: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from neura.agent_workbench.storage import derived_mp4_key
        from neura.workbench.evidence_repo import EvidenceRepo

        queued: list[tuple[str, dict[str, object]]] = []

        async def _try(job_name: str, **kwargs: object) -> tuple[str | None, str | None]:
            queued.append((job_name, kwargs))
            return "job-1", None

        monkeypatch.setattr(workbench_mcp, "_try_enqueue_job", _try)
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="once.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        key = created["r2_key"]
        patched_storage.objects[key] = _WEBM_EBML_SIGNATURE + b"\x00" * 64
        patched_storage.content_types[key] = "video/webm"
        first = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        assert first["status"] == "ready"
        repo = EvidenceRepo(patched_pools)
        await repo.merge_transcode(
            created["id"],
            {"status": "ready", "mp4_r2_key": derived_mp4_key(created["id"])},
        )
        second = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        assert second["status"] == "ready"
        transcode_jobs = [item for item in queued if item[0] == "process_evidence_transcode"]
        assert len(transcode_jobs) == 1
        assert transcode_jobs[0][1]["job_id"] == f"evidence_transcode:{created['id']}"

    async def test_shared_token_blocked_on_evidence_writes(
        self,
        mcp: Any,
        shared_scope: Any,
    ) -> None:
        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="shared.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        _assert_error(created, category="client", code="write_requires_user_token")
        completed = await get_tool_fn(mcp, "complete_evidence_upload")(
            evidence_id="11111111-1111-1111-1111-111111111111"
        )
        _assert_error(completed, category="client", code="write_requires_user_token")
        uploaded = await get_tool_fn(mcp, "upload_evidence")(
            agent_id="codex",
            kind="video",
            filename="shared.webm",
            content_base64=_webm_b64(64),
            content_type="video/webm",
        )
        _assert_error(uploaded, category="client", code="write_requires_user_token")

    async def test_get_evidence_reenqueues_pending_outbox(
        self,
        mcp: Any,
        user_scope: Any,
        patched_storage: Any,
        patched_pools: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from neura.workbench.evidence_repo import EvidenceRepo

        created = await get_tool_fn(mcp, "create_evidence_upload")(
            agent_id="codex",
            kind="video",
            filename="retry.webm",
            content_type="video/webm",
            size_bytes=len(_WEBM_EBML_SIGNATURE) + 64,
        )
        key = created["r2_key"]
        patched_storage.objects[key] = _WEBM_EBML_SIGNATURE + b"\x00" * 64
        patched_storage.content_types[key] = "video/webm"
        done = await get_tool_fn(mcp, "complete_evidence_upload")(evidence_id=created["id"])
        assert done["status"] == "ready"
        repo = EvidenceRepo(patched_pools)
        await repo.merge_transcode(
            created["id"],
            {"status": "pending", "enqueue_error": "enqueue_failed"},
        )
        queued: list[str] = []

        async def _try(job_name: str, **_kwargs: object) -> tuple[str | None, str | None]:
            queued.append(job_name)
            return "job-retry", None

        monkeypatch.setattr(workbench_mcp, "_try_enqueue_job", _try)
        fetched = await get_tool_fn(mcp, "get_evidence")(evidence_id=created["id"])
        assert fetched["transcode"]["status"] == "pending"
        assert "enqueue_error" not in fetched["transcode"]
        assert queued == ["process_evidence_transcode"]


# ===========================================================================
# ask_user / wait_for_answer (DB-only paths -- Slack stubbed)
# ===========================================================================


class TestAskUser:
    async def test_ask_user_returns_handle(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "ask_user")(
            ticket_id="abhirupghosh/neura#9500",
            prompt="Which option should we take?",
        )
        assert "error" not in result, result
        assert result["wait_with"] == "wait_for_answer"
        assert result["question_id"]

    async def test_wait_for_answer_unknown_id_404s(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "wait_for_answer")(
            question_id="00000000-0000-0000-0000-000000000000",
            max_wait_seconds=1,
        )
        _assert_error(result, category="client", code="not_found")

    async def test_wait_for_answer_zero_seconds_invalid(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "wait_for_answer")(
            question_id="00000000-0000-0000-0000-000000000000",
            max_wait_seconds=0,
        )
        _assert_error(result, category="client", code="invalid_input")
