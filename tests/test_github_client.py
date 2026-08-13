"""Tests for the GitHub API client."""

from __future__ import annotations

import base64
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx

from neura.github.client import GitHubAPIError, GitHubClient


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

    @respx.mock
    async def test_multiline_kwargs_reach_payload(self, github_client: GitHubClient) -> None:
        """Phase 7a: side / start_line / start_side are forwarded as JSON
        fields when supplied; otherwise the payload stays the legacy shape
        for back-compat with single-line callers."""
        import json as _json

        route = respx.post("https://api.github.com/repos/owner/repo/pulls/1/comments").mock(
            return_value=httpx.Response(201, json={"id": 7})
        )
        await github_client.post_review_comment(
            owner="owner",
            repo="repo",
            pr_number=1,
            body="block",
            commit_id="abc123",
            path="src/main.py",
            line=42,
            side="RIGHT",
            start_line=40,
            start_side="RIGHT",
        )
        assert route.called
        payload = _json.loads(route.calls.last.request.content)
        assert payload == {
            "body": "block",
            "commit_id": "abc123",
            "path": "src/main.py",
            "line": 42,
            "side": "RIGHT",
            "start_line": 40,
            "start_side": "RIGHT",
        }

    @respx.mock
    async def test_omitting_multiline_keeps_legacy_payload(
        self, github_client: GitHubClient
    ) -> None:
        """Existing callers that pass only the original positional kwargs
        must produce the original payload — no side/start_* keys leak in."""
        import json as _json

        route = respx.post("https://api.github.com/repos/owner/repo/pulls/1/comments").mock(
            return_value=httpx.Response(201, json={"id": 7})
        )
        await github_client.post_review_comment(
            owner="owner",
            repo="repo",
            pr_number=1,
            body="x",
            commit_id="abc",
            path="f.py",
            line=1,
        )
        payload = _json.loads(route.calls.last.request.content)
        assert "side" not in payload
        assert "start_line" not in payload
        assert "start_side" not in payload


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

    @respx.mock
    async def test_updates_issue_comment(self, github_client: GitHubClient) -> None:
        route = respx.patch("https://api.github.com/repos/owner/repo/issues/comments/99").mock(
            return_value=httpx.Response(200, json={"id": 99, "body": "edited"})
        )
        result = await github_client.update_issue_comment(
            owner="owner", repo="repo", comment_id=99, body="edited"
        )
        assert result["body"] == "edited"
        assert route.called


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


# -----------------------------------------------------------------
# NEURA-287: New PR lifecycle methods
# -----------------------------------------------------------------


class TestCreatePullRequest:
    @respx.mock
    async def test_creates_pr(self, github_client: GitHubClient) -> None:
        route = respx.post("https://api.github.com/repos/owner/repo/pulls").mock(
            return_value=httpx.Response(
                201,
                json={"number": 42, "html_url": "https://github.com/owner/repo/pull/42"},
            )
        )
        result = await github_client.create_pull_request(
            owner="owner",
            repo="repo",
            title="My PR",
            body="Description",
            head="feature-branch",
            base="main",
        )
        assert result["number"] == 42
        assert route.called

    @respx.mock
    async def test_raises_on_error(self, github_client: GitHubClient) -> None:
        respx.post("https://api.github.com/repos/owner/repo/pulls").mock(
            return_value=httpx.Response(422, text="Validation failed")
        )
        with pytest.raises(GitHubAPIError, match="422"):
            await github_client.create_pull_request(
                owner="owner",
                repo="repo",
                title="Bad PR",
                body="x",
                head="bad",
                base="main",
            )


class TestMergePullRequest:
    @respx.mock
    async def test_merges_pr(self, github_client: GitHubClient) -> None:
        route = respx.put("https://api.github.com/repos/owner/repo/pulls/42/merge").mock(
            return_value=httpx.Response(200, json={"merged": True, "sha": "abc"})
        )
        result = await github_client.merge_pull_request(
            owner="owner", repo="repo", pr_number=42, merge_method="squash"
        )
        assert result["merged"] is True
        assert route.called

    @respx.mock
    async def test_merge_conflict(self, github_client: GitHubClient) -> None:
        respx.put("https://api.github.com/repos/owner/repo/pulls/42/merge").mock(
            return_value=httpx.Response(405, text="Not allowed")
        )
        with pytest.raises(GitHubAPIError, match="405"):
            await github_client.merge_pull_request(owner="owner", repo="repo", pr_number=42)


