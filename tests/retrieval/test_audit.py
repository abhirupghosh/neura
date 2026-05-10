"""Tests for retrieval audit persistence helper."""

from __future__ import annotations

import json
from typing import Any

from neura.retrieval.audit import RetrievalAuditRepository
from neura.retrieval.models import RetrievalAuditPayload


class RecordingAuditRepository(RetrievalAuditRepository):
    def __init__(self) -> None:
        self.query = ""
        self.args: tuple[Any, ...] = ()

    async def _execute_insert(self, query: str, args: tuple = ()) -> int:
        self.query = query
        self.args = args
        return 123


async def test_record_serializes_audit_payload_for_existing_table() -> None:
    repo = RecordingAuditRepository()
    payload = RetrievalAuditPayload(
        tenant_id="platform",
        asker_user_id="u1",
        asker_tenant_id="platform",
        query_text="who owns retrieval?",
        retrieved_chunk_ids=("c1", "c2"),
        retrieved_page_ids=("p1",),
        retrieved_entity_ids=("e1",),
        source_acl_state_ids=(1, 2),
        purpose="unit-test",
        metadata={"intent": "entity"},
    )

    row_id = await repo.record(payload)

    assert row_id == 123
    assert "retrieval_audit_log" in repo.query
    assert repo.args[:4] == ("platform", "u1", "platform", "who owns retrieval?")
    assert json.loads(repo.args[4]) == ["c1", "c2"]
    assert json.loads(repo.args[7]) == [1, 2]
    assert json.loads(repo.args[9]) == {"intent": "entity"}
