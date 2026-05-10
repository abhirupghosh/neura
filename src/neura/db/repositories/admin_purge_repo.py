"""Repository for admin purge previews and redaction records."""

from __future__ import annotations

import json
from typing import Any

import bcrypt

from neura.admin.purge import PurgeImpactSummary, PurgeMode, PurgeTargetUser
from neura.db.connection import looks_like_select, translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.db.repositories.user_repo import UserRepository
from neura.db.tenant_context import set_owner_user_context, set_tenant_context, with_tenant

_TOKEN_TABLES = (
    "user_slack_tokens",
    "user_linear_tokens",
    "user_devin_tokens",
    "user_chatgpt_tokens",
    "user_github_installations",
)


class AdminPurgeRepository(BaseRepository):
    """Table-backed purge preview and redaction record storage."""

    async def resolve_user(self, user_id_or_email: str) -> PurgeTargetUser | None:
        """Resolve a target user by exact id or email."""
        rows = await self._execute(
            """
            SELECT id, email, name, role, is_active, id AS legacy_user_id
            FROM users
            WHERE id = %s OR LOWER(email) = LOWER(%s)
            LIMIT 1
            """,
            (user_id_or_email, user_id_or_email),
        )
        if not rows:
            rows = await self._resolve_better_auth_user(user_id_or_email)
        if not rows:
            return None
        row = rows[0]
        return PurgeTargetUser(
            id=str(row["id"]),
            email=str(row["email"]),
            name=str(row.get("name") or row["email"]),
            role=str(row.get("role") or ""),
            is_active=bool(row.get("is_active", True)),
            legacy_user_id=str(row["legacy_user_id"]) if row.get("legacy_user_id") else None,
        )

    async def _resolve_better_auth_user(self, user_id_or_email: str) -> list[dict[str, Any]]:
        auth_user = _auth_table("user", self._dialect)
        id_col = _auth_col("id", self._dialect)
        email_col = _auth_col("email", self._dialect)
        name_col = _auth_col("name", self._dialect)
        role_col = _auth_col("role", self._dialect)
        is_active_col = _auth_col("isActive", self._dialect)
        return await self._execute(
            f"""
            SELECT
                {id_col} AS id,
                {email_col} AS email,
                {name_col} AS name,
                {role_col} AS role,
                {is_active_col} AS is_active,
                NULL AS legacy_user_id
            FROM {auth_user}
            WHERE {id_col} = %s OR LOWER({email_col}) = LOWER(%s)
            LIMIT 1
            """,
            (user_id_or_email, user_id_or_email),
        )

    async def preview_impact(
        self,
        *,
        tenant_id: str,
        user_id: str,
        target_email: str,
        mode: PurgeMode,
    ) -> PurgeImpactSummary:
        """Count affected rows without mutating any purge target tables."""
        entity_count = 0
        edge_count = 0
        audit_count = 0
        projection_count = 0

        if mode in {"tombstone", "both"}:
            entity_count += await self._count_workspace_entities(
                tenant_id=tenant_id,
                user_id=user_id,
                target_email=target_email,
            )
            edge_count += await self._count_workspace_edges(
                tenant_id=tenant_id,
                user_id=user_id,
                target_email=target_email,
            )
            audit_count += await self._count_tombstone_audit_rows(
                tenant_id=tenant_id,
                user_id=user_id,
                target_email=target_email,
            )
            audit_count += await self._count_tombstone_user_state_rows(
                tenant_id=tenant_id,
                user_id=user_id,
                target_email=target_email,
            )
            audit_count += await self._count_better_auth_rows(
                user_id=user_id,
                target_email=target_email,
            )
            projection_count += await self._count_projection_rows(
                tenant_id=tenant_id,
                user_id=user_id,
                target_email=target_email,
            )

        if mode in {"crypto_shred", "both"}:
            entity_count += await self._count_personal_entities(
                tenant_id=tenant_id,
                user_id=user_id,
            )
            edge_count += await self._count_personal_edges(tenant_id=tenant_id, user_id=user_id)
            audit_count += await self._count_user_tokens(user_id=user_id)
            audit_count += await self._count_browser_test_credentials(user_id=user_id)

        embedding_count = await self._count_embedding_rows(
            tenant_id=tenant_id,
            user_id=user_id,
            target_email=target_email,
        )
        redaction_count = await self._count_redactions(tenant_id=tenant_id, user_id=user_id)
        return PurgeImpactSummary(
            entity_count=entity_count,
            edge_count=edge_count,
            audit_count=audit_count,
            projection_count=projection_count,
            embedding_count=embedding_count,
            redaction_count=redaction_count,
        )

    async def get_user_for_password_check(self, user_id: str) -> object | None:
        """Load the current admin user with password verifier behavior."""
        return await UserRepository(self._db).get_by_id(user_id)

    async def verify_admin_password(self, user_id: str, password: str) -> bool:
        """Verify admin confirmation against legacy and Better Auth credentials."""
        if not password:
            return False
        admin_user = await self.get_user_for_password_check(user_id)
        verify_password = getattr(admin_user, "verify_password", None)
        if callable(verify_password) and bool(verify_password(password)):
            return True
        email = str(getattr(admin_user, "email", "") or "")
        return await self._verify_better_auth_password(
            user_id=user_id,
            email=email,
            password=password,
        )

    async def record_redaction(
        self,
        *,
        tenant_id: str,
        target_user: PurgeTargetUser,
        redacted_by_user_id: str,
        mode: PurgeMode,
        legal_basis: str,
        legal_basis_text: str,
        impact: PurgeImpactSummary,
    ) -> str:
        """Insert a redaction audit row and return its public id."""
        metadata = {
            "source": "admin_purge",
            "phase": "0",
            "legal_basis_text": legal_basis_text,
            "impact": {
                "entity_count": impact.entity_count,
                "edge_count": impact.edge_count,
                "audit_count": impact.audit_count,
                "projection_count": impact.projection_count,
                "embedding_count": impact.embedding_count,
                "redaction_count": impact.redaction_count,
            },
        }
        async with self._transaction() as (conn, cur):
            if self._dialect == "postgres":
                await set_tenant_context(conn, tenant_id)  # type: ignore[arg-type]
                await set_owner_user_context(conn, target_user.id)  # type: ignore[arg-type]

            redaction_pk = await self._insert_redaction_in_transaction(
                cur,
                tenant_id=tenant_id,
                target_user=target_user,
                redacted_by_user_id=redacted_by_user_id,
                mode=mode,
                legal_basis=legal_basis,
                legal_basis_text=legal_basis_text,
                metadata=metadata,
            )
            redaction_id = str(redaction_pk)
            tombstone_ref = f"[REDACTED:{redaction_id}]"
            metadata["tombstone_ref"] = tombstone_ref
            await cur.execute(
                """
                UPDATE redactions
                SET tombstone_ref = %s,
                    metadata = %s
                WHERE tenant_id = %s AND id = %s
                """,
                (tombstone_ref, _json_dumps(metadata), tenant_id, redaction_pk),
            )
            await self._apply_purge_effects_in_transaction(
                cur,
                tenant_id=tenant_id,
                target_user=target_user,
                mode=mode,
                redaction_id=redaction_id,
                tombstone_ref=tombstone_ref,
            )
            return redaction_id

    async def _insert_redaction_in_transaction(
        self,
        cur: object,
        *,
        tenant_id: str,
        target_user: PurgeTargetUser,
        redacted_by_user_id: str,
        mode: PurgeMode,
        legal_basis: str,
        legal_basis_text: str,
        metadata: dict[str, Any],
    ) -> int:
        insert_sql = """
        INSERT INTO redactions (
            tenant_id,
            target_table,
            target_type,
            target_id,
            affected_user_id,
            redacted_by_user_id,
            mode,
            legal_basis,
            reason,
            tombstone_ref,
            metadata
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        insert_args = (
            tenant_id,
            "users",
            "user",
            target_user.id,
            target_user.legacy_user_id,
            redacted_by_user_id,
            mode,
            legal_basis,
            legal_basis_text,
            None,
            _json_dumps(metadata),
        )
        if self._dialect == "postgres":
            await cur.execute(insert_sql + " RETURNING id", insert_args)  # type: ignore[attr-defined]
            row = await cur.fetchone()  # type: ignore[attr-defined]
            if not row:
                raise RuntimeError("redaction insert returned no id")
            return int(row["id"])

        await cur.execute(insert_sql, insert_args)  # type: ignore[attr-defined]
        await cur.execute("SELECT LAST_INSERT_ID() as id")  # type: ignore[attr-defined]
        row = await cur.fetchone()  # type: ignore[attr-defined]
        return int(row["id"]) if row else 0

    async def _apply_purge_effects_in_transaction(
        self,
        cur: object,
        *,
        tenant_id: str,
        target_user: PurgeTargetUser,
        mode: PurgeMode,
        redaction_id: str,
        tombstone_ref: str,
    ) -> None:
        if mode in {"crypto_shred", "both"}:
            await self._crypto_shred_personal_rows_in_transaction(
                cur,
                tenant_id=tenant_id,
                user_id=target_user.id,
            )
            await self._delete_user_tokens_in_transaction(cur, user_id=target_user.id)
            await self._delete_browser_test_credentials_in_transaction(cur, user_id=target_user.id)

        if mode in {"tombstone", "both"}:
            await self._tombstone_workspace_rows_in_transaction(
                cur,
                tenant_id=tenant_id,
                user_id=target_user.id,
                target_email=target_user.email,
                redaction_id=redaction_id,
                tombstone_ref=tombstone_ref,
            )

    async def _crypto_shred_personal_rows_in_transaction(
        self,
        cur: object,
        *,
        tenant_id: str,
        user_id: str,
    ) -> None:
        await cur.execute(  # type: ignore[attr-defined]
            "DELETE FROM edges_personal WHERE tenant_id = %s AND owner_user_id = %s",
            (tenant_id, user_id),
        )
        await cur.execute(  # type: ignore[attr-defined]
            "DELETE FROM entities_personal WHERE tenant_id = %s AND owner_user_id = %s",
            (tenant_id, user_id),
        )

    async def _delete_user_tokens_in_transaction(self, cur: object, *, user_id: str) -> None:
        for table_name in _TOKEN_TABLES:
            await cur.execute(  # type: ignore[attr-defined]
                f"DELETE FROM {table_name} WHERE user_id = %s",
                (user_id,),
            )

    async def _delete_browser_test_credentials_in_transaction(
        self,
        cur: object,
        *,
        user_id: str,
    ) -> None:
        await cur.execute(  # type: ignore[attr-defined]
            """
            DELETE FROM browser_test_credentials
            WHERE user_id = %s
               OR created_by = %s
               OR id IN (
                   SELECT credential_id
                   FROM browser_tests
                   WHERE created_by = %s AND credential_id IS NOT NULL
               )
            """,
            (user_id, user_id, user_id),
        )

    async def _verify_better_auth_password(
        self,
        *,
        user_id: str,
        email: str,
        password: str,
    ) -> bool:
        auth_user = _auth_table("user", self._dialect)
        auth_account = _auth_table("account", self._dialect)
        user_id_col = _auth_col("userId", self._dialect)
        provider_id_col = _auth_col("providerId", self._dialect)
        password_col = _auth_col("password", self._dialect)
        id_col = _auth_col("id", self._dialect)
        email_col = _auth_col("email", self._dialect)
        rows = await self._execute(
            f"""
            SELECT a.{password_col} AS password_hash
            FROM {auth_account} a
            WHERE a.{provider_id_col} = %s
              AND a.{password_col} IS NOT NULL
              AND (
                  a.{user_id_col} = %s
                  OR (
                      %s <> ''
                      AND a.{user_id_col} IN (
                          SELECT {id_col}
                          FROM {auth_user}
                          WHERE LOWER({email_col}) = LOWER(%s)
                      )
                  )
              )
            LIMIT 1
            """,
            ("credential", user_id, email, email),
        )
        if not rows:
            return False
        password_hash = str(rows[0].get("password_hash") or "")
        if not password_hash:
            return False
        try:
            return bool(bcrypt.checkpw(password.encode(), password_hash.encode()))
        except ValueError:
            return False

    async def _tombstone_workspace_rows_in_transaction(
        self,
        cur: object,
        *,
        tenant_id: str,
        user_id: str,
        target_email: str,
        redaction_id: str,
        tombstone_ref: str,
    ) -> None:
        redacted_email = f"redacted-{redaction_id}@redacted.invalid"
        tombstone_properties = _json_dumps(
            {
                "redacted": True,
                "redaction_ref": tombstone_ref,
            }
        )
        audit_tombstone = _json_dumps(
            {
                "redacted": True,
                "redaction_ref": tombstone_ref,
                "affected_user_id": user_id,
            }
        )
        await self._tombstone_better_auth_rows_in_transaction(
            cur,
            user_id=user_id,
            target_email=target_email,
            redacted_email=redacted_email,
            tombstone_ref=tombstone_ref,
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE entities
            SET source_id = %s,
                compiled_truth_dirty = TRUE
            WHERE tenant_id = %s
              AND entity_type = %s
              AND id IN (
                  SELECT person_id
                  FROM person_identifier
                  WHERE tenant_id = %s
                    AND provider = %s
                    AND LOWER(value) = LOWER(%s)
              )
            """,
            (user_id, tenant_id, "person", tenant_id, "email", target_email),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE users
            SET email = %s,
                name = %s,
                api_token = NULL,
                is_active = FALSE
            WHERE id = %s
            """,
            (redacted_email, tombstone_ref, user_id),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE conversations
            SET title = %s,
                legacy_session_id = NULL
            WHERE user_id = %s
            """,
            (tombstone_ref, user_id),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE conversation_messages
            SET author_user_id = NULL,
                content = %s,
                model = NULL,
                error_message = NULL,
                tool_calls = %s,
                attachments = %s
            WHERE author_user_id = %s
               OR conversation_id IN (
                   SELECT id FROM conversations WHERE user_id = %s
               )
            """,
            (tombstone_ref, "[]", "[]", user_id, user_id),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE artifacts
            SET name = %s,
                content = %s,
                metadata = %s
            WHERE owner_user_id = %s
            """,
            (tombstone_ref, tombstone_ref, audit_tombstone, user_id),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE llm_usage_events
            SET provider_request_id = NULL,
                prompt_tokens = 0,
                completion_tokens = 0,
                reasoning_tokens = 0,
                cached_tokens = 0,
                cache_write_tokens = 0,
                total_tokens = 0,
                cost_credits = NULL,
                metadata = %s
            WHERE user_id = %s
            """,
            (audit_tombstone, user_id),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE project_members
            SET added_by = user_id
            WHERE added_by = %s AND user_id <> %s
            """,
            (user_id, user_id),
        )
        await cur.execute(  # type: ignore[attr-defined]
            "DELETE FROM project_members WHERE user_id = %s",
            (user_id,),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE entities
            SET display_name = %s,
                aliases = %s,
                properties = %s,
                compiled_truth_dirty = TRUE
            WHERE tenant_id = %s AND id = %s
            """,
            (tombstone_ref, "[]", tombstone_properties, tenant_id, user_id),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE entities
            SET display_name = %s,
                aliases = %s,
                properties = %s,
                compiled_truth_dirty = TRUE
            WHERE tenant_id = %s AND source_id = %s
            """,
            (tombstone_ref, "[]", tombstone_properties, tenant_id, user_id),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE edges
            SET properties = %s,
                metadata = %s,
                confidence = 0,
                valid_to = CURRENT_TIMESTAMP
            WHERE tenant_id = %s
              AND (
                  source_id = %s
                  OR from_entity_id IN (
                      SELECT id FROM entities
                      WHERE tenant_id = %s AND (id = %s OR source_id = %s)
                  )
                  OR to_entity_id IN (
                      SELECT id FROM entities
                      WHERE tenant_id = %s AND (id = %s OR source_id = %s)
                  )
              )
            """,
            (
                audit_tombstone,
                audit_tombstone,
                tenant_id,
                user_id,
                tenant_id,
                user_id,
                user_id,
                tenant_id,
                user_id,
                user_id,
            ),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE entity_audit_log
            SET before_json = %s,
                after_json = %s,
                metadata = %s
            WHERE tenant_id = %s
              AND (
                  actor_user_id = %s
                  OR entity_id IN (
                      SELECT id FROM entities
                      WHERE tenant_id = %s AND (id = %s OR source_id = %s)
                  )
              )
            """,
            (
                audit_tombstone,
                audit_tombstone,
                audit_tombstone,
                tenant_id,
                user_id,
                tenant_id,
                user_id,
                user_id,
            ),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE typed_facts
            SET value = %s,
                metadata = %s,
                confidence = 0,
                valid_to = CURRENT_TIMESTAMP
            WHERE tenant_id = %s
              AND (
                  source_id = %s
                  OR entity_id IN (
                      SELECT id FROM entities
                      WHERE tenant_id = %s AND (id = %s OR source_id = %s)
                  )
              )
            """,
            (audit_tombstone, audit_tombstone, tenant_id, user_id, tenant_id, user_id, user_id),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE retrieval_audit_log
            SET query_text = %s,
                retrieved_chunk_ids = %s,
                retrieved_page_ids = %s,
                retrieved_entity_ids = %s,
                source_acl_state_ids = %s,
                metadata = %s
            WHERE tenant_id = %s AND asker_user_id = %s
            """,
            (
                tombstone_ref,
                "[]",
                "[]",
                "[]",
                "[]",
                audit_tombstone,
                tenant_id,
                user_id,
            ),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE ingest_events
            SET event_payload = %s,
                metadata = %s,
                error_message = %s
            WHERE tenant_id = %s AND source_id = %s
            """,
            (audit_tombstone, audit_tombstone, tombstone_ref, tenant_id, user_id),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE ambiguous_reference
            SET reference_text = %s,
                context_excerpt = %s,
                candidate_entity_ids = %s,
                confidence_per_candidate = %s,
                status = %s,
                metadata = %s
            WHERE tenant_id = %s
              AND (
                  asker_user_id = %s
                  OR resolved_by_user_id = %s
                  OR source_id = %s
                  OR resolved_entity_id IN (
                      SELECT id FROM entities
                      WHERE tenant_id = %s AND (id = %s OR source_id = %s)
                  )
              )
            """,
            (
                tombstone_ref,
                tombstone_ref,
                "[]",
                "{}",
                "redacted",
                audit_tombstone,
                tenant_id,
                user_id,
                user_id,
                user_id,
                tenant_id,
                user_id,
                user_id,
            ),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE person_identifier
            SET value = CONCAT(%s, id),
                source_id = CONCAT(%s, id)
            WHERE tenant_id = %s
              AND (
                  person_id = %s
                  OR source_id = %s
                  OR (provider = %s AND LOWER(value) = LOWER(%s))
                  OR person_id IN (
                      SELECT matched_person_id
                      FROM (
                          SELECT person_id AS matched_person_id
                          FROM person_identifier
                          WHERE tenant_id = %s
                            AND provider = %s
                            AND LOWER(value) = LOWER(%s)
                      ) AS matched_email_people
                  )
              )
            """,
            (
                f"redacted:{redaction_id}:",
                f"redacted-source:{redaction_id}:",
                tenant_id,
                user_id,
                user_id,
                "email",
                target_email,
                tenant_id,
                "email",
                target_email,
            ),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE enrich_queue
            SET payload = %s,
                metadata = %s,
                error_message = %s
            WHERE tenant_id = %s
              AND (
                  entity_id IN (
                      SELECT id FROM entities
                      WHERE tenant_id = %s AND (id = %s OR source_id = %s)
                  )
                  OR ingest_event_id IN (
                      SELECT id FROM ingest_events
                      WHERE tenant_id = %s AND source_id = %s
                  )
              )
            """,
            (
                audit_tombstone,
                audit_tombstone,
                tombstone_ref,
                tenant_id,
                tenant_id,
                user_id,
                user_id,
                tenant_id,
                user_id,
            ),
        )
        await cur.execute(  # type: ignore[attr-defined]
            """
            UPDATE projection_dependency
            SET invalidated_at = CURRENT_TIMESTAMP
            WHERE tenant_id = %s
              AND (
                  user_id = %s
                  OR entity_id IN (
                      SELECT id FROM entities
                      WHERE tenant_id = %s AND (id = %s OR source_id = %s)
                  )
              )
            """,
            (tenant_id, user_id, tenant_id, user_id, user_id),
        )

    async def _tombstone_better_auth_rows_in_transaction(
        self,
        cur: object,
        *,
        user_id: str,
        target_email: str,
        redacted_email: str,
        tombstone_ref: str,
    ) -> None:
        auth_user = _auth_table("user", self._dialect)
        auth_session = _auth_table("session", self._dialect)
        auth_account = _auth_table("account", self._dialect)
        auth_verification = _auth_table("verification", self._dialect)
        user_id_col = _auth_col("userId", self._dialect)
        is_active_col = _auth_col("isActive", self._dialect)
        email_col = _auth_col("email", self._dialect)
        id_col = _auth_col("id", self._dialect)
        name_col = _auth_col("name", self._dialect)
        identifier_col = _auth_col("identifier", self._dialect)
        del redacted_email
        auth_user_match = (
            f"SELECT {id_col} FROM {auth_user} "
            f"WHERE {id_col} = %s OR LOWER({email_col}) = LOWER(%s)"
        )
        if self._dialect == "postgres":
            redacted_email_expr = f"%s || {id_col} || %s"
        else:
            redacted_email_expr = f"CONCAT(%s, {id_col}, %s)"

        await cur.execute(  # type: ignore[attr-defined]
            f"DELETE FROM {auth_session} WHERE {user_id_col} IN ({auth_user_match})",
            (user_id, target_email),
        )
        await cur.execute(  # type: ignore[attr-defined]
            f"DELETE FROM {auth_account} WHERE {user_id_col} IN ({auth_user_match})",
            (user_id, target_email),
        )
        await cur.execute(  # type: ignore[attr-defined]
            f"DELETE FROM {auth_verification} WHERE LOWER({identifier_col}) = LOWER(%s)",
            (target_email,),
        )
        await cur.execute(  # type: ignore[attr-defined]
            f"""
            UPDATE {auth_user}
            SET {email_col} = {redacted_email_expr},
                {name_col} = %s,
                {is_active_col} = FALSE
            WHERE {id_col} = %s OR LOWER({email_col}) = LOWER(%s)
            """,
            ("redacted-", "@redacted.invalid", tombstone_ref, user_id, target_email),
        )

    async def _count_workspace_entities(
        self,
        *,
        tenant_id: str,
        user_id: str,
        target_email: str,
    ) -> int:
        return await self._count(
            """
            SELECT (
                (SELECT COUNT(*) FROM users WHERE id = %s)
                + (SELECT COUNT(*) FROM entities
                   WHERE tenant_id = %s
                     AND (
                         id = %s
                         OR source_id = %s
                         OR id IN (
                             SELECT person_id
                             FROM person_identifier
                             WHERE tenant_id = %s
                               AND provider = %s
                               AND LOWER(value) = LOWER(%s)
                         )
                     ))
            ) AS count
            """,
            (user_id, tenant_id, user_id, user_id, tenant_id, "email", target_email),
            tenant_id=tenant_id,
        )

    async def _count_personal_entities(self, *, tenant_id: str, user_id: str) -> int:
        return await self._count(
            """
            SELECT COUNT(*) AS count
            FROM entities_personal
            WHERE tenant_id = %s AND owner_user_id = %s
            """,
            (tenant_id, user_id),
            tenant_id=tenant_id,
            owner_user_id=user_id,
        )

    async def _count_workspace_edges(
        self,
        *,
        tenant_id: str,
        user_id: str,
        target_email: str,
    ) -> int:
        return await self._count(
            """
            SELECT COUNT(*) AS count
            FROM edges e
            WHERE e.tenant_id = %s
              AND (
                  e.source_id = %s
                  OR e.from_entity_id IN (
                      SELECT id FROM entities
                      WHERE tenant_id = %s
                        AND (
                            id = %s
                            OR source_id = %s
                            OR id IN (
                                SELECT person_id
                                FROM person_identifier
                                WHERE tenant_id = %s
                                  AND provider = %s
                                  AND LOWER(value) = LOWER(%s)
                            )
                        )
                  )
                  OR e.to_entity_id IN (
                      SELECT id FROM entities
                      WHERE tenant_id = %s
                        AND (
                            id = %s
                            OR source_id = %s
                            OR id IN (
                                SELECT person_id
                                FROM person_identifier
                                WHERE tenant_id = %s
                                  AND provider = %s
                                  AND LOWER(value) = LOWER(%s)
                            )
                        )
                  )
              )
            """,
            (
                tenant_id,
                user_id,
                tenant_id,
                user_id,
                user_id,
                tenant_id,
                "email",
                target_email,
                tenant_id,
                user_id,
                user_id,
                tenant_id,
                "email",
                target_email,
            ),
            tenant_id=tenant_id,
        )

    async def _count_personal_edges(self, *, tenant_id: str, user_id: str) -> int:
        return await self._count(
            """
            SELECT COUNT(*) AS count
            FROM edges_personal
            WHERE tenant_id = %s AND owner_user_id = %s
            """,
            (tenant_id, user_id),
            tenant_id=tenant_id,
            owner_user_id=user_id,
        )

    async def _count_tombstone_audit_rows(
        self,
        *,
        tenant_id: str,
        user_id: str,
        target_email: str,
    ) -> int:
        return await self._count(
            """
            SELECT (
                (SELECT COUNT(*) FROM entity_audit_log
                 WHERE tenant_id = %s
                   AND (
                       actor_user_id = %s
                       OR entity_id IN (
                           SELECT id FROM entities
                           WHERE tenant_id = %s
                             AND (
                                 id = %s
                                 OR source_id = %s
                                 OR id IN (
                                     SELECT person_id
                                     FROM person_identifier
                                     WHERE tenant_id = %s
                                       AND provider = %s
                                       AND LOWER(value) = LOWER(%s)
                                 )
                             )
                       )
                   ))
                + (SELECT COUNT(*) FROM typed_facts
                   WHERE tenant_id = %s
                     AND (
                         source_id = %s
                         OR entity_id IN (
                             SELECT id FROM entities
                             WHERE tenant_id = %s
                               AND (
                                   id = %s
                                   OR source_id = %s
                                   OR id IN (
                                       SELECT person_id
                                       FROM person_identifier
                                       WHERE tenant_id = %s
                                         AND provider = %s
                                         AND LOWER(value) = LOWER(%s)
                                   )
                               )
                         )
                     ))
                + (SELECT COUNT(*) FROM retrieval_audit_log
                   WHERE tenant_id = %s AND asker_user_id = %s)
                + (SELECT COUNT(*) FROM ingest_events
                   WHERE tenant_id = %s AND source_id = %s)
                + (SELECT COUNT(*) FROM ambiguous_reference
                   WHERE tenant_id = %s
                     AND (
                         asker_user_id = %s
                         OR resolved_by_user_id = %s
                         OR source_id = %s
                         OR resolved_entity_id IN (
                             SELECT id FROM entities
                             WHERE tenant_id = %s
                               AND (
                                   id = %s
                                   OR source_id = %s
                                   OR id IN (
                                       SELECT person_id
                                       FROM person_identifier
                                       WHERE tenant_id = %s
                                         AND provider = %s
                                         AND LOWER(value) = LOWER(%s)
                                   )
                               )
                         )
                     ))
            ) AS count
            """,
            (
                tenant_id,
                user_id,
                tenant_id,
                user_id,
                user_id,
                tenant_id,
                "email",
                target_email,
                tenant_id,
                user_id,
                tenant_id,
                user_id,
                user_id,
                tenant_id,
                "email",
                target_email,
                tenant_id,
                user_id,
                tenant_id,
                user_id,
                tenant_id,
                user_id,
                user_id,
                user_id,
                tenant_id,
                user_id,
                user_id,
                tenant_id,
                "email",
                target_email,
            ),
            tenant_id=tenant_id,
        )

    async def _count_tombstone_user_state_rows(
        self,
        *,
        tenant_id: str,
        user_id: str,
        target_email: str,
    ) -> int:
        return await self._count(
            """
            SELECT (
                (SELECT COUNT(*) FROM conversations
                 WHERE user_id = %s)
                + (SELECT COUNT(*) FROM conversation_messages
                   WHERE author_user_id = %s
                      OR conversation_id IN (
                          SELECT id FROM conversations WHERE user_id = %s
                      ))
                + (SELECT COUNT(*) FROM artifacts
                   WHERE owner_user_id = %s)
                + (SELECT COUNT(*) FROM llm_usage_events
                   WHERE user_id = %s)
                + (SELECT COUNT(*) FROM project_members
                   WHERE user_id = %s OR added_by = %s)
                + (SELECT COUNT(*) FROM person_identifier
                   WHERE tenant_id = %s
                     AND (
                         person_id = %s
                         OR source_id = %s
                         OR (provider = %s AND LOWER(value) = LOWER(%s))
                         OR person_id IN (
                             SELECT person_id
                             FROM person_identifier
                             WHERE tenant_id = %s
                               AND provider = %s
                               AND LOWER(value) = LOWER(%s)
                         )
                     ))
            ) AS count
            """,
            (
                user_id,
                user_id,
                user_id,
                user_id,
                user_id,
                user_id,
                user_id,
                tenant_id,
                user_id,
                user_id,
                "email",
                target_email,
                tenant_id,
                "email",
                target_email,
            ),
            tenant_id=tenant_id,
        )

    async def _count_projection_rows(
        self,
        *,
        tenant_id: str,
        user_id: str,
        target_email: str,
    ) -> int:
        return await self._count(
            """
            SELECT (
                (SELECT COUNT(*) FROM projection_dependency
                 WHERE tenant_id = %s
                   AND (
                       user_id = %s
                       OR entity_id IN (
                           SELECT id FROM entities
                           WHERE tenant_id = %s
                             AND (
                                 id = %s
                                 OR source_id = %s
                                 OR id IN (
                                     SELECT person_id
                                     FROM person_identifier
                                     WHERE tenant_id = %s
                                       AND provider = %s
                                       AND LOWER(value) = LOWER(%s)
                                 )
                             )
                       )
                   ))
                + (SELECT COUNT(*) FROM enrich_queue
                   WHERE tenant_id = %s
                     AND (
                         entity_id IN (
                             SELECT id FROM entities
                             WHERE tenant_id = %s
                               AND (
                                   id = %s
                                   OR source_id = %s
                                   OR id IN (
                                       SELECT person_id
                                       FROM person_identifier
                                       WHERE tenant_id = %s
                                         AND provider = %s
                                         AND LOWER(value) = LOWER(%s)
                                   )
                               )
                         )
                         OR ingest_event_id IN (
                             SELECT id FROM ingest_events
                             WHERE tenant_id = %s AND source_id = %s
                         )
                     ))
            ) AS count
            """,
            (
                tenant_id,
                user_id,
                tenant_id,
                user_id,
                user_id,
                tenant_id,
                "email",
                target_email,
                tenant_id,
                tenant_id,
                user_id,
                user_id,
                tenant_id,
                "email",
                target_email,
                tenant_id,
                user_id,
            ),
            tenant_id=tenant_id,
        )

    async def _count_user_tokens(self, *, user_id: str) -> int:
        rows = await self._execute(
            """
            SELECT (
                (SELECT COUNT(*) FROM user_slack_tokens WHERE user_id = %s)
                + (SELECT COUNT(*) FROM user_linear_tokens WHERE user_id = %s)
                + (SELECT COUNT(*) FROM user_devin_tokens WHERE user_id = %s)
                + (SELECT COUNT(*) FROM user_chatgpt_tokens WHERE user_id = %s)
                + (SELECT COUNT(*) FROM user_github_installations WHERE user_id = %s)
            ) AS count
            """,
            (user_id, user_id, user_id, user_id, user_id),
        )
        if not rows:
            return 0
        return int(rows[0].get("count") or 0)

    async def _count_browser_test_credentials(self, *, user_id: str) -> int:
        rows = await self._execute(
            """
            SELECT COUNT(*) AS count
            FROM browser_test_credentials
            WHERE user_id = %s
               OR created_by = %s
               OR id IN (
                   SELECT credential_id
                   FROM browser_tests
                   WHERE created_by = %s AND credential_id IS NOT NULL
               )
            """,
            (user_id, user_id, user_id),
        )
        if not rows:
            return 0
        return int(rows[0].get("count") or 0)

    async def _count_better_auth_rows(self, *, user_id: str, target_email: str) -> int:
        auth_user = _auth_table("user", self._dialect)
        auth_session = _auth_table("session", self._dialect)
        auth_account = _auth_table("account", self._dialect)
        auth_verification = _auth_table("verification", self._dialect)
        user_id_col = _auth_col("userId", self._dialect)
        email_col = _auth_col("email", self._dialect)
        id_col = _auth_col("id", self._dialect)
        identifier_col = _auth_col("identifier", self._dialect)
        auth_user_match = (
            f"SELECT {id_col} FROM {auth_user} "
            f"WHERE {id_col} = %s OR LOWER({email_col}) = LOWER(%s)"
        )
        rows = await self._execute(
            f"""
            SELECT (
                (SELECT COUNT(*) FROM {auth_session} WHERE {user_id_col} IN ({auth_user_match}))
                + (SELECT COUNT(*) FROM {auth_account} WHERE {user_id_col} IN ({auth_user_match}))
                + (SELECT COUNT(*) FROM {auth_verification}
                   WHERE LOWER({identifier_col}) = LOWER(%s))
                + (SELECT COUNT(*) FROM {auth_user}
                   WHERE {id_col} = %s OR LOWER({email_col}) = LOWER(%s))
            ) AS count
            """,
            (
                user_id,
                target_email,
                user_id,
                target_email,
                target_email,
                user_id,
                target_email,
            ),
        )
        if not rows:
            return 0
        return int(rows[0].get("count") or 0)

    async def _count_embedding_rows(
        self,
        *,
        tenant_id: str,
        user_id: str,
        target_email: str,
    ) -> int:
        """Return persisted embedding rows affected by a purge.

        Phase 0 installs pgvector before every embedding-bearing schema has
        landed. Discover vector columns at runtime so previews account for
        entity-linked embeddings as soon as they exist.
        """
        if self._dialect != "postgres":
            return 0

        vector_columns = await self._execute_scoped(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name IN ('entities', 'typed_facts')
              AND udt_name = 'vector'
            ORDER BY table_name, column_name
            """,
            (),
            tenant_id=tenant_id,
        )
        if not vector_columns:
            return 0

        total = 0
        for row in vector_columns:
            table_name = str(row.get("table_name") or "")
            column_name = str(row.get("column_name") or "")
            if table_name not in {"entities", "typed_facts"} or not column_name.isidentifier():
                continue
            quoted_column = f'"{column_name}"'
            if table_name == "entities":
                total += await self._count(
                    f"""
                    SELECT COUNT(*) AS count
                    FROM entities
                    WHERE tenant_id = %s
                      AND {quoted_column} IS NOT NULL
                      AND (
                          id = %s
                          OR source_id = %s
                          OR id IN (
                              SELECT person_id
                              FROM person_identifier
                              WHERE tenant_id = %s
                                AND (
                                    person_id = %s
                                    OR source_id = %s
                                    OR (provider = %s AND LOWER(value) = LOWER(%s))
                                )
                          )
                      )
                    """,
                    (
                        tenant_id,
                        user_id,
                        user_id,
                        tenant_id,
                        user_id,
                        user_id,
                        "email",
                        target_email,
                    ),
                    tenant_id=tenant_id,
                )
                continue

            total += await self._count(
                f"""
                SELECT COUNT(*) AS count
                FROM typed_facts
                WHERE tenant_id = %s
                  AND {quoted_column} IS NOT NULL
                  AND (
                      source_id = %s
                      OR entity_id IN (
                          SELECT id
                          FROM entities
                          WHERE tenant_id = %s
                            AND (
                                id = %s
                                OR source_id = %s
                                OR id IN (
                                    SELECT person_id
                                    FROM person_identifier
                                    WHERE tenant_id = %s
                                      AND (
                                          person_id = %s
                                          OR source_id = %s
                                          OR (provider = %s AND LOWER(value) = LOWER(%s))
                                      )
                                )
                            )
                      )
                  )
                """,
                (
                    tenant_id,
                    user_id,
                    tenant_id,
                    user_id,
                    user_id,
                    tenant_id,
                    user_id,
                    user_id,
                    "email",
                    target_email,
                ),
                tenant_id=tenant_id,
            )
        return total

    async def _count_redactions(self, *, tenant_id: str, user_id: str) -> int:
        return await self._count(
            """
            SELECT COUNT(*) AS count
            FROM redactions
            WHERE tenant_id = %s AND affected_user_id = %s
            """,
            (tenant_id, user_id),
            tenant_id=tenant_id,
        )

    async def _count(
        self,
        query: str,
        args: tuple,
        *,
        tenant_id: str,
        owner_user_id: str | None = None,
    ) -> int:
        rows = await self._execute_scoped(
            query,
            args,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
        )
        if not rows:
            return 0
        return int(rows[0].get("count") or 0)

    async def _execute_scoped(
        self,
        query: str,
        args: tuple = (),
        *,
        tenant_id: str,
        owner_user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if self._dialect != "postgres":
            return await self._execute(query, args)
        async with with_tenant(self._db, tenant_id, owner_user_id=owner_user_id) as conn:
            if conn is None:
                return []
            pg_query = translate_placeholders(query, len(args))
            if looks_like_select(pg_query):
                records = await conn.fetch(pg_query, *args)
                return [dict(row) for row in records]
            await conn.execute(pg_query, *args)
            return []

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


def _json_dumps(value: dict[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _auth_table(name: str, dialect: str) -> str:
    return f'"{name}"' if dialect == "postgres" else f"`{name}`"


def _auth_col(name: str, dialect: str) -> str:
    return f'"{name}"' if dialect == "postgres" else f"`{name}`"