class TestGetPrStatus:
    @respx.mock
    async def test_returns_pr_data(self, github_client: GitHubClient) -> None:
        pr_data = {"number": 10, "state": "open", "title": "Test PR"}
        respx.get("https://api.github.com/repos/owner/repo/pulls/10").mock(
            return_value=httpx.Response(200, json=pr_data)
        )
        result = await github_client.get_pr_status(owner="owner", repo="repo", pr_number=10)
        assert result["state"] == "open"
        assert result["number"] == 10


class TestGetPrReviews:
    @respx.mock
    async def test_returns_reviews_list(self, github_client: GitHubClient) -> None:
        reviews = [
            {"id": 1, "state": "APPROVED", "user": {"login": "alice"}},
            {"id": 2, "state": "CHANGES_REQUESTED", "user": {"login": "bob"}},
        ]
        respx.get("https://api.github.com/repos/owner/repo/pulls/10/reviews").mock(
            return_value=httpx.Response(200, json=reviews)
        )
        result = await github_client.get_pr_reviews(owner="owner", repo="repo", pr_number=10)
        assert len(result) == 2
        assert result[0]["state"] == "APPROVED"


class TestGetCombinedStatus:
    @respx.mock
    async def test_returns_combined(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/owner/repo/commits/abc123/status").mock(
            return_value=httpx.Response(200, json={"state": "success"})
        )
        result = await github_client.get_combined_status(owner="owner", repo="repo", ref="abc123")
        assert result["state"] == "success"


class TestReplyToReviewComment:
    @respx.mock
    async def test_replies_to_comment(self, github_client: GitHubClient) -> None:
        route = respx.post(
            "https://api.github.com/repos/owner/repo/pulls/5/comments/100/replies"
        ).mock(return_value=httpx.Response(201, json={"id": 200}))
        result = await github_client.reply_to_review_comment(
            owner="owner", repo="repo", pr_number=5, comment_id=100, body="Fixed!"
        )
        assert result["id"] == 200
        assert route.called


# -----------------------------------------------------------------
# NEURA-485 phase 4: GitHub App installation_id mode
# -----------------------------------------------------------------


class TestFromInstallation:
    @respx.mock
    async def test_resolves_token_via_app_auth(self) -> None:
        route = respx.get("https://api.github.com/repos/o/r/pulls/1/files").mock(
            return_value=httpx.Response(200, json=[])
        )
        with patch(
            "neura.github.app_auth.get_installation_token",
            new=AsyncMock(return_value="ghs_resolved_token"),
        ) as mock_get_token:
            async with GitHubClient.from_installation(installation_id=42) as client:
                await client.get_pr_files(owner="o", repo="r", pr_number=1)

        mock_get_token.assert_awaited_once_with(42)
        assert route.called
        sent = route.calls.last.request
        assert sent.headers["Authorization"] == "Bearer ghs_resolved_token"

    def test_rejects_token_and_installation_id_together(self) -> None:
        with pytest.raises(ValueError, match="not both"):
            GitHubClient(token="x", installation_id=1)

    def test_rejects_neither_token_nor_installation_id(self) -> None:
        with pytest.raises(ValueError, match="requires token= or installation_id="):
            GitHubClient()

    @respx.mock
    async def test_resolves_token_per_request_not_cached_on_instance(self) -> None:
        """Long-running clients must not memoize the installation token.

        GitHub installation tokens expire after 60 min; if a client cached
        ``self._token`` indefinitely, a flow that spans the lifetime would
        start hitting 401s. The lower-level Redis cache (45 min TTL) handles
        the efficiency story, so per-request resolution is the right default.
        """
        respx.get("https://api.github.com/repos/o/r/pulls/1/files").mock(
            return_value=httpx.Response(200, json=[])
        )
        with patch(
            "neura.github.app_auth.get_installation_token",
            new=AsyncMock(side_effect=["token-A", "token-B"]),
        ) as mock_get_token:
            async with GitHubClient.from_installation(installation_id=42) as client:
                await client.get_pr_files(owner="o", repo="r", pr_number=1)
                await client.get_pr_files(owner="o", repo="r", pr_number=1)

        assert mock_get_token.await_count == 2


