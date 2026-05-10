"""Persistence helper for org-brain retrieval audit logging."""

from __future__ import annotations

import json

from neura.db.connection import translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import with_tenant
from neura.retrieval.models import RetrievalAuditPayload


class RetrievalAuditRepository(BaseRepository):
    """Write retrieval audit payloads to the existing audit table."""

    TABLE = "retrieval_audit_log"

    async def record(self, payload: RetrievalAuditPayload) -> int:
        """Persist one retrieval audit event and return its row id."""
        return await self._execute_insert_scoped(
            f"INSERT INTO {self.TABLE} "
            "(tenant_id, asker_user_id, asker_tenant_id, query_text, retrieved_chunk_ids, "
            "retrieved_page_ids, retrieved_entity_ids, source_acl_state_ids, purpose, metadata) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                payload.tenant_id,
                payload.asker_user_id,
                payload.asker_tenant_id,
                payload.query_text,
                json.dumps(list(payload.retrieved_chunk_ids)),
                json.dumps(list(payload.retrieved_page_ids)),
                json.dumps(list(payload.retrieved_entity_ids)),
                json.dumps(list(payload.source_acl_state_ids)),
                payload.purpose,
                json.dumps(payload.metadata),
            ),
            tenant_id=payload.tenant_id,
        )

    async def _execute_insert_scoped(
        self,
        query: str,
        args: tuple,
        *,
        tenant_id: str,
    ) -> int:
        if self._dialect != "postgres":
            return await self._execute_insert(query, args)
        async with with_tenant(self._db, tenant_id) as conn:
            if conn is None:
                raise RuntimeError("Postgres tenant connection unavailable")
            pg_query = translate_placeholders(query, len(args))
            return int(await conn.fetchval(pg_query + " RETURNING id", *args))
