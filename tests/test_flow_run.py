"""Tests for FlowRunContext."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from runners.agents.comms.flow_run import (
    FlowRunContext,
    _flow_run_key,
    load_flow_run,
    save_flow_run,
)


class TestFlowRunContext:
    def test_defaults(self) -> None:
        ctx = FlowRunContext()
        assert ctx.flow_run_id
        assert ctx.event == {}
        assert ctx.agents_involved == []
        assert ctx.current_phase == "init"
        assert ctx.artifacts == {}

    def test_add_artifact(self) -> None:
        ctx = FlowRunContext()
        ctx.add_artifact("diff", "some diff content")
        assert ctx.get_artifact("diff") == "some diff content"

    def test_get_artifact_missing(self) -> None:
        ctx = FlowRunContext()
        assert ctx.get_artifact("nope") is None

    def test_set_phase(self) -> None:
        ctx = FlowRunContext()
        ctx.set_phase("review")
        assert ctx.current_phase == "review"

    def test_set_phase_updates_timestamp(self) -> None:
        ctx = FlowRunContext()
        original = ctx.updated_at
        ctx.set_phase("review")
        assert ctx.updated_at >= original

    def test_add_artifact_updates_timestamp(self) -> None:
        ctx = FlowRunContext()
        original = ctx.updated_at
        ctx.add_artifact("key", "val")
        assert ctx.updated_at >= original

    def test_roundtrip_json(self) -> None:
        ctx = FlowRunContext(
            event={"action": "opened"},
            agents_involved=["reviewer", "editor"],
            current_phase="coding",
        )
        ctx.add_artifact("pr_url", "https://example.com/pr/1")
        raw = ctx.model_dump_json()
        restored = FlowRunContext.model_validate_json(raw)
        assert restored.flow_run_id == ctx.flow_run_id
        assert restored.event == {"action": "opened"}
        assert restored.agents_involved == ["reviewer", "editor"]
        assert restored.current_phase == "coding"
        assert restored.get_artifact("pr_url") == "https://example.com/pr/1"


class TestFlowRunPersistence:
    @pytest.fixture
    def redis(self) -> AsyncMock:
        return AsyncMock()

    async def test_save_flow_run(self, redis: AsyncMock) -> None:
        ctx = FlowRunContext(event={"action": "opened"})
        await save_flow_run(redis, ctx)
        redis.set.assert_awaited_once()
        key, data = redis.set.call_args[0]
        assert key == _flow_run_key(ctx.flow_run_id)
        restored = FlowRunContext.model_validate_json(data)
        assert restored.flow_run_id == ctx.flow_run_id

    async def test_load_flow_run(self, redis: AsyncMock) -> None:
        ctx = FlowRunContext(event={"action": "closed"}, current_phase="done")
        redis.get.return_value = ctx.model_dump_json().encode()

        loaded = await load_flow_run(redis, ctx.flow_run_id)
        assert loaded.flow_run_id == ctx.flow_run_id
        assert loaded.current_phase == "done"
        assert loaded.event == {"action": "closed"}
        redis.get.assert_awaited_once_with(_flow_run_key(ctx.flow_run_id))

    async def test_load_flow_run_not_found(self, redis: AsyncMock) -> None:
        redis.get.return_value = None
        with pytest.raises(KeyError, match="not found"):
            await load_flow_run(redis, "nonexistent")
