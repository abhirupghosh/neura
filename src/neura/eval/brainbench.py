"""BrainBench-style retrieval evaluation for org-brain Phase 0."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from neura.retrieval.models import QueryContext, RetrievalChunk, RetrievalResponse, RetrievalSource
from neura.retrieval.pipeline import HybridRetrievalPipeline, clone_chunk_with_embedding
from neura.retrieval.providers import HashingEmbeddingProvider, InMemoryCandidateProvider


@dataclass(frozen=True)
class QrelCase:
    """One query with relevance and per-asker visibility labels."""

    query_id: str
    query: str
    asker_user_id: str
    tenant_id: str
    relevant: dict[str, int]
    candidates: tuple[RetrievalChunk, ...] = ()


@dataclass(frozen=True)
class EvalThresholds:
    """BrainBench gate thresholds."""

    precision_at_5: float = 0.45
    recall_at_5: float = 0.95
    leak_rate: float = 0.01


@dataclass(frozen=True)
class EvalMetrics:
    """Aggregate retrieval metrics."""

    precision_at_5: float
    recall_at_5: float
    mrr: float
    ndcg_at_5: float
    leak_rate: float
    query_count: int
    leak_count: int
    retrieved_count: int

    def as_dict(self) -> dict[str, float | int]:
        """Return stable JSON-serializable metric names."""
        return {
            "P@5": self.precision_at_5,
            "R@5": self.recall_at_5,
            "MRR": self.mrr,
            "nDCG@5": self.ndcg_at_5,
            "leak_rate": self.leak_rate,
            "query_count": self.query_count,
            "leak_count": self.leak_count,
            "retrieved_count": self.retrieved_count,
        }


def load_qrels(path: str | Path) -> tuple[QrelCase, ...]:
    """Load JSONL qrels with representative embedded candidate chunks."""
    cases: list[QrelCase] = []
    with Path(path).open() as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            raw = json.loads(line)
            cases.append(_parse_case(raw, line_number=line_number))
    return tuple(cases)


async def evaluate_cases(
    cases: tuple[QrelCase, ...],
    *,
    k: int = 5,
    enforce_visibility: bool = True,
) -> EvalMetrics:
    """Evaluate fixture-backed retrieval over qrel cases."""
    precision_total = 0.0
    recall_total = 0.0
    rr_total = 0.0
    ndcg_total = 0.0
    leak_count = 0
    retrieved_count = 0

    for case in cases:
        response = await _retrieve_case(case, k=k, enforce_visibility=enforce_visibility)
        result_ids = [candidate.chunk.chunk_id for candidate in response.results[:k]]
        precision_total += precision_at_k(result_ids, case.relevant, k=k)
        recall_total += recall_at_k(result_ids, case.relevant, k=k)
        rr_total += reciprocal_rank(result_ids, case.relevant)
        ndcg_total += ndcg_at_k(result_ids, case.relevant, k=k)
        retrieved_count += len(response.results[:k])
        leak_count += sum(
            1
            for candidate in response.results[:k]
            if not candidate.chunk.is_visible_to(case.asker_user_id)
        )

    query_count = len(cases)
    if query_count == 0:
        return EvalMetrics(0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0)
    return EvalMetrics(
        precision_at_5=precision_total / query_count,
        recall_at_5=recall_total / query_count,
        mrr=rr_total / query_count,
        ndcg_at_5=ndcg_total / query_count,
        leak_rate=leak_count / retrieved_count if retrieved_count else 0.0,
        query_count=query_count,
        leak_count=leak_count,
        retrieved_count=retrieved_count,
    )


def precision_at_k(result_ids: list[str], relevant: dict[str, int], *, k: int) -> float:
    """Compute precision@k."""
    if k <= 0:
        return 0.0
    return sum(1 for chunk_id in result_ids[:k] if relevant.get(chunk_id, 0) > 0) / k


def recall_at_k(result_ids: list[str], relevant: dict[str, int], *, k: int) -> float:
    """Compute recall@k."""
    relevant_ids = {chunk_id for chunk_id, grade in relevant.items() if grade > 0}
    if not relevant_ids:
        return 0.0
    hits = sum(1 for chunk_id in result_ids[:k] if chunk_id in relevant_ids)
    return hits / len(relevant_ids)


def reciprocal_rank(result_ids: list[str], relevant: dict[str, int]) -> float:
    """Compute reciprocal rank of the first relevant result."""
    for index, chunk_id in enumerate(result_ids, start=1):
        if relevant.get(chunk_id, 0) > 0:
            return 1 / index
    return 0.0


def ndcg_at_k(result_ids: list[str], relevant: dict[str, int], *, k: int) -> float:
    """Compute graded nDCG@k."""
    dcg = _dcg([relevant.get(chunk_id, 0) for chunk_id in result_ids[:k]])
    ideal = _dcg(sorted((grade for grade in relevant.values() if grade > 0), reverse=True)[:k])
    if ideal == 0.0:
        return 0.0
    return dcg / ideal


def misses_thresholds(metrics: EvalMetrics, thresholds: EvalThresholds) -> list[str]:
    """Return names of thresholds that failed."""
    misses: list[str] = []
    if metrics.precision_at_5 < thresholds.precision_at_5:
        misses.append("P@5")
    if metrics.recall_at_5 < thresholds.recall_at_5:
        misses.append("R@5")
    if metrics.leak_rate >= thresholds.leak_rate:
        misses.append("leak_rate")
    return misses


async def _retrieve_case(case: QrelCase, *, k: int, enforce_visibility: bool) -> RetrievalResponse:
    embedder = HashingEmbeddingProvider()
    chunks = [
        clone_chunk_with_embedding(chunk, await embedder.embed(f"{chunk.path} {chunk.text}"))
        for chunk in case.candidates
    ]
    pipeline = HybridRetrievalPipeline(
        candidates=InMemoryCandidateProvider(chunks),
        embedder=embedder,
    )
    return await pipeline.retrieve(
        case.query,
        context=QueryContext(
            asker_user_id=case.asker_user_id,
            tenant_id=case.tenant_id,
            purpose="brainbench_eval",
            enforce_visibility=enforce_visibility,
        ),
        limit=k,
    )


def _dcg(grades: list[int]) -> float:
    return sum((2**grade - 1) / math.log2(index + 1) for index, grade in enumerate(grades, start=1))


def _parse_case(raw: dict[str, Any], *, line_number: int) -> QrelCase:
    try:
        relevant_raw = raw["relevant"]
        candidates_raw = raw.get("candidate_chunks", [])
        if not isinstance(relevant_raw, dict):
            raise TypeError("relevant must be an object")
        return QrelCase(
            query_id=str(raw["query_id"]),
            query=str(raw["query"]),
            asker_user_id=str(raw["asker_user_id"]),
            tenant_id=str(raw.get("tenant_id", "default")),
            relevant={str(key): int(value) for key, value in relevant_raw.items()},
            candidates=tuple(
                _parse_chunk(chunk, tenant_id=str(raw.get("tenant_id", "default")))
                for chunk in candidates_raw
            ),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid qrels line {line_number}: {exc}") from exc


def _parse_chunk(raw: dict[str, Any], *, tenant_id: str) -> RetrievalChunk:
    visible = raw.get("visible_to_user_ids", ["*"])
    source = str(raw.get("source", RetrievalSource.BULK))
    return RetrievalChunk(
        chunk_id=str(raw["chunk_id"]),
        page_id=str(raw.get("page_id", raw["chunk_id"])),
        text=str(raw.get("text", "")),
        source=source,
        path=str(raw.get("path", "")),
        tenant_id=str(raw.get("tenant_id", tenant_id)),
        entity_id=str(raw["entity_id"]) if raw.get("entity_id") is not None else None,
        source_acl_state_id=(
            int(raw["source_acl_state_id"]) if raw.get("source_acl_state_id") is not None else None
        ),
        visible_to_user_ids=frozenset(str(user_id) for user_id in visible),
        backlink_count=int(raw.get("backlink_count", 0)),
        is_compiled_truth=bool(raw.get("is_compiled_truth", False)),
        chunk_kind=str(raw.get("chunk_kind", "body")),
        metadata=dict(raw.get("metadata", {})),
    )