# -----------------------------------------------------------------
# NEURA-500 phase 1: PR Companion / review-page reads
# -----------------------------------------------------------------


class TestGetPrDiffWithShas:
    @respx.mock
    async def test_returns_diff_and_shas(self, github_client: GitHubClient) -> None:
        meta = {"head": {"sha": "head-sha-abc"}, "base": {"sha": "base-sha-def"}}
        # The two calls share the same URL but differ in Accept header. respx
        # delivers responses in order, so we sequence them via side_effect.
        route = respx.get("https://api.github.com/repos/owner/repo/pulls/1").mock(
            side_effect=[
                httpx.Response(200, json=meta),
                httpx.Response(200, text="diff --git a/f b/f\n+x"),
            ]
        )
        result = await github_client.get_pr_diff_with_shas(owner="owner", repo="repo", pr_number=1)
        assert result.diff == "diff --git a/f b/f\n+x"
        assert result.head_sha == "head-sha-abc"
        assert result.base_sha == "base-sha-def"
        assert route.call_count == 2
        # Diff request asserts the GitHub diff media type.
        diff_request = route.calls[1].request
        assert diff_request.headers["accept"] == "application/vnd.github.diff"

    @respx.mock
    async def test_handles_missing_shas_gracefully(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/owner/repo/pulls/1").mock(
            side_effect=[
                httpx.Response(200, json={}),
                httpx.Response(200, text=""),
            ]
        )
        result = await github_client.get_pr_diff_with_shas(owner="owner", repo="repo", pr_number=1)
        assert result.head_sha == ""
        assert result.base_sha == ""
        assert result.diff == ""


class TestListPrFilesPaginated:
    @respx.mock
    async def test_single_page(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/o/r/pulls/1/files").mock(
            return_value=httpx.Response(200, json=[{"filename": "a.py"}])
        )
        result = await github_client.list_pr_files_paginated(owner="o", repo="r", pr_number=1)
        assert [f["filename"] for f in result.items] == ["a.py"]
        assert result.has_more is False

    @respx.mock
    async def test_walks_link_next_until_done(self, github_client: GitHubClient) -> None:
        """Three-page pagination: server stops emitting ``next`` on page 3.

        respx matches by path (not query), so a single route with
        ``side_effect`` is the canonical way to mock paginated GitHub calls.
        """
        page1 = httpx.Response(
            200,
            json=[{"filename": "a.py"}],
            headers={
                "Link": ('<https://api.github.com/repos/o/r/pulls/1/files?page=2>; rel="next"'),
            },
        )
        page2 = httpx.Response(
            200,
            json=[{"filename": "b.py"}],
            headers={
                "Link": ('<https://api.github.com/repos/o/r/pulls/1/files?page=3>; rel="next"'),
            },
        )
        page3 = httpx.Response(200, json=[{"filename": "c.py"}])
        route = respx.get("https://api.github.com/repos/o/r/pulls/1/files")
        route.side_effect = [page1, page2, page3]
        result = await github_client.list_pr_files_paginated(owner="o", repo="r", pr_number=1)
        assert [f["filename"] for f in result.items] == ["a.py", "b.py", "c.py"]
        assert result.has_more is False
        assert route.call_count == 3

    @respx.mock
    async def test_caps_at_page_cap_and_reports_has_more(self, github_client: GitHubClient) -> None:
        """Beyond ``page_cap`` we stop walking and surface ``has_more=True``."""
        first = httpx.Response(
            200,
            json=[{"filename": "x.py"}],
            headers={
                "Link": ('<https://api.github.com/repos/o/r/pulls/1/files?page=2>; rel="next"'),
            },
        )
        second = httpx.Response(
            200,
            json=[{"filename": "y.py"}],
            headers={
                "Link": ('<https://api.github.com/repos/o/r/pulls/1/files?page=3>; rel="next"'),
            },
        )
        route = respx.get("https://api.github.com/repos/o/r/pulls/1/files")
        route.side_effect = [first, second]
        result = await github_client.list_pr_files_paginated(
            owner="o", repo="r", pr_number=1, page_cap=2
        )
        # 1 item from first page + 1 from the single follow-up page = 2.
        assert len(result.items) == 2
        assert result.has_more is True
        assert route.call_count == 2


