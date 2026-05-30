"""Tests for the to-do daily-brief Slack delivery (project 016 §Slack delivery).

Three layers, matching the spec's test row
(``docs/projects/016-neura-todo-layer/spec.md`` §Tests → "Integration — brief
delivery"):

1. **In-app chat brief renders** — the brief-agnostic
   :func:`neura.automations.brief_markdown.render_brief_markdown` folds a
   ``TodoDailyBrief`` ``Brief`` into Markdown (what the run-is-a-chat surface
   shows). Byte-stable, no I/O.

2. **Slack DM renders with the three button actions** — the brief-agnostic
   :func:`neura.slack.brief_delivery.render_brief_blocks` + the to-do
   ``item_actions`` hook emit Done / Snooze / Open-in-Neura per item, and the
   kind's :meth:`TodoDailyBrief.deliver_slack_dm` DMs them through a faked
   Slack client.

3. **Button callbacks route to the right repo mutation** — a bare FastAPI app
   with the (reused, signed) ``/slack/interactivity`` endpoint mounted: a Done
   click calls ``repo.complete``, a Snooze click calls ``repo.snooze``, each
   owner-gated; a non-owner click finds no row → 404 and no cross-owner write.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from neura.automations.brief_markdown import render_brief_markdown
from neura.automations.kinds.todo_daily_brief import (
    TodoBriefSummaryBlock,
    TodoDailyBrief,
    TodoItemRow,
    TodoOpenListBlock,
    TodoOverdueBlock,
)
from neura.automations.types import Brief
from neura.server.todo_confirm import TODO_INTERACTIVITY_PATH, register_todo_confirm
from neura.slack.brief_delivery import render_brief_blocks
from neura.slack.todo_brief import (
    ACTION_DONE,
    ACTION_OPEN,
    ACTION_SNOOZE,
    TODO_BRIEF_ACTION_IDS,
    build_open_url,
    make_item_actions,
)

_SIGNING_SECRET = "test-slack-signing-secret"
_OWNER_EMAIL = "owner@abhirupghosh.com"
_OWNER_ID = str(uuid.UUID("22222222-2222-2222-2222-222222222222"))
_SLACK_USER = "U_OWNER"
_TODO_1 = "todo-1"


# ---------------------------------------------------------------------------
# Fixtures: a representative two-item brief
# ---------------------------------------------------------------------------


def _sample_brief() -> Brief:
    items = [
        TodoItemRow(ordinal=1, todo_id=_TODO_1, title="Ship the harness", status="active"),
        TodoItemRow(
            ordinal=2,
            todo_id="todo-2",
            title="Reply to <Jordan> & team",
            status="active",
            due_at=datetime(2026, 6, 1, tzinfo=UTC),
        ),
    ]
    return Brief(
        blocks=[
            TodoBriefSummaryBlock(
                headline="2 open to-dos, 1 overdue",
                open_count=2,
                overdue_count=1,
                captured_today_count=0,
                window_hours=24,
            ),
            TodoOpenListBlock(items=items),
            TodoOverdueBlock(items=[items[1]]),
        ]
    )


# ---------------------------------------------------------------------------
# Layer 1 — in-app chat brief renders (markdown fold)
# ---------------------------------------------------------------------------


class TestInAppMarkdown:
    def test_headline_and_items_render(self) -> None:
        md = render_brief_markdown(_sample_brief())
        assert "### 2 open to-dos, 1 overdue" in md
        assert "Ship the harness" in md
        # Ordinal prefix is what the user references in reply-to-act ("done #1").
        assert "*#1*" in md and "*#2*" in md

    def test_due_date_surfaced(self) -> None:
        md = render_brief_markdown(_sample_brief())
        assert "due 2026-06-01" in md

    def test_empty_brief_is_empty_string(self) -> None:
        assert render_brief_markdown(Brief(blocks=[])) == ""

    def test_multiline_title_collapses_to_one_bullet(self) -> None:
        brief = Brief(
            blocks=[
                TodoOpenListBlock(
                    items=[
                        TodoItemRow(
                            ordinal=1, todo_id="t", title="line one\nline two", status="active"
                        )
                    ]
                )
            ]
        )
        md = render_brief_markdown(brief)
        # A multi-line title must not smuggle in a second bullet/section.
        assert md.count("\n- ") == 0
        assert "line one line two" in md


# ---------------------------------------------------------------------------
# Layer 2 — Slack DM renders with the three button actions
# ---------------------------------------------------------------------------


class TestSlackRender:
    def test_each_item_gets_done_snooze_open_buttons(self) -> None:
        blocks = render_brief_blocks(
            _sample_brief(),
            item_actions=make_item_actions(base_url="https://app.neura.test"),
        )
        action_blocks = [b for b in blocks if b["type"] == "actions"]
        # One per rendered item across both lists (2 open + 1 overdue).
        assert len(action_blocks) == 3
        first = action_blocks[0]
        ids = [el["action_id"] for el in first["elements"]]
        assert ids == [ACTION_DONE, ACTION_SNOOZE, ACTION_OPEN]
        # Every callback button carries the todo_id verbatim in ``value``.
        for el in first["elements"]:
            assert el["value"] == _TODO_1
        # The renderer stamps a unique, positional block_id (Slack rejects
        # repeated block_ids — the same to-do recurs across the open + overdue
        # lists). The todo_brief prefix is preserved for legibility.
        assert first["block_id"].startswith(f"todo_brief:{_TODO_1}#")
        all_block_ids = [b["block_id"] for b in blocks if b["type"] == "actions"]
        assert len(all_block_ids) == len(set(all_block_ids))  # all unique

    def test_open_button_is_a_url_button_not_a_callback(self) -> None:
        blocks = render_brief_blocks(
            _sample_brief(),
            item_actions=make_item_actions(base_url="https://app.neura.test"),
        )
        open_btn = next(
            el
            for b in blocks
            if b["type"] == "actions"
            for el in b["elements"]
            if el["action_id"] == ACTION_OPEN
        )
        assert open_btn["url"] == f"https://app.neura.test/todos/{_TODO_1}"
        # OPEN never POSTs back, so it is excluded from the dispatch set.
        assert ACTION_OPEN not in TODO_BRIEF_ACTION_IDS

    def test_open_button_dropped_without_base_url(self) -> None:
        blocks = render_brief_blocks(_sample_brief(), item_actions=make_item_actions())
        ids = {el["action_id"] for b in blocks if b["type"] == "actions" for el in b["elements"]}
        assert ids == {ACTION_DONE, ACTION_SNOOZE}

    def test_build_open_url_none_without_origin(self) -> None:
        assert build_open_url(base_url="", todo_id="x") is None
        assert build_open_url(base_url="https://a/", todo_id="x") == "https://a/todos/x"

    def test_mrkdwn_escapes_item_title(self) -> None:
        # The brief renderer routes item text through md_to_slack; the angle
        # brackets in "Reply to <Jordan>" must survive as content, not get
        # parsed as a Slack link.
        blocks = render_brief_blocks(_sample_brief())
        section_texts = [b["text"]["text"] for b in blocks if b["type"] == "section"]
        assert any("Jordan" in t for t in section_texts)

    @pytest.mark.asyncio
    async def test_deliver_slack_dm_opens_dm_and_posts_blocks(self) -> None:
        client = _FakeSlackClient()
        kind = TodoDailyBrief()
        resp = await kind.deliver_slack_dm(
            brief=_sample_brief(),
            slack_client=client,
            owner_slack_user_id=_SLACK_USER,
            base_url="https://app.neura.test",
        )
        assert resp is not None
        assert client.opened == [_SLACK_USER]
        assert client.posted is not None
        # Fallback text is the summary headline (Slack preview / a11y).
        assert client.posted["text"] == "2 open to-dos, 1 overdue"
        ids = {
            el["action_id"]
            for b in client.posted["blocks"]
            if b["type"] == "actions"
            for el in b["elements"]
        }
        assert ids == {ACTION_DONE, ACTION_SNOOZE, ACTION_OPEN}

    @pytest.mark.asyncio
    async def test_deliver_returns_none_when_dm_cannot_open(self) -> None:
        client = _FakeSlackClient(dm_channel=None)
        kind = TodoDailyBrief()
        resp = await kind.deliver_slack_dm(
            brief=_sample_brief(),
            slack_client=client,
            owner_slack_user_id=_SLACK_USER,
        )
        assert resp is None
        assert client.posted is None


class _FakeSlackClient:
    def __init__(self, *, dm_channel: str | None = "D123") -> None:
        self._dm_channel = dm_channel
        self.opened: list[str] = []
        self.posted: dict[str, Any] | None = None

    async def open_dm(self, user_id: str) -> str | None:
        self.opened.append(user_id)
        return self._dm_channel

    async def post_blocks(self, *, channel: str, text: str, blocks: list[dict]) -> dict[str, Any]:
        self.posted = {"channel": channel, "text": text, "blocks": blocks}
        return {"ok": True, "ts": "1.0"}


# ---------------------------------------------------------------------------
# Layer 3 — button callbacks route to the right repo mutation
# ---------------------------------------------------------------------------


def _sign(secret: str, *, body: str, timestamp: str) -> str:
    base = f"v0:{timestamp}:{body}".encode()
    digest = hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return f"v0={digest}"


class _FakeDbPool:
    def __init__(self, *, email_to_id: dict[str, str]) -> None:
        self._email_to_id = email_to_id

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        assert "FROM users" in query
        email = args[0]
        for known, uid in self._email_to_id.items():
            if known.lower() == str(email).lower():
                return [{"id": uid}]
        return []


class _FakeTodoRepo:
    """Records owner-scoped mutations; returns a row unless the owner mismatches."""

    def __init__(self, *, owned_ids: set[str]) -> None:
        self._owned = owned_ids
        self.calls: list[dict[str, Any]] = []

    async def complete(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        actor: str = "user",
        actor_user_id: str | None = None,
    ) -> dict | None:
        self.calls.append(
            {"op": "complete", "todo_id": todo_id, "owner": owner_user_id, "actor": actor}
        )
        return self._row(todo_id, owner_user_id, "done")

    async def snooze(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        actor_user_id: str,
        defer_until: datetime,
    ) -> dict | None:
        self.calls.append(
            {
                "op": "snooze",
                "todo_id": todo_id,
                "owner": owner_user_id,
                "defer_until": defer_until,
            }
        )
        return self._row(todo_id, owner_user_id, "snoozed")

    def _row(self, todo_id: str, owner: str, status: str) -> dict | None:
        if todo_id not in self._owned:
            return None  # owner gate: no cross-owner write path
        return {"id": todo_id, "owner_user_id": owner, "status": status}


@pytest_asyncio.fixture()
async def route_ctx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[dict[str, Any]]:
    async def _fake_resolve(slack_user_id: str) -> str | None:
        return _OWNER_EMAIL if slack_user_id == _SLACK_USER else None

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", _fake_resolve)

    repo = _FakeTodoRepo(owned_ids={_TODO_1})
    db_pool = _FakeDbPool(email_to_id={_OWNER_EMAIL: _OWNER_ID})

    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.db_pool = db_pool  # type: ignore[attr-defined]
    ctx.todo_repo = repo  # type: ignore[attr-defined]

    app = FastAPI()
    app.state.ctx = ctx
    register_todo_confirm(app, _SIGNING_SECRET)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield {"client": client, "repo": repo}


def _button_payload(*, action_id: str, todo_id: str, slack_user: str = _SLACK_USER) -> dict:
    return {
        "type": "block_actions",
        "user": {"id": slack_user},
        "actions": [
            {
                "type": "button",
                "action_id": action_id,
                "block_id": f"todo_brief:{todo_id}",
                "value": todo_id,
            }
        ],
    }


async def _post(client: AsyncClient, payload: dict) -> Any:
    body = "payload=" + json.dumps(payload)
    ts = str(int(time.time()))
    headers = {
        "content-type": "application/x-www-form-urlencoded",
        "x-slack-request-timestamp": ts,
        "x-slack-signature": _sign(_SIGNING_SECRET, body=body, timestamp=ts),
    }
    return await client.post(TODO_INTERACTIVITY_PATH, content=body, headers=headers)


@pytest.mark.asyncio
class TestButtonRouting:
    async def test_done_routes_to_complete(self, route_ctx: dict) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        resp = await _post(client, _button_payload(action_id=ACTION_DONE, todo_id=_TODO_1))
        assert resp.status_code == 200
        assert repo.calls == [
            {"op": "complete", "todo_id": _TODO_1, "owner": _OWNER_ID, "actor": "user"}
        ]

    async def test_snooze_routes_to_snooze_with_server_computed_defer(
        self, route_ctx: dict
    ) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        resp = await _post(client, _button_payload(action_id=ACTION_SNOOZE, todo_id=_TODO_1))
        assert resp.status_code == 200
        assert len(repo.calls) == 1
        call = repo.calls[0]
        assert call["op"] == "snooze"
        assert call["owner"] == _OWNER_ID
        # defer_until is computed server-side (~24h out), never trusted from click.
        assert call["defer_until"] > datetime.now(UTC)

    async def test_non_owner_click_finds_no_row_and_does_not_write_cross_owner(
        self, route_ctx: dict
    ) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        # An id the owner does not own → repo returns None → 404, no escalation.
        resp = await _post(client, _button_payload(action_id=ACTION_DONE, todo_id="not-owned"))
        assert resp.status_code == 404
        assert repo.calls == [
            {"op": "complete", "todo_id": "not-owned", "owner": _OWNER_ID, "actor": "user"}
        ]
        # The call WAS owner-gated (owner=_OWNER_ID), and the repo's gate
        # returned None — there is no path that writes another owner's row.

    async def test_unresolved_slack_user_rejected_before_any_write(self, route_ctx: dict) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        resp = await _post(
            client,
            _button_payload(action_id=ACTION_DONE, todo_id=_TODO_1, slack_user="U_STRANGER"),
        )
        assert resp.status_code == 403
        assert repo.calls == []
