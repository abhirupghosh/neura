"""Tests for org-brain entity reads."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from neura.db.repositories.entity_read_repo import EntityReadRepository


class FakeDB:
    dialect = "mysql"

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        return self.rows


@pytest.mark.asyncio
async def test_get_entity_exposes_compiled_truth_refresh_state() -> None:
    refreshed_at = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    db = FakeDB(
        [
            {
                "id": "entity-1",
                "tenant_id": "platform",
                "entity_type": "person",
                "slug": "sapna-g",
                "display_name": "Sapna G",
                "aliases": json.dumps(["sapna"]),
                "properties": {"title": "CEO", "per_asker_addenda": ["private"]},
                "visibility_scope": "workspace",
                "compiled_truth_dirty": True,
                "last_refresh_at": refreshed_at,
                "created_at": None,
                "updated_at": None,
            }
        ]
    )
    repo = EntityReadRepository(db)  # type: ignore[arg-type]

    entity = await repo.get_entity(tenant_id="platform", entity_id="entity-1")

    assert entity is not None
    assert entity.id == "entity-1"
    assert entity.aliases == ("sapna",)
    assert entity.properties == {"title": "CEO"}
    assert entity.compiled_truth_dirty is True
    assert entity.last_refresh_at == refreshed_at
    assert db.calls[0][1] == ("platform", "entity-1", "entity-1", "entity-1")


@pytest.mark.asyncio
async def test_get_entity_returns_none_when_missing() -> None:
    repo = EntityReadRepository(FakeDB([]))  # type: ignore[arg-type]

    assert await repo.get_entity(tenant_id="platform", entity_id="missing") is None


@pytest.mark.asyncio
async def test_get_entity_hides_restricted_entity_from_wrong_asker() -> None:
    repo = EntityReadRepository(
        FakeDB(
            [
                {
                    "id": "entity-1",
                    "tenant_id": "platform",
                    "entity_type": "person",
                    "slug": "sapna-g",
                    "display_name": "Sapna G",
                    "aliases": "[]",
                    "properties": {},
                    "visibility_scope": {"visible_to_user_ids": ["user-allowed"]},
                    "compiled_truth_dirty": False,
                    "last_refresh_at": None,
                    "created_at": None,
                    "updated_at": None,
                }
            ]
        )
    )  # type: ignore[arg-type]

    entity = await repo.get_entity(
        tenant_id="platform",
        entity_id="entity-1",
        asker_user_id="user-other",
    )

    assert entity is None


@pytest.mark.asyncio
async def test_get_entity_hides_private_channel_profile_from_out_of_channel_viewer() -> None:
    repo = EntityReadRepository(
        FakeDB(
            [
                {
                    "id": "entity-1",
                    "tenant_id": "platform",
                    "entity_type": "person",
                    "slug": "sapna-g",
                    "display_name": "Sapna G",
                    "aliases": "[]",
                    "properties": {
                        "title": "CEO",
                        "private_addenda": [
                            "Private channel says Sapna owns the acquisition thread."
                        ],
                    },
                    "visibility_scope": json.dumps(
                        {
                            "scope": "slack_channel",
                            "channel_id": "C-private-x",
                            "members": ["user-in-channel"],
                        }
                    ),
                    "compiled_truth_dirty": False,
                    "last_refresh_at": None,
                    "created_at": None,
                    "updated_at": None,
                }
            ]
        )
    )  # type: ignore[arg-type]

    entity = await repo.get_entity(
        tenant_id="platform",
        entity_id="entity-1",
        asker_user_id="user-out-of-channel",
    )

    assert entity is None


@pytest.mark.asyncio
async def test_get_entity_allows_private_channel_profile_for_channel_member() -> None:
    repo = EntityReadRepository(
        FakeDB(
            [
                {
                    "id": "entity-1",
                    "tenant_id": "platform",
                    "entity_type": "person",
                    "slug": "sapna-g",
                    "display_name": "Sapna G",
                    "aliases": "[]",
                    "properties": {"title": "CEO"},
                    "visibility_scope": {
                        "scope": "slack_channel",
                        "channel_id": "C-private-x",
                        "members": ["user-in-channel"],
                    },
                    "compiled_truth_dirty": False,
                    "last_refresh_at": None,
                    "created_at": None,
                    "updated_at": None,
                }
            ]
        )
    )  # type: ignore[arg-type]

    entity = await repo.get_entity(
        tenant_id="platform",
        entity_id="entity-1",
        asker_user_id="user-in-channel",
    )

    assert entity is not None
    assert entity.id == "entity-1"


@pytest.mark.asyncio
async def test_get_entity_allows_restricted_entity_for_listed_asker() -> None:
    repo = EntityReadRepository(
        FakeDB(
            [
                {
                    "id": "entity-1",
                    "tenant_id": "platform",
                    "entity_type": "person",
                    "slug": "sapna-g",
                    "display_name": "Sapna G",
                    "aliases": "[]",
                    "properties": {},
                    "visibility_scope": json.dumps({"visible_to_user_ids": ["user-allowed"]}),
                    "compiled_truth_dirty": False,
                    "last_refresh_at": None,
                    "created_at": None,
                    "updated_at": None,
                }
            ]
        )
    )  # type: ignore[arg-type]

    entity = await repo.get_entity(
        tenant_id="platform",
        entity_id="entity-1",
        asker_user_id="user-allowed",
    )

    assert entity is not None
    assert entity.id == "entity-1"


@pytest.mark.asyncio
async def test_get_entity_allows_calendar_participant_scope_for_participant_user() -> None:
    repo = EntityReadRepository(
        FakeDB(
            [
                {
                    "id": "meeting-1",
                    "tenant_id": "platform",
                    "entity_type": "meeting",
                    "slug": "customer-call",
                    "display_name": "Customer call",
                    "aliases": "[]",
                    "properties": {},
                    "visibility_scope": {
                        "scope": "calendar_participants",
                        "participant_user_ids": ["user-priya"],
                        "attendee_emails": ["priya@abhirupghosh.com"],
                    },
                    "compiled_truth_dirty": False,
                    "last_refresh_at": None,
                    "created_at": None,
                    "updated_at": None,
                }
            ]
        )
    )  # type: ignore[arg-type]

    allowed = await repo.get_entity(
        tenant_id="platform",
        entity_id="meeting-1",
        asker_user_id="user-priya",
    )
    denied = await repo.get_entity(
        tenant_id="platform",
        entity_id="meeting-1",
        asker_user_id="user-other",
    )

    assert allowed is not None
    assert denied is None


@pytest.mark.asyncio
async def test_get_entity_strips_acl_filtered_profile_state_buckets() -> None:
    repo = EntityReadRepository(
        FakeDB(
            [
                {
                    "id": "entity-1",
                    "tenant_id": "platform",
                    "entity_type": "person",
                    "slug": "sapna-g",
                    "display_name": "Sapna G",
                    "aliases": "[]",
                    "properties": {
                        "title": "CEO",
                        "per_asker_addenda": [
                            "Private channel says Sapna owns the acquisition thread."
                        ],
                        "visibility_scoped_facts": [
                            {
                                "visibility_scope": "slack_channel:C-private-x",
                                "text": "Private channel says Sapna owns the acquisition thread.",
                            }
                        ],
                    },
                    "visibility_scope": "workspace",
                    "compiled_truth_dirty": False,
                    "last_refresh_at": None,
                    "created_at": None,
                    "updated_at": None,
                }
            ]
        )
    )  # type: ignore[arg-type]

    entity = await repo.get_entity(
        tenant_id="platform",
        entity_id="entity-1",
        asker_user_id="user-out-of-channel",
    )

    assert entity is not None
    assert entity.properties == {"title": "CEO"}


@pytest.mark.asyncio
async def test_knowledge_store_summary_selects_aggregate_entity_metadata_only() -> None:
    db = FakeDB(
        [
            {
                "entity_type": "artifact",
                "source": "github",
                "total_entities": 3,
                "dirty_entities": 1,
                "latest_entity_at": datetime(2026, 6, 15, 9, 0, tzinfo=UTC),
            }
        ]
    )
    repo = EntityReadRepository(db)  # type: ignore[arg-type]

    rows = await repo.knowledge_store_summary(tenant_id="tenant-e2e", limit=25)

    assert rows[0]["total_entities"] == 3
    query, args = db.calls[0]
    assert "entity_type" in query
    assert "source" in query
    assert "COUNT(*) AS total_entities" in query
    assert "compiled_truth_dirty" in query
    assert "MAX(updated_at) AS latest_entity_at" in query
    assert "FROM entities" in query
    assert "WHERE tenant_id = %s" in query
    assert "GROUP BY entity_type, source" in query
    assert "LIMIT %s" in query
    assert "display_name" not in query
    assert "slug" not in query
    assert "aliases" not in query
    assert "properties" not in query
    assert "source_id" not in query
    assert "source_ref" not in query
    assert "entities_personal" not in query
    assert args == ("tenant-e2e", 25)


@pytest.mark.asyncio
async def test_knowledge_store_totals_count_only_org_brain_tables() -> None:
    db = FakeDB(
        [
            {
                "total_entities": 5,
                "dirty_entities": 2,
                "latest_entity_at": datetime(2026, 6, 15, 9, 0, tzinfo=UTC),
                "total_relationships": 4,
                "total_facts": 3,
            }
        ]
    )
    repo = EntityReadRepository(db)  # type: ignore[arg-type]

    row = await repo.knowledge_store_totals(tenant_id="tenant-e2e")

    assert row["total_relationships"] == 4
    assert row["total_facts"] == 3
    query, args = db.calls[0]
    assert "COUNT(*) FROM entities" in query
    assert "COUNT(*) FROM edges" in query
    assert "COUNT(*) FROM typed_facts" in query
    assert "MAX(updated_at) FROM entities" in query
    assert "display_name" not in query
    assert "properties" not in query
    assert "source_id" not in query
    assert "source_ref" not in query
    assert "entities_personal" not in query
    assert "edges_personal" not in query
    assert "value" not in query
    assert args == ("tenant-e2e", "tenant-e2e", "tenant-e2e", "tenant-e2e", "tenant-e2e")
