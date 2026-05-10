"""Tests for deterministic org-brain auto-link extraction."""

from __future__ import annotations

from dataclasses import replace

import pytest

from neura.autolink import (
    AutoLinkEntity,
    AutoLinkExtraction,
    AutoLinkExtractor,
    AutoLinkResult,
    AutoLinkSource,
    EdgeType,
    EntityType,
    ExtractedEdge,
    ambiguity_rate_per_1000_events,
)


class InMemoryAutoLinkStore:
    def __init__(self, entities: tuple[AutoLinkEntity, ...]) -> None:
        self.entities = entities
        self.edges: dict[tuple[str, str, str, str, str, EdgeType], ExtractedEdge] = {}
        self.ambiguous: list[dict[str, object]] = []

    async def list_entities(self, *, tenant_id: str) -> tuple[AutoLinkEntity, ...]:
        return tuple(entity for entity in self.entities if entity.tenant_id == tenant_id)

    async def replace_source_links(
        self,
        *,
        source: AutoLinkSource,
        extraction: AutoLinkExtraction,
    ) -> AutoLinkResult:
        source_key = (source.tenant_id, source.source, source.source_id)
        stale_keys = [
            key
            for key in self.edges
            if key[:3] == source_key
            and key[3] == source.source_entity_id
            and key[3:]
            not in {
                (edge.from_entity_id, edge.to_entity_id, edge.edge_type)
                for edge in extraction.edges
            }
        ]
        for key in stale_keys:
            del self.edges[key]

        existing_count = len(self.edges)
        for edge in extraction.edges:
            self.edges[
                (
                    source.tenant_id,
                    source.source,
                    source.source_id,
                    edge.from_entity_id,
                    edge.to_entity_id,
                    edge.edge_type,
                )
            ] = edge

        self.ambiguous = [
            row
            for row in self.ambiguous
            if (row["tenant_id"], row["source"], row["source_id"]) != source_key
        ]
        for reference in extraction.ambiguous_references:
            self.ambiguous.append(
                {
                    "tenant_id": source.tenant_id,
                    "source": source.source,
                    "source_id": source.source_id,
                    "reference_text": reference.reference_text,
                    "candidate_entity_ids": reference.candidate_entity_ids,
                }
            )

        return AutoLinkResult(
            edges_written=max(0, len(self.edges) - existing_count),
            edges_dropped=len(stale_keys),
            ambiguous_references_written=len(extraction.ambiguous_references),
        )


def entity(
    entity_id: str,
    entity_type: EntityType,
    slug: str,
    display_name: str,
    *,
    aliases: tuple[str, ...] = (),
    properties: dict[str, object] | None = None,
) -> AutoLinkEntity:
    return AutoLinkEntity(
        id=entity_id,
        tenant_id="platform",
        entity_type=entity_type,
        slug=slug,
        display_name=display_name,
        aliases=aliases,
        properties=properties or {},
    )


def source(
    entity_type: EntityType = EntityType.PROJECT,
    source_id: str = "doc-1",
) -> AutoLinkSource:
    return AutoLinkSource(
        source_entity_id=f"{entity_type.value}-source",
        source_entity_type=entity_type,
        source="notion",
        source_id=source_id,
        source_ref=f"https://neura.test/{source_id}",
    )


@pytest.mark.asyncio
async def test_extracts_supported_link_patterns_across_entity_types() -> None:
    entities = (
        entity("p1", EntityType.PERSON, "sapna-g", "Sapna G"),
        entity("o1", EntityType.ORGANIZATION, "platform", "Neura"),
        entity("pr1", EntityType.PROJECT, "org-brain", "Org Brain", aliases=("brain v1",)),
        entity(
            "m1",
            EntityType.MEETING,
            "kickoff",
            "Kickoff",
            properties={"aliases": ["Build kickoff"]},
        ),
        entity("d1", EntityType.DECISION, "ship-v1", "Ship v1"),
    )
    store = InMemoryAutoLinkStore(entities)
    extractor = AutoLinkExtractor(store)

    await extractor.process(
        """
        [Sapna](people/sapna-g) joined [[organizations/platform|Neura]].
        Bare project: projects/org-brain. URL: https://neura.test/decisions/ship-v1.
        Alias exact: Build kickoff. Property alias exact: brain v1.
        ```md
        people/sapna-g decisions/ship-v1
        ```
        """,
        source=source(),
    )

    targets = {edge.to_entity_id for edge in store.edges.values()}
    assert targets == {"p1", "o1", "pr1", "m1", "d1"}
    assert all(edge.edge_type == EdgeType.MENTIONS for edge in store.edges.values())


