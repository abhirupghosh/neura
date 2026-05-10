"""Phase 0 D11 spike regression: hot projection query latency."""

from __future__ import annotations

import math
import time

from neura.retrieval import QueryContext, RetrievalChunk, RetrievalSource
from neura.retrieval.pipeline import HybridRetrievalPipeline, clone_chunk_with_embedding
from neura.retrieval.providers import HashingEmbeddingProvider, InMemoryCandidateProvider

HOT_QUERY_P95_THRESHOLD_MS = 500.0
SAMPLE_COUNT = 7


async def test_hot_projection_queries_stay_below_phase_0_p95_threshold() -> None:
    """Pin the Phase 0 500ms p95 gate with a deterministic local retrieval proxy."""
    chunks = await _build_projection_fixture()
    pipeline = HybridRetrievalPipeline(candidates=InMemoryCandidateProvider(chunks))
    context = QueryContext(asker_user_id="u-00", tenant_id="platform", purpose="spike_storage")

    query_expectations = {
        "18 month touchpoint projection owner blockers renewal": "hot-per-user",
        "org touchpoint timeline launch board decision": "hot-org-timeline",
        "cross source trace github linear slack notion decision": "hot-cross-source",
    }
    measured: dict[str, float] = {}

    for query, expected_prefix in query_expectations.items():
        p95_ms, result_ids = await _measure_query_p95_ms(pipeline, query, context)
        measured[query] = p95_ms
        assert any(chunk_id.startswith(expected_prefix) for chunk_id in result_ids)

    assert measured
    assert max(measured.values()) < HOT_QUERY_P95_THRESHOLD_MS


async def _measure_query_p95_ms(
    pipeline: HybridRetrievalPipeline,
    query: str,
    context: QueryContext,
) -> tuple[float, tuple[str, ...]]:
    await pipeline.retrieve(query, context=context, limit=5, candidate_limit=40)

    samples: list[float] = []
    result_ids: tuple[str, ...] = ()
    for _ in range(SAMPLE_COUNT):
        started = time.perf_counter()
        response = await pipeline.retrieve(query, context=context, limit=5, candidate_limit=40)
        samples.append((time.perf_counter() - started) * 1000)
        result_ids = tuple(candidate.chunk.chunk_id for candidate in response.results)
    return _p95(samples), result_ids


async def _build_projection_fixture() -> list[RetrievalChunk]:
    embedder = HashingEmbeddingProvider()
    chunks: list[RetrievalChunk] = [
        _chunk(
            "hot-per-user-compiled",
            text=(
                "Compiled truth for 18 month touchpoint projection: owner blockers renewal "
                "and customer risk for u-00."
            ),
            source=RetrievalSource.COMPILED_TRUTH,
            is_compiled_truth=True,
            backlink_count=32,
        ),
        _chunk(
            "hot-per-user-fact",
            text="Typed fact owner blockers renewal touchpoint evidence for the per user profile.",
            source=RetrievalSource.TYPED_FACT,
            backlink_count=20,
        ),
        _chunk(
            "hot-org-timeline-compiled",
            text="Org touchpoint timeline launch board decision and account follow-up sequence.",
            source=RetrievalSource.COMPILED_TRUTH,
            is_compiled_truth=True,
            backlink_count=28,
        ),
        _chunk(
            "hot-org-timeline-decision",
            text="Decision record for the org touchpoint timeline launch board.",
            source=RetrievalSource.DECISION,
            backlink_count=14,
        ),
        _chunk(
            "hot-cross-source-compiled",
            text=(
                "Cross source trace links GitHub PR, Linear ticket, Slack thread, Notion decision."
            ),
            source=RetrievalSource.COMPILED_TRUTH,
            is_compiled_truth=True,
            backlink_count=30,
        ),
        _chunk(
            "hot-cross-source-github",
            text="GitHub and Linear evidence in the four hop cross source trace.",
            source=RetrievalSource.GITHUB,
            backlink_count=10,
        ),
    ]
    for index in range(360):
        chunks.append(
            _chunk(
                f"decoy-{index:03d}",
                text=(
                    f"Background artifact {index} about onboarding notes, meeting summaries, "
                    "and unrelated customer context."
                ),
                source=RetrievalSource.BULK,
                visible_to=frozenset({"u-00", "u-01"}) if index % 3 else frozenset({"u-01"}),
            )
        )

    return [
        clone_chunk_with_embedding(chunk, await embedder.embed(f"{chunk.path} {chunk.text}"))
        for chunk in chunks
    ]


def _chunk(
    chunk_id: str,
    *,
    text: str,
    source: RetrievalSource,
    visible_to: frozenset[str] = frozenset({"u-00"}),
    is_compiled_truth: bool = False,
    backlink_count: int = 0,
) -> RetrievalChunk:
    return RetrievalChunk(
        chunk_id=chunk_id,
        page_id=f"page-{chunk_id}",
        text=text,
        source=source,
        path=f"synthetic/projection/{chunk_id}.md",
        tenant_id="platform",
        entity_id=f"entity-{chunk_id}",
        source_acl_state_id=900,
        visible_to_user_ids=visible_to,
        backlink_count=backlink_count,
        is_compiled_truth=is_compiled_truth,
        chunk_kind="compiled_truth" if is_compiled_truth else "body",
    )


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]
