"""Tests for dual-path ticket comment writeback (Phase C)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.agent_orchestrator.ticket_writer import post_ticket_comment


@pytest.mark.asyncio
async def test_github_shaped_ticket_posts_issue_comment() -> None:
    client = MagicMock()
    client.post_issue_comment = AsyncMock(return_value={"id": 99, "body": "ok"})
    client.aclose = AsyncMock()

    with patch(
        "neura.agent_orchestrator.ticket_writer._resolve_github_client",
        new=AsyncMock(return_value=client),
    ):
        result = await post_ticket_comment(
            ticket_id="abhirupghosh/neura#42",
            body_md="**Agent**: progress",
        )

    assert result.status == "ok"
    assert result.comment_id == "99"
    client.post_issue_comment.assert_awaited_once_with(
        "abhirupghosh", "neura", 42, "**Agent**: progress"
    )


@pytest.mark.asyncio
async def test_github_shaped_skips_when_no_client() -> None:
    with patch(
        "neura.agent_orchestrator.ticket_writer._resolve_github_client",
        new=AsyncMock(return_value=None),
    ):
        result = await post_ticket_comment(
            ticket_id="o/r#1",
            body_md="hi",
        )
    assert result.status == "skipped"
    assert result.reason == "no_github_client"


@pytest.mark.asyncio
async def test_legacy_linear_id_routes_to_linear_writer() -> None:
    linear_result = MagicMock()
    linear_result.status = "ok"
    linear_result.comment_id = "lin-1"

    with patch(
        "neura.agent_orchestrator.ticket_writer.post_linear_comment",
        new=AsyncMock(return_value=linear_result),
    ) as mock_linear:
        result = await post_ticket_comment(
            ticket_id="NEURA-100",
            body_md="legacy",
            user_id="user-1",
        )

    assert result is linear_result
    mock_linear.assert_awaited_once()
    kwargs = mock_linear.await_args.kwargs
    assert kwargs["linear_issue_id"] == "NEURA-100"
    assert kwargs["body_md"] == "legacy"


@pytest.mark.asyncio
async def test_linear_issue_id_alias() -> None:
    with patch(
        "neura.agent_orchestrator.ticket_writer.post_linear_comment",
        new=AsyncMock(return_value=MagicMock(status="ok", comment_id="x")),
    ) as mock_linear:
        await post_ticket_comment(linear_issue_id="NEU-9", body_md="alias")
    assert mock_linear.await_args.kwargs["linear_issue_id"] == "NEU-9"
