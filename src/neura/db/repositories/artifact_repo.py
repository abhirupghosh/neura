"""Repository for scoped chat artifacts."""

from __future__ import annotations

import json
from typing import Any, Literal

from neura.db.repositories.base import BaseRepository

ArtifactScope = Literal["user", "project"]
ArtifactKind = Literal["file", "prompt"]


def _json_or_none(value: dict[str, Any] | None) -> str | None:
    return json.dumps(value) if value is not None else None


def _decode(row: dict) -> dict:
    metadata = row.get("metadata")
    if isinstance(metadata, str):
        try:
            row["metadata"] = json.loads(metadata)
        except (json.JSONDecodeError, TypeError):
            row["metadata"] = None
    return row


class ArtifactRepository(BaseRepository):
    """CRUD operations for user and project artifact libraries."""

    TABLE = "artifacts"

    async def create(
        self,
        *,
        scope: ArtifactScope,
        owner_user_id: str,
        kind: ArtifactKind,
        name: str,
        content: str,
        metadata: dict[str, Any] | None = None,
        project_id: str | None = None,
    ) -> dict:
        artifact_id = await self._execute_insert(
            f"INSERT INTO {self.TABLE} "
            "(scope, owner_user_id, project_id, kind, name, content, metadata) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                scope,
                owner_user_id,
                project_id,
                kind,
                name,
                content,
                _json_or_none(metadata),
            ),
        )
        row = await self.get(artifact_id)
        return row or {"id": artifact_id}

    async def get(self, artifact_id: int) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (artifact_id,),
        )
        return _decode(rows[0]) if rows else None

    async def list_for_user(self, owner_user_id: str, kind: str | None = None) -> list[dict]:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE scope = 'user' AND owner_user_id = %s AND (%s IS NULL OR kind = %s) "
            "ORDER BY updated_at DESC, id DESC",
            (owner_user_id, kind, kind),
        )
        return [_decode(row) for row in rows]

    async def list_for_project(self, project_id: str, kind: str | None = None) -> list[dict]:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE scope = 'project' AND project_id = %s AND (%s IS NULL OR kind = %s) "
            "ORDER BY updated_at DESC, id DESC",
            (project_id, kind, kind),
        )
        return [_decode(row) for row in rows]

    async def update(
        self,
        artifact_id: int,
        *,
        name: str | None = None,
        content: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict | None:
        updates: list[str] = []
        values: list[Any] = []
        for column, value in (
            ("name", name),
            ("content", content),
            ("metadata", _json_or_none(metadata) if metadata is not None else None),
        ):
            if value is not None:
                updates.append(f"{column} = %s")
                values.append(value)
        if updates:
            updates.append("updated_at = CURRENT_TIMESTAMP")
            values.append(artifact_id)
            await self._execute(
                f"UPDATE {self.TABLE} SET {', '.join(updates)} WHERE id = %s",
                tuple(values),
            )
        return await self.get(artifact_id)

    async def copy_with_scope(
        self,
        artifact_id: int,
        *,
        scope: ArtifactScope,
        owner_user_id: str,
        project_id: str | None,
    ) -> dict | None:
        source = await self.get(artifact_id)
        if not source:
            return None
        return await self.create(
            scope=scope,
            owner_user_id=owner_user_id,
            project_id=project_id,
            kind=source["kind"],
            name=source["name"],
            content=source["content"],
            metadata=source.get("metadata"),
        )

    async def referenced_conversation_ids(self, artifact_id: int) -> list[int]:
        if self._dialect == "postgres":
            rows = await self._execute(
                "SELECT DISTINCT conversation_id FROM conversation_messages "
                "WHERE attachments IS NOT NULL "
                "AND EXISTS ("
                "SELECT 1 FROM jsonb_array_elements(attachments) AS attachment "
                "WHERE attachment->>'artifact_id' = %s"
                ")",
                (str(artifact_id),),
            )
            return [int(row["conversation_id"]) for row in rows]

        rows = await self._execute(
            "SELECT DISTINCT conversation_id FROM conversation_messages "
            "WHERE attachments IS NOT NULL "
            "AND JSON_CONTAINS(JSON_EXTRACT(attachments, '$[*].artifact_id'), CAST(%s AS JSON))",
            (artifact_id,),
        )
        return [int(row["conversation_id"]) for row in rows]

    async def delete(self, artifact_id: int) -> None:
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE id = %s",
            (artifact_id,),
        )
