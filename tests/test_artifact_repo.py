"""Tests for artifact repository query behavior."""

from __future__ import annotations

import json
from typing import Any

import pytest

from neura.db.repositories.artifact_repo import ArtifactRepository


class RecordingArtifactRepository(ArtifactRepository):
    def __init__(self) -> None:
        self.queries: list[tuple[str, tuple[Any, ...]]] = []
        self.rows: dict[int, dict[str, Any]] = {
            1: {
                "id": 1,
                "scope": "user",
                "owner_user_id": "u1",
                "project_id": None,
                "kind": "prompt",
                "name": "Review",
                "content": "Review this",
                "metadata": json.dumps({"vars": []}),
            }
        }
        self.next_id = 2

    async def _execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.queries.append((query, args))
        normalized = " ".join(query.split())
        if "WHERE id = %s" in normalized:
            row = self.rows.get(int(args[0]))
            return [dict(row)] if row else []
        if "scope = 'user'" in normalized:
            return [dict(row) for row in self.rows.values() if row["scope"] == "user"]
        if "scope = 'project'" in normalized:
            return [dict(row) for row in self.rows.values() if row["scope"] == "project"]
        if "SELECT DISTINCT conversation_id" in normalized:
            return [{"conversation_id": 7}]
        return []

    async def _execute_insert(self, query: str, args: tuple = ()) -> int:
        self.queries.append((query, args))
        artifact_id = self.next_id
        self.next_id += 1
        self.rows[artifact_id] = {
            "id": artifact_id,
            "scope": args[0],
            "owner_user_id": args[1],
            "project_id": args[2],
            "kind": args[3],
            "name": args[4],
            "content": args[5],
            "metadata": args[6],
        }
        return artifact_id


@pytest.mark.asyncio
async def test_create_decodes_metadata() -> None:
    repo = RecordingArtifactRepository()

    row = await repo.create(
        scope="user",
        owner_user_id="u1",
        kind="prompt",
        name="Plan",
        content="Make a plan",
        metadata={"vars": ["topic"]},
    )

    assert row["id"] == 2
    assert row["metadata"] == {"vars": ["topic"]}


@pytest.mark.asyncio
async def test_promote_user_to_project_copy_semantics() -> None:
    repo = RecordingArtifactRepository()

    copied = await repo.copy_with_scope(
        1,
        scope="project",
        owner_user_id="u1",
        project_id="p1",
    )

    assert copied is not None
    assert copied["id"] != 1
    assert copied["scope"] == "project"
    assert copied["project_id"] == "p1"
    assert repo.rows[1]["scope"] == "user"


@pytest.mark.asyncio
async def test_delete_rejected_when_referenced() -> None:
    repo = RecordingArtifactRepository()

    conversation_ids = await repo.referenced_conversation_ids(1)

    assert conversation_ids == [7]
    query, args = repo.queries[-1]
    assert "JSON_CONTAINS(JSON_EXTRACT(attachments, '$[*].artifact_id'), CAST(%s AS JSON))" in query
    assert args == (1,)
