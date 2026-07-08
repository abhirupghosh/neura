"""Tests for Greptile-gated Slack merge notifications."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from neura.server.pr_merge_notifications import (
    MERGE_ACTION_ID,
    extract_greptile_confidence_score,
    handle_merge_button,
    maybe_notify_greptile_merge_ready,
)
from neura.server.slack_interactivity import SLACK_INTERACTIVITY_PATH, register_slack_interactivity


class RecordingSlack:
    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []

    async def post_blocks(
        self,
        channel: str,
        text: str,
        blocks: list[dict[str, Any]],
        thread_ts: str | None = None,
    ) -> dict[str, Any]:
        self.posts.append(
            {"channel": channel, "text": text, "blocks": blocks, "thread_ts": thread_ts}
        )
        return {"ok": True, "ts": "123.456"}


def _greptile_issue_comment_payload(
    *, body: str, author: str = "greptile-apps[bot]"
) -> dict[str, Any]:
    return {
        "action": "created",
        "repository": {
            "full_name": "abhirupghosh/document-intelligence",
            "html_url": "https://github.com/abhirupghosh/document-intelligence",
        },
        "issue": {
            "number": 42,
            "title": "Ship safe parser",
            "html_url": "https://github.com/abhirupghosh/document-intelligence/pull/42",
            "pull_request": {
                "url": "https://api.github.com/repos/abhirupghosh/document-intelligence/pulls/42"
            },
            "user": {"login": "alice"},
        },
        "comment": {
            "id": 123,
            "body": body,
            "user": {"login": author},
        },
    }


@pytest.mark.parametrize(
    ("body", "score"),
    [
        ("Greptile review complete. Confidence score: 5/5", 5),
        ("Score: 4/5. Confidence is high but not perfect.", 4),
        ("No confidence score here, just a random 5/5 rating.", None),
    ],
)
def test_extract_greptile_confidence_score(body: str, score: int | None) -> None:
    assert extract_greptile_confidence_score(body) == score


@pytest.mark.asyncio
async def test_posts_slack_merge_prompt_only_for_greptile_5(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PR_MERGE_NOTIFICATION_CHANNEL", raising=False)
    slack = RecordingSlack()

    posted = await maybe_notify_greptile_merge_ready(
        event_type="issue_comment",
        payload=_greptile_issue_comment_payload(body="Confidence score: 5/5"),
        slack_client=slack,
        channel="C123MERGE",
    )

    assert posted is True
    assert slack.posts[0]["channel"] == "C123MERGE"
    assert "document-intelligence#42" in slack.posts[0]["text"]
    action_block = slack.posts[0]["blocks"][1]
    merge_button = action_block["elements"][0]
    assert merge_button["action_id"] == MERGE_ACTION_ID
    assert json.loads(merge_button["value"]) == {
        "repo_full_name": "abhirupghosh/document-intelligence",
        "pr_number": 42,
        "confidence_score": 5,
    }


@pytest.mark.asyncio
async def test_skips_non_5_or_non_greptile() -> None:
    slack = RecordingSlack()

    assert (
        await maybe_notify_greptile_merge_ready(
            event_type="issue_comment",
            payload=_greptile_issue_comment_payload(body="Confidence score: 4/5"),
            slack_client=slack,
            channel="C123MERGE",
        )
        is False
    )
    assert (
        await maybe_notify_greptile_merge_ready(
            event_type="issue_comment",
            payload=_greptile_issue_comment_payload(
                body="Confidence score: 5/5", author="not-greptile"
            ),
            slack_client=slack,
            channel="C123MERGE",
        )
        is False
    )
    assert slack.posts == []


class FakeGitHub:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int, str]] = []

    async def merge_pull_request(
        self, owner: str, repo: str, pr_number: int, merge_method: str = "squash"
    ) -> dict[str, Any]:
        self.calls.append((owner, repo, pr_number, merge_method))
        return {"merged": True, "sha": "abcdef1234567890"}


@pytest.mark.asyncio
async def test_handle_merge_button_calls_github_app(monkeypatch: pytest.MonkeyPatch) -> None:
    github = FakeGitHub()

    async def fake_resolve(account_login: str) -> FakeGitHub:
        assert account_login == "abhirupghosh"
        return github

    from neura.github import app_auth

    monkeypatch.setattr(app_auth, "resolve_github_client_for_repo", fake_resolve)

    response = await handle_merge_button(
        {
            "type": "block_actions",
            "user": {"id": "U123"},
            "actions": [
                {
                    "action_id": MERGE_ACTION_ID,
                    "value": json.dumps(
                        {
                            "repo_full_name": "abhirupghosh/document-intelligence",
                            "pr_number": 42,
                            "confidence_score": 5,
                        }
                    ),
                }
            ],
        }
    )

    assert github.calls == [("abhirupghosh", "document-intelligence", 42, "squash")]
    assert response is not None
    assert response["replace_original"] is True
    assert "merged" in response["text"]


@pytest.mark.asyncio
async def test_slack_interactivity_routes_merge_button_without_question_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_handle(payload: dict[str, Any]) -> dict[str, Any] | None:
        assert payload["actions"][0]["action_id"] == MERGE_ACTION_ID
        return {"replace_original": True, "text": "✅ merged"}

    monkeypatch.setattr("neura.server.pr_merge_notifications.handle_merge_button", fake_handle)

    signing_secret = "test-signing-secret"
    app = FastAPI()
    register_slack_interactivity(app, signing_secret)
    payload = {
        "type": "block_actions",
        "user": {"id": "U123"},
        "actions": [{"action_id": MERGE_ACTION_ID, "value": "{}"}],
    }
    body = "payload=" + json.dumps(payload)
    ts = str(int(time.time()))
    signature = _sign(signing_secret, body=body, timestamp=ts)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            SLACK_INTERACTIVITY_PATH,
            content=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Slack-Request-Timestamp": ts,
                "X-Slack-Signature": signature,
            },
        )

    assert resp.status_code == 200
    assert resp.json() == {"replace_original": True, "text": "✅ merged"}


def _sign(secret: str, *, body: str, timestamp: str) -> str:
    base = f"v0:{timestamp}:{body}".encode()
    digest = hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return f"v0={digest}"
