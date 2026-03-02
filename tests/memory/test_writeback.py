"""Tests for run journal write-back and issue scratchpad (NEURA-342)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.memory.writeback import update_issue_scratchpad, write_run_journal
from neura.tools.executor import ToolResult


@pytest.fixture
def mock_executor() -> AsyncMock:
    executor = AsyncMock()
    # Simulate create_page returning a JSON object with page ID
    executor.execute = AsyncMock(return_value=ToolResult(output='{"id": "new-page-123"}'))
    return executor


class TestWriteRunJournal:
    @pytest.mark.asyncio
    async def test_journal_created_successfully(self, mock_executor: AsyncMock) -> None:
        run_context = {
            "run_id": "run-1",
            "branch": "neura/project/test",
            "issue_ids": ["NEURA-100"],
            "test_results": "10 passed",
        }
        await write_run_journal(run_context, mock_executor, "journal-page")

        # Should have called create_page + append_block_children
        assert mock_executor.execute.call_count == 2
        first_call = mock_executor.execute.call_args_list[0]
        assert first_call[0][0] == "create_page"
        second_call = mock_executor.execute.call_args_list[1]
        assert second_call[0][0] == "append_block_children"
        # Verify content is appended to the NEW page, not the journal index
        assert second_call[0][1]["block_id"] == "new-page-123"

    @pytest.mark.asyncio
    async def test_retry_on_failure(self, mock_executor: AsyncMock) -> None:
        call_count = 0

        async def side_effect(
            tool_name: str,
            arguments: dict | None = None,
            session_id: str | None = None,
        ) -> ToolResult:
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                return ToolResult(error="API error")
            return ToolResult(output='{"id": "new-page-456"}')

        mock_executor.execute = AsyncMock(side_effect=side_effect)

        await write_run_journal(
            {"run_id": "run-1"},
            mock_executor,
            "journal-page",
            backoff_base=0.01,
        )
        assert call_count >= 3  # Retried until success

    @pytest.mark.asyncio
    async def test_final_failure_does_not_raise(self) -> None:
        """Final failure should log but NOT raise."""
        executor = AsyncMock()
        executor.execute = AsyncMock(
            return_value=ToolResult(error="Permanent failure"),
        )

        # Should not raise
        await write_run_journal(
            {"run_id": "run-1"},
            executor,
            "journal-page",
            max_retries=2,
            backoff_base=0.01,
        )

    @pytest.mark.asyncio
    async def test_minimal_context(self, mock_executor: AsyncMock) -> None:
        """Works with minimal run context (empty dict)."""
        await write_run_journal({}, mock_executor, "journal-page")
        assert mock_executor.execute.call_count == 2

    @pytest.mark.asyncio
    async def test_commands_list_joined(self, mock_executor: AsyncMock) -> None:
        """Commands provided as a list are joined with newlines."""
        run_context = {
            "run_id": "run-2",
            "commands": ["git status", "uv run pytest"],
        }
        await write_run_journal(run_context, mock_executor, "journal-page")

        # Verify the append call includes joined commands
        append_call = mock_executor.execute.call_args_list[1]
        children = append_call[0][1]["children"]
        body_text: str = children[0]["paragraph"]["rich_text"][0]["text"]["content"]
        assert "git status\nuv run pytest" in body_text

    @pytest.mark.asyncio
    async def test_exception_during_execute_retries(self) -> None:
        """If execute raises an exception (not just returns error), retry."""
        call_count = 0

        async def side_effect(
            tool_name: str,
            arguments: dict | None = None,
            session_id: str | None = None,
        ) -> ToolResult:
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise ConnectionError("network down")
            return ToolResult(output='{"id": "new-page-789"}')

        executor = AsyncMock()
        executor.execute = AsyncMock(side_effect=side_effect)

        await write_run_journal(
            {"run_id": "run-3"},
            executor,
            "journal-page",
            backoff_base=0.01,
        )
        # attempt 1: create_page raises (call 1), retry
        # attempt 2: create_page ok (call 2) + append_block_children (call 3)
        assert call_count == 3


class TestUpdateIssueScratchpad:
    @pytest.mark.asyncio
    async def test_scratchpad_updated(self, mock_executor: AsyncMock) -> None:
        await update_issue_scratchpad(
            "NEURA-100", "Important finding", mock_executor, "sp-page"
        )
        mock_executor.execute.assert_called_once()
        call_args = mock_executor.execute.call_args
        assert call_args[0][0] == "append_block_children"

    @pytest.mark.asyncio
    async def test_retry_on_failure(self) -> None:
        call_count = 0

        async def side_effect(
            tool_name: str,
            arguments: dict | None = None,
            session_id: str | None = None,
        ) -> ToolResult:
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                return ToolResult(error="Transient error")
            return ToolResult(output="ok")

        executor = AsyncMock()
        executor.execute = AsyncMock(side_effect=side_effect)

        await update_issue_scratchpad(
            "NEURA-100",
            "notes",
            executor,
            "sp-page",
            backoff_base=0.01,
        )
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_final_failure_does_not_raise(self) -> None:
        executor = AsyncMock()
        executor.execute = AsyncMock(
            return_value=ToolResult(error="Always fails"),
        )

        # Should not raise
        await update_issue_scratchpad(
            "NEURA-100",
            "notes",
            executor,
            "sp-page",
            max_retries=2,
            backoff_base=0.01,
        )

    @pytest.mark.asyncio
    async def test_notes_include_issue_id(self, mock_executor: AsyncMock) -> None:
        """The appended text should be prefixed with the issue ID."""
        await update_issue_scratchpad(
            "NEURA-200", "Root cause found", mock_executor, "sp-page"
        )
        call_args = mock_executor.execute.call_args
        children = call_args[0][1]["children"]
        text: str = children[0]["paragraph"]["rich_text"][0]["text"]["content"]
        assert text == "[NEURA-200] Root cause found"
