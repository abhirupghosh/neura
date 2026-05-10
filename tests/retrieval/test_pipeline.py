"""Tests for the org-brain hybrid retrieval pipeline."""

from __future__ import annotations

from neura.retrieval import QueryContext, RetrievalChunk, RetrievalSource
from neura.retrieval.pipeline import HybridRetrievalPipeline
from neura.retrieval.providers import FixtureCandidateProvider, RuleBasedIntentClassifier


def _chunk(
    chunk_id: str,
    *,
    page_id: str | None = None,
    text: str | None = None,
    source: RetrievalSource | str = RetrievalSource.BULK,
    path: str | None = None,
    visible_to: frozenset[str] = frozenset({"u1"}),
    is_compiled_truth: bool = False,
    backlink_count: int = 0,
    chunk_kind: str = "body",
) -> RetrievalChunk:
    return RetrievalChunk(
        chunk_id=chunk_id,
        page_id=page_id or f"page-{chunk_id}",
        text=text or f"{chunk_id} retrieval evidence",
        source=source,
        path=path or f"pages/{chunk_id}.md",
        visible_to_user_ids=visible_to,
        is_compiled_truth=is_compiled_truth,
        backlink_count=backlink_count,
        chunk_kind=chunk_kind,
        entity_id=f"entity-{chunk_id}",
        source_acl_state_id=7,
    )


class TestRuleBasedIntentClassifier:
    def test_classifies_entity_temporal_event_and_general_queries(self) -> None:
        classifier = RuleBasedIntentClassifier()

        assert classifier.classify("Who owns PR Companion?") == "entity"
        assert classifier.classify("When did the kickoff happen?") == "temporal"
        assert classifier.classify("Summarize the launch meeting") == "event"
        assert classifier.classify("Explain retrieval quality") == "general"


class TestHybridRetrievalPipeline:
    async def test_rrf_fuses_vector_and_keyword_rankings(self) -> None:
        chunks = {name: _chunk(name) for name in ("a", "b", "c")}
        provider = FixtureCandidateProvider(
            chunks,
            vector_rankings={"query": ("a", "b", "c")},
            keyword_rankings={"query": ("b", "c", "a")},
        )
        pipeline = HybridRetrievalPipeline(candidates=provider)

        response = await pipeline.retrieve(
            "query",
            context=QueryContext(asker_user_id="u1"),
            limit=3,
        )

        assert [candidate.chunk.chunk_id for candidate in response.results] == ["b", "a", "c"]
        assert response.results[0].rrf_score > response.results[1].rrf_score

    async def test_source_compiled_truth_and_backlink_boosts_affect_ranking(self) -> None:
        chunks = {
            "slack": _chunk("slack", source=RetrievalSource.SLACK),
            "compiled": _chunk(
                "compiled",
                source=RetrievalSource.COMPILED_TRUTH,
                is_compiled_truth=True,
                backlink_count=20,
                chunk_kind="compiled_truth",
            ),
        }
        provider = FixtureCandidateProvider(
            chunks,
            vector_rankings={"boost query": ("slack", "compiled")},
            keyword_rankings={"boost query": ("slack", "compiled")},
        )
        pipeline = HybridRetrievalPipeline(candidates=provider)

        response = await pipeline.retrieve(
            "boost query",
            context=QueryContext(asker_user_id="u1"),
            limit=2,
        )

        assert [candidate.chunk.chunk_id for candidate in response.results] == ["compiled", "slack"]
        assert response.results[0].compiled_truth_boost > 0
        assert response.results[0].backlink_boost > 0

    async def test_hard_excludes_and_visibility_filters_remove_unsafe_chunks(self) -> None:
        chunks = {
            "good": _chunk("good"),
            "test": _chunk("test", path="test/retrieval.md"),
            "archive": _chunk("archive", path="archive/retrieval.md"),
            "attachment": _chunk("attachment", path="attachments/retrieval.txt"),
            "raw": _chunk("raw", path=".raw/retrieval.json"),
            "private": _chunk("private", visible_to=frozenset({"u2"})),
        }
        ranking = tuple(chunks)
        provider = FixtureCandidateProvider(
            chunks,
            vector_rankings={"visibility query": ranking},
            keyword_rankings={"visibility query": ranking},
        )
        pipeline = HybridRetrievalPipeline(candidates=provider)

        response = await pipeline.retrieve(
            "visibility query",
            context=QueryContext(asker_user_id="u1"),
            limit=5,
        )

        assert [candidate.chunk.chunk_id for candidate in response.results] == ["good"]
        assert set(response.excluded_chunk_ids) == {
            "test",
            "archive",
            "attachment",
            "raw",
            "private",
        }

    async def test_dedupe_guarantees_one_compiled_truth_chunk_per_page(self) -> None:
        chunks = {
            "ct-a": _chunk(
                "ct-a",
                page_id="page-1",
                source=RetrievalSource.COMPILED_TRUTH,
                is_compiled_truth=True,
                chunk_kind="compiled_truth",
            ),
            "ct-b": _chunk(
                "ct-b",
                page_id="page-1",
                source=RetrievalSource.COMPILED_TRUTH,
                is_compiled_truth=True,
                chunk_kind="compiled_truth",
            ),
            "body": _chunk("body", page_id="page-1", chunk_kind="body"),
        }
        provider = FixtureCandidateProvider(
            chunks,
            vector_rankings={"dedupe query": ("ct-a", "ct-b", "body")},
            keyword_rankings={"dedupe query": ("ct-a", "ct-b", "body")},
        )
        pipeline = HybridRetrievalPipeline(candidates=provider)

        response = await pipeline.retrieve(
            "dedupe query",
            context=QueryContext(asker_user_id="u1"),
            limit=5,
        )

        result_ids = [candidate.chunk.chunk_id for candidate in response.results]
        assert len({"ct-a", "ct-b"} & set(result_ids)) == 1
        assert "body" in result_ids

    async def test_audit_payload_contains_visibility_and_ranking_shape(self) -> None:
        chunks = {"good": _chunk("good", page_id="page-good")}
        provider = FixtureCandidateProvider(
            chunks,
            vector_rankings={"audit query": ("good",)},
            keyword_rankings={"audit query": ("good",)},
        )
        pipeline = HybridRetrievalPipeline(candidates=provider)

        response = await pipeline.retrieve(
            "audit query",
            context=QueryContext(asker_user_id="u1", purpose="unit-test"),
            limit=1,
        )

        payload = response.audit_payload
        assert payload.asker_user_id == "u1"
        assert payload.query_text == "audit query"
        assert payload.retrieved_chunk_ids == ("good",)
        assert payload.retrieved_page_ids == ("page-good",)
        assert payload.retrieved_entity_ids == ("entity-good",)
        assert payload.source_acl_state_ids == (7,)
        assert payload.metadata["ranked"][0]["visibility_allowed"] is True
        assert payload.metadata["intent"] == "general"
