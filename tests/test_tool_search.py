"""Tests for the ToolSearchEngine (NEURA-293)."""

from __future__ import annotations

import pytest

from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier
from neura.tools.search import ToolSearchEngine, ToolSummary


def _tool(
    name: str,
    desc: str = "",
    category: ToolCategory = ToolCategory.CUSTOM,
    tier: ToolTier = ToolTier.DEFERRED,
) -> ToolDefinition:
    return ToolDefinition(
        name=name,
        description=desc,
        category=category,
        tier=tier,
        token_estimate=100,
    )


@pytest.fixture
def engine() -> ToolSearchEngine:
    tools = [
        _tool("read_file", "Read a file from the filesystem", ToolCategory.FILESYSTEM),
        _tool("write_file", "Write content to a file", ToolCategory.FILESYSTEM),
        _tool("git_diff", "Show git diff output", ToolCategory.GIT),
        _tool("git_log", "Show git commit log", ToolCategory.GIT),
        _tool("slack_send", "Send a message to Slack", ToolCategory.COMMUNICATION),
        _tool("search_code", "Search code in the repository", ToolCategory.SEARCH),
    ]
    return ToolSearchEngine(tools)


class TestToolSearchEngine:
    def test_empty_query(self, engine: ToolSearchEngine) -> None:
        results = engine.search("")
        assert results == []

    def test_single_keyword(self, engine: ToolSearchEngine) -> None:
        results = engine.search("file")
        assert len(results) >= 2
        names = {r.name for r in results}
        assert "read_file" in names
        assert "write_file" in names

    def test_category_filter(self, engine: ToolSearchEngine) -> None:
        results = engine.search("git", category=ToolCategory.GIT)
        for r in results:
            assert r.category == ToolCategory.GIT

    def test_category_filter_excludes(self, engine: ToolSearchEngine) -> None:
        results = engine.search("file", category=ToolCategory.GIT)
        assert results == []

    def test_limit(self, engine: ToolSearchEngine) -> None:
        results = engine.search("file", limit=1)
        assert len(results) == 1

    def test_no_match(self, engine: ToolSearchEngine) -> None:
        results = engine.search("nonexistent_xyz_tool")
        assert results == []

    def test_result_type(self, engine: ToolSearchEngine) -> None:
        results = engine.search("slack")
        assert len(results) >= 1
        r = results[0]
        assert isinstance(r, ToolSummary)
        assert r.name == "slack_send"
        assert r.category == ToolCategory.COMMUNICATION

    def test_set_tools_updates(self) -> None:
        engine = ToolSearchEngine()
        assert engine.search("file") == []
        engine.set_tools([_tool("read_file", "Read a file")])
        results = engine.search("file")
        assert len(results) == 1

    def test_name_match_scores_higher(self, engine: ToolSearchEngine) -> None:
        results = engine.search("search")
        # "search_code" has "search" in name (score 2) + desc (score 1) = 3
        # Others may have "search" only in description
        assert results[0].name == "search_code"

    def test_multi_keyword(self, engine: ToolSearchEngine) -> None:
        results = engine.search("git diff")
        # "git_diff" matches both "git" and "diff" in name
        assert results[0].name == "git_diff"
