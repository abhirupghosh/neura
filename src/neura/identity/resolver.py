"""Deterministic Person identity resolver for the org brain."""

from __future__ import annotations

from typing import Protocol

from neura.identity.models import (
    IdentityPredicate,
    IdentityResolutionAction,
    IdentityResolutionResult,
    ManualMergeResult,
    PersonEntity,
    PersonIdentityRecord,
    is_shared_mailbox,
)


class PersonIdentityStore(Protocol):
    """Storage seam used by the resolver and backed by org-brain tables."""

    async def find_person_by_alias(
        self,
        *,
        tenant_id: str,
        alias: str,
    ) -> PersonEntity | None: ...

    async def find_person_by_source_user_id(
        self,
        *,
        tenant_id: str,
        source: str,
        source_user_id: str,
    ) -> PersonEntity | None: ...

    async def find_person_by_identifier(
        self,
        *,
        tenant_id: str,
        provider: str,
        value: str,
    ) -> PersonEntity | None: ...

    async def find_people_by_display_workspace(
        self,
        *,
        tenant_id: str,
        display_name_key: str,
        workspace_key: str,
    ) -> list[PersonEntity]: ...

    async def get_person_identifier_values(
        self,
        *,
        tenant_id: str,
        person_id: str,
        providers: tuple[str, ...],
    ) -> dict[str, set[str]]: ...

    async def create_person(self, record: PersonIdentityRecord) -> PersonEntity: ...

    async def bind_record_to_person(
        self,
        *,
        person_id: str,
        record: PersonIdentityRecord,
        predicate: IdentityPredicate,
        confidence: float,
        shared_mailbox: str | None = None,
    ) -> None: ...

    async def record_ambiguous_match(
        self,
        *,
        record: PersonIdentityRecord,
        candidate_person_ids: tuple[str, ...],
        confidence_per_candidate: dict[str, float],
        predicate: IdentityPredicate,
    ) -> int: ...

    async def merge_person_entities(
        self,
        *,
        tenant_id: str,
        target_person_id: str,
        merged_person_id: str,
        actor_user_id: str,
        reason: str,
        source: str,
        source_ref: str | None = None,
    ) -> ManualMergeResult: ...


