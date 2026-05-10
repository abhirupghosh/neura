"""Deterministic provider implementations for org-brain retrieval tests and CLI evals."""

from __future__ import annotations

import math
import re
from collections import Counter

from neura.retrieval.models import QueryContext, RetrievalChunk, RetrievalIntent

TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> tuple[str, ...]:
    """Return normalized alphanumeric tokens."""
    return tuple(TOKEN_RE.findall(text.lower()))


def cosine_similarity(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    """Return cosine similarity for unequal-length vectors."""
    if not left or not right:
        return 0.0
    size = max(len(left), len(right))
    left_padded = (*left, *((0.0,) * (size - len(left))))
    right_padded = (*right, *((0.0,) * (size - len(right))))
    dot = sum(a * b for a, b in zip(left_padded, right_padded, strict=True))
    left_norm = math.sqrt(sum(a * a for a in left_padded))
    right_norm = math.sqrt(sum(b * b for b in right_padded))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / (left_norm * right_norm)


class RuleBasedIntentClassifier:
    """Small deterministic classifier for Phase 0 routing."""

    _TEMPORAL = {
        "before",
        "after",
        "when",
        "timeline",
        "recent",
        "latest",
        "last",
        "date",
        "q1",
        "q2",
        "q3",
        "q4",
    }
    _EVENT = {
        "meeting",
        "incident",
        "launch",
        "rollout",
        "shipped",
        "happened",
        "standup",
        "kickoff",
        "retro",
    }
    _ENTITY = {"who", "person", "people", "org", "organization", "company", "owner", "owns"}

    def classify(self, query: str) -> RetrievalIntent:
        """Classify query intent using conservative lexical rules."""
        tokens = set(tokenize(query))
        if tokens & self._TEMPORAL:
            return RetrievalIntent.TEMPORAL
        if tokens & self._EVENT:
            return RetrievalIntent.EVENT
        if tokens & self._ENTITY or "@" in query or "#" in query:
            return RetrievalIntent.ENTITY
        return RetrievalIntent.GENERAL


class NoopQueryExpander:
    """Default deterministic multi-query seam."""

    async def expand(self, query: str, intent: RetrievalIntent) -> tuple[str, ...]:
        del intent
        return (query,)


class StaticQueryExpander:
    """Fixture expander used by tests and offline eval fixtures."""

    def __init__(self, expansions: dict[str, tuple[str, ...]]) -> None:
        self._expansions = expansions

    async def expand(self, query: str, intent: RetrievalIntent) -> tuple[str, ...]:
        del intent
        return self._expansions.get(query, (query,))


class HashingEmbeddingProvider:
    """Deterministic bag-of-words embedding provider.

    This is intentionally not a production embedding model. It gives tests and
    fixture-backed evals a stable vector seam without network calls.
    """

    def __init__(self, dimensions: int = 32) -> None:
        self._dimensions = dimensions

    async def embed(self, text: str) -> tuple[float, ...]:
        vector = [0.0] * self._dimensions
        for token in tokenize(text):
            vector[sum(ord(char) for char in token) % self._dimensions] += 1.0
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            return tuple(vector)
        return tuple(value / norm for value in vector)


class InMemoryCandidateProvider:
    """In-memory vector and keyword candidate provider."""

    def __init__(self, chunks: list[RetrievalChunk]) -> None:
        self._chunks = chunks

    async def vector_search(
        self,
        query: str,
        embedding: tuple[float, ...],
        *,
        context: QueryContext,
        intent: RetrievalIntent,
        limit: int,
    ) -> list[RetrievalChunk]:
        del query, intent
        ranked = sorted(
            self._tenant_chunks(context),
            key=lambda chunk: (-cosine_similarity(embedding, chunk.embedding), chunk.chunk_id),
        )
        return ranked[:limit]

    async def keyword_search(
        self,
        query: str,
        *,
        context: QueryContext,
        intent: RetrievalIntent,
        limit: int,
    ) -> list[RetrievalChunk]:
        del intent
        query_counts = Counter(tokenize(query))
        ranked = sorted(
            self._tenant_chunks(context),
            key=lambda chunk: (-_keyword_score(query_counts, chunk), chunk.chunk_id),
        )
        return ranked[:limit]

    def _tenant_chunks(self, context: QueryContext) -> list[RetrievalChunk]:
        return [chunk for chunk in self._chunks if chunk.tenant_id == context.tenant_id]


class FixtureCandidateProvider:
    """Provider that returns caller-specified ranked lists for each query."""

    def __init__(
        self,
        chunks: dict[str, RetrievalChunk],
        *,
        vector_rankings: dict[str, tuple[str, ...]],
        keyword_rankings: dict[str, tuple[str, ...]],
    ) -> None:
        self._chunks = chunks
        self._vector_rankings = vector_rankings
        self._keyword_rankings = keyword_rankings

    async def vector_search(
        self,
        query: str,
        embedding: tuple[float, ...],
        *,
        context: QueryContext,
        intent: RetrievalIntent,
        limit: int,
    ) -> list[RetrievalChunk]:
        del embedding, context, intent
        return self._resolve(self._vector_rankings.get(query, ()), limit)

    async def keyword_search(
        self,
        query: str,
        *,
        context: QueryContext,
        intent: RetrievalIntent,
        limit: int,
    ) -> list[RetrievalChunk]:
        del context, intent
        return self._resolve(self._keyword_rankings.get(query, ()), limit)

    def _resolve(self, chunk_ids: tuple[str, ...], limit: int) -> list[RetrievalChunk]:
        return [self._chunks[chunk_id] for chunk_id in chunk_ids if chunk_id in self._chunks][
            :limit
        ]


def _keyword_score(query_counts: Counter[str], chunk: RetrievalChunk) -> float:
    if not query_counts:
        return 0.0
    chunk_counts = Counter(tokenize(f"{chunk.path} {chunk.text}"))
    overlap = sum(min(count, chunk_counts[token]) for token, count in query_counts.items())
    return overlap / sum(query_counts.values())
