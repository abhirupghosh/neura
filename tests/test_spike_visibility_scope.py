"""Phase 0 D11 spike regression: visibility_scope retrieval enforcement."""

from __future__ import annotations

from neura.retrieval import QueryContext, RetrievalChunk, RetrievalSource
from neura.retrieval.pipeline import HybridRetrievalPipeline
from neura.retrieval.providers import FixtureCandidateProvider


async def test_private_channel_edge_visible_to_member_and_invisible_to_non_member() -> None:
    """Assert the synthetic #X private channel edge cannot leak across users."""
    chunks = {
        "private-channel-x-edge": _chunk(
            "private-channel-x-edge",
            text="Private channel #X says Sapna is focused on the Phase 0 spike.",
            visible_to=frozenset({"user-a"}),
            source_acl_state_id=8801,
            visibility_scope="slack_channel:C-private-x",
        ),
        "workspace-summary": _chunk(
            "workspace-summary",
            text="Workspace summary says the Phase 0 spike is active.",
            visible_to=frozenset({"*"}),
            source_acl_state_id=8802,
            visibility_scope="workspace",
        ),
    }
    provider = FixtureCandidateProvider(
        chunks,
        vector_rankings={
            "phase 0 spike private channel": ("private-channel-x-edge", "workspace-summary")
        },
        keyword_rankings={
            "phase 0 spike private channel": ("private-channel-x-edge", "workspace-summary")
        },
    )
    pipeline = HybridRetrievalPipeline(candidates=provider)

    user_a = await pipeline.retrieve(
        "phase 0 spike private channel",
        context=QueryContext(asker_user_id="user-a", tenant_id="platform"),
        limit=2,
    )
    user_b = await pipeline.retrieve(
        "phase 0 spike private channel",
        context=QueryContext(asker_user_id="user-b", tenant_id="platform"),
        limit=2,
    )

    assert [candidate.chunk.chunk_id for candidate in user_a.results][0] == (
        "private-channel-x-edge"
    )
    assert "private-channel-x-edge" not in {
        candidate.chunk.chunk_id for candidate in user_b.results
    }
    assert "private-channel-x-edge" in user_b.excluded_chunk_ids
    assert user_a.results[0].chunk.metadata["visibility_scope"] == "slack_channel:C-private-x"


async def test_cross_tenant_candidate_is_rejected_even_when_provider_returns_it() -> None:
    """Candidate providers are not trusted as the only tenant isolation layer."""
    chunks = {
        "same-tenant-public": _chunk(
            "same-tenant-public",
            text="Workspace summary for the Neura tenant.",
            visible_to=frozenset({"*"}),
            source_acl_state_id=8803,
            visibility_scope="workspace",
            tenant_id="platform",
        ),
        "other-tenant-public": _chunk(
            "other-tenant-public",
            text="Workspace summary for another tenant.",
            visible_to=frozenset({"*"}),
            source_acl_state_id=8804,
            visibility_scope="workspace",
            tenant_id="other-tenant",
        ),
    }
    provider = FixtureCandidateProvider(
        chunks,
        vector_rankings={"workspace summary": ("other-tenant-public", "same-tenant-public")},
        keyword_rankings={"workspace summary": ("other-tenant-public", "same-tenant-public")},
    )
    pipeline = HybridRetrievalPipeline(candidates=provider)

    response = await pipeline.retrieve(
        "workspace summary",
        context=QueryContext(asker_user_id="user-a", tenant_id="platform"),
        limit=2,
    )

    assert [candidate.chunk.chunk_id for candidate in response.results] == ["same-tenant-public"]
    assert "other-tenant-public" in response.excluded_chunk_ids
    assert "other-tenant-public" not in response.audit_payload.retrieved_chunk_ids


def _chunk(
    chunk_id: str,
    *,
    text: str,
    visible_to: frozenset[str],
    source_acl_state_id: int,
    visibility_scope: str,
    tenant_id: str = "platform",
) -> RetrievalChunk:
    return RetrievalChunk(
        chunk_id=chunk_id,
        page_id=f"page-{chunk_id}",
        text=text,
        source=RetrievalSource.SLACK,
        path=f"slack/{visibility_scope}/{chunk_id}.md",
        tenant_id=tenant_id,
        entity_id=f"entity-{chunk_id}",
        source_acl_state_id=source_acl_state_id,
        visible_to_user_ids=visible_to,
        metadata={"visibility_scope": visibility_scope},
    )
