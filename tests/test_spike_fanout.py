"""Phase 0 D11 spike regression: fan-out invalidation and cold-cache rebuild."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from neura.retrieval import QueryContext, RetrievalChunk, RetrievalSource
from neura.retrieval.pipeline import HybridRetrievalPipeline, clone_chunk_with_embedding
from neura.retrieval.providers import HashingEmbeddingProvider, InMemoryCandidateProvider

COLD_CACHE_REBUILD_P95_THRESHOLD_MS = 2_000.0
AFFECTED_USER_COUNT = 30


@dataclass(frozen=True)
class ProjectionDependency:
    """Synthetic projection dependency row matching the Phase 0 fan-out contract."""

    projection_key: str
    user_id: str
    edge_id: str
    source_acl_state_id: int


async def test_hot_edge_fanout_rebuild_stays_below_phase_0_p95_threshold() -> None:
    """Measure a deterministic cold-cache rebuild proxy for each affected user."""
    affected_users = tuple(f"u-{index:02d}" for index in range(AFFECTED_USER_COUNT))
    dependencies = tuple(
        ProjectionDependency(
            projection_key=f"profile:{user_id}:org-brain",
            user_id=user_id,
            edge_id="edge-hot-general",
            source_acl_state_id=701,
        )
        for user_id in affected_users
    )
    store = SyntheticProjectionStore(dependencies)
    pipeline = HybridRetrievalPipeline(
        candidates=InMemoryCandidateProvider(await _build_fanout_chunks(affected_users))
    )

    users_to_rebuild = store.affected_users_for_edge("edge-hot-general")
    assert users_to_rebuild == affected_users

    samples: list[float] = []
    rebuilt: dict[str, tuple[str, ...]] = {}
    for user_id in users_to_rebuild:
        started = time.perf_counter()
        rebuilt[user_id] = await _rebuild_user_projection(pipeline, user_id)
        samples.append((time.perf_counter() - started) * 1000)

    assert _p95(samples) < COLD_CACHE_REBUILD_P95_THRESHOLD_MS
    assert all("edge-hot-general" in result_ids for result_ids in rebuilt.values())
    assert "private-control" in rebuilt["u-00"]
    assert "private-control" not in rebuilt["u-01"]


class SyntheticProjectionStore:
    """Minimal deterministic stand-in for projection_dependency fan-out lookups."""

    def __init__(self, dependencies: tuple[ProjectionDependency, ...]) -> None:
        self._dependencies = dependencies

    def affected_users_for_edge(self, edge_id: str) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(row.user_id for row in self._dependencies if row.edge_id == edge_id)
        )


async def _rebuild_user_projection(
    pipeline: HybridRetrievalPipeline,
    user_id: str,
) -> tuple[str, ...]:
    response = await pipeline.retrieve(
        "general launch blocker hot edge projection",
        context=QueryContext(
            asker_user_id=user_id,
            tenant_id="platform",
            purpose="spike_fanout_rebuild",
        ),
        limit=5,
        candidate_limit=80,
    )
    return tuple(candidate.chunk.chunk_id for candidate in response.results)


async def _build_fanout_chunks(user_ids: tuple[str, ...]) -> list[RetrievalChunk]:
    embedder = HashingEmbeddingProvider()
    chunks = [
        _chunk(
            "edge-hot-general",
            text=(
                "General channel hot edge about launch blocker and projection rebuild "
                "for all affected users."
            ),
            source=RetrievalSource.SLACK,
            visible_to=frozenset(user_ids),
            backlink_count=40,
        ),
        _chunk(
            "private-control",
            text="Private launch blocker detail visible only to u-00.",
            source=RetrievalSource.SLACK,
            visible_to=frozenset({"u-00"}),
            backlink_count=50,
        ),
    ]
    for index, user_id in enumerate(user_ids):
        chunks.append(
            _chunk(
                f"user-context-{index:02d}",
                text=f"Cold cache profile context for {user_id} and the launch projection.",
                source=RetrievalSource.TYPED_FACT,
                visible_to=frozenset({user_id}),
                backlink_count=3,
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
    visible_to: frozenset[str],
    backlink_count: int,
) -> RetrievalChunk:
    return RetrievalChunk(
        chunk_id=chunk_id,
        page_id=f"page-{chunk_id}",
        text=text,
        source=source,
        path=f"synthetic/fanout/{chunk_id}.md",
        tenant_id="platform",
        entity_id=f"entity-{chunk_id}",
        source_acl_state_id=701,
        visible_to_user_ids=visible_to,
        backlink_count=backlink_count,
    )


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]
