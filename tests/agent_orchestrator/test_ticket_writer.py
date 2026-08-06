"""Tests for GitHub-only ticket comment writeback (Phase D)."""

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
async def test_legacy_linear_id_skipped() -> None:
    result = await post_ticket_comment(
        ticket_id="NEURA-100",
        body_md="legacy",
        user_id="user-1",
    )
    assert result.status == "skipped"
    assert result.reason == "non_github_ticket_id"


@pytest.mark.asyncio
async def test_linear_issue_id_alias_skipped() -> None:
    result = await post_ticket_comment(linear_issue_id="NEU-9", body_md="alias")
    assert result.status == "skipped"
    assert result.reason == "non_github_ticket_id"


@pytest.mark.asyncio
async def test_missing_ticket_id_fails() -> None:
    result = await post_ticket_comment(body_md="no id")
    assert result.status == "failed"
    assert result.reason == "missing_ticket_id"
