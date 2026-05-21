"""Repository for persisted chat conversations."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from neura.db.repositories.base import BaseRepository

MessageRole = Literal["user", "assistant", "tool"]
MessageStatus = Literal["streaming", "complete", "interrupted", "errored"]


def _json_or_none(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value)


def _decode_json(value: Any) -> Any:
    if value is None or not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _decode_row(row: dict[str, Any]) -> dict[str, Any]:
    for key in ("tool_calls", "attachments"):
        if key in row:
            row[key] = _decode_json(row[key])
    return row


class ConversationRepository(BaseRepository):
    """CRUD operations for conversations and conversation_messages."""

    TABLE = "conversations"
    MESSAGE_TABLE = "conversation_messages"

    async def create(
        self,
        user_id: str,
        project_id: str | None,
        title: str,
        legacy_session_id: str | None = None,
    ) -> dict:
        conversation_id = await self._execute_insert(
            f"INSERT INTO {self.TABLE} "
            "(user_id, project_id, legacy_session_id, title) VALUES (%s, %s, %s, %s)",
            (user_id, project_id, legacy_session_id, title),
        )
        created = await self.get(conversation_id)
        return created or {
            "id": conversation_id,
            "user_id": user_id,
            "project_id": project_id,
            "legacy_session_id": legacy_session_id,
            "title": title,
        }

    async def get(self, conversation_id: int) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (conversation_id,),
        )
        return rows[0] if rows else None

    async def get_by_legacy_session_id(self, session_id: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE legacy_session_id = %s",
            (session_id,),
        )
        return rows[0] if rows else None

    async def list_for_user(
        self,
        user_id: str,
        cursor: datetime | None = None,
        limit: int = 50,
    ) -> list[dict]:
        return await self._execute(
            "SELECT id, user_id, project_id, title, created_at, updated_at FROM ("
            f"SELECT c.id, c.user_id, c.project_id, c.title, c.created_at, c.updated_at "
            f"FROM {self.TABLE} c "
            "WHERE c.user_id = %s AND c.project_id IS NULL "
            "UNION ALL "
            f"SELECT c.id, c.user_id, c.project_id, c.title, c.created_at, c.updated_at "
            f"FROM {self.TABLE} c "
            "JOIN project_members pm ON pm.project_id = c.project_id AND pm.user_id = %s"
            ") accessible_conversations "
            "WHERE %s IS NULL OR updated_at < %s "
            "ORDER BY updated_at DESC "
            "LIMIT %s",
            (user_id, user_id, cursor, cursor, limit),
        )

    async def list_personal_for_user(
        self,
        user_id: str,
        cursor: datetime | None = None,
        limit: int = 50,
    ) -> list[dict]:
        return await self._execute(
            f"SELECT id, user_id, project_id, title, created_at, updated_at FROM {self.TABLE} "
            "WHERE user_id = %s AND project_id IS NULL AND (%s IS NULL OR updated_at < %s) "
            "ORDER BY updated_at DESC "
            "LIMIT %s",
            (user_id, cursor, cursor, limit),
        )

    async def list_legacy_for_user(self, user_id: str) -> list[dict]:
        return await self._execute(
            f"SELECT c.*, COUNT(cm.id) AS message_count "
            f"FROM {self.TABLE} c "
            f"LEFT JOIN {self.MESSAGE_TABLE} cm ON cm.conversation_id = c.id "
            "WHERE c.user_id = %s AND c.legacy_session_id IS NOT NULL "
            "GROUP BY c.id "
            "ORDER BY c.updated_at DESC",
            (user_id,),
        )

    async def list_for_project(
        self,
        project_id: str,
        cursor: datetime | None = None,
        limit: int = 50,
    ) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE project_id = %s AND (%s IS NULL OR updated_at < %s) "
            "ORDER BY updated_at DESC LIMIT %s",
            (project_id, cursor, cursor, limit),
        )

    async def update_title(self, conversation_id: int, title: str) -> None:
        await self._execute(
            f"UPDATE {self.TABLE} SET title = %s WHERE id = %s",
            (title, conversation_id),
        )

    async def update_project_id(self, conversation_id: int, project_id: str | None) -> None:
        await self._execute(
            f"UPDATE {self.TABLE} SET project_id = %s WHERE id = %s",
            (project_id, conversation_id),
        )

    async def delete(self, conversation_id: int) -> None:
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE id = %s",
            (conversation_id,),
        )

    async def append_message(
        self,
        conversation_id: int,
        role: MessageRole,
        content: str,
        author_user_id: str | None = None,
        model: str | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        status: MessageStatus = "complete",
        finish_reason: str | None = None,
        error_type: str | None = None,
        error_message: str | None = None,
    ) -> dict:
        message_id = await self._execute_insert(
            f"INSERT INTO {self.MESSAGE_TABLE} "
            "(conversation_id, author_user_id, role, content, model, status, "
            "finish_reason, error_type, error_message, tool_calls, attachments) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                conversation_id,
                author_user_id,
                role,
                content,
                model,
                status,
                finish_reason,
                error_type,
                error_message,
                _json_or_none(tool_calls),
                _json_or_none(attachments),
            ),
        )
        rows = await self._execute(
            f"SELECT * FROM {self.MESSAGE_TABLE} WHERE id = %s",
            (message_id,),
        )
        return (
            _decode_row(rows[0])
            if rows
            else {
                "id": message_id,
                "conversation_id": conversation_id,
            }
        )

    async def update_message(
        self,
        message_id: int,
        *,
        content: str | None = None,
        status: MessageStatus | None = None,
        finish_reason: str | None = None,
        error_type: str | None = None,
        error_message: str | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
    ) -> None:
        updates: list[str] = []
        values: list[Any] = []
        for column, value in (
            ("content", content),
            ("status", status),
            ("finish_reason", finish_reason),
            ("error_type", error_type),
            ("error_message", error_message),
            ("tool_calls", _json_or_none(tool_calls) if tool_calls is not None else None),
        ):
            if value is not None:
                updates.append(f"{column} = %s")
                values.append(value)
        if not updates:
            return
        values.append(message_id)
        await self._execute(
            f"UPDATE {self.MESSAGE_TABLE} SET {', '.join(updates)} WHERE id = %s",
            tuple(values),
        )

    async def list_messages(
        self,
        conversation_id: int,
        limit: int = 100,
        before_id: int | None = None,
    ) -> list[dict]:
        rows = await self._execute(
            f"SELECT * FROM {self.MESSAGE_TABLE} "
            "WHERE conversation_id = %s AND (%s::bigint IS NULL OR id < %s::bigint) "
            "ORDER BY created_at ASC, id ASC "
            "LIMIT %s",
            (conversation_id, before_id, before_id, limit),
        )
        return [_decode_row(row) for row in rows]
