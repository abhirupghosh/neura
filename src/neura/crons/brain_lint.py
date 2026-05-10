"""Brain-lint cron for deterministic org-brain health findings."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Protocol

from neura.crons.harness import CronCheckpoint, CronJobResult, CronRunContext
from neura.identity.models import normalize_alias


@dataclass(frozen=True)
class AmbiguousReferenceLintRecord:
    id: int
    tenant_id: str
    reference_text: str
    candidate_entity_ids: tuple[str, ...]
    status: str = "open"


@dataclass(frozen=True)
class BrainLintEntityRecord:
    id: str
    tenant_id: str
    entity_type: str
    display_name: str
    aliases: tuple[str, ...] = ()
    compiled_truth_dirty: bool = False
    last_compiled_at: Any | None = None
    updated_at: Any | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TypedFactLintRecord:
    id: int
    tenant_id: str
    entity_id: str
    fact_key: str
    value: Any
    confidence: float
    source: str
    source_ref: str | None = None


@dataclass(frozen=True)
class LintFinding:
    finding_id: str
    tenant_id: str
    category: str
    severity: str
    message: str
    entity_id: str | None = None
    source_ref: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class BrainLintStore(Protocol):
    """Read/write seam for brain-lint inputs and findings."""

    async def list_open_ambiguous_references(
        self,
        *,
        tenant_id: str,
    ) -> tuple[AmbiguousReferenceLintRecord, ...]: ...

    async def list_entities_for_lint(
        self,
        *,
        tenant_id: str,
    ) -> tuple[BrainLintEntityRecord, ...]: ...

    async def list_typed_facts_for_lint(
        self,
        *,
        tenant_id: str,
    ) -> tuple[TypedFactLintRecord, ...]: ...

    async def record_lint_findings(self, findings: tuple[LintFinding, ...]) -> None: ...


class BrainLintJob:
    """Sweep org-brain tables for actionable maintenance findings."""

    name = "brain-lint"
    default_budget = 1000
    lease_ttl_seconds = 600

    def __init__(self, store: BrainLintStore, *, stale_days: int = 180) -> None:
        self._store = store
        self._stale_days = stale_days

    async def run(self, context: CronRunContext) -> CronJobResult:
        ambiguous = await self._store.list_open_ambiguous_references(
            tenant_id=context.tenant_id,
        )
        entities = await self._store.list_entities_for_lint(tenant_id=context.tenant_id)
        facts = await self._store.list_typed_facts_for_lint(tenant_id=context.tenant_id)

        candidate_findings = [
            *_ambiguous_reference_findings(context.tenant_id, ambiguous),
            *_identity_ambiguity_findings(context.tenant_id, entities),
            *_compiled_truth_findings(context.tenant_id, entities, context, self._stale_days),
            *_missing_alias_findings(context.tenant_id, entities),
            *_typed_fact_contradiction_findings(context.tenant_id, facts),
        ]

        findings: list[LintFinding] = []
        for finding in candidate_findings:
            if not context.consume_budget():
                break
            is_new = await context.claim_idempotency_key(
                f"brain-lint:{finding.finding_id}",
                {"category": finding.category, "entity_id": finding.entity_id},
            )
            if is_new:
                findings.append(finding)
        finding_tuple = tuple(findings)
        if finding_tuple:
            await self._store.record_lint_findings(finding_tuple)
        return CronJobResult(
            processed=len(candidate_findings),
            news_count=len(finding_tuple),
            findings=finding_tuple,
            checkpoint=CronCheckpoint(state={"last_linted_at": context.now.isoformat()}),
        )


def _ambiguous_reference_findings(
    tenant_id: str,
    records: tuple[AmbiguousReferenceLintRecord, ...],
) -> list[LintFinding]:
    findings: list[LintFinding] = []
    for record in records:
        if record.status != "open":
            continue
        findings.append(
            LintFinding(
                finding_id=f"ambiguous-reference:{record.id}",
                tenant_id=tenant_id,
                category="ambiguous_reference",
                severity="warning",
                message=(
                    f"Reference '{record.reference_text}' has "
                    f"{len(record.candidate_entity_ids)} candidate entities."
                ),
                metadata={"candidate_entity_ids": list(record.candidate_entity_ids)},
            )
        )
    return findings


def _identity_ambiguity_findings(
    tenant_id: str,
    entities: tuple[BrainLintEntityRecord, ...],
) -> list[LintFinding]:
    by_name: dict[tuple[str, str], list[BrainLintEntityRecord]] = defaultdict(list)
    for entity in entities:
        if entity.entity_type not in {"person", "organization"}:
            continue
        normalized = normalize_alias(entity.display_name)
        if normalized:
            by_name[(entity.entity_type, normalized)].append(entity)

    findings: list[LintFinding] = []
    for (entity_type, normalized), matches in by_name.items():
        if len(matches) < 2:
            continue
        findings.append(
            LintFinding(
                finding_id=f"identity-ambiguity:{entity_type}:{normalized}",
                tenant_id=tenant_id,
                category="identity_ambiguity",
                severity="warning",
                message=f"{len(matches)} {entity_type} entities share display name '{normalized}'.",
                metadata={"entity_ids": [entity.id for entity in matches]},
            )
        )
    return findings


def _compiled_truth_findings(
    tenant_id: str,
    entities: tuple[BrainLintEntityRecord, ...],
    context: CronRunContext,
    stale_days: int,
) -> list[LintFinding]:
    stale_before = context.now - timedelta(days=stale_days)
    findings: list[LintFinding] = []
    for entity in entities:
        stale = entity.last_compiled_at is None or entity.last_compiled_at < stale_before
        if not entity.compiled_truth_dirty and not stale:
            continue
        findings.append(
            LintFinding(
                finding_id=f"compiled-truth-stale:{entity.id}",
                tenant_id=tenant_id,
                category="stale_compiled_truth",
                severity="warning" if entity.compiled_truth_dirty else "info",
                message=f"Compiled truth for {entity.display_name} needs refresh.",
                entity_id=entity.id,
                metadata={
                    "compiled_truth_dirty": entity.compiled_truth_dirty,
                    "last_compiled_at": (
                        entity.last_compiled_at.isoformat()
                        if entity.last_compiled_at is not None
                        else None
                    ),
                },
            )
        )
    return findings


def _missing_alias_findings(
    tenant_id: str,
    entities: tuple[BrainLintEntityRecord, ...],
) -> list[LintFinding]:
    findings: list[LintFinding] = []
    for entity in entities:
        if entity.entity_type not in {"person", "organization"}:
            continue
        normalized_aliases = {normalize_alias(alias) for alias in entity.aliases}
        if normalize_alias(entity.display_name) in normalized_aliases and entity.aliases:
            continue
        findings.append(
            LintFinding(
                finding_id=f"missing-alias:{entity.id}",
                tenant_id=tenant_id,
                category="missing_alias",
                severity="info",
                message=f"{entity.display_name} is missing a first-class alias entry.",
                entity_id=entity.id,
            )
        )
    return findings


def _typed_fact_contradiction_findings(
    tenant_id: str,
    facts: tuple[TypedFactLintRecord, ...],
) -> list[LintFinding]:
    grouped: dict[tuple[str, str], list[TypedFactLintRecord]] = defaultdict(list)
    for fact in facts:
        grouped[(fact.entity_id, fact.fact_key)].append(fact)

    findings: list[LintFinding] = []
    for (entity_id, fact_key), fact_group in grouped.items():
        by_value: dict[str, list[TypedFactLintRecord]] = defaultdict(list)
        for fact in fact_group:
            by_value[_canonical_json(fact.value)].append(fact)
        if len(by_value) < 2:
            continue
        findings.append(
            LintFinding(
                finding_id=f"typed-fact-contradiction:{entity_id}:{fact_key}",
                tenant_id=tenant_id,
                category="typed_fact_contradiction",
                severity="warning",
                message=f"Fact '{fact_key}' has {len(by_value)} conflicting values.",
                entity_id=entity_id,
                metadata={
                    "fact_key": fact_key,
                    "values": [
                        {
                            "value": json.loads(value),
                            "sources": [fact.source for fact in source_facts],
                        }
                        for value, source_facts in by_value.items()
                    ],
                },
            )
        )
    return findings


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
