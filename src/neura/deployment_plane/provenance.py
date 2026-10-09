"""Durable, immutable definitions and separately persisted aggregate assessments."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, Field, model_validator

from neura.db.repositories.base import _AsyncpgCursorAdapter
from neura.db.repositories.deployment_plane_repo import (
    DeploymentPlaneRepository,
    PlaneNotFoundError,
    ReceiptConflictError,
    _json,
    _page_bounds,
    _time,
)
from neura.deployment_plane.canary import CanaryDefinition
from neura.deployment_plane.dependencies import (
    ApprovalRequirement,
    DependencySpec,
    RegisteredSource,
)
from neura.deployment_plane.models import (
    Digest,
    Identifier,
    ObservationInput,
    ObservationRecord,
    PlaneModel,
    ProducerIdentity,
    RuleResult,
    ShadowPayload,
    canonical_json,
)
from neura.deployment_plane.policy import PolicyAssessment, PolicyDefinition, evaluate_release


class SourceDefinition(RegisteredSource):
    name: str = Field(min_length=1, max_length=128)
    source_reference: Identifier


class RegistrationInput(PlaneModel):
    kind: Literal["policy", "canary", "source", "dependency", "approval"]
    key: Identifier
    version: Identifier
    name: str = Field(min_length=1, max_length=128)
    definition: (
        PolicyDefinition
        | CanaryDefinition
        | SourceDefinition
        | DependencySpec
        | ApprovalRequirement
    )

    @model_validator(mode="after")
    def matching_kind(self) -> RegistrationInput:
        types = {
            "policy": PolicyDefinition,
            "canary": CanaryDefinition,
            "source": SourceDefinition,
            "dependency": DependencySpec,
            "approval": ApprovalRequirement,
        }
        if not isinstance(self.definition, types[self.kind]):
            raise ValueError("Registration kind and definition disagree")
        if isinstance(self.definition, PolicyDefinition) and (
            self.key != self.definition.policy_id or self.version != self.definition.version
        ):
            raise ValueError("Policy registration must match immutable policy identity")
        if (
            isinstance(self.definition, CanaryDefinition)
            and self.version != self.definition.definition_version
        ):
            raise ValueError("Canary registration must match definition version")
        return self

    def digest(self) -> str:
        return hashlib.sha256(canonical_json(self.model_dump(mode="json")).encode()).hexdigest()


class RegistrationRecord(PlaneModel):
    id: UUID
    project_id: str
    registration: RegistrationInput
    digest: Digest
    created_by: str
    ingested_at: AwareDatetime


class RegistrationPage(PlaneModel):
    items: tuple[RegistrationRecord, ...]
    next_before: int | None = None


class AssessmentRecord(PlaneModel):
    id: UUID
    project_id: str
    release_id: UUID
    registration_id: UUID
    assessment: PolicyAssessment
    digest: Digest
    created_by: str
    ingested_at: AwareDatetime


class AssessmentPage(PlaneModel):
    items: tuple[AssessmentRecord, ...]
    next_before: int | None = None


class EvaluationInput(PlaneModel):
    registration_id: UUID
    evaluated_at: AwareDatetime | None = None
    known_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def ordered_boundaries(self) -> EvaluationInput:
        if self.evaluated_at and self.known_at and self.known_at > self.evaluated_at:
            raise ValueError("Knowledge boundary cannot exceed evaluation time")
        return self


def _registration(row: dict) -> RegistrationRecord:
    return RegistrationRecord.model_validate(
        {
            key: _json(row[key]) if key == "registration" else row[key]
            for key in RegistrationRecord.model_fields
        }
    )


def _assessment(row: dict) -> AssessmentRecord:
    return AssessmentRecord.model_validate(
        {
            key: _json(row[key]) if key == "assessment" else row[key]
            for key in AssessmentRecord.model_fields
        }
    )


class DeploymentProvenanceRepository(DeploymentPlaneRepository):
    async def register_definition(
        self, project_id: str, actor: str, value: RegistrationInput
    ) -> RegistrationRecord:
        await self.authorize(project_id, actor, write=True)
        value = RegistrationInput.model_validate_json(value.model_dump_json())
        definition = value.definition
        scope = getattr(definition, "project_id", None)
        sources = getattr(definition, "sources", ())
        if scope not in (None, project_id) or any(s.project_id != project_id for s in sources):
            raise ValueError("Registration project scope mismatch")
        if len(value.model_dump_json().encode()) > 60000:
            raise ValueError("Registration exceeds storage budget")
        rows = await self._execute(
            "INSERT INTO deployment_plane_registrations "
            "(id,project_id,kind,registration_key,version,digest,registration,created_by) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s) "
            "ON CONFLICT (project_id,kind,registration_key,version) DO NOTHING RETURNING *",
            (
                uuid4(),
                project_id,
                value.kind,
                value.key,
                value.version,
                value.digest(),
                value.model_dump_json(),
                actor,
            ),
        )
        if not rows:
            rows = await self._execute(
                "SELECT * FROM deployment_plane_registrations WHERE "
                "project_id=%s AND kind=%s AND registration_key=%s AND version=%s",
                (project_id, value.kind, value.key, value.version),
            )
        if not rows or rows[0]["digest"] != value.digest():
            raise ReceiptConflictError
        return _registration(rows[0])

    async def get_registration(
        self,
        project_id: str,
        actor: str,
        registration_id: UUID,
        *,
        known_at: datetime | None = None,
    ) -> RegistrationRecord:
        await self.authorize(project_id, actor)
        rows = await self._execute(
            "SELECT * FROM deployment_plane_registrations WHERE "
            "project_id=%s AND id=%s AND ingested_at<=%s",
            (project_id, registration_id, _time(known_at)),
        )
        if not rows:
            raise PlaneNotFoundError
        return _registration(rows[0])

    async def list_registrations(
        self,
        project_id: str,
        actor: str,
        *,
        limit: int = 50,
        before: int | None = None,
        known_at: datetime | None = None,
    ) -> RegistrationPage:
        await self.authorize(project_id, actor)
        _page_bounds(limit, before)
        rows = await self._execute(
            "SELECT * FROM deployment_plane_registrations WHERE project_id=%s "
            "AND (%s::bigint IS NULL OR seq<%s) AND ingested_at<=%s "
            "ORDER BY seq DESC LIMIT %s",
            (project_id, before, before, _time(known_at), limit + 1),
        )
        return RegistrationPage(
            items=tuple(_registration(row) for row in rows[:limit]),
            next_before=rows[limit - 1]["seq"] if len(rows) > limit else None,
        )

    async def assess_release(
        self, project_id: str, actor: str, release_id: UUID, value: EvaluationInput
    ) -> AssessmentRecord:
        await self.authorize(project_id, actor, write=True)
        evaluated = _time(value.evaluated_at)
        known = _time(value.known_at or evaluated)
        if known > evaluated:
            raise ValueError("Knowledge boundary cannot exceed evaluation time")
        if max(evaluated, known) > datetime.now(UTC):
            raise ValueError("Cannot assess future evidence")
        registration = await self.get_registration(
            project_id, actor, value.registration_id, known_at=known
        )
        if registration.registration.kind != "policy":
            raise ValueError("Policy registration required")
        release = await self.get_release(project_id, actor, release_id, known_at=known)
        observations = []
        before = None
        complete = False
        for _ in range(100):
            page = await self.list_observations(
                project_id,
                actor,
                release_id=release_id,
                limit=100,
                before=before,
                as_of=evaluated,
                known_at=known,
            )
            observations.extend(page.items)
            before = page.next_before
            if before is None:
                complete = True
                break
        result = evaluate_release(
            release,
            observations,
            policy=registration.registration.definition,
            evaluated_at=evaluated,
            known_at=known,
            evidence_complete=complete,
        )
        content = canonical_json(
            {"registration_id": str(registration.id), "assessment": result.model_dump(mode="json")}
        )
        if len(content.encode()) > 900000:
            raise ValueError("Assessment exceeds storage budget")
        digest = hashlib.sha256(content.encode()).hexdigest()
        async with self._transaction() as (_, cursor):
            transaction = _TransactionalProvenanceRepository(self._db, cursor)
            return await transaction._persist_assessment(
                project_id, actor, release_id, registration, result, observations, digest
            )

    async def _persist_assessment(
        self,
        project_id: str,
        actor: str,
        release_id: UUID,
        registration: RegistrationRecord,
        result: PolicyAssessment,
        observations: list[ObservationRecord],
        digest: str,
    ) -> AssessmentRecord:
        evaluated, known = result.evaluated_at, result.known_at
        rows = await self._execute(
            "INSERT INTO deployment_plane_assessments "
            "(id,project_id,release_id,registration_id,assessment,digest,created_by) "
            "VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s) "
            "ON CONFLICT (project_id,digest) DO NOTHING RETURNING *",
            (
                uuid4(),
                project_id,
                release_id,
                registration.id,
                result.model_dump_json(),
                digest,
                actor,
            ),
        )
        if not rows:
            rows = await self._execute(
                "SELECT * FROM deployment_plane_assessments WHERE project_id=%s AND digest=%s",
                (project_id, digest),
            )
        stored = _assessment(rows[0])
        # Aggregate coverage is never assigned to a single target. Target rules
        # can reference only receipts belonging to that exact manifest service.
        for service in result.services:
            evidence = {r.id for r in observations if r.receipt.target == service.target}
            rules = tuple(
                RuleResult(
                    rule_id=r.rule_id,
                    verdict=r.verdict,
                    reason_code=r.reason_code,
                    evidence_ids=tuple(eid for eid in r.evidence_ids if eid in evidence)[:1],
                )
                for r in service.rules
            )
            verdict = (
                "pass"
                if service.decision == "would_allow"
                else "fail"
                if service.decision == "would_block"
                else "insufficient"
            )
            await self.append_observation(
                project_id,
                actor,
                ObservationInput(
                    release_id=release_id,
                    target=service.target,
                    source_id="deployment-policy",
                    source_event_id=f"{stored.id}:"
                    + hashlib.sha256(
                        canonical_json(service.target.model_dump(mode="json")).encode()
                    ).hexdigest(),
                    observed_at=evaluated,
                    payload=ShadowPayload(
                        policy_id=result.policy.policy_id,
                        policy_version=result.policy.version,
                        policy_digest=result.policy.digest,
                        policy_registration_id=registration.id,
                        assessment_id=stored.id,
                        input_digest=result.input_digest,
                        evaluated_at=evaluated,
                        known_at=known,
                        verdict=verdict,
                        rules=rules,
                    ),
                ),
                producer=ProducerIdentity(
                    producer_id="deployment-policy:1", trust="derived", actor_user_id=actor
                ),
            )
        return stored

    async def list_assessments(
        self,
        project_id: str,
        actor: str,
        *,
        release_id: UUID | None = None,
        limit: int = 50,
        before: int | None = None,
        known_at: datetime | None = None,
        as_of: datetime | None = None,
    ) -> AssessmentPage:
        await self.authorize(project_id, actor)
        _page_bounds(limit, before)
        if release_id:
            await self.get_release(project_id, actor, release_id, known_at=known_at)
        rows = await self._execute(
            "SELECT * FROM deployment_plane_assessments WHERE project_id=%s "
            "AND (%s::uuid IS NULL OR release_id=%s) AND (%s::bigint IS NULL OR seq<%s) "
            "AND ingested_at<=%s AND (assessment->>'evaluated_at')::timestamptz<=%s "
            "ORDER BY seq DESC LIMIT %s",
            (
                project_id,
                release_id,
                release_id,
                before,
                before,
                _time(known_at),
                _time(as_of),
                limit + 1,
            ),
        )
        return AssessmentPage(
            items=tuple(_assessment(row) for row in rows[:limit]),
            next_before=rows[limit - 1]["seq"] if len(rows) > limit else None,
        )


class _TransactionalProvenanceRepository(DeploymentProvenanceRepository):
    """Reuse receipt validation/idempotency on the aggregate's SQL transaction."""

    def __init__(self, db, cursor: _AsyncpgCursorAdapter):
        super().__init__(db)
        self._cursor = cursor

    async def _execute(self, query: str, args: tuple = ()) -> list[dict]:
        await self._cursor.execute(query, args)
        return await self._cursor.fetchall()
