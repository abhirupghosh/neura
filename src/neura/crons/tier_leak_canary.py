"""Tier-leak canary cron for personal-to-org projection leaks."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

from neura.crons.harness import CronCheckpoint, CronJobResult, CronRunContext


@dataclass(frozen=True)
class PersonalCanaryRecord:
    """A known personal-tier row or marker that must not appear in org projections."""

    id: str
    tenant_id: str
    owner_user_id: str
    identifiers: tuple[str, ...] = ()
    content_markers: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProjectionPayloadRecord:
    """Projection/cache payload scanned by the canary."""

    projection_key: str
    tenant_id: str
    tier: str
    payload: Any
    user_id: str | None = None


@dataclass(frozen=True)
class TierLeakAlert:
    """Actionable canary alert for a leaked personal marker."""

    tenant_id: str
    projection_key: str
    personal_record_id: str
    marker: str
    marker_type: str
    severity: str = "critical"
    metadata: dict[str, Any] = field(default_factory=dict)


class TierLeakCanaryStore(Protocol):
    """Read seam for personal canaries and org-tier projection payloads."""

    async def list_personal_canaries(
        self,
        *,
        tenant_id: str,
    ) -> tuple[PersonalCanaryRecord, ...]: ...

    async def list_org_projection_payloads(
        self,
        *,
        tenant_id: str,
        cursor: str | None,
        limit: int,
    ) -> tuple[ProjectionPayloadRecord, ...]: ...

    async def record_tier_leak_alerts(self, alerts: tuple[TierLeakAlert, ...]) -> None: ...


class TierLeakCanaryJob:
    """Scan org-tier projections for tier=personal identifiers and content."""

    name = "tier-leak-canary"
    default_budget = 500
    lease_ttl_seconds = 300

    def __init__(self, store: TierLeakCanaryStore) -> None:
        self._store = store

    async def run(self, context: CronRunContext) -> CronJobResult:
        canaries = await self._store.list_personal_canaries(tenant_id=context.tenant_id)
        payloads = await self._store.list_org_projection_payloads(
            tenant_id=context.tenant_id,
            cursor=context.checkpoint.cursor,
            limit=context.budget.max_items + 1,
        )
        alerts: list[TierLeakAlert] = []
        last_cursor = context.checkpoint.cursor
        processed = 0
        for payload in payloads:
            if not context.consume_budget():
                break
            processed += 1
            last_cursor = payload.projection_key
            if payload.tier != "org":
                continue
            serialized = _stable_payload_text(payload.payload)
            for canary in canaries:
                for marker_type, marker in _canary_markers(canary):
                    if marker and marker in serialized:
                        idempotency_key = (
                            f"tier-leak:{payload.projection_key}:{canary.id}:{marker_type}:{marker}"
                        )
                        is_new = await context.claim_idempotency_key(
                            idempotency_key,
                            {
                                "projection_key": payload.projection_key,
                                "personal_record_id": canary.id,
                            },
                        )
                        if is_new:
                            alerts.append(
                                TierLeakAlert(
                                    tenant_id=context.tenant_id,
                                    projection_key=payload.projection_key,
                                    personal_record_id=canary.id,
                                    marker=marker,
                                    marker_type=marker_type,
                                    metadata={"user_id": payload.user_id},
                                )
                            )
        alert_tuple = tuple(alerts)
        if alert_tuple:
            await self._store.record_tier_leak_alerts(alert_tuple)
        return CronJobResult(
            processed=processed,
            news_count=len(alert_tuple),
            checkpoint=CronCheckpoint(cursor=last_cursor),
            alerts=alert_tuple,
        )


def _stable_payload_text(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))


def _canary_markers(record: PersonalCanaryRecord) -> tuple[tuple[str, str], ...]:
    markers: list[tuple[str, str]] = [("personal_record_id", record.id)]
    markers.extend(("identifier", value) for value in record.identifiers)
    markers.extend(("content", value) for value in record.content_markers)
    return tuple(markers)
