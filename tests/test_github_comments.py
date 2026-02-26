"""Tests for GitHub comment formatting helpers."""

from __future__ import annotations

from runners.github.comments import (
    format_error_response,
    format_review_response,
    truncate_to_github_limit,
)


class TestFormatReviewResponse:
    def test_basic_formatting(self) -> None:
        result = format_review_response("Code looks clean.", ["Fix typo on line 3"])
        assert "## Code Review" in result
        assert "Code looks clean." in result
        assert "### Suggestions" in result
        assert "- Fix typo on line 3" in result

    def test_no_suggestions(self) -> None:
        result = format_review_response("All good.", [])
        assert "## Code Review" in result
        assert "All good." in result
        assert "### Suggestions" not in result

    def test_multiple_suggestions(self) -> None:
        result = format_review_response("Review.", ["A", "B", "C"])
        assert result.count("- ") == 3


class TestFormatErrorResponse:
    def test_error_formatting(self) -> None:
        result = format_error_response("Timed out")
        assert "**Error:** Timed out" in result
        assert "review manually" in result

    def test_preserves_error_text(self) -> None:
        result = format_error_response("Something specific went wrong")
        assert "Something specific went wrong" in result


class TestTruncateToGithubLimit:
    def test_short_text_unchanged(self) -> None:
        text = "short"
        assert truncate_to_github_limit(text) == text

    def test_exact_limit_unchanged(self) -> None:
        text = "x" * 65536
        assert truncate_to_github_limit(text) == text

    def test_over_limit_truncated(self) -> None:
        text = "x" * 70000
        result = truncate_to_github_limit(text)
        assert len(result) <= 65536
        assert "truncated" in result

    def test_custom_limit(self) -> None:
        text = "x" * 200
        result = truncate_to_github_limit(text, limit=100)
        assert len(result) <= 100
        assert "truncated" in result
