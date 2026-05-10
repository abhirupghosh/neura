"""Typed records for deterministic org-brain auto-link extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from neura.db.tenant_context import DEFAULT_TENANT_ID


class EntityType(StrEnum):
    """Org-brain entity types that auto-link can target."""

    PERSON = "person"
    ORGANIZATION = "organization"
    PROJECT = "project"
    MEETING = "meeting"
    DECISION = "decision"


class EdgeType(StrEnum):
    """Typed graph edges emitted by the deterministic cascade."""

    ATTENDED = "ATTENDED"
    FOUNDED = "FOUNDED"
    INVESTED_IN = "INVESTED_IN"
    ADVISES = "ADVISES"
    WORKS_AT = "WORKS_AT"
    MENTIONS = "MENTIONS"


@dataclass(frozen=True)
class AutoLinkEntity:
    """Subset of an org-brain entity row needed for deterministic linking."""

    id: str
    tenant_id: str
    entity_type: EntityType
    slug: str
    display_name: str
    aliases: tuple[str, ...] = ()
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AutoLinkSource:
    """Source document or event being scanned for entity references."""

    source_entity_id: str
    source_entity_type: EntityType
    source: str
    source_id: str
    tenant_id: str = DEFAULT_TENANT_ID
    source_ref: str | None = None
    asker_user_id: str | None = None


@dataclass(frozen=True)
class ExtractedReference:
    """Resolved, safe reference to one target entity."""

    target_entity_id: str
    target_entity_type: EntityType
    edge_type: EdgeType
    reference_text: str
    reference_kind: str
    start: int
    end: int
    context_excerpt: str


@dataclass(frozen=True)
class ExtractedEdge:
    """Deduplicated edge ready for persistence."""

    from_entity_id: str
    to_entity_id: str
    edge_type: EdgeType
    references: tuple[ExtractedReference, ...]


@dataclass(frozen=True)
class AmbiguousReference:
    """Reference that was intentionally not linked."""

    reference_text: str
    context_excerpt: str
    candidate_entity_ids: tuple[str, ...]
    confidence_per_candidate: dict[str, float]
    reference_kind: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AutoLinkExtraction:
    """Pure extraction result before repository reconciliation."""

    edges: tuple[ExtractedEdge, ...]
    ambiguous_references: tuple[AmbiguousReference, ...]


@dataclass(frozen=True)
class AutoLinkResult:
    """Persistence result after stale-link reconciliation."""

    edges_written: int
    edges_dropped: int
    ambiguous_references_written: int


class AutoLinkStore(Protocol):
    """Storage seam used by :class:`AutoLinkExtractor`."""

    async def list_entities(self, *, tenant_id: str) -> tuple[AutoLinkEntity, ...]: ...

    async def replace_source_links(
        self,
        *,
        source: AutoLinkSource,
        extraction: AutoLinkExtraction,
    ) -> AutoLinkResult: ...
