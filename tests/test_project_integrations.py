"""Focused integration-config regression tests for PR4."""

from __future__ import annotations

import pytest

from neura.projects.integrations import (
    NotionIntegrationConfig,
    merge_integration_config,
    parse_integration_config,
)


def test_notion_variant_roundtrip() -> None:
    parsed = parse_integration_config(
        {
            "type": "notion",
            "workspace_id": "ws-123",
            "workspace_name": "Neura",
            "notion_token": "secret",
        }
    )

    assert isinstance(parsed, NotionIntegrationConfig)
    assert parsed.workspace_id == "ws-123"
    assert parsed.workspace_name == "Neura"
    assert parsed.notion_token == "secret"

    merged = merge_integration_config(
        parsed.model_dump(),
        {"workspace_name": "Customer Ops", "notion_token": "new-secret"},
    )

    restored = parse_integration_config(merged)
    assert isinstance(restored, NotionIntegrationConfig)
    assert restored.workspace_id == "ws-123"
    assert restored.workspace_name == "Customer Ops"
    assert restored.notion_token == "new-secret"

    with pytest.raises(ValueError, match="workspace_id is immutable"):
        merge_integration_config(merged, {"workspace_id": "ws-other"})
