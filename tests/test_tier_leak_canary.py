"""Poisoned canary coverage for personal-tier leakage into org projections."""

from __future__ import annotations

from datetime import UTC, datetime

from neura.crons import CronHarness, InMemoryCronStateStore, TierLeakCanaryJob
from neura.crons.harness import CronRunStatus
from neura.crons.tier_leak_canary import (
    PersonalCanaryRecord,
    ProjectionPayloadRecord,
    TierLeakAlert,
)


class FakeTierLeakStore:
    def __init__(
        self,
        *,
        entities_personal: tuple[PersonalCanaryRecord, ...],
        org_projection_cache: tuple[ProjectionPayloadRecord, ...],
    ) -> None:
        self.entities_personal = entities_personal
        self.org_projection_cache = org_projection_cache
        self.alerts: list[TierLeakAlert] = []

    async def list_personal_canaries(
        self,
        *,
        tenant_id: str,
    ) -> tuple[PersonalCanaryRecord, ...]:
        return tuple(canary for canary in self.entities_personal if canary.tenant_id == tenant_id)

    async def list_org_projection_payloads(
        self,
        *,
        tenant_id: str,
        cursor: str | None,
        limit: int,
    ) -> tuple[ProjectionPayloadRecord, ...]:
        candidates = [
            payload
            for payload in self.org_projection_cache
            if payload.tenant_id == tenant_id
            and (cursor is None or payload.projection_key > cursor)
        ]
        return tuple(candidates[:limit])

    async def record_tier_leak_alerts(self, alerts: tuple[TierLeakAlert, ...]) -> None:
        self.alerts.extend(alerts)


async def test_tier_leak_canary_alerts_on_poisoned_personal_row_id() -> None:
    poisoned_personal_row_id = "entities_personal:personal-canary-1"
    store = FakeTierLeakStore(
        entities_personal=(
            PersonalCanaryRecord(
                id=poisoned_personal_row_id,
                tenant_id="platform",
                owner_user_id="u-private",
                identifiers=("personal-only@example.test",),
                content_markers=("private birthday dinner",),
            ),
        ),
        org_projection_cache=(
            ProjectionPayloadRecord(
                projection_key="org-profile:platform",
                tenant_id="platform",
                tier="org",
                payload={
                    "compiled_truth": "Leaked private birthday dinner",
                    "source_entity_ids": [poisoned_personal_row_id],
                },
            ),
        ),
    )
    state = InMemoryCronStateStore()
    result = await CronHarness(state).run_once(
        TierLeakCanaryJob(store),
        now=datetime(2026, 5, 10, tzinfo=UTC),
    )

    assert result.status == CronRunStatus.COMPLETED
    assert result.news_count == 2
    assert poisoned_personal_row_id in {alert.personal_record_id for alert in result.alerts}
    assert {alert.projection_key for alert in result.alerts} == {"org-profile:platform"}
    assert {alert.marker_type for alert in result.alerts} == {"personal_record_id", "content"}
    assert store.alerts == list(result.alerts)


async def test_tier_leak_canary_is_silent_and_idempotent_when_repeated() -> None:
    store = FakeTierLeakStore(
        entities_personal=(
            PersonalCanaryRecord(
                id="personal-canary-1",
                tenant_id="platform",
                owner_user_id="u-private",
                identifiers=("personal-only@example.test",),
            ),
        ),
        org_projection_cache=(
            ProjectionPayloadRecord(
                projection_key="org-profile:platform",
                tenant_id="platform",
                tier="org",
                payload={"body": "personal-only@example.test"},
            ),
        ),
    )
    state = InMemoryCronStateStore()
    harness = CronHarness(state)
    job = TierLeakCanaryJob(store)

    first = await harness.run_once(job, now=datetime(2026, 5, 10, tzinfo=UTC))
    second = await harness.run_once(job, now=datetime(2026, 5, 10, 0, 1, tzinfo=UTC))

    assert first.news_count == 1
    assert second.news_count == 0
    assert second.notifications_suppressed is True
    assert len(store.alerts) == 1
