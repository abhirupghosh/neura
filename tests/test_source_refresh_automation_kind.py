"""Tests for the provider-neutral source refresh automation kind."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from neura.automations.kinds.source_refresh import SourceRefresh, SourceRefreshInputs
from neura.automations.registry import KIND_REGISTRY


class _RecordingChat:
    def __init__(self) -> None:
        self.tool_results: list[dict[str, object]] = []

    async def write_tool_result(
        self,
        *,
        call_id: str,
        result: object,
        error: dict[str, object] | None = None,
    ) -> None:
        self.tool_results.append({"call_id": call_id, "result": result, "error": error})


def test_source_refresh_kind_registers_public_contract() -> None:
    assert KIND_REGISTRY[("source_refresh", 1)] is SourceRefresh
    assert SourceRefresh.default_tool_grants.mcp_servers == []
    assert SourceRefresh.default_tool_grants.dollar_cap == 0.0


def test_source_refresh_inputs_require_safe_explicit_sources() -> None:
    inputs = SourceRefreshInputs(
        source_key="notion",
        source_keys=["github", "notion"],
        managed_schedule_key="Notion-Meeting-Autofill",
    )

    assert inputs.source_key == "notion"
    assert inputs.source_keys == ["github", "notion"]
    assert inputs.managed_schedule_key == "notion-meeting-autofill"

    with pytest.raises(ValidationError, match="at least one source key is required"):
        SourceRefreshInputs()

    with pytest.raises(ValidationError, match="safe Neura schedule key"):
        SourceRefreshInputs(source_key="notion", managed_schedule_key="/home/abhirup/private")

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        SourceRefreshInputs(
            source_key="notion",
            managed_schedule_key="notion-meeting-autofill",
            prompt="Hermes Gbrain TOKEN must-not-surface",  # type: ignore[call-arg]
        )


async def test_source_refresh_run_returns_metadata_only_brief() -> None:
    chat = _RecordingChat()
    inputs = SourceRefreshInputs(
        source_keys=["notion", "github"],
        managed_schedule_key="notion-meeting-autofill",
    )
    ctx = SimpleNamespace(inputs=inputs, chat=chat)

    brief = await SourceRefresh().run(ctx)  # type: ignore[arg-type]

    assert brief.model_dump(mode="json") == {
        "blocks": [
            {
                "type": "source_refresh.status",
                "source_keys": ["notion", "github"],
                "source_labels": ["Notion", "GitHub"],
                "managed_schedule_key": "notion-meeting-autofill",
                "execution_state": "accepted",
                "source_fetch_started": False,
                "persisted_payload": "metadata_only",
            }
        ]
    }
    assert chat.tool_results == [
        {
            "call_id": "source_refresh.accepted",
            "result": brief.blocks[0].model_dump(mode="json"),
            "error": None,
        }
    ]
