"""Tests for the GitHub API client."""

from __future__ import annotations

import base64

import httpx
import pytest
import respx

from runners.github.client import GitHubAPIError, GitHubClient


@pytest.fixture
def github_client() -> GitHubClient:
    """Provide a GitHubClient pointed at the mock base URL."""
    return GitHubClient(token="test-token", base_url="https://api.github.com")


class TestPostReviewComment:
    @respx.mock
    async def test_posts_inline_comment(self, github_client: GitHubClient) -> None:
        route = respx.post("https://api.github.com/repos/owner/repo/pulls/1/comments").mock(
            return_value=httpx.Response(201, json={"id": 42})
        )
        result = await github_client.post_review_comment(
            owner="owner",
            repo="repo",
            pr_number=1,
            body="Looks good",
            commit_id="abc123",
            path="src/main.py",
            line=10,
        )
        assert result == {"id": 42}
        assert route.called
        request = route.calls.last.request
        assert b'"commit_id": "abc123"' in request.content or b"abc123" in request.content

    @respx.mock
    async def test_raises_on_error(self, github_client: GitHubClient) -> None:
        respx.post("https://api.github.com/repos/owner/repo/pulls/1/comments").mock(
            return_value=httpx.Response(422, text="Validation failed")
        )
        with pytest.raises(GitHubAPIError, match="422"):
            await github_client.post_review_comment(
                owner="owner",
                repo="repo",
                pr_number=1,
                body="x",
                commit_id="abc",
                path="f.py",
                line=1,
            )


class TestPostIssueComment:
    @respx.mock
    async def test_posts_issue_comment(self, github_client: GitHubClient) -> None:
        route = respx.post("https://api.github.com/repos/owner/repo/issues/5/comments").mock(
            return_value=httpx.Response(201, json={"id": 99, "body": "hello"})
        )
        result = await github_client.post_issue_comment(
            owner="owner", repo="repo", issue_number=5, body="hello"
        )
        assert result["id"] == 99
        assert route.called

    @respx.mock
    async def test_raises_on_not_found(self, github_client: GitHubClient) -> None:
        respx.post("https://api.github.com/repos/owner/repo/issues/999/comments").mock(
            return_value=httpx.Response(404, text="Not Found")
        )
        with pytest.raises(GitHubAPIError, match="404"):
            await github_client.post_issue_comment(
                owner="owner", repo="repo", issue_number=999, body="hi"
            )


class TestGetPrDiff:
    @respx.mock
    async def test_returns_diff_text(self, github_client: GitHubClient) -> None:
        diff_text = "diff --git a/f.py b/f.py\n+hello"
        respx.get("https://api.github.com/repos/owner/repo/pulls/3").mock(
            return_value=httpx.Response(200, text=diff_text)
        )
        result = await github_client.get_pr_diff(owner="owner", repo="repo", pr_number=3)
        assert result == diff_text

    @respx.mock
    async def test_raises_on_error(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/owner/repo/pulls/3").mock(
            return_value=httpx.Response(404, text="Not Found")
        )
        with pytest.raises(GitHubAPIError, match="404"):
            await github_client.get_pr_diff(owner="owner", repo="repo", pr_number=3)


class TestGetPrFiles:
    @respx.mock
    async def test_returns_file_list(self, github_client: GitHubClient) -> None:
        files = [{"filename": "a.py", "status": "modified"}]
        respx.get("https://api.github.com/repos/owner/repo/pulls/2/files").mock(
            return_value=httpx.Response(200, json=files)
        )
        result = await github_client.get_pr_files(owner="owner", repo="repo", pr_number=2)
        assert len(result) == 1
        assert result[0]["filename"] == "a.py"


class TestGetFileContent:
    @respx.mock
    async def test_returns_decoded_content(self, github_client: GitHubClient) -> None:
        encoded = base64.b64encode(b"print('hello')").decode()
        respx.get("https://api.github.com/repos/owner/repo/contents/src/app.py").mock(
            return_value=httpx.Response(200, json={"content": encoded, "encoding": "base64"})
        )
        result = await github_client.get_file_content(
            owner="owner", repo="repo", path="src/app.py", ref="main"
        )
        assert result == "print('hello')"


class TestRetryOnRateLimit:
    @respx.mock
    async def test_retries_on_rate_limit(self, github_client: GitHubClient) -> None:
        """Client retries when it receives a 403 rate-limit response."""
        route = respx.get("https://api.github.com/repos/owner/repo/pulls/1/files")
        route.side_effect = [
            httpx.Response(
                403,
                text="API rate limit exceeded",
                headers={"Retry-After": "0"},
            ),
            httpx.Response(200, json=[{"filename": "ok.py"}]),
        ]
        result = await github_client.get_pr_files(owner="owner", repo="repo", pr_number=1)
        assert result == [{"filename": "ok.py"}]
        assert route.call_count == 2


class TestContextManager:
    @respx.mock
    async def test_async_context_manager(self) -> None:
        respx.get("https://api.github.com/repos/o/r/pulls/1/files").mock(
            return_value=httpx.Response(200, json=[])
        )
        async with GitHubClient(token="t") as client:
            result = await client.get_pr_files(owner="o", repo="r", pr_number=1)
        assert result == []
