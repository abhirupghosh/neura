"""Tests for repo-wide PR listing (``list_all_prs`` / ``list_pr_reviews``).

These cover the backfill path that powers
:class:`neura.github.sync.GitHubRepoSync` — full Link-header pagination
with no cap, plus state-filter validation.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from neura.github.client import GitHubClient


@pytest.fixture
def github_client() -> GitHubClient:
    return GitHubClient(token="test-token", base_url="https://api.github.com")


class TestListAllPRs:
    @respx.mock
    async def test_single_page(self, github_client: GitHubClient) -> None:
        route = respx.get("https://api.github.com/repos/o/r/pulls").mock(
            return_value=httpx.Response(200, json=[{"number": 1}, {"number": 2}])
        )
        pages: list[list[dict]] = []
        async for page in github_client.list_all_prs("o", "r", state="all"):
            pages.append(page)
        assert pages == [[{"number": 1}, {"number": 2}]]
        assert route.called
        request = route.calls.last.request
        url = str(request.url)
        assert "state=all" in url
        assert "per_page=100" in url
        assert "sort=updated" in url
        assert "direction=desc" in url

    @respx.mock
    async def test_paginates_via_link_header(self, github_client: GitHubClient) -> None:
        """Two-page pagination via ``Link: rel="next"``.

        respx matches by path (not query), so we use ``side_effect`` on a
        single route — same convention as ``test_walks_link_next_until_done``
        in ``test_github_client.py``.
        """
        page1 = httpx.Response(
            200,
            json=[{"number": 1}],
            headers={
                "Link": ('<https://api.github.com/repos/o/r/pulls?page=2&state=all>; rel="next"'),
            },
        )
        page2 = httpx.Response(200, json=[{"number": 2}])
        route = respx.get("https://api.github.com/repos/o/r/pulls")
        route.side_effect = [page1, page2]
        pages: list[list[dict]] = []
        async for page in github_client.list_all_prs("o", "r"):
            pages.append(page)
        assert pages == [[{"number": 1}], [{"number": 2}]]
        assert route.call_count == 2

    @respx.mock
    async def test_state_filter_open_is_forwarded(self, github_client: GitHubClient) -> None:
        route = respx.get("https://api.github.com/repos/o/r/pulls").mock(
            return_value=httpx.Response(200, json=[]),
        )
        async for _ in github_client.list_all_prs("o", "r", state="open"):
            pass
        assert route.called
        assert "state=open" in str(route.calls.last.request.url)

    async def test_state_filter_rejects_merged(self, github_client: GitHubClient) -> None:
        with pytest.raises(ValueError, match="state must be one of"):
            async for _ in github_client.list_all_prs("o", "r", state="merged"):
                pass


class TestListPRReviews:
    @respx.mock
    async def test_single_page(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/o/r/pulls/7/reviews").mock(
            return_value=httpx.Response(200, json=[{"id": 1, "state": "APPROVED"}])
        )
        reviews = await github_client.list_pr_reviews("o", "r", 7)
        assert reviews == [{"id": 1, "state": "APPROVED"}]

    @respx.mock
    async def test_paginates_via_link_header(self, github_client: GitHubClient) -> None:
        page1 = httpx.Response(
            200,
            json=[{"id": 1}],
            headers={
                "Link": ('<https://api.github.com/repos/o/r/pulls/7/reviews?page=2>; rel="next"'),
            },
        )
        page2 = httpx.Response(200, json=[{"id": 2}, {"id": 3}])
        route = respx.get("https://api.github.com/repos/o/r/pulls/7/reviews")
        route.side_effect = [page1, page2]
        reviews = await github_client.list_pr_reviews("o", "r", 7)
        assert reviews == [{"id": 1}, {"id": 2}, {"id": 3}]
        assert route.call_count == 2

    @respx.mock
    async def test_empty_returns_empty_list(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/o/r/pulls/7/reviews").mock(
            return_value=httpx.Response(200, json=[]),
        )
        reviews = await github_client.list_pr_reviews("o", "r", 7)
        assert reviews == []