class TestGetPrReviewComments:
    @respx.mock
    async def test_returns_paginated_inline_comments(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/o/r/pulls/9/comments").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"id": 1, "pull_request_review_id": 100, "line": 10},
                    {"id": 2, "pull_request_review_id": 100, "line": None, "original_line": 539},
                ],
            )
        )
        result = await github_client.get_pr_review_comments(owner="o", repo="r", pr_number=9)
        assert len(result.items) == 2
        # Outdated inline comment (line=null) is passed through unchanged.
        assert result.items[1]["line"] is None
        assert result.items[1]["original_line"] == 539
        assert result.has_more is False


class TestGetPrIssueComments:
    @respx.mock
    async def test_returns_conversation_comments(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/o/r/issues/9/comments").mock(
            return_value=httpx.Response(200, json=[{"id": 1, "body": "LGTM"}])
        )
        result = await github_client.get_pr_issue_comments(owner="o", repo="r", pr_number=9)
        assert result.items == [{"id": 1, "body": "LGTM"}]


class TestListPrReviewsPaginated:
    @respx.mock
    async def test_returns_review_list(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/o/r/pulls/9/reviews").mock(
            return_value=httpx.Response(200, json=[{"id": 100, "state": "APPROVED"}])
        )
        result = await github_client.list_pr_reviews_paginated(owner="o", repo="r", pr_number=9)
        assert result.items[0]["state"] == "APPROVED"


class TestGetCheckRuns:
    @respx.mock
    async def test_flattens_envelope_to_list(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/o/r/commits/abc123/check-runs").mock(
            return_value=httpx.Response(
                200,
                json={
                    "total_count": 2,
                    "check_runs": [
                        {"id": 1, "name": "lint", "conclusion": "success"},
                        {"id": 2, "name": "test", "conclusion": "failure"},
                    ],
                },
            )
        )
        runs = await github_client.get_check_runs(owner="o", repo="r", sha="abc123")
        assert [r["name"] for r in runs] == ["lint", "test"]

    @respx.mock
    async def test_returns_empty_list_when_envelope_malformed(
        self, github_client: GitHubClient
    ) -> None:
        respx.get("https://api.github.com/repos/o/r/commits/abc/check-runs").mock(
            return_value=httpx.Response(200, json={"total_count": 0})
        )
        runs = await github_client.get_check_runs(owner="o", repo="r", sha="abc")
        assert runs == []


# -----------------------------------------------------------------
# NEURA-500 phase 2: GraphQL reviewThreads overlay
# -----------------------------------------------------------------


