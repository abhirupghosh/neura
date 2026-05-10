"""Repository for org-brain Person identity resolution."""

from __future__ import annotations

import json
import uuid
from typing import Any

from neura.db.connection import looks_like_select, translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql
from neura.db.tenant_context import set_tenant_context, with_tenant
from neura.identity.models import (
    IdentityPredicate,
    ManualMergeResult,
    PersonEntity,
    PersonIdentityRecord,
    normalize_alias,
    slugify_person,
)


class PersonIdentityRepository(BaseRepository):
    """Table-backed identity store for Person entities."""

    async def find_person_by_alias(
        self,
        *,
        tenant_id: str,
        alias: str,
    ) -> PersonEntity | None:
        normalized = normalize_alias(alias)
        if not normalized:
            return None
        rows = await self._execute_scoped(
            """
            SELECT id, tenant_id, display_name, aliases, properties, metadata
            FROM entities
            WHERE tenant_id = %s AND entity_type = %s
            """,
            (tenant_id, "person"),
            tenant_id=tenant_id,
        )
        for row in rows:
            entity = _row_to_person(row)
            aliases = {normalize_alias(value) for value in entity.aliases}
            if normalized in aliases:
                return entity
        return None

    async def find_person_by_source_user_id(
        self,
        *,
        tenant_id: str,
        source: str,
        source_user_id: str,
    ) -> PersonEntity | None:
        rows = await self._execute_scoped(
            """
            SELECT e.id, e.tenant_id, e.display_name, e.aliases, e.properties, e.metadata
            FROM person_identifier pi
            JOIN entities e ON e.id = pi.person_id
            WHERE pi.tenant_id = %s
              AND pi.source = %s
              AND pi.source_id = %s
              AND pi.provider = %s
              AND e.entity_type = %s
            LIMIT 1
            """,
            (tenant_id, source, source_user_id, "source_user_id", "person"),
            tenant_id=tenant_id,
        )
        return _row_to_person(rows[0]) if rows else None

    async def find_person_by_identifier(
        self,
        *,
        tenant_id: str,
        provider: str,
        value: str,
    ) -> PersonEntity | None:
        rows = await self._execute_scoped(
            """
            SELECT e.id, e.tenant_id, e.display_name, e.aliases, e.properties, e.metadata
            FROM person_identifier pi
            JOIN entities e ON e.id = pi.person_id
            WHERE pi.tenant_id = %s
              AND pi.provider = %s
              AND pi.value = %s
              AND e.entity_type = %s
            LIMIT 1
            """,
            (tenant_id, provider, value, "person"),
            tenant_id=tenant_id,
        )
        return _row_to_person(rows[0]) if rows else None

    async def find_people_by_display_workspace(
        self,
        *,
        tenant_id: str,
        display_name_key: str,
        workspace_key: str,
    ) -> list[PersonEntity]:
        rows = await self._execute_scoped(
            """
            SELECT id, tenant_id, display_name, aliases, properties, metadata
            FROM entities
            WHERE tenant_id = %s AND entity_type = %s AND LOWER(display_name) = %s
            """,
            (tenant_id, "person", display_name_key),
            tenant_id=tenant_id,
        )
        matches: list[PersonEntity] = []
        for row in rows:
            entity = _row_to_person(row)
            for workspace in _workspace_display_names(entity.properties):
                if (
                    workspace.get("workspace_key") == workspace_key
                    and workspace.get("display_name_key") == display_name_key
                ):
                    matches.append(entity)
                    break
        return matches

    async def get_person_identifier_values(
        self,
        *,
        tenant_id: str,
        person_id: str,
        providers: tuple[str, ...],
    ) -> dict[str, set[str]]:
        if not providers:
            return {}
        placeholders = ", ".join(["%s"] * len(providers))
        rows = await self._execute_scoped(
            f"""
            SELECT provider, value
            FROM person_identifier
            WHERE tenant_id = %s AND person_id = %s AND provider IN ({placeholders})
            """,
            (tenant_id, person_id, *providers),
            tenant_id=tenant_id,
        )
        values: dict[str, set[str]] = {provider: set() for provider in providers}
        for row in rows:
            values.setdefault(str(row["provider"]), set()).add(str(row["value"]))
        return values

    async def create_person(self, record: PersonIdentityRecord) -> PersonEntity:
        person_id = str(uuid.uuid4())
        aliases = _merged_aliases((), record.alias_variants)
        properties = _merged_properties({}, record)
        metadata = {"identity": {"created_by_predicate": IdentityPredicate.CREATED.value}}
        await self._execute_scoped(
            """
            INSERT INTO entities (
                id,
                tenant_id,
                entity_type,
                slug,
                display_name,
                aliases,
                properties,
                metadata,
                source,
                source_id,
                source_ref
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                person_id,
                record.tenant_id,
                "person",
                f"{slugify_person(record.display_name)}-{person_id[:8]}",
                record.display_name,
                _json_dumps(aliases),
                _json_dumps(properties),
                _json_dumps(metadata),
                record.source_name,
                record.source_user_id,
                record.source_ref,
            ),
            tenant_id=record.tenant_id,
        )
        await self._insert_audit(
            tenant_id=record.tenant_id,
            entity_id=person_id,
            operation="person_created",
            before_json=None,
            after_json={"id": person_id, "display_name": record.display_name},
            source=record.source_name,
            source_id=record.source_user_id,
            source_ref=record.source_ref,
            actor_user_id=record.actor_user_id,
            metadata={"predicate": IdentityPredicate.CREATED.value},
        )
        return PersonEntity(
            id=person_id,
            tenant_id=record.tenant_id,
            display_name=record.display_name,
            aliases=aliases,
            properties=properties,
            metadata=metadata,
        )

    async def bind_record_to_person(
        self,
        *,
        person_id: str,
        record: PersonIdentityRecord,
        predicate: IdentityPredicate,
        confidence: float,
        shared_mailbox: str | None = None,
    ) -> None:
        person = await self._get_person(record.tenant_id, person_id)
        if person is None:
            raise ValueError(f"person not found: {person_id}")

        aliases = _merged_aliases(person.aliases, record.alias_variants)
        properties = _merged_properties(person.properties, record)
        await self._execute_scoped(
            """
            UPDATE entities
            SET aliases = %s,
                properties = %s,
                compiled_truth_dirty = TRUE
            WHERE tenant_id = %s AND id = %s AND entity_type = %s
            """,
            (
                _json_dumps(aliases),
                _json_dumps(properties),
                record.tenant_id,
                person_id,
                "person",
            ),
            tenant_id=record.tenant_id,
        )
        source_owner_id = await self._upsert_identifier(
            tenant_id=record.tenant_id,
            person_id=person_id,
            source=record.source_name,
            source_id=record.source_user_id,
            provider="source_user_id",
            value=record.source_user_id,
            identifier_type="source_user_id",
        )
        if source_owner_id and source_owner_id != person_id:
            await self.merge_person_entities(
                tenant_id=record.tenant_id,
                target_person_id=source_owner_id,
                merged_person_id=person_id,
                actor_user_id=record.actor_user_id or "identity-resolution",
                reason="source-user-id-conflict",
                source=record.source_name,
                source_ref=record.source_ref,
            )
            person_id = source_owner_id
        if record.normalized_email:
            if shared_mailbox:
                await self._upsert_identifier(
                    tenant_id=record.tenant_id,
                    person_id=person_id,
                    source=record.source_name,
                    source_id=_synthetic_source_id(record, "shared_mailbox", shared_mailbox),
                    provider="shared_mailbox",
                    value=_scoped_shared_mailbox_value(record, shared_mailbox),
                    identifier_type="shared_mailbox",
                )
            else:
                await self._upsert_identifier(
                    tenant_id=record.tenant_id,
                    person_id=person_id,
                    source=record.source_name,
                    source_id=_synthetic_source_id(record, "email", record.normalized_email),
                    provider="email",
                    value=record.normalized_email,
                    identifier_type="email",
                )
        if record.normalized_upn:
            await self._upsert_identifier(
                tenant_id=record.tenant_id,
                person_id=person_id,
                source=record.source_name,
                source_id=_synthetic_source_id(record, "microsoft_upn", record.normalized_upn),
                provider="microsoft_upn",
                value=record.normalized_upn,
                identifier_type="microsoft_upn",
            )
        await self._insert_audit(
            tenant_id=record.tenant_id,
            entity_id=person_id,
            operation="identity_resolved",
            before_json={
                "aliases": list(person.aliases),
                "properties": person.properties,
            },
            after_json={
                "aliases": list(aliases),
                "properties": properties,
            },
            source=record.source_name,
            source_id=record.source_user_id,
            source_ref=record.source_ref,
            actor_user_id=record.actor_user_id,
            metadata={
                "predicate": predicate.value,
                "confidence": confidence,
                "shared_mailbox": shared_mailbox,
                "email": record.normalized_email,
                "microsoft_upn": record.normalized_upn,
            },
        )

    async def record_ambiguous_match(
        self,
        *,
        record: PersonIdentityRecord,
        candidate_person_ids: tuple[str, ...],
        confidence_per_candidate: dict[str, float],
        predicate: IdentityPredicate,
    ) -> int:
        return await self._execute_insert_scoped(
            """
            INSERT INTO ambiguous_reference (
                tenant_id,
                source,
                source_id,
                source_ref,
                reference_text,
                candidate_entity_ids,
                confidence_per_candidate,
                metadata
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                record.tenant_id,
                record.source_name,
                record.source_user_id,
                record.source_ref,
                record.display_name,
                _json_dumps(list(candidate_person_ids)),
                _json_dumps(confidence_per_candidate),
                _json_dumps({"predicate": predicate.value, "kind": "person_identity"}),
            ),
            tenant_id=record.tenant_id,
        )

    async def merge_person_entities(
        self,
        *,
        tenant_id: str,
        target_person_id: str,
        merged_person_id: str,
        actor_user_id: str,
        reason: str,
        source: str,
        source_ref: str | None = None,
    ) -> ManualMergeResult:
        if target_person_id == merged_person_id:
            raise ValueError("target_person_id and merged_person_id must differ")

        async with self._transaction() as (conn, cur):
            if self._dialect == "postgres":
                await set_tenant_context(conn, tenant_id)
            await cur.execute(
                """
                SELECT id, tenant_id, display_name, aliases, properties, metadata
                FROM entities
                WHERE tenant_id = %s AND id IN (%s, %s) AND entity_type = %s
                FOR UPDATE
                """,
                (tenant_id, target_person_id, merged_person_id, "person"),
            )
            rows = await cur.fetchall()
            people = {_row_to_person(row).id: _row_to_person(row) for row in rows}
            target = people.get(target_person_id)
            merged = people.get(merged_person_id)
            if target is None or merged is None:
                raise ValueError("both person entities must exist")

            aliases = _merged_aliases(
                target.aliases,
                (*merged.aliases, merged.display_name),
            )
            properties = _merge_dicts(target.properties, merged.properties)
            metadata = _merge_dicts(
                target.metadata,
                {"identity": {"manual_merges": [{"merged_person_id": merged_person_id}]}},
            )
            await cur.execute(
                """
                UPDATE entities
                SET aliases = %s,
                    properties = %s,
                    metadata = %s,
                    compiled_truth_dirty = TRUE
                WHERE tenant_id = %s AND id = %s AND entity_type = %s
                """,
                (
                    _json_dumps(aliases),
                    _json_dumps(properties),
                    _json_dumps(metadata),
                    tenant_id,
                    target_person_id,
                    "person",
                ),
            )
            merged_metadata = _merge_dicts(
                merged.metadata,
                {"identity": {"merged_into": target_person_id, "merge_reason": reason}},
            )
            await cur.execute(
                """
                UPDATE entities
                SET metadata = %s,
                    compiled_truth_dirty = TRUE
                WHERE tenant_id = %s AND id = %s AND entity_type = %s
                """,
                (_json_dumps(merged_metadata), tenant_id, merged_person_id, "person"),
            )
            await cur.execute(
                """
                UPDATE person_identifier
                SET person_id = %s
                WHERE tenant_id = %s AND person_id = %s
                """,
                (target_person_id, tenant_id, merged_person_id),
            )
            audit_log_id = await self._insert_audit_in_transaction(
                conn=conn,
                cur=cur,
                tenant_id=tenant_id,
                entity_id=target_person_id,
                operation=IdentityPredicate.MANUAL_OVERRIDE.value,
                before_json={
                    "target": _person_to_json(target),
                    "merged": _person_to_json(merged),
                },
                after_json={
                    "target_person_id": target_person_id,
                    "merged_person_id": merged_person_id,
                },
                source=source,
                source_id=merged_person_id,
                source_ref=source_ref,
                actor_user_id=actor_user_id,
                metadata={"reason": reason},
            )
        return ManualMergeResult(
            target_person_id=target_person_id,
            merged_person_id=merged_person_id,
            audit_log_id=audit_log_id,
        )

    async def _get_person(self, tenant_id: str, person_id: str) -> PersonEntity | None:
        rows = await self._execute_scoped(
            """
            SELECT id, tenant_id, display_name, aliases, properties, metadata
            FROM entities
            WHERE tenant_id = %s AND id = %s AND entity_type = %s
            LIMIT 1
            """,
            (tenant_id, person_id, "person"),
            tenant_id=tenant_id,
        )
        return _row_to_person(rows[0]) if rows else None

    async def _upsert_identifier(
        self,
        *,
        tenant_id: str,
        person_id: str,
        source: str,
        source_id: str,
        provider: str,
        value: str,
        identifier_type: str,
    ) -> str | None:
        if provider != "source_user_id":
            query = upsert_sql(
                table="person_identifier",
                insert_columns=(
                    "tenant_id",
                    "person_id",
                    "source",
                    "source_id",
                    "provider",
                    "value",
                    "identifier_type",
                ),
                conflict_columns=("tenant_id", "provider", "value"),
                update_columns=(),
                dialect=self._dialect,
            )
            await self._execute_scoped(
                query,
                (tenant_id, person_id, source, source_id, provider, value, identifier_type),
                tenant_id=tenant_id,
            )
            return None

        value = _scoped_source_user_id_value(source, value)
        query = upsert_sql(
            table="person_identifier",
            insert_columns=(
                "tenant_id",
                "person_id",
                "source",
                "source_id",
                "provider",
                "value",
                "identifier_type",
            ),
            conflict_columns=("tenant_id", "source", "source_id"),
            update_columns=(),
            dialect=self._dialect,
        )
        await self._execute_scoped(
            query,
            (tenant_id, person_id, source, source_id, provider, value, identifier_type),
            tenant_id=tenant_id,
        )
        rows = await self._execute_scoped(
            """
            SELECT person_id
            FROM person_identifier
            WHERE tenant_id = %s
              AND source = %s
              AND source_id = %s
              AND provider = %s
            LIMIT 1
            """,
            (tenant_id, source, source_id, provider),
            tenant_id=tenant_id,
        )
        return str(rows[0]["person_id"]) if rows else None

    async def _insert_audit(
        self,
        *,
        tenant_id: str,
        entity_id: str,
        operation: str,
        before_json: dict[str, Any] | None,
        after_json: dict[str, Any] | None,
        source: str,
        source_id: str,
        source_ref: str | None,
        actor_user_id: str | None,
        metadata: dict[str, Any],
    ) -> int:
        return await self._execute_insert_scoped(
            """
            INSERT INTO entity_audit_log (
                tenant_id,
                entity_id,
                operation,
                before_json,
                after_json,
                source,
                source_id,
                source_ref,
                actor_user_id,
                metadata
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                tenant_id,
                entity_id,
                operation,
                _json_dumps(before_json),
                _json_dumps(after_json),
                source,
                source_id,
                source_ref,
                actor_user_id,
                _json_dumps(metadata),
            ),
            tenant_id=tenant_id,
        )

    async def _insert_audit_in_transaction(
        self,
        *,
        conn: object,
        cur: object,
        tenant_id: str,
        entity_id: str,
        operation: str,
        before_json: dict[str, Any] | None,
        after_json: dict[str, Any] | None,
        source: str,
        source_id: str,
        source_ref: str | None,
        actor_user_id: str | None,
        metadata: dict[str, Any],
    ) -> int | None:
        query = """
            INSERT INTO entity_audit_log (
                tenant_id,
                entity_id,
                operation,
                before_json,
                after_json,
                source,
                source_id,
                source_ref,
                actor_user_id,
                metadata
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        args = (
            tenant_id,
            entity_id,
            operation,
            _json_dumps(before_json),
            _json_dumps(after_json),
            source,
            source_id,
            source_ref,
            actor_user_id,
            _json_dumps(metadata),
        )
        if self._dialect == "postgres":
            pg_query = translate_placeholders(query, len(args))
            return await conn.fetchval(pg_query + " RETURNING id", *args)  # type: ignore[attr-defined]
        await cur.execute(query, args)  # type: ignore[attr-defined]
        await cur.execute("SELECT LAST_INSERT_ID() as id")  # type: ignore[attr-defined]
        row = await cur.fetchone()  # type: ignore[attr-defined]
        return int(row["id"]) if row else None

    async def _execute_scoped(
        self,
        query: str,
        args: tuple = (),
        *,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        if self._dialect != "postgres":
            return await self._execute(query, args)
        async with with_tenant(self._db, tenant_id) as conn:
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


def _json_dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _json_loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        return parsed if parsed is not None else default
    return default


def _row_to_person(row: dict[str, Any]) -> PersonEntity:
    aliases = _json_loads(row.get("aliases"), [])
    return PersonEntity(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        display_name=str(row["display_name"]),
        aliases=tuple(str(alias) for alias in aliases if alias),
        properties=_json_loads(row.get("properties"), {}),
        metadata=_json_loads(row.get("metadata"), {}),
    )


def _person_to_json(person: PersonEntity) -> dict[str, Any]:
    return {
        "id": person.id,
        "tenant_id": person.tenant_id,
        "display_name": person.display_name,
        "aliases": list(person.aliases),
        "properties": person.properties,
        "metadata": person.metadata,
    }


def _merged_aliases(existing: tuple[str, ...], incoming: tuple[str, ...]) -> tuple[str, ...]:
    merged: list[str] = []
    seen: set[str] = set()
    for alias in (*existing, *incoming):
        normalized = normalize_alias(alias)
        if normalized and normalized not in seen:
            seen.add(normalized)
            merged.append(normalized)
    return tuple(merged)


def _workspace_display_names(properties: dict[str, Any]) -> list[dict[str, str]]:
    identity = properties.get("identity")
    if not isinstance(identity, dict):
        return []
    workspaces = identity.get("workspace_display_names")
    if not isinstance(workspaces, list):
        return []
    return [workspace for workspace in workspaces if isinstance(workspace, dict)]


def _merged_properties(
    existing: dict[str, Any],
    record: PersonIdentityRecord,
) -> dict[str, Any]:
    properties = _merge_dicts(existing, record.properties)
    identity = properties.setdefault("identity", {})
    if not isinstance(identity, dict):
        identity = {}
        properties["identity"] = identity
    if record.workspace is not None:
        workspaces = identity.setdefault("workspace_display_names", [])
        if not isinstance(workspaces, list):
            workspaces = []
            identity["workspace_display_names"] = workspaces
        entry = {
            "workspace_key": record.workspace.workspace_key,
            "display_name_key": record.workspace.display_name_key,
        }
        if entry not in workspaces:
            workspaces.append(entry)
    return properties


def _merge_dicts(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    merged = dict(left)
    for key, value in right.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_dicts(merged[key], value)
        elif isinstance(value, list) and isinstance(merged.get(key), list):
            merged[key] = [*merged[key], *[item for item in value if item not in merged[key]]]
        else:
            merged[key] = value
    return merged


def _synthetic_source_id(record: PersonIdentityRecord, provider: str, value: str) -> str:
    return f"{record.source_user_id}:{provider}:{value}"


def _scoped_source_user_id_value(source: str, source_user_id: str) -> str:
    return f"{source}:{source_user_id}"


def _scoped_shared_mailbox_value(record: PersonIdentityRecord, email: str) -> str:
    return f"{record.source_name}:{record.source_user_id}:{email}"
