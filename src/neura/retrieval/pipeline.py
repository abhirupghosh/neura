"""Hybrid org-brain retrieval pipeline."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import replace
from typing import Any

from neura.retrieval.models import (
    CandidateProvider,
    EmbeddingProvider,
    QueryContext,
    QueryExpander,
    RankedCandidate,
    RetrievalAuditPayload,
    RetrievalChunk,
    RetrievalQuery,
    RetrievalResponse,
    RetrievalSource,
)
from neura.retrieval.providers import (
    HashingEmbeddingProvider,
    NoopQueryExpander,
    RuleBasedIntentClassifier,
    cosine_similarity,
)

RRF_K = 60
DEFAULT_HARD_EXCLUDES = ("test/", "archive/", "attachments/", ".raw/")
_SPACE_RE = re.compile(r"\s+")


class HybridRetrievalPipeline:
    """Foundation primitive for ACL-aware hybrid org-brain retrieval."""

    def __init__(
        self,
        *,
        candidates: CandidateProvider,
        classifier: RuleBasedIntentClassifier | None = None,
        expander: QueryExpander | None = None,
        embedder: EmbeddingProvider | None = None,
        hard_excludes: tuple[str, ...] = DEFAULT_HARD_EXCLUDES,
        rrf_k: int = RRF_K,
    ) -> None:
        self._candidates = candidates
        self._classifier = classifier or RuleBasedIntentClassifier()
        self._expander = expander or NoopQueryExpander()
        self._embedder = embedder or HashingEmbeddingProvider()
        self._hard_excludes = tuple(value.lower() for value in hard_excludes)
        self._rrf_k = rrf_k

    async def retrieve(
        self,
        query: str,
        *,
        context: QueryContext,
        limit: int = 5,
        candidate_limit: int = 50,
    ) -> RetrievalResponse:
        """Run intent routing, hybrid search, fusion, re-score, dedupe, and audit shaping."""
        intent = self._classifier.classify(query)
        expansions = await self._expander.expand(query, intent)
        if query not in expansions:
            expansions = (query, *expansions)
        query_embedding = await self._embedder.embed(query)
        retrieval_query = RetrievalQuery(
            text=query,
            intent=intent,
            expansions=tuple(dict.fromkeys(expansions)),
            embedding=query_embedding,
        )

        fused: dict[str, RankedCandidate] = {}
        excluded: set[str] = set()
        for expansion in retrieval_query.expansions:
            expansion_embedding = await self._embedder.embed(expansion)
            vector = await self._candidates.vector_search(
                expansion,
                expansion_embedding,
                context=context,
                intent=intent,
                limit=candidate_limit,
            )
            keyword = await self._candidates.keyword_search(
                expansion,
                context=context,
                intent=intent,
                limit=candidate_limit,
            )
            for source_name, ranked_chunks in (("vector", vector), ("keyword", keyword)):
                for rank, chunk in enumerate(ranked_chunks, start=1):
                    if self._is_hard_excluded(chunk):
                        excluded.add(chunk.chunk_id)
                        continue
                    if chunk.tenant_id != context.tenant_id:
                        excluded.add(chunk.chunk_id)
                        continue
                    visible = chunk.is_visible_to(context.asker_user_id)
                    if context.enforce_visibility and not visible:
                        excluded.add(chunk.chunk_id)
                        continue
                    self._merge_candidate(
                        fused,
                        chunk=chunk,
                        rank=rank,
                        source_name=source_name,
                        query_embedding=query_embedding,
                        visible=visible,
                    )

        ranked = self._dedupe(sorted(fused.values(), key=_rank_sort_key), limit=limit)
        audit_payload = self._audit_payload(
            query=retrieval_query,
            context=context,
            results=ranked,
            excluded_chunk_ids=tuple(sorted(excluded)),
        )
        return RetrievalResponse(
            query=retrieval_query,
            results=tuple(ranked),
            excluded_chunk_ids=tuple(sorted(excluded)),
            audit_payload=audit_payload,
        )

    def _merge_candidate(
        self,
        fused: dict[str, RankedCandidate],
        *,
        chunk: RetrievalChunk,
        rank: int,
        source_name: str,
        query_embedding: tuple[float, ...],
        visible: bool,
    ) -> None:
        rrf_score = 1 / (self._rrf_k + rank)
        existing = fused.get(chunk.chunk_id)
        existing_features: dict[str, Any] = dict(existing.rank_features) if existing else {}
        source_ranks = dict(existing_features.get("source_ranks", {}))
        best_rank = source_ranks.get(source_name)
        source_ranks[source_name] = rank if best_rank is None else min(best_rank, rank)
        existing_features["source_ranks"] = source_ranks

        base_rrf = existing.rrf_score if existing else 0.0
        candidate = self._score_candidate(
            chunk,
            rrf_score=base_rrf + rrf_score,
            query_embedding=query_embedding,
            visible=visible,
            features=existing_features,
        )
        fused[chunk.chunk_id] = candidate

    def _score_candidate(
        self,
        chunk: RetrievalChunk,
        *,
        rrf_score: float,
        query_embedding: tuple[float, ...],
        visible: bool,
        features: dict[str, Any],
    ) -> RankedCandidate:
        cosine_score = cosine_similarity(query_embedding, chunk.embedding)
        source_boost = _source_boost(chunk)
        compiled_truth_boost = 0.18 if chunk.is_compiled_truth else 0.0
        backlink_boost = min(math.log1p(max(chunk.backlink_count, 0)) * 0.025, 0.15)
        final_score = rrf_score + (cosine_score * 0.2) + source_boost
        final_score += compiled_truth_boost + backlink_boost
        return RankedCandidate(
            chunk=chunk,
            final_score=final_score,
            rrf_score=rrf_score,
            cosine_score=cosine_score,
            source_boost=source_boost,
            compiled_truth_boost=compiled_truth_boost,
            backlink_boost=backlink_boost,
            visibility_allowed=visible,
            rank_features=features,
        )

    def _dedupe(self, candidates: list[RankedCandidate], *, limit: int) -> list[RankedCandidate]:
        seen_chunk_ids: set[str] = set()
        seen_fingerprints: set[str] = set()
        seen_page_kind: set[tuple[str, str]] = set()
        compiled_truth_pages: set[str] = set()
        deduped: list[RankedCandidate] = []

        for candidate in candidates:
            chunk = candidate.chunk
            fingerprint = _fingerprint(chunk.text)
            page_kind = (chunk.page_id, chunk.chunk_kind)
            if chunk.chunk_id in seen_chunk_ids:
                continue
            if fingerprint in seen_fingerprints:
                continue
            if page_kind in seen_page_kind and not chunk.is_compiled_truth:
                continue
            if chunk.is_compiled_truth and chunk.page_id in compiled_truth_pages:
                continue

            seen_chunk_ids.add(chunk.chunk_id)
            seen_fingerprints.add(fingerprint)
            seen_page_kind.add(page_kind)
            if chunk.is_compiled_truth:
                compiled_truth_pages.add(chunk.page_id)
            deduped.append(candidate)
            if len(deduped) >= limit:
                break
        return deduped

    def _is_hard_excluded(self, chunk: RetrievalChunk) -> bool:
        path = chunk.path.lower()
        return any(pattern in path for pattern in self._hard_excludes)

    def _audit_payload(
        self,
        *,
        query: RetrievalQuery,
        context: QueryContext,
        results: list[RankedCandidate],
        excluded_chunk_ids: tuple[str, ...],
    ) -> RetrievalAuditPayload:
        chunks = [candidate.chunk for candidate in results]
        return RetrievalAuditPayload(
            tenant_id=context.tenant_id,
            asker_user_id=context.asker_user_id,
            asker_tenant_id=context.tenant_id,
            query_text=query.text,
            retrieved_chunk_ids=tuple(chunk.chunk_id for chunk in chunks),
            retrieved_page_ids=tuple(dict.fromkeys(chunk.page_id for chunk in chunks)),
            retrieved_entity_ids=tuple(
                dict.fromkeys(chunk.entity_id for chunk in chunks if chunk.entity_id)
            ),
            source_acl_state_ids=tuple(
                dict.fromkeys(
                    chunk.source_acl_state_id
                    for chunk in chunks
                    if chunk.source_acl_state_id is not None
                )
            ),
            purpose=context.purpose,
            metadata={
                "intent": query.intent.value,
                "expansions": list(query.expansions),
                "excluded_chunk_ids": list(excluded_chunk_ids),
                "ranked": [
                    {
                        "chunk_id": candidate.chunk.chunk_id,
                        "score": candidate.final_score,
                        "rrf_score": candidate.rrf_score,
                        "cosine_score": candidate.cosine_score,
                        "source_boost": candidate.source_boost,
                        "compiled_truth_boost": candidate.compiled_truth_boost,
                        "backlink_boost": candidate.backlink_boost,
                        "visibility_allowed": candidate.visibility_allowed,
                        "source_ranks": candidate.rank_features.get("source_ranks", {}),
                    }
                    for candidate in results
                ],
            },
        )


def _rank_sort_key(candidate: RankedCandidate) -> tuple[float, str]:
    return (-candidate.final_score, candidate.chunk.chunk_id)


def _fingerprint(text: str) -> str:
    normalized = _SPACE_RE.sub(" ", text.strip().lower())
    return hashlib.sha256(normalized.encode()).hexdigest()


def _source_boost(chunk: RetrievalChunk) -> float:
    source = str(chunk.source)
    if source == RetrievalSource.COMPILED_TRUTH:
        return 0.12
    if source == RetrievalSource.ENTITY_PAGE:
        return 0.1
    if source == RetrievalSource.TYPED_FACT:
        return 0.08
    if source in {
        RetrievalSource.DECISION,
        RetrievalSource.GITHUB,
        RetrievalSource.LINEAR,
        RetrievalSource.NOTION,
    }:
        return 0.04
    if source in {RetrievalSource.SLACK, RetrievalSource.EMAIL, RetrievalSource.BULK}:
        return 0.0
    return 0.02


def clone_chunk_with_embedding(
    chunk: RetrievalChunk,
    embedding: tuple[float, ...],
) -> RetrievalChunk:
    """Return a copy with an embedding. Useful for fixture builders."""
    return replace(chunk, embedding=embedding)
