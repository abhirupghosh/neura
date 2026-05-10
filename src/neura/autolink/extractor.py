"""Deterministic zero-LLM auto-link extraction for org-brain content."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from neura.autolink.models import (
    AmbiguousReference,
    AutoLinkEntity,
    AutoLinkExtraction,
    AutoLinkResult,
    AutoLinkSource,
    AutoLinkStore,
    EdgeType,
    EntityType,
    ExtractedEdge,
    ExtractedReference,
)
from neura.identity.models import normalize_alias

CODE_FENCE_RE = re.compile(r"(^|\n)(`{3,}|~{3,})[\s\S]*?(\n\2)(?=\n|$)", re.MULTILINE)
MARKDOWN_LINK_RE = re.compile(r"(?<!!)\[([^\]\n]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
WIKI_LINK_RE = re.compile(r"\[\[([^\]|\n]+)(?:\|([^\]\n]+))?\]\]")
URL_RE = re.compile(r"https?://[^\s<>\])]+")

PREFIX_TO_ENTITY_TYPE: dict[str, EntityType] = {
    "person": EntityType.PERSON,
    "people": EntityType.PERSON,
    "organization": EntityType.ORGANIZATION,
    "organizations": EntityType.ORGANIZATION,
    "org": EntityType.ORGANIZATION,
    "orgs": EntityType.ORGANIZATION,
    "project": EntityType.PROJECT,
    "projects": EntityType.PROJECT,
    "meeting": EntityType.MEETING,
    "meetings": EntityType.MEETING,
    "decision": EntityType.DECISION,
    "decisions": EntityType.DECISION,
}
SLUG_PREFIXES = tuple(sorted(PREFIX_TO_ENTITY_TYPE, key=len, reverse=True))
BARE_SLUG_RE = re.compile(
    rf"(?<![\w/.-])/?(?:{'|'.join(re.escape(prefix) for prefix in SLUG_PREFIXES)})/"
    r"[a-z0-9][a-z0-9-]*(?![\w/-])",
    re.IGNORECASE,
)
ROLE_AT_RE = re.compile(
    r"\b(?:ceo|cto|coo|cfo|founder|co[- ]?founder|engineer|designer|pm|"
    r"product manager|advisor|partner|investor|operator|head of [a-z ]{2,40}|"
    r"chief [a-z ]{2,40})\s+at\s+$",
    re.IGNORECASE,
)
FOUNDED_RE = re.compile(r"\b(?:co[- ]?founded|founded)\s+(?:the\s+)?$", re.IGNORECASE)
INVESTED_IN_RE = re.compile(r"\binvested\s+in\s+(?:the\s+)?$", re.IGNORECASE)
ADVISES_RE = re.compile(r"\badvises\s+(?:the\s+)?$", re.IGNORECASE)

CONTEXT_CHARS = 96
RELATION_WINDOW_CHARS = 90
MIN_TEXT_LABEL_CHARS = 3
TEXT_LABEL_KEYS = frozenset(
    {
        "alias",
        "aliases",
        "aka",
        "alternate_name",
        "alternate_names",
        "alternateNames",
        "known_as",
        "knownAs",
    }
)


@dataclass(frozen=True)
class _RawReference:
    text: str
    kind: str
    start: int
    end: int
    path: str | None = None


class AutoLinkExtractor:
    """Extract typed entity links using deterministic regexes only."""

    def __init__(self, store: AutoLinkStore) -> None:
        self._store = store

    async def process(self, content: str, *, source: AutoLinkSource) -> AutoLinkResult:
        """Extract links, reconcile stale source edges, and return persistence counts."""
        entities = await self._store.list_entities(tenant_id=source.tenant_id)
        extraction = self.extract(content, source=source, entities=entities)
        return await self._store.replace_source_links(source=source, extraction=extraction)

    def extract(
        self,
        content: str,
        *,
        source: AutoLinkSource,
        entities: tuple[AutoLinkEntity, ...],
    ) -> AutoLinkExtraction:
        """Return deterministic references without writing to storage."""
        searchable = strip_code_fences(content)
        index = _EntityIndex(entities)
        raw_refs, masked_ranges = _extract_explicit_references(searchable)
        raw_refs.extend(_extract_text_references(searchable, index, masked_ranges))

        edge_refs: dict[tuple[str, str, EdgeType], list[ExtractedReference]] = defaultdict(list)
        ambiguous: dict[tuple[str, tuple[str, ...], str], AmbiguousReference] = {}

        for raw_ref in sorted(raw_refs, key=lambda ref: (ref.start, ref.end, ref.kind)):
            candidates = index.resolve(raw_ref)
            if len(candidates) == 1:
                target = candidates[0]
                edge_type = _infer_edge_type(source, target, searchable, raw_ref.start)
                reference = ExtractedReference(
                    target_entity_id=target.id,
                    target_entity_type=target.entity_type,
                    edge_type=edge_type,
                    reference_text=raw_ref.text,
                    reference_kind=raw_ref.kind,
                    start=raw_ref.start,
                    end=raw_ref.end,
                    context_excerpt=_context_excerpt(searchable, raw_ref.start, raw_ref.end),
                )
                edge_refs[(source.source_entity_id, target.id, edge_type)].append(reference)
                continue

            if len(candidates) > 1:
                candidate_ids = tuple(candidate.id for candidate in candidates)
                key = (normalize_alias(raw_ref.text), candidate_ids, raw_ref.kind)
                ambiguous.setdefault(
                    key,
                    AmbiguousReference(
                        reference_text=raw_ref.text,
                        context_excerpt=_context_excerpt(searchable, raw_ref.start, raw_ref.end),
                        candidate_entity_ids=candidate_ids,
                        confidence_per_candidate={
                            candidate_id: 0.0 for candidate_id in candidate_ids
                        },
                        reference_kind=raw_ref.kind,
                        metadata={
                            "kind": "autolink",
                            "reason": "multiple_entity_matches",
                            "candidate_count": len(candidate_ids),
                        },
                    ),
                )

        return AutoLinkExtraction(
            edges=tuple(
                ExtractedEdge(
                    from_entity_id=from_entity_id,
                    to_entity_id=to_entity_id,
                    edge_type=edge_type,
                    references=tuple(references),
                )
                for (from_entity_id, to_entity_id, edge_type), references in edge_refs.items()
            ),
            ambiguous_references=tuple(ambiguous.values()),
        )


def strip_code_fences(content: str) -> str:
    """Remove fenced code while preserving string offsets for deterministic spans."""

    def replace(match: re.Match[str]) -> str:
        return " " * (match.end() - match.start())

    return CODE_FENCE_RE.sub(replace, content)


def ambiguity_rate_per_1000_events(ambiguous_count: int, event_count: int) -> float:
    """Normalize ambiguity volume to the Phase 0 spike metric."""
    if event_count <= 0:
        return 0.0
    return (ambiguous_count / event_count) * 1000.0


class _EntityIndex:
    def __init__(self, entities: tuple[AutoLinkEntity, ...]) -> None:
        self._by_path: dict[tuple[EntityType, str], list[AutoLinkEntity]] = defaultdict(list)
        self._by_label: dict[str, list[AutoLinkEntity]] = defaultdict(list)
        for entity in entities:
            self._by_path[(entity.entity_type, entity.slug.lower())].append(entity)
            for label in _entity_labels(entity):
                normalized = normalize_alias(label)
                if len(normalized) >= MIN_TEXT_LABEL_CHARS:
                    self._by_label[normalized].append(entity)

    @property
    def text_labels(self) -> tuple[str, ...]:
        return tuple(sorted(self._by_label, key=lambda label: (-len(label), label)))

    def resolve(self, ref: _RawReference) -> tuple[AutoLinkEntity, ...]:
        if ref.path:
            entity_type, slug = _entity_type_and_slug_from_path(ref.path)
            if entity_type is not None and slug:
                return tuple(_dedupe_entities(self._by_path.get((entity_type, slug.lower()), ())))
        return tuple(_dedupe_entities(self._by_label.get(normalize_alias(ref.text), ())))


def _extract_explicit_references(content: str) -> tuple[list[_RawReference], list[tuple[int, int]]]:
    refs: list[_RawReference] = []
    masked_ranges: list[tuple[int, int]] = []

    for match in MARKDOWN_LINK_RE.finditer(content):
        label, target = match.group(1), match.group(2)
        path = _path_from_link_target(target)
        if path is not None:
            refs.append(
                _RawReference(
                    text=label.strip(),
                    kind="markdown_link",
                    start=match.start(),
                    end=match.end(),
                    path=path,
                )
            )
            masked_ranges.append((match.start(), match.end()))

    for match in WIKI_LINK_RE.finditer(content):
        target, label = match.group(1), match.group(2)
        path = _path_from_link_target(target)
        if path is not None:
            refs.append(
                _RawReference(
                    text=(label or target).strip(),
                    kind="wikilink",
                    start=match.start(),
                    end=match.end(),
                    path=path,
                )
            )
            masked_ranges.append((match.start(), match.end()))

    for match in URL_RE.finditer(content):
        path = _path_from_link_target(match.group(0))
        if path is not None:
            refs.append(
                _RawReference(
                    text=match.group(0),
                    kind="url",
                    start=match.start(),
                    end=match.end(),
                    path=path,
                )
            )
            masked_ranges.append((match.start(), match.end()))

    for match in BARE_SLUG_RE.finditer(content):
        path = match.group(0)
        refs.append(
            _RawReference(
                text=path.strip("/"),
                kind="bare_slug",
                start=match.start(),
                end=match.end(),
                path=path,
            )
        )
        masked_ranges.append((match.start(), match.end()))

    return refs, _merge_ranges(masked_ranges)


def _extract_text_references(
    content: str,
    index: _EntityIndex,
    masked_ranges: list[tuple[int, int]],
) -> list[_RawReference]:
    refs: list[_RawReference] = []
    occupied = list(masked_ranges)
    for label in index.text_labels:
        pattern = re.compile(rf"(?<![\w-]){re.escape(label)}(?![\w-])", re.IGNORECASE)
        for match in pattern.finditer(content):
            if _overlaps_any(match.start(), match.end(), occupied):
                continue
            refs.append(
                _RawReference(
                    text=match.group(0),
                    kind="text",
                    start=match.start(),
                    end=match.end(),
                )
            )
            occupied.append((match.start(), match.end()))
    return refs


def _infer_edge_type(
    source: AutoLinkSource,
    target: AutoLinkEntity,
    content: str,
    ref_start: int,
) -> EdgeType:
    if source.source_entity_type == EntityType.MEETING and target.entity_type == EntityType.PERSON:
        return EdgeType.ATTENDED

    before = content[max(0, ref_start - RELATION_WINDOW_CHARS) : ref_start]
    if target.entity_type in {EntityType.ORGANIZATION, EntityType.PROJECT}:
        if FOUNDED_RE.search(before):
            return EdgeType.FOUNDED
        if INVESTED_IN_RE.search(before):
            return EdgeType.INVESTED_IN
        if ADVISES_RE.search(before):
            return EdgeType.ADVISES
        if target.entity_type == EntityType.ORGANIZATION and ROLE_AT_RE.search(before):
            return EdgeType.WORKS_AT

    return EdgeType.MENTIONS


def _path_from_link_target(target: str) -> str | None:
    parsed = urlparse(target)
    path = parsed.path if parsed.scheme and parsed.netloc else target
    entity_type, slug = _entity_type_and_slug_from_path(path)
    if entity_type is None or not slug:
        return None
    return f"{entity_type.value}/{slug}"


def _entity_type_and_slug_from_path(path: str) -> tuple[EntityType | None, str | None]:
    clean_path = path.strip().split("#", 1)[0].split("?", 1)[0].strip("/")
    parts = [part for part in clean_path.split("/") if part]
    for index, part in enumerate(parts[:-1]):
        entity_type = PREFIX_TO_ENTITY_TYPE.get(part.lower())
        if entity_type is not None:
            return entity_type, parts[index + 1]
    return None, None


def _entity_labels(entity: AutoLinkEntity) -> set[str]:
    labels = {entity.display_name, *entity.aliases}
    labels.update(_property_aliases(entity.properties))
    return {label.strip() for label in labels if label and label.strip()}


def _property_aliases(value: Any) -> set[str]:
    aliases: set[str] = set()
    if isinstance(value, dict):
        for key, nested in value.items():
            if key in TEXT_LABEL_KEYS:
                aliases.update(_string_values(nested))
            elif isinstance(nested, dict):
                aliases.update(_property_aliases(nested))
    return aliases


def _string_values(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value}
    if isinstance(value, list | tuple | set):
        return {item for nested in value for item in _string_values(nested)}
    return set()


def _context_excerpt(content: str, start: int, end: int) -> str:
    excerpt = content[max(0, start - CONTEXT_CHARS) : min(len(content), end + CONTEXT_CHARS)]
    return re.sub(r"\s+", " ", excerpt).strip()


def _dedupe_entities(entities: Any) -> list[AutoLinkEntity]:
    deduped: list[AutoLinkEntity] = []
    seen: set[str] = set()
    for entity in entities:
        if entity.id in seen:
            continue
        seen.add(entity.id)
        deduped.append(entity)
    return deduped


def _merge_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
            continue
        previous_start, previous_end = merged[-1]
        merged[-1] = (previous_start, max(previous_end, end))
    return merged


def _overlaps_any(start: int, end: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start < range_end and end > range_start for range_start, range_end in ranges)
