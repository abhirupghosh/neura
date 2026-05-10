"""Typed contracts for the org-brain hybrid retrieval seam."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from neura.db.tenant_context import DEFAULT_TENANT_ID


class RetrievalIntent(StrEnum):
    """High-level query intents that can tune retrieval routing."""

    ENTITY = "entity"
    TEMPORAL = "temporal"
    EVENT = "event"
    GENERAL = "general"


class RetrievalSource(StrEnum):
    """Source classes used for deterministic source-aware ranking."""

    COMPILED_TRUTH = "compiled_truth"
    ENTITY_PAGE = "entity_page"
    TYPED_FACT = "typed_fact"
    DECISION = "decision"
    GITHUB = "github"
    LINEAR = "linear"
    NOTION = "notion"
    SLACK = "slack"
    EMAIL = "email"
    BULK = "bulk"


@dataclass(frozen=True)
class QueryContext:
    """Requester context needed for ACL-aware retrieval."""

    asker_user_id: str
    tenant_id: str = DEFAULT_TENANT_ID
    purpose: str | None = None
    enforce_visibility: bool = True


@dataclass(frozen=True)
class RetrievalQuery:
    """Classified and expanded query state."""

    text: str
    intent: RetrievalIntent
    expansions: tuple[str, ...]
    embedding: tuple[float, ...] = ()


@dataclass(frozen=True)
class RetrievalChunk:
    """A retrievable org-brain chunk with ranking and ACL metadata."""

    chunk_id: str
    page_id: str
    text: str
    source: RetrievalSource | str
    path: str
    tenant_id: str = DEFAULT_TENANT_ID
    entity_id: str | None = None
    source_acl_state_id: int | None = None
    visible_to_user_ids: frozenset[str] = frozenset({"*"})
    embedding: tuple[float, ...] = ()
    backlink_count: int = 0
    is_compiled_truth: bool = False
    chunk_kind: str = "body"
    metadata: dict[str, Any] = field(default_factory=dict)

    def is_visible_to(self, asker_user_id: str) -> bool:
        """Return whether this chunk is visible to the asker."""
        return "*" in self.visible_to_user_ids or asker_user_id in self.visible_to_user_ids


@dataclass(frozen=True)
class RankedCandidate:
    """A chunk with intermediate and final ranking scores."""

    chunk: RetrievalChunk
    final_score: float
    rrf_score: float = 0.0
    cosine_score: float = 0.0
    source_boost: float = 0.0
    compiled_truth_boost: float = 0.0
    backlink_boost: float = 0.0
    visibility_allowed: bool = True
    rank_features: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievalAuditPayload:
    """Serializable audit payload for ``retrieval_audit_log``."""

    tenant_id: str
    asker_user_id: str
    asker_tenant_id: str
    query_text: str
    retrieved_chunk_ids: tuple[str, ...]
    retrieved_page_ids: tuple[str, ...]
    retrieved_entity_ids: tuple[str, ...]
    source_acl_state_ids: tuple[int, ...]
    purpose: str | None
    metadata: dict[str, Any]


@dataclass(frozen=True)
class RetrievalResponse:
    """Returned retrieval result set plus audit data."""

    query: RetrievalQuery
    results: tuple[RankedCandidate, ...]
    excluded_chunk_ids: tuple[str, ...]
    audit_payload: RetrievalAuditPayload


class QueryExpander(Protocol):
    """Multi-query expansion seam."""

    async def expand(self, query: str, intent: RetrievalIntent) -> tuple[str, ...]: ...


class EmbeddingProvider(Protocol):
    """Embedding seam. Tests use deterministic local providers."""

    async def embed(self, text: str) -> tuple[float, ...]: ...


class CandidateProvider(Protocol):
    """Vector and keyword candidate provider seam."""

    async def vector_search(
        self,
        query: str,
        embedding: tuple[float, ...],
        *,
        context: QueryContext,
        intent: RetrievalIntent,
        limit: int,
    ) -> list[RetrievalChunk]: ...

    async def keyword_search(
        self,
        query: str,
        *,
        context: QueryContext,
        intent: RetrievalIntent,
        limit: int,
    ) -> list[RetrievalChunk]: ...
