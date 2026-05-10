"""Tests for deterministic org-brain brain-lint findings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from neura.crons.brain_lint import (
    AmbiguousReferenceLintRecord,
    BrainLintEntityRecord,
    BrainLintJob,
    LintFinding,
    TypedFactLintRecord,
)
from neura.crons.harness import CronHarness, CronRunStatus, InMemoryCronStateStore


class FakeBrainLintStore:
    def __init__(
        self,
        *,
        ambiguous: tuple[AmbiguousReferenceLintRecord, ...] = (),
        entities: tuple[BrainLintEntityRecord, ...] = (),
        facts: tuple[TypedFactLintRecord, ...] = (),
    ) -> None:
        self.ambiguous = ambiguous
        self.entities = entities
        self.facts = facts
        self.findings: list[LintFinding] = []

    async def list_open_ambiguous_references(
        self,
        *,
        tenant_id: str,
    ) -> tuple[AmbiguousReferenceLintRecord, ...]:
        return tuple(row for row in self.ambiguous if row.tenant_id == tenant_id)

    async def list_entities_for_lint(
        self,
        *,
        tenant_id: str,
    ) -> tuple[BrainLintEntityRecord, ...]:
        return tuple(row for row in self.entities if row.tenant_id == tenant_id)

    async def list_typed_facts_for_lint(
        self,
        *,
        tenant_id: str,
    ) -> tuple[TypedFactLintRecord, ...]:
        return tuple(row for row in self.facts if row.tenant_id == tenant_id)

    async def record_lint_findings(self, findings: tuple[LintFinding, ...]) -> None:
        self.findings.extend(findings)


async def test_brain_lint_reports_actionable_findings() -> None:
    now = datetime(2026, 5, 10, tzinfo=UTC)
    store = FakeBrainLintStore(
        ambiguous=(
            AmbiguousReferenceLintRecord(
                id=1,
                tenant_id="platform",
                reference_text="Sapna",
                candidate_entity_ids=("p1", "p2"),
            ),
        ),
        entities=(
            BrainLintEntityRecord(
                id="p1",
                tenant_id="platform",
                entity_type="person",
                display_name="Sapna",
                aliases=(),
                compiled_truth_dirty=True,
                last_compiled_at=now - timedelta(days=200),
            ),
            BrainLintEntityRecord(
                id="p2",
                tenant_id="platform",
                entity_type="person",
                display_name="Sapna",
                aliases=("Sapna",),
                compiled_truth_dirty=False,
                last_compiled_at=now,
            ),
        ),
        facts=(
            TypedFactLintRecord(
                id=1,
                tenant_id="platform",
                entity_id="p1",
                fact_key="role",
                value={"title": "CEO"},
                confidence=0.9,
                source="linear",
            ),
            TypedFactLintRecord(
                id=2,
                tenant_id="platform",
                entity_id="p1",
                fact_key="role",
                value={"title": "CTO"},
                confidence=0.8,
                source="slack",
            ),
        ),
    )

    result = await CronHarness(InMemoryCronStateStore()).run_once(BrainLintJob(store), now=now)

    assert result.status == CronRunStatus.COMPLETED
    assert {finding.category for finding in result.findings} == {
        "ambiguous_reference",
        "identity_ambiguity",
        "stale_compiled_truth",
        "missing_alias",
        "typed_fact_contradiction",
    }
    assert store.findings == list(result.findings)


async def test_brain_lint_idempotency_suppresses_repeated_findings() -> None:
    now = datetime(2026, 5, 10, tzinfo=UTC)
    store = FakeBrainLintStore(
        ambiguous=(
            AmbiguousReferenceLintRecord(
                id=1,
                tenant_id="platform",
                reference_text="Sapna",
                candidate_entity_ids=("p1", "p2"),
            ),
        )
    )
    state = InMemoryCronStateStore()
    harness = CronHarness(state)
    job = BrainLintJob(store)

    first = await harness.run_once(job, now=now)
    second = await harness.run_once(job, now=now + timedelta(minutes=1))

    assert first.news_count == 1
    assert second.news_count == 0
    assert second.notifications_suppressed is True
    assert len(store.findings) == 1
