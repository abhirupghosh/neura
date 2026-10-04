"""Tests for the Slack @mention → to-do capture flow (project 016).

Covers (spec §Capture flow (@mention) + §Tests / verification — Unit, extraction):

* fixture thread → structured items (Vercel AI Gateway stubbed via respx);
* owner resolution via ``user_identity_links`` (``provider='slack'``);
* unresolved owners are dropped, never guessed;
* idempotency — re-running capture on the same thread is a no-op for already
  captured ``source_ref``s;
* the ``SlackMentionFlow`` capture branch is gated (off by default + trigger
  keyword) and isolated (a capture failure never breaks the answer path).
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from neura.agents.todo_extraction import ExtractedTodo, extract_todos
from neura.config import get_settings
from neura.flows.base import NormalizedEvent
from neura.flows.slack_mention import SlackMentionFlow
from neura.slack.todo_capture import (
    TodoCaptureService,
    _render_thread,
    _resolve_slack_user_id,
    _slack_deep_link,
)

GATEWAY_CHAT_URL = "https://ai-gateway.vercel.sh/v1/chat/completions"


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "vck-test")
    monkeypatch.delenv("TODO_CAPTURE_MODEL", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _completion_response(items: list[dict[str, Any]]) -> httpx.Response:
    """A non-streaming gateway chat completion whose content is the JSON wrap."""
    content = json.dumps({"items": items})
    return httpx.Response(
        200,
        json={
            "id": "cmpl-1",
            "model": "openai/gpt-6-luna",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
        },
    )


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeSlackClient:
    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self._messages = messages
        self.calls: list[tuple[str, str]] = []

    async def get_thread_replies(
        self, channel: str, thread_ts: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        self.calls.append((channel, thread_ts))
        return self._messages


class RecordingLogger:
    def __init__(self) -> None:
        self.info_calls: list[tuple[str, dict[str, Any]]] = []

    def info(self, event_name: str, **fields: Any) -> None:
        self.info_calls.append((event_name, fields))


class FakeIdentityRepo:
    """Stand-in for UserIdentityLinkRepository.lookup_by_external."""

    def __init__(self, links: dict[str, dict[str, Any]]) -> None:
        # keyed by slack external_id
        self._links = links

    async def lookup_by_external(self, provider: str, external_id: str) -> dict[str, Any] | None:
        assert provider == "slack"
        return self._links.get(external_id)


class FakeTodoRepo:
    """In-memory TodoRepository stand-in honoring owner scoping + sources."""

    def __init__(self) -> None:
        # owner_user_id -> list[todo dict]; todo dict carries _sources list
        self._by_owner: dict[str, list[dict[str, Any]]] = {}
        self._seq = 0

    async def create_todo(
        self,
        *,
        owner_user_id: str,
        title: str,
        event_kind: str = "captured",
        actor: str = "user",
        actor_user_id: str | None = None,
        confidence: Any = None,
        due_is_inferred: bool = False,
        event_payload: dict[str, Any] | None = None,
        source: dict[str, Any] | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        self._seq += 1
        todo = {
            "id": f"todo-{self._seq}",
            "owner_user_id": owner_user_id,
            "title": title,
            "status": "suggested",
            "confidence": confidence,
            "due_is_inferred": due_is_inferred,
            "_event_kind": event_kind,
            "_actor": actor,
            "_event_payload": event_payload or {},
            "_sources": [dict(source)] if source else [],
        }
        self._by_owner.setdefault(owner_user_id, []).append(todo)
        return todo

    async def list_todos(
        self, *, owner_user_id: str, status: str | None = None, include_terminal: bool = False
    ) -> list[dict[str, Any]]:
        return list(self._by_owner.get(owner_user_id, []))

    async def list_sources(self, todo_id: str, *, owner_user_id: str) -> list[dict[str, Any]]:
        for todo in self._by_owner.get(owner_user_id, []):
            if todo["id"] == todo_id:
                return list(todo["_sources"])
        return []


# fixture thread: Abhirup asks Dana to ship the migration by Friday.
THREAD = [
    {"user": "UABHIRUP", "text": "@Neura capture this", "ts": "100.1", "bot_id": None},
    {"user": "UABHIRUP", "text": "Dana can you ship the migration by Friday?", "ts": "100.2"},
    {"user": "UDANA", "text": "yes, on it", "ts": "100.3", "bot_id": None},
    {"user": None, "text": "Neura bot reply", "ts": "100.4", "bot_id": "B1"},
]


# ---------------------------------------------------------------------------
# Extraction (respx-stubbed Vercel AI Gateway)
# ---------------------------------------------------------------------------


@respx.mock
async def test_extract_todos_parses_structured_items() -> None:
    route = respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_completion_response(
            [
                {
                    "title": "Ship the migration",
                    "owner_hint": "<@UDANA>",
                    "due_hint": "by Friday",
                    "confidence": 0.82,
                    "source_excerpt": "Dana can you ship the migration by Friday?",
                }
            ]
        )
    )

    items = await extract_todos("UABHIRUP: Dana can you ship the migration by Friday?")

    assert route.called
    body = json.loads(route.calls.last.request.content)
    assert body["model"] == "openai/gpt-6-luna"
    assert body["reasoning_effort"] == "low"
    assert body["response_format"] == {"type": "json_object"}
    assert route.calls.last.request.headers["authorization"] == "Bearer vck-test"
    assert len(items) == 1
    assert items[0].title == "Ship the migration"
    assert items[0].owner_hint == "<@UDANA>"
    assert items[0].due_hint == "by Friday"
    assert items[0].confidence == pytest.approx(0.82)


@respx.mock
async def test_extract_todos_empty_on_no_items() -> None:
    respx.post(GATEWAY_CHAT_URL).mock(return_value=_completion_response([]))
    assert await extract_todos("just chatter") == []


@respx.mock
async def test_extract_todos_drops_titleless_and_clamps_confidence() -> None:
    respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_completion_response(
            [
                {"title": "", "confidence": 0.9},  # dropped: no title
                {"title": "Real task", "confidence": 5.0},  # clamped to 1.0
            ]
        )
    )
    items = await extract_todos("text")
    assert [i.title for i in items] == ["Real task"]
    assert items[0].confidence == 1.0


@respx.mock
async def test_extract_todos_retired_model_falls_back_to_luna() -> None:
    route = respx.post(GATEWAY_CHAT_URL).mock(return_value=_completion_response([]))
    await extract_todos("text", model="openai/gpt-oss-120b:nitro")
    assert json.loads(route.calls.last.request.content)["model"] == "openai/gpt-6-luna"


@respx.mock
async def test_extract_todos_api_error_is_empty() -> None:
    respx.post(GATEWAY_CHAT_URL).mock(return_value=httpx.Response(500, json={"error": "boom"}))
    assert await extract_todos("text") == []


async def test_extract_todos_blank_thread_short_circuits() -> None:
    # No respx route registered — must not hit the network.
    assert await extract_todos("   ") == []


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def test_slack_deep_link_strips_dot() -> None:
    assert _slack_deep_link("C123", "1700000000.000100") == (
        "https://slack.com/archives/C123/p1700000000000100"
    )


def test_render_thread_drops_bot_and_blank() -> None:
    rendered = _render_thread(THREAD)
    assert "Neura bot reply" not in rendered
    assert "<@UABHIRUP>: Dana can you ship the migration by Friday?" in rendered


def test_resolve_slack_user_id_from_mention() -> None:
    item = ExtractedTodo(title="t", owner_hint="<@UDANA|dana>")
    assert _resolve_slack_user_id(item, "UFALLBACK") == "UDANA"


def test_resolve_slack_user_id_freetext_name_drops() -> None:
    item = ExtractedTodo(title="t", owner_hint="Dana")
    assert _resolve_slack_user_id(item, "UFALLBACK") is None


def test_resolve_slack_user_id_falls_back_to_author() -> None:
    item = ExtractedTodo(title="t", owner_hint=None)
    assert _resolve_slack_user_id(item, "UABHIRUP") == "UABHIRUP"


# ---------------------------------------------------------------------------
# Capture service: owner resolution, unresolved-drop, persistence
# ---------------------------------------------------------------------------


def _item(owner_hint: str | None, title: str = "Ship the migration") -> ExtractedTodo:
    return ExtractedTodo(
        title=title,
        owner_hint=owner_hint,
        due_hint="by Friday",
        confidence=0.8,
        source_excerpt=f"excerpt for {title}",
    )


async def test_capture_resolves_owner_and_persists() -> None:
    slack = FakeSlackClient(THREAD)
    identity = FakeIdentityRepo(
        {"UDANA": {"user_id": "neura-dana", "verified_at": "2026-05-01T00:00:00Z"}}
    )
    todos = FakeTodoRepo()

    async def fake_extract(_text: str) -> list[ExtractedTodo]:
        return [_item("<@UDANA>")]

    svc = TodoCaptureService(
        slack_client=slack, todo_repo=todos, identity_repo=identity, extractor=fake_extract
    )
    outcome = await svc.capture_from_thread(
        channel="C123", thread_ts="100.1", fallback_slack_user="UABHIRUP"
    )

    assert outcome.captured == 1
    assert outcome.dropped_unresolved == 0
    persisted = todos._by_owner["neura-dana"]
    assert len(persisted) == 1
    todo = persisted[0]
    assert todo["_event_kind"] == "inferred"
    assert todo["_actor"] == "neura"
    src = todo["_sources"][0]
    assert src["source_type"] == "slack"
    assert src["source_ref"].startswith("https://slack.com/archives/C123/p1001#")
    assert src["raw_excerpt"] == "excerpt for Ship the migration"


async def test_capture_drops_unresolved_owner() -> None:
    slack = FakeSlackClient(THREAD)
    identity = FakeIdentityRepo({})  # no slack link for anyone
    todos = FakeTodoRepo()

    async def fake_extract(_text: str) -> list[ExtractedTodo]:
        return [_item("<@UDANA>")]

    svc = TodoCaptureService(
        slack_client=slack, todo_repo=todos, identity_repo=identity, extractor=fake_extract
    )
    outcome = await svc.capture_from_thread(
        channel="C123", thread_ts="100.1", fallback_slack_user="UABHIRUP"
    )

    assert outcome.captured == 0
    assert outcome.dropped_unresolved == 1
    assert todos._by_owner == {}


async def test_capture_drop_logs_do_not_include_extracted_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = RecordingLogger()
    monkeypatch.setattr("neura.slack.todo_capture.logger", logger)
    secret_title = "private acquisition plan"
    slack = FakeSlackClient(THREAD)
    identity = FakeIdentityRepo({})
    todos = FakeTodoRepo()

    async def fake_extract(_text: str) -> list[ExtractedTodo]:
        return [_item("Dana", secret_title)]

    svc = TodoCaptureService(
        slack_client=slack, todo_repo=todos, identity_repo=identity, extractor=fake_extract
    )
    await svc.capture_from_thread(channel="C123", thread_ts="100.1")

    _, fields = next(
        call for call in logger.info_calls if call[0] == "todo_capture.dropped_no_owner"
    )
    assert "title" not in fields
    assert fields["title_length"] == len(secret_title)
    assert isinstance(fields["title_sha256"], str)
    assert len(fields["title_sha256"]) == 64
    assert secret_title not in repr(logger.info_calls)


async def test_capture_unresolved_owner_logs_do_not_include_extracted_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = RecordingLogger()
    monkeypatch.setattr("neura.slack.todo_capture.logger", logger)
    secret_title = "private acquisition plan"
    slack = FakeSlackClient(THREAD)
    identity = FakeIdentityRepo({})
    todos = FakeTodoRepo()

    async def fake_extract(_text: str) -> list[ExtractedTodo]:
        return [_item("<@UDANA>", secret_title)]

    svc = TodoCaptureService(
        slack_client=slack, todo_repo=todos, identity_repo=identity, extractor=fake_extract
    )
    await svc.capture_from_thread(channel="C123", thread_ts="100.1")

    _, fields = next(
        call for call in logger.info_calls if call[0] == "todo_capture.dropped_unresolved_owner"
    )
    assert "title" not in fields
    assert fields["title_length"] == len(secret_title)
    assert isinstance(fields["title_sha256"], str)
    assert len(fields["title_sha256"]) == 64
    assert secret_title not in repr(logger.info_calls)


async def test_capture_drops_unverified_link() -> None:
    slack = FakeSlackClient(THREAD)
    identity = FakeIdentityRepo({"UDANA": {"user_id": "neura-dana", "verified_at": None}})
    todos = FakeTodoRepo()

    async def fake_extract(_text: str) -> list[ExtractedTodo]:
        return [_item("<@UDANA>")]

    svc = TodoCaptureService(
        slack_client=slack, todo_repo=todos, identity_repo=identity, extractor=fake_extract
    )
    outcome = await svc.capture_from_thread(channel="C123", thread_ts="100.1")
    assert outcome.captured == 0
    assert outcome.dropped_unresolved == 1


async def test_capture_is_idempotent_on_rerun() -> None:
    slack = FakeSlackClient(THREAD)
    identity = FakeIdentityRepo(
        {"UDANA": {"user_id": "neura-dana", "verified_at": "2026-05-01T00:00:00Z"}}
    )
    todos = FakeTodoRepo()

    async def fake_extract(_text: str) -> list[ExtractedTodo]:
        return [_item("<@UDANA>")]

    svc = TodoCaptureService(
        slack_client=slack, todo_repo=todos, identity_repo=identity, extractor=fake_extract
    )
    first = await svc.capture_from_thread(channel="C123", thread_ts="100.1")
    second = await svc.capture_from_thread(channel="C123", thread_ts="100.1")

    assert first.captured == 1
    assert second.captured == 0
    assert second.skipped_existing == 1
    # Only one row total — the re-run was a no-op for the captured item.
    assert len(todos._by_owner["neura-dana"]) == 1


async def test_capture_duplicate_logs_do_not_include_source_ref_slug(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = RecordingLogger()
    monkeypatch.setattr("neura.slack.todo_capture.logger", logger)
    secret_title = "private acquisition plan"
    slack = FakeSlackClient(THREAD)
    identity = FakeIdentityRepo(
        {"UDANA": {"user_id": "neura-dana", "verified_at": "2026-05-01T00:00:00Z"}}
    )
    todos = FakeTodoRepo()

    async def fake_extract(_text: str) -> list[ExtractedTodo]:
        return [_item("<@UDANA>", secret_title)]

    svc = TodoCaptureService(
        slack_client=slack, todo_repo=todos, identity_repo=identity, extractor=fake_extract
    )
    await svc.capture_from_thread(channel="C123", thread_ts="100.1")
    await svc.capture_from_thread(channel="C123", thread_ts="100.1")

    _, fields = next(
        call for call in logger.info_calls if call[0] == "todo_capture.skipped_duplicate"
    )
    assert "source_ref" not in fields
    assert isinstance(fields["source_ref_sha256"], str)
    assert len(fields["source_ref_sha256"]) == 64
    assert fields["source_ref_length"] > len(secret_title)
    assert secret_title not in repr(logger.info_calls)


async def test_capture_distinct_items_are_separate_rows() -> None:
    slack = FakeSlackClient(THREAD)
    identity = FakeIdentityRepo(
        {"UDANA": {"user_id": "neura-dana", "verified_at": "2026-05-01T00:00:00Z"}}
    )
    todos = FakeTodoRepo()

    async def fake_extract(_text: str) -> list[ExtractedTodo]:
        return [_item("<@UDANA>", "Ship migration"), _item("<@UDANA>", "Write the ADR")]

    svc = TodoCaptureService(
        slack_client=slack, todo_repo=todos, identity_repo=identity, extractor=fake_extract
    )
    outcome = await svc.capture_from_thread(channel="C123", thread_ts="100.1")
    assert outcome.captured == 2
    refs = {t["_sources"][0]["source_ref"] for t in todos._by_owner["neura-dana"]}
    assert len(refs) == 2  # distinct excerpts → distinct source_refs


async def test_capture_dedups_duplicate_items_within_one_run() -> None:
    # Two extracted items with identical excerpts → identical source_ref →
    # only the first lands (within-run idempotency), even before a re-run.
    slack = FakeSlackClient(THREAD)
    identity = FakeIdentityRepo(
        {"UDANA": {"user_id": "neura-dana", "verified_at": "2026-05-01T00:00:00Z"}}
    )
    todos = FakeTodoRepo()

    async def fake_extract(_text: str) -> list[ExtractedTodo]:
        dup = _item("<@UDANA>", "Ship migration")
        return [dup, _item("<@UDANA>", "Ship migration")]

    svc = TodoCaptureService(
        slack_client=slack, todo_repo=todos, identity_repo=identity, extractor=fake_extract
    )
    outcome = await svc.capture_from_thread(channel="C123", thread_ts="100.1")
    assert outcome.captured == 1
    assert outcome.skipped_existing == 1
    assert len(todos._by_owner["neura-dana"]) == 1


async def test_capture_empty_thread_is_noop() -> None:
    slack = FakeSlackClient([])
    identity = FakeIdentityRepo({})
    todos = FakeTodoRepo()
    svc = TodoCaptureService(slack_client=slack, todo_repo=todos, identity_repo=identity)
    outcome = await svc.capture_from_thread(channel="C123", thread_ts="100.1")
    assert outcome.extracted == 0
    assert outcome.captured == 0


# ---------------------------------------------------------------------------
# Capture service wired to the real extractor through respx
# ---------------------------------------------------------------------------


@respx.mock
async def test_capture_end_to_end_with_respx_extractor() -> None:
    respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_completion_response(
            [
                {
                    "title": "Ship the migration",
                    "owner_hint": "<@UDANA>",
                    "due_hint": "by Friday",
                    "confidence": 0.8,
                    "source_excerpt": "Dana can you ship the migration by Friday?",
                }
            ]
        )
    )
    slack = FakeSlackClient(THREAD)
    identity = FakeIdentityRepo(
        {"UDANA": {"user_id": "neura-dana", "verified_at": "2026-05-01T00:00:00Z"}}
    )
    todos = FakeTodoRepo()
    svc = TodoCaptureService(slack_client=slack, todo_repo=todos, identity_repo=identity)

    outcome = await svc.capture_from_thread(channel="C123", thread_ts="100.1")

    assert outcome.captured == 1
    assert todos._by_owner["neura-dana"][0]["title"] == "Ship the migration"


# ---------------------------------------------------------------------------
# SlackMentionFlow capture branch: gating + isolation
# ---------------------------------------------------------------------------


def _mention_event(text: str) -> NormalizedEvent:
    return NormalizedEvent(
        source="slack",
        event_type="app_mention",
        action="mention",
        payload={
            "channel": "C123",
            "user": "UABHIRUP",
            "text": text,
            "ts": "100.1",
            "thread_ts": "100.1",
        },
    )


def _flow_context() -> dict[str, Any]:
    return {
        "slack_client": FakeSlackClient(THREAD),
        "conversation_repo": AsyncMock(),
        "user_repo": AsyncMock(),
        "todo_repo": FakeTodoRepo(),
        "user_identity_link_repo": FakeIdentityRepo(
            {"UDANA": {"user_id": "neura-dana", "verified_at": "x"}}
        ),
    }


async def test_flow_capture_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TODO_CAPTURE_ENABLED", "false")
    get_settings.cache_clear()
    flow = SlackMentionFlow()

    called = {"capture": False}

    class _NoCapture:
        def __init__(self, **_: Any) -> None:
            called["capture"] = True

        async def capture_from_thread(self, **_: Any) -> Any:  # pragma: no cover
            raise AssertionError("capture must not run when disabled")

    monkeypatch.setattr("neura.slack.todo_capture.TodoCaptureService", _NoCapture)
    # Chat harness is also short-circuited via missing conversation_repo below.
    ctx = _flow_context()
    ctx.pop("conversation_repo")
    await flow.execute(_mention_event("@Neura capture this"), ctx)
    assert called["capture"] is False


async def test_flow_capture_requires_trigger_keyword(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TODO_CAPTURE_ENABLED", "true")
    monkeypatch.setenv("TODO_CAPTURE_TRIGGER", "capture")
    get_settings.cache_clear()
    flow = SlackMentionFlow()

    ran = {"capture": False}

    class _Recorder:
        def __init__(self, **_: Any) -> None:
            pass

        async def capture_from_thread(self, **_: Any) -> Any:
            ran["capture"] = True
            from neura.slack.todo_capture import CaptureOutcome

            return CaptureOutcome()

    monkeypatch.setattr("neura.slack.todo_capture.TodoCaptureService", _Recorder)
    ctx = _flow_context()
    ctx.pop("conversation_repo")  # short-circuit the answer path
    # No trigger word -> no capture.
    await flow.execute(_mention_event("@Neura what's up?"), ctx)
    assert ran["capture"] is False
    # Trigger word present -> capture runs.
    await flow.execute(_mention_event("@Neura please capture this thread"), ctx)
    assert ran["capture"] is True


async def test_flow_capture_failure_does_not_break_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TODO_CAPTURE_ENABLED", "true")
    get_settings.cache_clear()
    flow = SlackMentionFlow()

    class _Boom:
        def __init__(self, **_: Any) -> None:
            pass

        async def capture_from_thread(self, **_: Any) -> Any:
            raise RuntimeError("extractor exploded")

    monkeypatch.setattr("neura.slack.todo_capture.TodoCaptureService", _Boom)

    # Answer path is short-circuited by removing conversation_repo; the call must
    # still return a FlowResult (capture exception swallowed) rather than raise.
    ctx = _flow_context()
    ctx.pop("conversation_repo")
    result = await flow.execute(_mention_event("capture this"), ctx)
    assert result.success is False  # answer path degraded, but no exception
