"""Repository for uploaded files stored in MinIO/S3."""

from __future__ import annotations

import json
from typing import Any, Literal

from neura.db.repositories.base import BaseRepository

FileScope = Literal["user", "project"]
FileVisibility = Literal["public", "private"]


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


class FileRepository(BaseRepository):
    """CRUD operations for user and project uploaded file blobs."""

    TABLE = "files"

    async def create(
        self,
        *,
        scope: FileScope,
        owner_user_id: str,
        project_id: str | None,
        name: str,
        storage_key: str,
        content_type: str,
        size_bytes: int,
        checksum_sha256: str | None,
        visibility: FileVisibility,
        public_url: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> dict:
        file_id = await self._execute_insert(
            f"INSERT INTO {self.TABLE} "
            "(owner_user_id, project_id, scope, name, storage_key, content_type, "
            "size_bytes, checksum_sha256, visibility, public_url, metadata) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                owner_user_id,
                project_id,
                scope,
                name,
                storage_key,
                content_type,
                size_bytes,
                checksum_sha256,
                visibility,
                public_url,
                _json_or_none(metadata),
            ),
        )
        row = await self.get(file_id)
        return row or {"id": file_id}

    async def get(self, file_id: int) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (file_id,),
        )
        return _decode(rows[0]) if rows else None

    async def get_by_storage_key(self, storage_key: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE storage_key = %s",
            (storage_key,),
        )
        return _decode(rows[0]) if rows else None

    async def list_for_user(
        self,
        owner_user_id: str,
        project_id: str | None = None,
    ) -> list[dict]:
        if project_id is None:
            rows = await self._execute(
                f"SELECT * FROM {self.TABLE} "
                "WHERE scope = 'user' AND owner_user_id = %s "
                "ORDER BY updated_at DESC, id DESC",
                (owner_user_id,),
            )
        else:
            rows = await self._execute(
                f"SELECT * FROM {self.TABLE} "
                "WHERE scope = 'project' AND owner_user_id = %s AND project_id = %s "
                "ORDER BY updated_at DESC, id DESC",
                (owner_user_id, project_id),
            )
        return [_decode(row) for row in rows]

    async def list_for_project(self, project_id: str) -> list[dict]:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE scope = 'project' AND project_id = %s "
            "ORDER BY updated_at DESC, id DESC",
            (project_id,),
        )
        return [_decode(row) for row in rows]

    async def delete(self, file_id: int) -> None:
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE id = %s",
            (file_id,),
        )