class TestGetReviewThreads:
    @respx.mock
    async def test_single_page_returns_threads_and_issue_comments(
        self, github_client: GitHubClient
    ) -> None:
        """Happy path: one page with a resolved thread, outdated thread, and
        a minimized conversation comment. Issue comments come back in the
        same round-trip via the ``pullRequest.comments`` slice."""
        payload = {
            "data": {
                "repository": {
                    "pullRequest": {
                        "comments": {
                            "nodes": [
                                {
                                    "databaseId": 4447502996,
                                    "isMinimized": False,
                                    "minimizedReason": None,
                                },
                                {
                                    "databaseId": 4447505579,
                                    "isMinimized": True,
                                    "minimizedReason": "SPAM",
                                },
                            ]
                        },
                        "reviewThreads": {
                            "pageInfo": {"endCursor": "cur1", "hasNextPage": False},
                            "nodes": [
                                {
                                    "id": "PRRT_a",
                                    "isResolved": True,
                                    "isCollapsed": True,
                                    "isOutdated": False,
                                    "resolvedBy": {"login": "octocat"},
                                    "comments": {
                                        "nodes": [
                                            {
                                                "databaseId": 1,
                                                "isMinimized": False,
                                                "minimizedReason": None,
                                                "replyTo": None,
                                            }
                                        ]
                                    },
                                },
                                {
                                    "id": "PRRT_b",
                                    "isResolved": False,
                                    "isCollapsed": False,
                                    "isOutdated": True,
                                    "resolvedBy": None,
                                    "comments": {
                                        "nodes": [
                                            {
                                                "databaseId": 2,
                                                "isMinimized": True,
                                                "minimizedReason": "OUTDATED",
                                                "replyTo": None,
                                            }
                                        ]
                                    },
                                },
                            ],
                        },
                    }
                }
            }
        }
        respx.post("https://api.github.com/graphql").mock(
            return_value=httpx.Response(200, json=payload)
        )
        result = await github_client.get_review_threads(owner="o", repo="r", number=1)
        assert len(result.threads) == 2
        assert result.threads[0]["isResolved"] is True
        assert result.threads[0]["resolvedBy"] == {"login": "octocat"}
        assert result.threads[1]["isOutdated"] is True
        assert result.threads[1]["resolvedBy"] is None
        assert len(result.issue_comments) == 2
        assert result.issue_comments[1]["isMinimized"] is True
        assert result.has_more is False

    @respx.mock
    async def test_rate_limit_maps_to_403_github_api_error(
        self, github_client: GitHubClient
    ) -> None:
        """GraphQL returns HTTP 200 with errors[0].type=RATE_LIMITED.

        The client maps that into the same :class:`GitHubAPIError(403, ...)`
        the REST path raises after retries are exhausted, so callers handle
        rate-limit identically across transports.
        """
        respx.post("https://api.github.com/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "errors": [
                        {
                            "type": "RATE_LIMITED",
                            "message": "API rate limit exceeded",
                        }
                    ]
                },
            )
        )
        with pytest.raises(GitHubAPIError) as excinfo:
            await github_client.get_review_threads(owner="o", repo="r", number=1)
        assert excinfo.value.status_code == 403
        assert "rate limit" in str(excinfo.value).lower()

    @respx.mock
    async def test_paginates_via_end_cursor_and_merges_results(
        self, github_client: GitHubClient
    ) -> None:
        """Three pages of threads merged into one result.

        Validates the ``after`` cursor is threaded through and the issue
        comments are only collected on the first page.
        """
        page1 = {
            "data": {
                "repository": {
                    "pullRequest": {
                        "comments": {
                            "nodes": [
                                {"databaseId": 100, "isMinimized": False, "minimizedReason": None}
                            ]
                        },
                        "reviewThreads": {
                            "pageInfo": {"endCursor": "c1", "hasNextPage": True},
                            "nodes": [
                                {
                                    "id": "PRRT_1",
                                    "isResolved": False,
                                    "isCollapsed": False,
                                    "isOutdated": False,
                                    "resolvedBy": None,
                                    "comments": {
                                        "nodes": [
                                            {
                                                "databaseId": 1,
                                                "isMinimized": False,
                                                "minimizedReason": None,
                                            }
                                        ]
                                    },
                                }
                            ],
                        },
                    }
                }
            }
        }
        page2 = {
            "data": {
                "repository": {
                    "pullRequest": {
                        "comments": {
                            "nodes": [
                                # Should NOT be merged a second time — the
                                # helper only collects issue_comments on page 1.
                                {"databaseId": 999, "isMinimized": True, "minimizedReason": "SPAM"}
                            ]
                        },
                        "reviewThreads": {
                            "pageInfo": {"endCursor": "c2", "hasNextPage": True},
                            "nodes": [
                                {
                                    "id": "PRRT_2",
                                    "isResolved": True,
                                    "isCollapsed": False,
                                    "isOutdated": False,
                                    "resolvedBy": {"login": "alice"},
                                    "comments": {"nodes": []},
                                }
                            ],
                        },
                    }
                }
            }
        }
        page3 = {
            "data": {
                "repository": {
                    "pullRequest": {
                        "comments": {"nodes": []},
                        "reviewThreads": {
                            "pageInfo": {"endCursor": "c3", "hasNextPage": False},
                            "nodes": [
                                {
                                    "id": "PRRT_3",
                                    "isResolved": False,
                                    "isCollapsed": False,
                                    "isOutdated": False,
                                    "resolvedBy": None,
                                    "comments": {"nodes": []},
                                }
                            ],
                        },
                    }
                }
            }
        }
        route = respx.post("https://api.github.com/graphql")
        route.side_effect = [
            httpx.Response(200, json=page1),
            httpx.Response(200, json=page2),
            httpx.Response(200, json=page3),
        ]
        result = await github_client.get_review_threads(owner="o", repo="r", number=1)
        assert [t["id"] for t in result.threads] == ["PRRT_1", "PRRT_2", "PRRT_3"]
        # Issue comments collected only once (from page 1) — id=999 stays out.
        assert [c["databaseId"] for c in result.issue_comments] == [100]
        assert result.has_more is False
        assert route.call_count == 3

    @respx.mock
    async def test_cap_at_page_cap_surfaces_has_more(self, github_client: GitHubClient) -> None:
        """When the cap is hit and GitHub still reports more, ``has_more`` is True."""
        page = {
            "data": {
                "repository": {
                    "pullRequest": {
                        "comments": {"nodes": []},
                        "reviewThreads": {
                            "pageInfo": {"endCursor": "c", "hasNextPage": True},
                            "nodes": [
                                {
                                    "id": "PRRT_x",
                                    "isResolved": False,
                                    "isCollapsed": False,
                                    "isOutdated": False,
                                    "resolvedBy": None,
                                    "comments": {"nodes": []},
                                }
                            ],
                        },
                    }
                }
            }
        }
        route = respx.post("https://api.github.com/graphql")
        route.side_effect = [
            httpx.Response(200, json=page),
            httpx.Response(200, json=page),
        ]
        result = await github_client.get_review_threads(owner="o", repo="r", number=1, page_cap=2)
        assert len(result.threads) == 2
        assert result.has_more is True
        assert route.call_count == 2

    @respx.mock
    async def test_non_rate_limit_errors_raise_502(self, github_client: GitHubClient) -> None:
        respx.post("https://api.github.com/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"errors": [{"type": "NOT_FOUND", "message": "PR missing"}]},
            )
        )
        with pytest.raises(GitHubAPIError) as excinfo:
            await github_client.get_review_threads(owner="o", repo="r", number=1)
        assert excinfo.value.status_code == 502