@pytest.mark.asyncio
async def test_typed_cascade_meeting_attended_and_relationship_edges() -> None:
    sapna = entity("p1", EntityType.PERSON, "sapna-g", "Sapna G")
    platform = entity("o1", EntityType.ORGANIZATION, "platform", "Neura")
    store = InMemoryAutoLinkStore((sapna, platform))
    extractor = AutoLinkExtractor(store)

    await extractor.process("Attendees: Sapna G", source=source(EntityType.MEETING, "meeting-1"))

    meeting_edges = list(store.edges.values())
    assert len(meeting_edges) == 1
    assert meeting_edges[0].edge_type == EdgeType.ATTENDED

    store = InMemoryAutoLinkStore((sapna, platform))
    extractor = AutoLinkExtractor(store)
    person_source = replace(source(EntityType.PERSON, "person-page"), source_entity_id="p1")
    await extractor.process(
        """
        Sapna founded Neura.
        Sapna invested in Neura.
        Sapna advises Neura.
        Sapna is CEO at Neura.
        """,
        source=person_source,
    )

    assert {edge.edge_type for edge in store.edges.values() if edge.to_entity_id == "o1"} == {
        EdgeType.FOUNDED,
        EdgeType.INVESTED_IN,
        EdgeType.ADVISES,
        EdgeType.WORKS_AT,
    }


@pytest.mark.asyncio
async def test_dedupes_same_source_target_edge_but_allows_multi_type_edges() -> None:
    store = InMemoryAutoLinkStore((entity("o1", EntityType.ORGANIZATION, "platform", "Neura"),))
    extractor = AutoLinkExtractor(store)
    person_source = replace(source(EntityType.PERSON), source_entity_id="p1")

    await extractor.process(
        "Sapna founded Neura, then founded Neura again, and advises Neura.",
        source=person_source,
    )

    edges = list(store.edges.values())
    assert len(edges) == 2
    founded = next(edge for edge in edges if edge.edge_type == EdgeType.FOUNDED)
    assert len(founded.references) == 2
    assert {edge.edge_type for edge in edges} == {EdgeType.FOUNDED, EdgeType.ADVISES}


@pytest.mark.asyncio
async def test_reprocess_drops_stale_source_edges_without_touching_other_sources() -> None:
    store = InMemoryAutoLinkStore(
        (
            entity("o1", EntityType.ORGANIZATION, "platform", "Neura"),
            entity("pr1", EntityType.PROJECT, "org-brain", "Org Brain"),
        )
    )
    extractor = AutoLinkExtractor(store)

    await extractor.process("Mentions Neura and Org Brain.", source=source(source_id="doc-1"))
    await extractor.process(
        "Other source still mentions Org Brain.", source=source(source_id="doc-2")
    )
    await extractor.process("Edited to keep only Neura.", source=source(source_id="doc-1"))

    doc_1_targets = {edge.to_entity_id for key, edge in store.edges.items() if key[2] == "doc-1"}
    doc_2_targets = {edge.to_entity_id for key, edge in store.edges.items() if key[2] == "doc-2"}
    assert doc_1_targets == {"o1"}
    assert doc_2_targets == {"pr1"}


@pytest.mark.asyncio
async def test_ambiguous_bare_text_writes_reference_instead_of_edge() -> None:
    store = InMemoryAutoLinkStore(
        (
            entity("p1", EntityType.PERSON, "sapna-g", "Sapna", aliases=("sapna",)),
            entity("p2", EntityType.PERSON, "sapna-r", "Sapna", aliases=("sapna",)),
        )
    )
    extractor = AutoLinkExtractor(store)

    await extractor.process("Sapna is focused on the Phase 0 spike.", source=source())

    assert store.edges == {}
    assert len(store.ambiguous) == 1
    assert store.ambiguous[0]["reference_text"] == "Sapna"
    assert store.ambiguous[0]["candidate_entity_ids"] == ("p1", "p2")
    assert ambiguity_rate_per_1000_events(1, 1000) == 1.0
    assert ambiguity_rate_per_1000_events(11, 100) == 110.0
