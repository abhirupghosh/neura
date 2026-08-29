"""Repository for hosted documents (project-scoped markdown / HTML hosting).

Mirrors :mod:`neura.db.repositories.file_repo` — raw-SQL subclass of
:class:`BaseRepository` with ``%s`` placeholders the dialect layer translates
to asyncpg ``$n``. Unlike ``files`` (auto-increment ``BIGINT`` PK) a document
carries a ``UUID`` PK and a high-entropy ``share_token``; both are minted in
Python so the row can be read back via :meth:`get` without a ``RETURNING``
round-trip.

The same repository is constructed against the main app pool by the backend
API + the ``/mcp/docs`` MCP server, AND against an independent read pool by
the public **share service** (``neura.share.app``) — so every method is a
plain query over ``documents`` with no hidden app-context coupling.
"""

from __future__ import annotations

import json
import secrets
import uuid
from typing import Any, Literal

from neura.db.repositories.base import BaseRepository

DocType = Literal["markdown", "html"]
Visibility = Literal["project", "public"]

# Columns selected back on every read. Explicit so a future additive column
# never silently widens the API surface.
_COLS = (
    "id, project_id, owner_user_id, repo_full_name, name, doc_type, "
    "visibility, share_token, storage_key, content_type, size_bytes, "
    "checksum_sha256, metadata, created_at, updated_at"
)


def _json_or_default(value: dict[str, Any] | None) -> str:
    return json.dumps(value) if value is not None else "{}"


def _decode(row: dict) -> dict:
    """Normalize a raw DB row for serialization.

    * ``id`` is a Postgres ``UUID`` — asyncpg hands it back as a ``uuid.UUID``
      object, but the API/MCP serializers expect a ``str``, so stringify it.
    * JSONB ``metadata`` may arrive as a JSON string (depending on codec) — coerce
      it to a dict.
    """
    doc_id = row.get("id")
    if doc_id is not None and not isinstance(doc_id, str):
        row["id"] = str(doc_id)
    metadata = row.get("metadata")
    if isinstance(metadata, str):
        try:
            row["metadata"] = json.loads(metadata)
        except (json.JSONDecodeError, TypeError):
            row["metadata"] = {}
    elif metadata is None:
        row["metadata"] = {}
    return row


def generate_share_token() -> str:
    """Mint a high-entropy URL-safe share token (~128 bits)."""
    return secrets.token_urlsafe(16)


class DocumentRepository(BaseRepository):
    """CRUD over the ``documents`` table."""

    TABLE = "documents"

    async def create(
        self,
        *,
        project_id: str,
        owner_user_id: str,
        name: str,
        doc_type: DocType,
        storage_key: str,
        content_type: str,
        size_bytes: int,
        checksum_sha256: str | None,
        repo_full_name: str | None = None,
        visibility: Visibility = "project",
        metadata: dict[str, Any] | None = None,
    ) -> dict:
        """Insert a document row, minting its ``id`` + ``share_token``.

        The id + token are generated here (not via the server default) so the
        row can be read back by primary key in the same call without relying on
        ``RETURNING`` — keeping this within the ``BaseRepository`` ``_execute``
        contract.
        """
        doc_id = str(uuid.uuid4())
        share_token = generate_share_token()
        await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(id, project_id, owner_user_id, repo_full_name, name, doc_type, "
            "visibility, share_token, storage_key, content_type, size_bytes, "
            "checksum_sha256, metadata) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)",
            (
                doc_id,
                project_id,
                owner_user_id,
                repo_full_name,
                name,
                doc_type,
                visibility,
                share_token,
                storage_key,
                content_type,
                size_bytes,
                checksum_sha256,
                _json_or_default(metadata),
            ),
        )
        row = await self.get(doc_id)
        return row or {"id": doc_id, "share_token": share_token}

    async def get(self, doc_id: str) -> dict | None:
        rows = await self._execute(
            f"SELECT {_COLS} FROM {self.TABLE} WHERE id = %s",
            (doc_id,),
        )
        return _decode(rows[0]) if rows else None

    async def get_by_share_token(self, share_token: str) -> dict | None:
        rows = await self._execute(
            f"SELECT {_COLS} FROM {self.TABLE} WHERE share_token = %s",
            (share_token,),
        )
        return _decode(rows[0]) if rows else None

    async def list_for_project(self, project_id: str) -> list[dict]:
        rows = await self._execute(
            f"SELECT {_COLS} FROM {self.TABLE} "
            "WHERE project_id = %s "
            "ORDER BY created_at DESC, id DESC",
            (project_id,),
        )
        return [_decode(row) for row in rows]

    async def list_for_owner(
        self,
        owner_user_id: str,
        *,
        query: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """Hosted HTML/markdown docs owned by one user, newest first."""
        clauses = ["owner_user_id = %s"]
        args: list[Any] = [owner_user_id]
        needle = (query or "").strip()
        if needle:
            escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("name ILIKE %s ESCAPE '\\'")
            args.append(f"%{escaped}%")
        args.append(max(1, min(limit, 200)))
        rows = await self._execute(
            f"SELECT {_COLS} FROM {self.TABLE} "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY created_at DESC, id DESC "
            "LIMIT %s",
            tuple(args),
        )
        return [_decode(row) for row in rows]

    async def update_meta(
        self,
        doc_id: str,
        *,
        name: str | None = None,
        visibility: Visibility | None = None,
        repo_full_name: str | None = None,
        repo_full_name_set: bool = False,
    ) -> dict | None:
        """Patch mutable metadata (name / visibility / repo link).

        Only the fields explicitly supplied are written. ``repo_full_name`` is
        nullable, so clearing it needs the explicit ``repo_full_name_set`` flag
        to distinguish "set to NULL" from "leave untouched".
        """
        sets: list[str] = []
        params: list[Any] = []
        if name is not None:
            sets.append("name = %s")
            params.append(name)
        if visibility is not None:
            sets.append("visibility = %s")
            params.append(visibility)
        if repo_full_name_set:
            sets.append("repo_full_name = %s")
            params.append(repo_full_name)
        if not sets:
            return await self.get(doc_id)
        params.append(doc_id)
        await self._execute(
            f"UPDATE {self.TABLE} SET {', '.join(sets)} WHERE id = %s",
            tuple(params),
        )
        return await self.get(doc_id)

    async def delete(self, doc_id: str) -> None:
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE id = %s",
            (doc_id,),
        )
