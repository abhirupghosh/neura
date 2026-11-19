"""Tests for :class:`GitHubUserClient` (PR writes as the user). GitHub is mocked."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from neura.github.user_client import GitHubUserAPIError, GitHubUserClient

API = "https://api.github.com"
TOKEN = "ghu_client_secret_token"


def _body(route: respx.Route) -> dict:
    return json.loads(route.calls.last.request.content)


@respx.mock
async def test_merge_pins_sha_and_sends_user_token() -> None:
    route = respx.put(f"{API}/repos/o/r/pulls/5/merge").mock(
        return_value=httpx.Response(200, json={"merged": True, "sha": "m" * 40})
    )
    async with GitHubUserClient(TOKEN) as gh:
        result = await gh.merge_pull(
            "o", "r", 5, merge_method="squash", sha="a" * 40, commit_title="t"
        )
    assert result["merged"] is True
    assert _body(route) == {"merge_method": "squash", "sha": "a" * 40, "commit_title": "t"}
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize(
    ("status", "headers", "message", "code", "mapped"),
    [
        (401, {}, "Bad credentials", "github_unauthorized", 401),
        (403, {}, "Resource not accessible by integration", "github_forbidden", 403),
        (
            403,
            {"x-ratelimit-remaining": "0"},
            "API rate limit exceeded",
            "github_rate_limited",
            429,
        ),
        (404, {}, "Not Found", "github_not_found", 404),
        (405, {}, "Pull Request is not mergeable", "not_mergeable", 405),
        (409, {}, "Head branch was modified", "github_conflict", 409),
        (422, {}, "Validation Failed", "github_validation", 422),
        (503, {}, "unavailable", "github_unavailable", 502),
    ],
)
@respx.mock
async def test_rest_errors_map_to_stable_codes(status, headers, message, code, mapped) -> None:
    respx.put(f"{API}/repos/o/r/pulls/5/merge").mock(
        return_value=httpx.Response(status, json={"message": message}, headers=headers)
    )
    async with GitHubUserClient(TOKEN) as gh:
        with pytest.raises(GitHubUserAPIError) as info:
            await gh.merge_pull("o", "r", 5, merge_method="merge", sha="a" * 40)
    assert info.value.code == code
    assert info.value.status_code == mapped
    assert TOKEN not in str(info.value)


@respx.mock
async def test_network_error_never_carries_request() -> None:
    respx.get(f"{API}/repos/o/r/pulls/5").mock(side_effect=httpx.ConnectError("down"))
    async with GitHubUserClient(TOKEN) as gh:
        with pytest.raises(GitHubUserAPIError) as info:
            await gh.get_pull("o", "r", 5)
    assert info.value.code == "github_unreachable"
    assert info.value.__cause__ is None
    assert TOKEN not in repr(info.value)


def test_repr_redacts_token() -> None:
    assert TOKEN not in repr(GitHubUserClient(TOKEN))


@respx.mock
async def test_create_review_and_comment_payloads() -> None:
    review = respx.post(f"{API}/repos/o/r/pulls/5/reviews").mock(
        return_value=httpx.Response(200, json={"id": 1, "state": "APPROVED"})
    )
    comment = respx.post(f"{API}/repos/o/r/issues/5/comments").mock(
        return_value=httpx.Response(201, json={"id": 2})
    )
    async with GitHubUserClient(TOKEN) as gh:
        await gh.create_review("o", "r", 5, event="APPROVE", body=None, commit_id="b" * 40)
        await gh.create_issue_comment("o", "r", 5, "hello")
    assert _body(review) == {"event": "APPROVE", "commit_id": "b" * 40}
    assert _body(comment) == {"body": "hello"}


@respx.mock
async def test_reviewers_and_state() -> None:
    reviewers = respx.post(f"{API}/repos/o/r/pulls/5/requested_reviewers").mock(
        return_value=httpx.Response(201, json={"requested_reviewers": []})
    )
    state = respx.patch(f"{API}/repos/o/r/pulls/5").mock(
        return_value=httpx.Response(200, json={"state": "closed"})
    )
    async with GitHubUserClient(TOKEN) as gh:
        await gh.request_reviewers("o", "r", 5, reviewers=["a"], team_reviewers=["t"])
        result = await gh.set_state("o", "r", 5, "closed")
    assert _body(reviewers) == {"reviewers": ["a"], "team_reviewers": ["t"]}
    assert _body(state) == {"state": "closed"}
    assert result["state"] == "closed"


@respx.mock
async def test_graphql_thread_lookup_reply_and_resolve() -> None:
    responses = iter(
        [
            {
                "data": {
                    "node": {
                        "id": "PRRT_1",
                        "isResolved": False,
                        "pullRequest": {"number": 5, "repository": {"nameWithOwner": "o/r"}},
                    }
                }
            },
            {
                "data": {
                    "addPullRequestReviewThreadReply": {
                        "comment": {"id": "PRRC_9", "databaseId": 9, "url": "https://x"}
                    }
                }
            },
            {"data": {"resolveReviewThread": {"thread": {"id": "PRRT_1", "isResolved": True}}}},
            {"data": {"unresolveReviewThread": {"thread": {"id": "PRRT_1", "isResolved": False}}}},
        ]
    )
    route = respx.post(f"{API}/graphql").mock(
        side_effect=lambda request: httpx.Response(200, json=next(responses))
    )
    async with GitHubUserClient(TOKEN) as gh:
        thread = await gh.get_review_thread("PRRT_1")
        reply = await gh.reply_to_thread("PRRT_1", "thanks")
        resolved = await gh.set_thread_resolved("PRRT_1", resolved=True)
        unresolved = await gh.set_thread_resolved("PRRT_1", resolved=False)
    assert thread == {"id": "PRRT_1", "is_resolved": False, "pr_number": 5, "repo": "o/r"}
    assert reply == {"node_id": "PRRC_9", "comment_id": 9, "html_url": "https://x"}
    assert resolved is True
    assert unresolved is False
    assert route.call_count == 4
    assert json.loads(route.calls[1].request.content)["variables"] == {
        "threadId": "PRRT_1",
        "body": "thanks",
    }


@respx.mock
async def test_graphql_not_a_thread_returns_none() -> None:
    respx.post(f"{API}/graphql").mock(return_value=httpx.Response(200, json={"data": {"node": {}}}))
    async with GitHubUserClient(TOKEN) as gh:
        assert await gh.get_review_thread("PR_x") is None


@pytest.mark.parametrize(
    ("gql_type", "status", "code"),
    [
        ("FORBIDDEN", 403, "github_forbidden"),
        ("NOT_FOUND", 404, "github_not_found"),
        ("UNPROCESSABLE", 422, "github_validation"),
    ],
)
@respx.mock
async def test_graphql_errors_map(gql_type, status, code) -> None:
    respx.post(f"{API}/graphql").mock(
        return_value=httpx.Response(
            200, json={"errors": [{"type": gql_type, "message": "nope"}], "data": None}
        )
    )
    async with GitHubUserClient(TOKEN) as gh:
        with pytest.raises(GitHubUserAPIError) as info:
            await gh.set_draft("PR_1", draft=True)
    assert info.value.status_code == status
    assert info.value.code == code


@respx.mock
async def test_set_draft_both_ways() -> None:
    responses = iter(
        [
            {"data": {"convertPullRequestToDraft": {"pullRequest": {"isDraft": True}}}},
            {"data": {"markPullRequestReadyForReview": {"pullRequest": {"isDraft": False}}}},
        ]
    )
    route = respx.post(f"{API}/graphql").mock(
        side_effect=lambda request: httpx.Response(200, json=next(responses))
    )
    async with GitHubUserClient(TOKEN) as gh:
        assert await gh.set_draft("PR_1", draft=True) is True
        assert await gh.set_draft("PR_1", draft=False) is False
    assert "convertPullRequestToDraft" in json.loads(route.calls[0].request.content)["query"]
    assert "markPullRequestReadyForReview" in json.loads(route.calls[1].request.content)["query"]


async def test_use_outside_context_manager_is_an_error() -> None:
    with pytest.raises(RuntimeError):
        await GitHubUserClient(TOKEN).get_pull("o", "r", 1)
