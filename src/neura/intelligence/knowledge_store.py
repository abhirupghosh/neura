"""Metadata-only knowledge-store inventory snapshots for Neura surfaces."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from neura.db.repositories.entity_read_repo import EntityReadRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.intelligence.status import CapabilityScope

KnowledgeStoreBucketKind = Literal["entity_type", "source"]
KNOWLEDGE_STORE_GROUP_LIMIT = 100


@dataclass(frozen=True)
class KnowledgeStoreBucket:
    """One aggregate knowledge-store bucket without entity contents."""

    key: str
    label: str
    kind: KnowledgeStoreBucketKind
    scope: CapabilityScope
    total_entities: int
    dirty_entities: int
    latest_entity_at: str | None


@dataclass(frozen=True)
class KnowledgeStoreSnapshot:
    """Aggregate org knowledge metadata visible through Neura."""

    generated_at: datetime
    total_entities: int
    total_relationships: int
    total_facts: int
    dirty_entities: int
    latest_entity_at: str | None
    entity_types: tuple[KnowledgeStoreBucket, ...]
    sources: tuple[KnowledgeStoreBucket, ...]
    unavailable: tuple[str, ...] = ()


async def build_knowledge_store_snapshot(
    *,
    context: Any | None,
    tenant_id: str = DEFAULT_TENANT_ID,
    limit: int = KNOWLEDGE_STORE_GROUP_LIMIT,
) -> KnowledgeStoreSnapshot:
    """Build aggregate knowledge-store metadata without reading entity contents."""

    generated_at = datetime.now(UTC)
    repo = _entity_repo(context)
    method = getattr(repo, "knowledge_store_summary", None)
    if method is None:
        return _unavailable_snapshot(generated_at)

    bounded_limit = max(1, min(int(limit), 500))
    try:
        rows = await method(tenant_id=tenant_id, limit=bounded_limit)
    except Exception:
        return _unavailable_snapshot(generated_at)
    totals_row = await _totals_row(repo, tenant_id=tenant_id)

    entity_buckets: dict[str, KnowledgeStoreBucket] = {}
    source_buckets: dict[str, KnowledgeStoreBucket] = {}
    row_total_entities = 0
    row_dirty_entities = 0
    row_latest_entity_at: str | None = None

    for row in rows:
        row_total = _safe_int(row.get("total_entities"))
        row_dirty = min(_safe_int(row.get("dirty_entities")), row_total)
        row_latest = _safe_timestamp(row.get("latest_entity_at"))
        row_total_entities += row_total
        row_dirty_entities += row_dirty
        row_latest_entity_at = _max_timestamp(row_latest_entity_at, row_latest)

        entity_key = _entity_type_key(row.get("entity_type"))
        source_key = _source_key(row.get("source"))
        entity_buckets[entity_key] = _merge_bucket(
            existing=entity_buckets.get(entity_key),
            key=entity_key,
            label=_ENTITY_TYPE_LABELS[entity_key],
            kind="entity_type",
            total_entities=row_total,
            dirty_entities=row_dirty,
            latest_entity_at=row_latest,
        )
        source_buckets[source_key] = _merge_bucket(
            existing=source_buckets.get(source_key),
            key=source_key,
            label=_SOURCE_LABELS[source_key],
            kind="source",
            total_entities=row_total,
            dirty_entities=row_dirty,
            latest_entity_at=row_latest,
        )

    total_entities = _safe_int(totals_row.get("total_entities")) or row_total_entities
    dirty_entities = min(
        _safe_int(totals_row.get("dirty_entities")) or row_dirty_entities,
        total_entities,
    )
    latest_entity_at = _safe_timestamp(totals_row.get("latest_entity_at")) or row_latest_entity_at

    return KnowledgeStoreSnapshot(
        generated_at=generated_at,
        total_entities=total_entities,
        total_relationships=_safe_int(totals_row.get("total_relationships")),
        total_facts=_safe_int(totals_row.get("total_facts")),
        dirty_entities=dirty_entities,
        latest_entity_at=latest_entity_at,
        entity_types=tuple(_sorted_buckets(entity_buckets.values())[:bounded_limit]),
        sources=tuple(_sorted_buckets(source_buckets.values())[:bounded_limit]),
    )


def _entity_repo(context: Any | None) -> Any | None:
    repo = _ctx_value(context, "entity_read_repo")
    if repo is not None:
        return repo
    db_pool = _ctx_value(context, "db_pool")
    if db_pool is None:
        return None
    return EntityReadRepository(db_pool)


def _ctx_value(context: Any | None, name: str) -> Any | None:
    if context is None:
        return None
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


async def _totals_row(repo: Any, *, tenant_id: str) -> dict[str, Any]:
    method = getattr(repo, "knowledge_store_totals", None)
    if method is None:
        return {}
    try:
        row = await method(tenant_id=tenant_id)
    except Exception:
        return {}
    return row if isinstance(row, dict) else {}


def _unavailable_snapshot(generated_at: datetime) -> KnowledgeStoreSnapshot:
    return KnowledgeStoreSnapshot(
        generated_at=generated_at,
        total_entities=0,
        total_relationships=0,
        total_facts=0,
        dirty_entities=0,
        latest_entity_at=None,
        entity_types=(),
        sources=(),
        unavailable=("knowledge_entities",),
    )


def _merge_bucket(
    *,
    existing: KnowledgeStoreBucket | None,
    key: str,
    label: str,
    kind: KnowledgeStoreBucketKind,
    total_entities: int,
    dirty_entities: int,
    latest_entity_at: str | None,
) -> KnowledgeStoreBucket:
    if existing is None:
        return KnowledgeStoreBucket(
            key=key,
            label=label,
            kind=kind,
            scope="organization",
            total_entities=total_entities,
            dirty_entities=dirty_entities,
            latest_entity_at=latest_entity_at,
        )
    return KnowledgeStoreBucket(
        key=existing.key,
        label=existing.label,
        kind=existing.kind,
        scope=existing.scope,
        total_entities=existing.total_entities + total_entities,
        dirty_entities=existing.dirty_entities + dirty_entities,
        latest_entity_at=_max_timestamp(existing.latest_entity_at, latest_entity_at),
    )


def _sorted_buckets(values: Any) -> list[KnowledgeStoreBucket]:
    return sorted(
        values,
        key=lambda bucket: (-bucket.total_entities, bucket.label, bucket.key),
    )


def _entity_type_key(value: Any) -> str:
    rendered = str(value or "").strip().lower()
    return rendered if rendered in _ENTITY_TYPE_LABELS else "other"


def _source_key(value: Any) -> str:
    rendered = str(value or "").strip().lower()
    if not rendered:
        return "neura"
    return rendered if rendered in _SOURCE_LABELS else "other"


def _safe_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    return max(parsed, 0)


def _safe_timestamp(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return parsed.isoformat()
    rendered = str(value).strip()
    if not rendered or len(rendered) > 64:
        return None
    try:
        datetime.fromisoformat(rendered.replace("Z", "+00:00"))
    except ValueError:
        return None
    return rendered


def _max_timestamp(left: str | None, right: str | None) -> str | None:
    if left is None:
        return right
    if right is None:
        return left
    return left if _sort_timestamp(left) >= _sort_timestamp(right) else right


def _sort_timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


_ENTITY_TYPE_LABELS: dict[str, str] = {
    "artifact": "Artifacts",
    "decision": "Decisions",
    "meeting": "Meetings",
    "organization": "Organizations",
    "person": "People",
    "project": "Projects",
    "other": "Other entities",
}

_SOURCE_LABELS: dict[str, str] = {
    "github": "GitHub",
    "linear": "Linear",
    "neura": "Neura workspace",
    "notion": "Notion",
    "slack": "Slack",
    "teams": "Teams",
    "outlook_calendar": "Outlook calendar",
    "outlook_mailbox": "Outlook mailbox",
    "figma": "Figma",
    "railway": "Railway",
    "other": "Other sources",
}