class IdentityResolver:
    """Resolve incoming Person variants using the Phase 0 deterministic predicates."""

    def __init__(self, store: PersonIdentityStore) -> None:
        self._store = store

    async def resolve_person(self, record: PersonIdentityRecord) -> IdentityResolutionResult:
        """Resolve or create a Person entity for an incoming source variant."""
        shared_mailbox = record.normalized_email if is_shared_mailbox(record.email) else None

        alias_match = await self._resolve_by_alias(record)
        if alias_match is not None:
            await self._store.bind_record_to_person(
                person_id=alias_match.id,
                record=record,
                predicate=IdentityPredicate.ALIAS_MATCH,
                confidence=1.0,
                shared_mailbox=shared_mailbox,
            )
            return IdentityResolutionResult(
                person_id=alias_match.id,
                action=IdentityResolutionAction.REUSED,
                predicate=IdentityPredicate.ALIAS_MATCH,
                confidence=1.0,
                shared_mailbox=shared_mailbox,
            )

        source_match = await self._store.find_person_by_source_user_id(
            tenant_id=record.tenant_id,
            source=record.source_name,
            source_user_id=record.source_user_id,
        )
        if source_match is not None:
            await self._store.bind_record_to_person(
                person_id=source_match.id,
                record=record,
                predicate=IdentityPredicate.SOURCE_IDENTIFIER,
                confidence=1.0,
                shared_mailbox=shared_mailbox,
            )
            return IdentityResolutionResult(
                person_id=source_match.id,
                action=IdentityResolutionAction.REUSED,
                predicate=IdentityPredicate.SOURCE_IDENTIFIER,
                confidence=1.0,
                shared_mailbox=shared_mailbox,
            )

        if record.normalized_email and shared_mailbox is None:
            email_match = await self._store.find_person_by_identifier(
                tenant_id=record.tenant_id,
                provider="email",
                value=record.normalized_email,
            )
            if email_match is not None:
                await self._store.bind_record_to_person(
                    person_id=email_match.id,
                    record=record,
                    predicate=IdentityPredicate.EMAIL_MATCH,
                    confidence=1.0,
                )
                return IdentityResolutionResult(
                    person_id=email_match.id,
                    action=IdentityResolutionAction.REUSED,
                    predicate=IdentityPredicate.EMAIL_MATCH,
                    confidence=1.0,
                )

        if record.normalized_upn and shared_mailbox is None:
            upn_match = await self._store.find_person_by_identifier(
                tenant_id=record.tenant_id,
                provider="microsoft_upn",
                value=record.normalized_upn,
            )
            if upn_match is not None:
                await self._store.bind_record_to_person(
                    person_id=upn_match.id,
                    record=record,
                    predicate=IdentityPredicate.MICROSOFT_UPN_MATCH,
                    confidence=1.0,
                    shared_mailbox=shared_mailbox,
                )
                return IdentityResolutionResult(
                    person_id=upn_match.id,
                    action=IdentityResolutionAction.REUSED,
                    predicate=IdentityPredicate.MICROSOFT_UPN_MATCH,
                    confidence=1.0,
                    shared_mailbox=shared_mailbox,
                )

        display_result = await self._resolve_by_display_workspace(record, shared_mailbox)
        if display_result is not None:
            return display_result

        created = await self._store.create_person(record)
        await self._store.bind_record_to_person(
            person_id=created.id,
            record=record,
            predicate=IdentityPredicate.CREATED,
            confidence=1.0,
            shared_mailbox=shared_mailbox,
        )
        race_result = await self._resolve_created_email_collision(record, created, shared_mailbox)
        if race_result is not None:
            return race_result
        return IdentityResolutionResult(
            person_id=created.id,
            action=IdentityResolutionAction.CREATED,
            predicate=IdentityPredicate.CREATED,
            confidence=1.0,
            shared_mailbox=shared_mailbox,
        )

    async def _resolve_created_email_collision(
        self,
        record: PersonIdentityRecord,
        created: PersonEntity,
        shared_mailbox: str | None,
    ) -> IdentityResolutionResult | None:
        if not record.normalized_email or shared_mailbox is not None:
            return None

        canonical = await self._store.find_person_by_identifier(
            tenant_id=record.tenant_id,
            provider="email",
            value=record.normalized_email,
        )
        if canonical is None or canonical.id == created.id:
            return None

        await self._store.merge_person_entities(
            tenant_id=record.tenant_id,
            target_person_id=canonical.id,
            merged_person_id=created.id,
            actor_user_id=record.actor_user_id or "system",
            reason="concurrent email identifier collision",
            source=record.source_name,
            source_ref=record.source_ref,
        )
        await self._store.bind_record_to_person(
            person_id=canonical.id,
            record=record,
            predicate=IdentityPredicate.EMAIL_MATCH,
            confidence=1.0,
        )
        return IdentityResolutionResult(
            person_id=canonical.id,
            action=IdentityResolutionAction.REUSED,
            predicate=IdentityPredicate.EMAIL_MATCH,
            confidence=1.0,
        )

    async def merge_person_entities(
        self,
        *,
        tenant_id: str,
        target_person_id: str,
        merged_person_id: str,
        actor_user_id: str,
        reason: str,
        source: str = "manual_override",
        source_ref: str | None = None,
    ) -> IdentityResolutionResult:
        """Admin/manual override merge with repository-backed audit trail."""
        result = await self._store.merge_person_entities(
            tenant_id=tenant_id,
            target_person_id=target_person_id,
            merged_person_id=merged_person_id,
            actor_user_id=actor_user_id,
            reason=reason,
            source=source,
            source_ref=source_ref,
        )
        return IdentityResolutionResult(
            person_id=result.target_person_id,
            action=IdentityResolutionAction.MERGED,
            predicate=IdentityPredicate.MANUAL_OVERRIDE,
            confidence=1.0,
        )

    async def _resolve_by_alias(self, record: PersonIdentityRecord) -> PersonEntity | None:
        for alias in record.alias_variants:
            match = await self._store.find_person_by_alias(
                tenant_id=record.tenant_id,
                alias=alias,
            )
            if match is not None:
                return match
        return None

    async def _resolve_by_display_workspace(
        self,
        record: PersonIdentityRecord,
        shared_mailbox: str | None,
    ) -> IdentityResolutionResult | None:
        workspace = record.workspace
        if workspace is None or not workspace.trusted or shared_mailbox is not None:
            return None

        candidates = await self._store.find_people_by_display_workspace(
            tenant_id=record.tenant_id,
            display_name_key=workspace.display_name_key,
            workspace_key=workspace.workspace_key,
        )
        if not candidates:
            return None

        non_conflicting = [
            candidate
            for candidate in candidates
            if not await self._has_conflicting_identifier_evidence(record, candidate.id)
        ]
        if len(non_conflicting) == 1:
            person = non_conflicting[0]
            await self._store.bind_record_to_person(
                person_id=person.id,
                record=record,
                predicate=IdentityPredicate.DISPLAY_NAME_WORKSPACE_MATCH,
                confidence=0.7,
            )
            return IdentityResolutionResult(
                person_id=person.id,
                action=IdentityResolutionAction.REUSED,
                predicate=IdentityPredicate.DISPLAY_NAME_WORKSPACE_MATCH,
                confidence=0.7,
            )

        created = await self._store.create_person(record)
        await self._store.bind_record_to_person(
            person_id=created.id,
            record=record,
            predicate=IdentityPredicate.AMBIGUOUS,
            confidence=0.0,
            shared_mailbox=shared_mailbox,
        )
        candidate_ids = tuple(candidate.id for candidate in candidates) + (created.id,)
        ambiguous_id = await self._store.record_ambiguous_match(
            record=record,
            candidate_person_ids=candidate_ids,
            confidence_per_candidate={candidate_id: 0.0 for candidate_id in candidate_ids},
            predicate=IdentityPredicate.DISPLAY_NAME_WORKSPACE_MATCH,
        )
        return IdentityResolutionResult(
            person_id=created.id,
            action=IdentityResolutionAction.AMBIGUOUS_CREATED,
            predicate=IdentityPredicate.AMBIGUOUS,
            confidence=0.0,
            ambiguous_reference_id=ambiguous_id,
            shared_mailbox=shared_mailbox,
        )

    async def _has_conflicting_identifier_evidence(
        self,
        record: PersonIdentityRecord,
        person_id: str,
    ) -> bool:
        identifiers = await self._store.get_person_identifier_values(
            tenant_id=record.tenant_id,
            person_id=person_id,
            providers=("email", "microsoft_upn"),
        )
        emails = identifiers.get("email", set())
        upns = identifiers.get("microsoft_upn", set())
        if record.normalized_email and emails and record.normalized_email not in emails:
            return True
        return bool(record.normalized_upn and upns and record.normalized_upn not in upns)
