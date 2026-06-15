"""Raw-SQL repository for encrypted Neura memory MCP credentials."""

from __future__ import annotations

from typing import Any

from neura.db.connection import translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope


class MemoryMCPCredentialsRepository(BaseRepository):
    """Store one encrypted memory MCP OAuth credential per tenant/key."""

    TABLE = "memory_mcp_credentials"
    DEFAULT_KEY = "neura-memory"

    async def upsert(
        self,
        *,
        token_url: str,
        client_id: str,
        client_secret_encrypted: str,
        scope: str,
        updated_by_user_id: str,
        credential_key: str = DEFAULT_KEY,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any]:
        """Insert or replace a credential row, clearing revocation."""
        rows = await self._fetch_with_tenant(
            f"INSERT INTO {self.TABLE} "
            "(tenant_id, credential_key, token_url, client_id, client_secret_encrypted, "
            "scope, created_by_user_id, updated_by_user_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant_id, credential_key) DO UPDATE SET "
            "token_url = EXCLUDED.token_url, "
            "client_id = EXCLUDED.client_id, "
            "client_secret_encrypted = EXCLUDED.client_secret_encrypted, "
            "scope = EXCLUDED.scope, "
            "updated_by_user_id = EXCLUDED.updated_by_user_id, "
            "updated_at = CURRENT_TIMESTAMP, "
            "revoked_at = NULL "
            "RETURNING *",
            (
                tenant_id,
                credential_key,
                token_url,
                client_id,
                client_secret_encrypted,
                scope,
                updated_by_user_id,
                updated_by_user_id,
            ),
            tenant_id=tenant_id,
        )
        return rows[0] if rows else {}

    async def get(
        self,
        *,
        credential_key: str = DEFAULT_KEY,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """Return a credential row regardless of revocation state."""
        rows = await self._fetch_with_tenant(
            f"SELECT * FROM {self.TABLE} WHERE tenant_id = %s AND credential_key = %s",
            (tenant_id, credential_key),
            tenant_id=tenant_id,
        )
        return rows[0] if rows else None

    async def get_active(
        self,
        *,
        credential_key: str = DEFAULT_KEY,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """Return a credential row only when present and not revoked."""
        rows = await self._fetch_with_tenant(
            f"SELECT * FROM {self.TABLE} "
            "WHERE tenant_id = %s AND credential_key = %s AND revoked_at IS NULL",
            (tenant_id, credential_key),
            tenant_id=tenant_id,
        )
        return rows[0] if rows else None

    async def revoke(
        self,
        *,
        updated_by_user_id: str,
        credential_key: str = DEFAULT_KEY,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """Soft-revoke a credential row; idempotent."""
        rows = await self._fetch_with_tenant(
            f"UPDATE {self.TABLE} SET "
            "updated_by_user_id = %s, "
            "revoked_at = CURRENT_TIMESTAMP, "
            "updated_at = CURRENT_TIMESTAMP "
            "WHERE tenant_id = %s AND credential_key = %s AND revoked_at IS NULL "
            "RETURNING *",
            (updated_by_user_id, tenant_id, credential_key),
            tenant_id=tenant_id,
        )
        if rows:
            return rows[0]
        return await self.get(credential_key=credential_key, tenant_id=tenant_id)

    async def _fetch_with_tenant(
        self,
        query: str,
        args: tuple[Any, ...],
        *,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        if self._db.pool is None:
            raise RuntimeError("Database pool not connected")
        pg_query = translate_placeholders(query, len(args))
        async with (
            self._db.pool.acquire() as conn,
            conn.transaction(),
            tenant_scope(conn, tenant_id),
        ):
            records = await conn.fetch(pg_query, *args)
            return [dict(row) for row in records]
