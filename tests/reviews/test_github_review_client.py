from __future__ import annotations

from typing import Any

import pytest

from neura.reviews.github_review_client import CHECK_RUN_NAME, ReviewGitHubClient, split_repo


class _Resp:
    def __init__(self, data: Any, status: int = 200) -> None:
        self._data, self.status_code = data, status

    def json(self) -> Any:
        return self._data


class FakeTransport:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict[str, Any]]] = []
        self.graphql_calls: list[tuple[str, dict[str, Any]]] = []
        self.responses: list[Any] = []
        self.graphql_responses: list[dict[str, Any]] = []

    async def _request(self, method: str, url: str, **kwargs: Any) -> _Resp:
        self.requests.append((method, url, kwargs))
        return _Resp(self.responses.pop(0) if self.responses else {"id": 1})

    async def _graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self.graphql_calls.append((query, variables))
        return self.graphql_responses.pop(0)


def test_split_repo():
    assert split_repo("a/b") == ("a", "b")
    for bad in ("a", "a/b/c", "/b", "a/"):
        with pytest.raises(ValueError):
            split_repo(bad)


async def test_create_review_is_comment_event():
    t = FakeTransport()
    await ReviewGitHubClient(t).create_review(
        "o/r", 5, commit_id="c" * 40, body="", comments=[{"x": 1}]
    )
    method, url, kw = t.requests[0]
    assert (method, url) == ("POST", "/repos/o/r/pulls/5/reviews")
    assert kw["json"] == {"commit_id": "c" * 40, "event": "COMMENT", "comments": [{"x": 1}]}


async def test_paginates_until_short_page():
    t = FakeTransport()
    t.responses = [[{"id": i} for i in range(100)], [{"id": 100}]]
    items = await ReviewGitHubClient(t).list_issue_comments("o/r", 5)
    assert len(items) == 101 and [r[2]["params"]["page"] for r in t.requests] == [1, 2]


async def test_reply_and_multiline_comment_payloads():
    t = FakeTransport()
    c = ReviewGitHubClient(t)
    await c.reply_to_review_comment("o/r", 5, 77, "hi")
    await c.create_review_comment(
        "o/r", 5, commit_id="c", path="p", start_line=3, end_line=4, body="b"
    )
    assert t.requests[0][1] == "/repos/o/r/pulls/5/comments/77/replies"
    assert t.requests[1][2]["json"] == {
        "commit_id": "c",
        "path": "p",
        "line": 4,
        "side": "RIGHT",
        "body": "b",
        "start_line": 3,
        "start_side": "RIGHT",
    }


async def test_check_run_create_and_update():
    t = FakeTransport()
    c = ReviewGitHubClient(t)
    await c.create_check_run(
        "o/r",
        head_sha="h",
        external_id="e",
        status="completed",
        conclusion="neutral",
        title="t",
        summary="s",
    )
    await c.update_check_run(
        "o/r", 9, status="in_progress", conclusion=None, title="t", summary="s"
    )
    assert t.requests[0][2]["json"]["name"] == CHECK_RUN_NAME
    assert t.requests[0][2]["json"]["conclusion"] == "neutral"
    assert t.requests[1][:2] == ("PATCH", "/repos/o/r/check-runs/9")
    assert "conclusion" not in t.requests[1][2]["json"]


async def test_threads_paginate_and_map_root():
    t = FakeTransport()

    def page(nodes, more, cursor=None):
        return {
            "repository": {
                "pullRequest": {
                    "reviewThreads": {
                        "pageInfo": {"hasNextPage": more, "endCursor": cursor},
                        "nodes": nodes,
                    }
                }
            }
        }

    node = {
        "id": "T1",
        "isResolved": True,
        "isOutdated": False,
        "comments": {"nodes": [{"id": "N1", "databaseId": 11, "body": "root"}]},
    }
    t.graphql_responses = [page([node], True, "c1"), page([{**node, "id": "T2"}], False)]
    threads = await ReviewGitHubClient(t).list_review_threads("o/r", 5)
    assert [x.thread_id for x in threads] == ["T1", "T2"]
    assert threads[0].root_comment_id == 11 and threads[0].is_resolved
    assert t.graphql_calls[1][1]["cursor"] == "c1"


async def test_resolve_unresolve_mutations():
    t = FakeTransport()
    t.graphql_responses = [
        {"resolveReviewThread": {"thread": {"id": "T", "isResolved": True}}},
        {"unresolveReviewThread": {"thread": {"id": "T", "isResolved": False}}},
    ]
    c = ReviewGitHubClient(t)
    assert await c.resolve_thread("T") and await c.unresolve_thread("T")
    assert "resolveReviewThread" in t.graphql_calls[0][0]
    assert t.graphql_calls[1][1] == {"threadId": "T"}
