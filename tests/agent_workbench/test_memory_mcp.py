"""Tool-level tests for ``/mcp/agent-memory`` (6 tools, NEURA-535).

Same harness as ``test_evidence_mcp.py``: pull each tool off the FastMCP
instance, invoke its ``fn`` against the live test Postgres, assert on
the structured envelopes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from neura.agent_workbench import memory_mcp

from .conftest import get_tool_fn, requires_pg

pytestmark = requires_pg


def _assert_error(result: Any, *, category: str, code: str) -> dict[str, Any]:
    assert isinstance(result, dict), result
    assert "error" in result, result
    err = result["error"]
    assert err["category"] == category, err
    assert err["code"] == code, err
    return err


@pytest.fixture()
def mcp(patched_pool: Any) -> Any:
    return memory_mcp._build_mcp()


# ===========================================================================
# record_learning
# ===========================================================================


class TestRecordLearning:
    async def test_happy_path(self, mcp: Any, user_scope: Any) -> None:
        fn = get_tool_fn(mcp, "record_learning")
        result = await fn(
            repo="owner/repo",
            agent_id="claude",
            kind="gotcha",
            title="redis token expiry",
            content="needs await before publish",
            pr_number=42,
            tags=["redis", "auth"],
            severity="warn",
        )
        assert "error" not in result
        assert result["title"] == "redis token expiry"
        assert result["kind"] == "gotcha"
        assert result["severity"] == "warn"
        assert result["tags"] == ["redis", "auth"]
        assert result["created_by"] == "tester@abhirupghosh.com"

    async def test_cross_pr_learning_pr_number_none(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "record_learning")(
            repo="owner/repo",
            agent_id="claude",
            kind="pattern",
            title="repo-wide convention",
            content="always run ruff before commits",
            pr_number=None,
        )
        assert "error" not in result
        assert result["pr_number"] is None

    async def test_shared_token_blocked(self, mcp: Any, shared_scope: Any) -> None:
        result = await get_tool_fn(mcp, "record_learning")(
            repo="owner/repo",
            agent_id="claude",
            kind="gotcha",
            title="x",
            content="y",
        )
        _assert_error(result, category="client", code="write_requires_user_token")

    async def test_invalid_kind_caught(self, mcp: Any, user_scope: Any) -> None:
        """Bad kind passes through Pydantic → ValueError → internal_error envelope."""
        result = await get_tool_fn(mcp, "record_learning")(
            repo="owner/repo",
            agent_id="claude",
            kind="not-a-real-kind",  # type: ignore[arg-type]
            title="x",
            content="y",
        )
        assert "error" in result


# ===========================================================================
# search_learnings
# ===========================================================================


class TestSearchLearnings:
    async def _seed(self, mcp: Any) -> None:
        # The famous "two rows where one outranks the other" assertion.
        await get_tool_fn(mcp, "record_learning")(
            repo="owner/repo",
            agent_id="claude",
            kind="gotcha",
            title="auth token validation gotcha",
            content=(
                "the redis token expiry path needs to call await before "
                "publish to avoid races during auth failover"
            ),
            tags=["auth", "redis"],
        )
        await get_tool_fn(mcp, "record_learning")(
            repo="owner/repo",
            agent_id="claude",
            kind="pattern",
            title="webhook retry logic",
            content="unrelated webhook retry logic for fanout delivery",
            tags=["webhook"],
        )

    async def test_query_ranks_by_ts_rank(self, mcp: Any, user_scope: Any) -> None:
        await self._seed(mcp)
        result = await get_tool_fn(mcp, "search_learnings")(query="auth token")
        assert result["ranked_by"] == "ts_rank"
        items = result["items"]
        assert items, "expected at least one match"
        # The auth-token row outranks the unrelated webhook row.
        assert items[0]["title"] == "auth token validation gotcha"

    async def test_recency_when_no_query(self, mcp: Any, user_scope: Any) -> None:
        await self._seed(mcp)
        result = await get_tool_fn(mcp, "search_learnings")()
        assert result["ranked_by"] == "recency"
        # Most recent first — webhook was inserted second.
        assert result["items"][0]["title"] == "webhook retry logic"

    async def test_filter_tags_any(self, mcp: Any, user_scope: Any) -> None:
        await self._seed(mcp)
        result = await get_tool_fn(mcp, "search_learnings")(tags_any=["webhook"])
        assert result["total"] == 1
        assert result["items"][0]["title"] == "webhook retry logic"

    async def test_filter_tags_all(self, mcp: Any, user_scope: Any) -> None:
        await self._seed(mcp)
        # Both seeded rows have at most one of these tags; tags_all requires both.
        result = await get_tool_fn(mcp, "search_learnings")(tags_all=["auth", "redis"])
        assert result["total"] == 1
        assert result["items"][0]["title"] == "auth token validation gotcha"

    async def test_filter_combined_tags(self, mcp: Any, user_scope: Any) -> None:
        await self._seed(mcp)
        result = await get_tool_fn(mcp, "search_learnings")(
            tags_any=["auth", "webhook"], tags_all=["auth"]
        )
        assert result["total"] == 1
        assert result["items"][0]["title"] == "auth token validation gotcha"

    async def test_since_filter(self, mcp: Any, user_scope: Any) -> None:
        await self._seed(mcp)
        # Future timestamp → zero rows.
        result = await get_tool_fn(mcp, "search_learnings")(since=datetime(2100, 1, 1, tzinfo=UTC))
        assert result["total"] == 0

    async def test_pagination_next_offset(self, mcp: Any, user_scope: Any) -> None:
        for i in range(3):
            await get_tool_fn(mcp, "record_learning")(
                repo="owner/repo",
                agent_id="claude",
                kind="reference",
                title=f"row-{i}",
                content="x",
            )
        result = await get_tool_fn(mcp, "search_learnings")(limit=2, offset=0)
        assert result["total"] == 3
        assert result["next_offset"] == 2
        result2 = await get_tool_fn(mcp, "search_learnings")(limit=2, offset=2)
        assert result2["total"] == 3
        assert result2["next_offset"] is None


# ===========================================================================
# list_learnings_for_pr
# ===========================================================================


class TestListLearningsForPR:
    async def test_filter_by_kind(self, mcp: Any, user_scope: Any) -> None:
        for kind in ("gotcha", "gotcha", "decision"):
            await get_tool_fn(mcp, "record_learning")(
                repo="owner/repo",
                agent_id="claude",
                kind=kind,
                title="x",
                content="y",
                pr_number=42,
            )
        result = await get_tool_fn(mcp, "list_learnings_for_pr")(
            repo="owner/repo", pr_number=42, kind="gotcha"
        )
        assert result["total"] == 2
        for item in result["items"]:
            assert item["kind"] == "gotcha"

    async def test_empty(self, mcp: Any, shared_scope: Any) -> None:
        result = await get_tool_fn(mcp, "list_learnings_for_pr")(repo="owner/repo", pr_number=999)
        assert result["total"] == 0
        assert result["items"] == []
        assert result["next_offset"] is None


# ===========================================================================
# get_learning / delete_learning
# ===========================================================================


class TestGetDeleteLearning:
    async def test_get_not_found(self, mcp: Any, shared_scope: Any) -> None:
        result = await get_tool_fn(mcp, "get_learning")(
            learning_id="00000000-0000-0000-0000-000000000000"
        )
        _assert_error(result, category="client", code="not_found")

    async def test_delete_happy_path(self, mcp: Any, user_scope: Any) -> None:
        inserted = await get_tool_fn(mcp, "record_learning")(
            repo="owner/repo",
            agent_id="claude",
            kind="gotcha",
            title="x",
            content="y",
        )
        result = await get_tool_fn(mcp, "delete_learning")(learning_id=inserted["id"])
        assert result == {"deleted": True}
        # Subsequent get returns 404.
        gone = await get_tool_fn(mcp, "get_learning")(learning_id=inserted["id"])
        _assert_error(gone, category="client", code="not_found")

    async def test_delete_missing_returns_false(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "delete_learning")(
            learning_id="00000000-0000-0000-0000-000000000000"
        )
        assert result == {"deleted": False}

    async def test_delete_shared_token_blocked(self, mcp: Any, shared_scope: Any) -> None:
        result = await get_tool_fn(mcp, "delete_learning")(
            learning_id="00000000-0000-0000-0000-000000000000"
        )
        _assert_error(result, category="client", code="write_requires_user_token")


# ===========================================================================
# tag_learning
# ===========================================================================


class TestTagLearning:
    async def test_idempotent_add(self, mcp: Any, user_scope: Any) -> None:
        inserted = await get_tool_fn(mcp, "record_learning")(
            repo="owner/repo",
            agent_id="claude",
            kind="gotcha",
            title="x",
            content="y",
            tags=[],
        )
        result = await get_tool_fn(mcp, "tag_learning")(
            learning_id=inserted["id"], add_tags=["redis", "redis"]
        )
        assert result["tags"].count("redis") == 1

    async def test_remove_then_add(self, mcp: Any, user_scope: Any) -> None:
        inserted = await get_tool_fn(mcp, "record_learning")(
            repo="owner/repo",
            agent_id="claude",
            kind="gotcha",
            title="x",
            content="y",
            tags=["webhook", "auth"],
        )
        result = await get_tool_fn(mcp, "tag_learning")(
            learning_id=inserted["id"],
            add_tags=["redis"],
            remove_tags=["auth"],
        )
        assert set(result["tags"]) == {"webhook", "redis"}

    async def test_neither_add_nor_remove_rejected(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "tag_learning")(
            learning_id="00000000-0000-0000-0000-000000000000"
        )
        _assert_error(result, category="client", code="invalid_input")

    async def test_missing_learning_returns_not_found(self, mcp: Any, user_scope: Any) -> None:
        result = await get_tool_fn(mcp, "tag_learning")(
            learning_id="00000000-0000-0000-0000-000000000000",
            add_tags=["x"],
        )
        _assert_error(result, category="client", code="not_found")

    async def test_shared_token_blocked(self, mcp: Any, shared_scope: Any) -> None:
        result = await get_tool_fn(mcp, "tag_learning")(
            learning_id="00000000-0000-0000-0000-000000000000",
            add_tags=["x"],
        )
        _assert_error(result, category="client", code="write_requires_user_token")


# ===========================================================================
# Registration smoke + setup-doc
# ===========================================================================


class TestRegistration:
    async def test_registers_six_tools(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        from fastapi import FastAPI

        app = FastAPI()
        mcp = memory_mcp.register_agent_memory_mcp(app)
        names = {t.name for t in mcp._tool_manager.list_tools()}
        assert names == {
            "record_learning",
            "search_learnings",
            "list_learnings_for_pr",
            "get_learning",
            "delete_learning",
            "tag_learning",
        }

    async def test_setup_doc_loader(self) -> None:
        content, err = memory_mcp._load_setup_doc()
        if content is None:
            assert err is not None
        else:
            assert isinstance(content, str)
            assert len(content) > 0


# ===========================================================================
# _check_pool_breaker for memory_mcp
# ===========================================================================


class TestCheckPoolBreaker:
    async def test_not_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from neura.agent_workbench.pool import AgentWorkbenchNotConfiguredError
        from neura.server.mcp_auth import MCPToolError

        async def _raises() -> Any:
            raise AgentWorkbenchNotConfiguredError("nope")

        monkeypatch.setattr(memory_mcp, "get_pool", _raises)
        with pytest.raises(MCPToolError) as ei:
            await memory_mcp._check_pool_breaker()
        assert ei.value.code == "db_not_configured"

    async def test_closing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from types import SimpleNamespace

        from neura.server.mcp_auth import MCPToolError

        closing = SimpleNamespace(is_closing=lambda: True)

        async def _fake() -> Any:
            return closing

        monkeypatch.setattr(memory_mcp, "get_pool", _fake)
        with pytest.raises(MCPToolError) as ei:
            await memory_mcp._check_pool_breaker()
        assert ei.value.code == "db_unavailable"