class TestListOpenPRsIndex:
    @respx.mock
    async def test_indexes_open_prs_by_head_and_base_ref(self, github_client: GitHubClient) -> None:
        page = [
            {
                "number": 1,
                "head": {"ref": "feat/a"},
                "base": {"ref": "main"},
            },
            {
                "number": 2,
                "head": {"ref": "feat/b"},
                "base": {"ref": "feat/a"},  # stacked on 1
            },
            {
                "number": 3,
                "head": {"ref": "feat/c"},
                "base": {"ref": "feat/a"},  # also stacked on 1 (sibling of 2)
            },
        ]
        respx.get("https://api.github.com/repos/o/r/pulls").mock(
            return_value=httpx.Response(200, json=page)
        )
        result = await github_client.list_open_prs_index(owner="o", repo="r")
        assert set(result.by_head_ref.keys()) == {"feat/a", "feat/b", "feat/c"}
        assert result.by_head_ref["feat/a"]["number"] == 1
        # base "main" has one PR; base "feat/a" has two children.
        assert [p["number"] for p in result.by_base_ref["main"]] == [1]
        assert {p["number"] for p in result.by_base_ref["feat/a"]} == {2, 3}
        assert result.has_more is False

    @respx.mock
    async def test_sends_state_open_query_param(self, github_client: GitHubClient) -> None:
        route = respx.get("https://api.github.com/repos/o/r/pulls").mock(
            return_value=httpx.Response(200, json=[])
        )
        await github_client.list_open_prs_index(owner="o", repo="r")
        assert route.called
        assert route.calls.last.request.url.params.get("state") == "open"

    @respx.mock
    async def test_skips_records_missing_refs(self, github_client: GitHubClient) -> None:
        # Defensive: ignore malformed entries rather than raising.
        page = [
            {"number": 10, "head": {}, "base": {}},
            {"number": 11, "head": {"ref": "good"}, "base": {"ref": "main"}},
        ]
        respx.get("https://api.github.com/repos/o/r/pulls").mock(
            return_value=httpx.Response(200, json=page)
        )
        result = await github_client.list_open_prs_index(owner="o", repo="r")
        assert list(result.by_head_ref.keys()) == ["good"]
        assert list(result.by_base_ref.keys()) == ["main"]
