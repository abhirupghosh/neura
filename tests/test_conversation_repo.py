"""Tests for the persisted conversation repository."""

from __future__ import annotations

import json
from typing import Any

import pytest

from neura.db.repositories.conversation_repo import ConversationRepository


class RecordingConversationRepository(ConversationRepository):
    def __init__(self) -> None:
        self.queries: list[tuple[str, tuple[Any, ...]]] = []
        self.rows_by_id: dict[int, dict[str, Any]] = {
            1: {
                "id": 1,
                "user_id": "u1",
                "project_id": None,
                "legacy_session_id": None,
                "title": "New chat",
            }
        }

    async def _execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.queries.append((query, args))
        normalized = " ".join(query.split())
        if normalized.startswith("SELECT") and "WHERE id = %s" in normalized and args:
            return [self.rows_by_id[int(args[0])]]
        if "WHERE conversation_id = %s" in normalized:
            return [
                {
                    "id": 7,
                    "conversation_id": args[0],
                    "role": "assistant",
                    "content": "hello",
                    "tool_calls": json.dumps([{"type": "tool.start"}]),
                    "content_blocks": json.dumps([{"type": "text", "text": "hello"}]),
                    "attachments": None,
                }
            ]
        return []

    async def _execute_insert(self, query: str, args: tuple = ()) -> int:
        self.queries.append((query, args))
        return 1


@pytest.mark.asyncio
async def test_create_personal_conversation() -> None:
    repo = RecordingConversationRepository()

    row = await repo.create(user_id="u1", project_id=None, title="New chat")

    assert row["id"] == 1
    assert repo.queries[0][1] == ("u1", None, None, "New chat")


@pytest.mark.asyncio
async def test_list_for_user_includes_project_member_chats() -> None:
    repo = RecordingConversationRepository()

    await repo.list_for_user("u1")

    query = repo.queries[0][0]
    assert "project_members" in query
    assert ") accessible_conversations " in query
    assert ") accessible " not in query
    assert "%s::timestamptz IS NULL OR updated_at < %s::timestamptz" in query
    assert repo.queries[0][1] == ("u1", "u1", None, None, 50)


@pytest.mark.asyncio
async def test_list_personal_for_user_casts_nullable_cursor_for_postgres() -> None:
    repo = RecordingConversationRepository()

    await repo.list_personal_for_user("u1")

    query, args = repo.queries[0]
    assert "%s::timestamptz IS NULL OR updated_at < %s::timestamptz" in query
    assert args == ("u1", None, None, 50)


@pytest.mark.asyncio
async def test_list_for_project_casts_nullable_cursor_for_postgres() -> None:
    repo = RecordingConversationRepository()

    await repo.list_for_project("p1")

    query, args = repo.queries[0]
    assert "%s::timestamptz IS NULL OR updated_at < %s::timestamptz" in query
    assert args == ("p1", None, None, 50)


@pytest.mark.asyncio
async def test_list_messages_decodes_json_columns() -> None:
    repo = RecordingConversationRepository()

    rows = await repo.list_messages(1)

    assert rows[0]["tool_calls"] == [{"type": "tool.start"}]
    assert rows[0]["attachments"] is None


@pytest.mark.asyncio
async def test_list_messages_casts_nullable_before_id_for_postgres() -> None:
    repo = RecordingConversationRepository()

    await repo.list_messages(1)

    query, args = repo.queries[0]
    assert "%s::bigint IS NULL OR id < %s::bigint" in query
    assert args == (1, None, None, 100)


@pytest.mark.asyncio
async def test_list_messages_decodes_content_blocks() -> None:
    repo = RecordingConversationRepository()

    rows = await repo.list_messages(1)

    assert rows[0]["content_blocks"] == [{"type": "text", "text": "hello"}]


@pytest.mark.asyncio
async def test_append_message_persists_content_blocks_column() -> None:
    repo = RecordingConversationRepository()
    blocks = [
        {"type": "text", "text": "hi"},
        {
            "type": "tool_call",
            "call_id": "c1",
            "tool_name": "search",
            "arguments": {"q": "x"},
            "result": {"ok": True},
            "error": None,
        },
    ]

    await repo.append_message(
        conversation_id=1,
        role="assistant",
        content="hi",
        content_blocks=blocks,
    )

    insert_query, insert_args = repo.queries[0]
    normalized = " ".join(insert_query.split())
    assert "content_blocks" in normalized
    # tool_calls (None) then content_blocks (json) then attachments (None) — by position.
    assert json.loads(insert_args[10]) == blocks


@pytest.mark.asyncio
async def test_update_message_persists_content_blocks() -> None:
    repo = RecordingConversationRepository()
    blocks = [{"type": "text", "text": "answer"}]

    await repo.update_message(7, content="answer", content_blocks=blocks)

    update_query, update_args = repo.queries[0]
    assert "content_blocks = %s" in update_query
    # content_blocks is JSON-encoded in the value list.
    assert json.dumps(blocks) in update_args


@pytest.mark.asyncio
async def test_update_message_omits_content_blocks_when_not_provided() -> None:
    repo = RecordingConversationRepository()

    await repo.update_message(7, content="answer")

    update_query, _ = repo.queries[0]
    assert "content_blocks" not in update_query
