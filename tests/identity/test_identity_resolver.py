"""Tests for deterministic org-brain Person identity resolution."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from neura.identity import (
    IdentityPredicate,
    IdentityResolutionAction,
    IdentityResolver,
    IdentitySource,
    ManualMergeResult,
    PersonEntity,
    PersonIdentityRecord,
    WorkspaceIdentity,
)
from neura.identity.models import normalize_alias


class InMemoryPersonIdentityStore:
    def __init__(self) -> None:
        self.people: dict[str, PersonEntity] = {}
        self.identifiers: dict[tuple[str, str, str], str] = {}
        self.source_identifiers: dict[tuple[str, str, str], str] = {}
        self.ambiguous: list[dict[str, Any]] = []
        self.audit: list[dict[str, Any]] = []
        self._next_id = 1

    async def find_person_by_alias(
        self,
        *,
        tenant_id: str,
        alias: str,
    ) -> PersonEntity | None:
        normalized = normalize_alias(alias)
        for person in self.people.values():
            if person.tenant_id != tenant_id:
                continue
            if normalized in {normalize_alias(value) for value in person.aliases}:
                return person
        return None

    async def find_person_by_source_user_id(
        self,
        *,
        tenant_id: str,
        source: str,
        source_user_id: str,
    ) -> PersonEntity | None:
        person_id = self.source_identifiers.get((tenant_id, source, source_user_id))
        return self.people.get(person_id) if person_id else None

    async def find_person_by_identifier(
        self,
        *,
        tenant_id: str,
        provider: str,
        value: str,
    ) -> PersonEntity | None:
        person_id = self.identifiers.get((tenant_id, provider, value))
        return self.people.get(person_id) if person_id else None

    async def find_people_by_display_workspace(
        self,
        *,
        tenant_id: str,
        display_name_key: str,
        workspace_key: str,
    ) -> list[PersonEntity]:
        matches: list[PersonEntity] = []
        for person in self.people.values():
            if person.tenant_id != tenant_id:
                continue
            if normalize_alias(person.display_name) != display_name_key:
                continue
            identity = person.properties.get("identity", {})
            workspaces = identity.get("workspace_display_names", [])
            if {
                "workspace_key": workspace_key,
                "display_name_key": display_name_key,
            } in workspaces:
                matches.append(person)
        return matches

    async def get_person_identifier_values(
        self,
        *,
        tenant_id: str,
        person_id: str,
        providers: tuple[str, ...],
    ) -> dict[str, set[str]]:
        values: dict[str, set[str]] = {provider: set() for provider in providers}
        for (row_tenant, provider, value), row_person_id in self.identifiers.items():
            if row_tenant == tenant_id and row_person_id == person_id and provider in providers:
                values[provider].add(value)
        return values

    async def create_person(self, record: PersonIdentityRecord) -> PersonEntity:
        person_id = f"person-{self._next_id}"
        self._next_id += 1
        person = PersonEntity(
            id=person_id,
            tenant_id=record.tenant_id,
            display_name=record.display_name,
            aliases=record.alias_variants,
            properties=self._properties_for(record),
        )
        self.people[person_id] = person
        self.audit.append({"operation": "person_created", "person_id": person_id})
        return person

    async def bind_record_to_person(
        self,
        *,
        person_id: str,
        record: PersonIdentityRecord,
        predicate: IdentityPredicate,
        confidence: float,
        shared_mailbox: str | None = None,
    ) -> None:
        person = self.people[person_id]
        aliases = tuple(
            dict.fromkeys(
                [
                    *person.aliases,
                    *record.alias_variants,
                ]
            )
        )
        properties = self._merge_workspace(person.properties, record)
        self.people[person_id] = replace(person, aliases=aliases, properties=properties)
        self.source_identifiers[(record.tenant_id, record.source_name, record.source_user_id)] = (
            person_id
        )
        self.identifiers[(record.tenant_id, "source_user_id", record.source_user_id)] = person_id
        if record.normalized_email:
            if shared_mailbox:
                value = f"{record.source_name}:{record.source_user_id}:{shared_mailbox}"
                self.identifiers[(record.tenant_id, "shared_mailbox", value)] = person_id
            else:
                self.identifiers[(record.tenant_id, "email", record.normalized_email)] = person_id
        if record.normalized_upn:
            self.identifiers[(record.tenant_id, "microsoft_upn", record.normalized_upn)] = person_id
        self.audit.append(
            {
                "operation": "identity_resolved",
                "person_id": person_id,
                "predicate": predicate.value,
                "confidence": confidence,
                "email": record.normalized_email,
                "shared_mailbox": shared_mailbox,
            }
        )

    async def record_ambiguous_match(
        self,
        *,
        record: PersonIdentityRecord,
        candidate_person_ids: tuple[str, ...],
        confidence_per_candidate: dict[str, float],
        predicate: IdentityPredicate,
    ) -> int:
        row = {
            "record": record,
            "candidate_person_ids": candidate_person_ids,
            "confidence_per_candidate": confidence_per_candidate,
            "predicate": predicate.value,
        }
        self.ambiguous.append(row)
        return len(self.ambiguous)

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
    ) -> ManualMergeResult:
        target = self.people[target_person_id]
        merged = self.people[merged_person_id]
        aliases = tuple(dict.fromkeys([*target.aliases, *merged.aliases, merged.display_name]))
        self.people[target_person_id] = replace(target, aliases=aliases)
        for key, person_id in list(self.identifiers.items()):
            if person_id == merged_person_id:
                self.identifiers[key] = target_person_id
        for key, person_id in list(self.source_identifiers.items()):
            if person_id == merged_person_id:
                self.source_identifiers[key] = target_person_id
        self.audit.append(
            {
                "operation": IdentityPredicate.MANUAL_OVERRIDE.value,
                "target_person_id": target_person_id,
                "merged_person_id": merged_person_id,
                "actor_user_id": actor_user_id,
                "reason": reason,
                "source": source,
                "source_ref": source_ref,
                "tenant_id": tenant_id,
            }
        )
        return ManualMergeResult(
            target_person_id=target_person_id,
            merged_person_id=merged_person_id,
            audit_log_id=len(self.audit),
        )

    def _properties_for(self, record: PersonIdentityRecord) -> dict[str, Any]:
        return self._merge_workspace(dict(record.properties), record)

    def _merge_workspace(
        self,
        properties: dict[str, Any],
        record: PersonIdentityRecord,
    ) -> dict[str, Any]:
        if record.workspace is None:
            return properties
        identity = properties.setdefault("identity", {})
        workspaces = identity.setdefault("workspace_display_names", [])
        entry = {
            "workspace_key": record.workspace.workspace_key,
            "display_name_key": record.workspace.display_name_key,
        }
        if entry not in workspaces:
            workspaces.append(entry)
        return properties


class StaleEmailLookupStore(InMemoryPersonIdentityStore):
    def __init__(self) -> None:
        super().__init__()
        self.email_lookup_misses = 0

    async def find_person_by_identifier(
        self,
        *,
        tenant_id: str,
        provider: str,
        value: str,
    ) -> PersonEntity | None:
        if provider == "email" and self.email_lookup_misses:
            self.email_lookup_misses -= 1
            return None
        return await super().find_person_by_identifier(
            tenant_id=tenant_id,
            provider=provider,
            value=value,
        )

    async def bind_record_to_person(
        self,
        *,
        person_id: str,
        record: PersonIdentityRecord,
        predicate: IdentityPredicate,
        confidence: float,
        shared_mailbox: str | None = None,
    ) -> None:
        email_key = (
            (record.tenant_id, "email", record.normalized_email)
            if record.normalized_email and shared_mailbox is None
            else None
        )
        existing_email_owner = self.identifiers.get(email_key) if email_key else None
        await super().bind_record_to_person(
            person_id=person_id,
            record=record,
            predicate=predicate,
            confidence=confidence,
            shared_mailbox=shared_mailbox,
        )
        if email_key and existing_email_owner and existing_email_owner != person_id:
            self.identifiers[email_key] = existing_email_owner


def _record(
    source: str,
    source_user_id: str,
    display_name: str,
    *,
    email: str | None = None,
    upn: str | None = None,
    aliases: tuple[str, ...] = (),
    workspace_id: str | None = "platform",
) -> PersonIdentityRecord:
    workspace = (
        WorkspaceIdentity(source=source, workspace_id=workspace_id, display_name=display_name)
        if workspace_id
        else None
    )
    return PersonIdentityRecord(
        source=source,
        source_user_id=source_user_id,
        display_name=display_name,
        email=email,
        microsoft_upn=upn,
        aliases=aliases,
        workspace=workspace,
    )


@pytest.mark.asyncio
async def test_alias_match_reuses_existing_person_before_creating_duplicate() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("slack", "U1", "Sapna Gupta", aliases=("sapna g",))
    )

    result = await resolver.resolve_person(
        _record("linear", "L1", "S. Gupta", email="sapna@abhirupghosh.com", aliases=("sapna g",))
    )

    assert result.person_id == existing.person_id
    assert result.predicate == IdentityPredicate.ALIAS_MATCH
    assert len(store.people) == 1
    assert ("platform", "email", "sapna@abhirupghosh.com") in store.identifiers


@pytest.mark.asyncio
async def test_email_match_resolves_same_person_across_sources() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("slack", "U1", "Avery Chen", email="avery@abhirupghosh.com")
    )

    result = await resolver.resolve_person(
        _record("github", "averyhub", "Avery C", email="AVERY@abhirupghosh.com")
    )

    assert result.person_id == existing.person_id
    assert result.predicate == IdentityPredicate.EMAIL_MATCH
    assert len(store.people) == 1


@pytest.mark.asyncio
async def test_created_email_race_rebinds_duplicate_to_canonical_person() -> None:
    store = StaleEmailLookupStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("slack", "U1", "Avery Chen", email="avery@abhirupghosh.com")
    )
    store.email_lookup_misses = 1

    result = await resolver.resolve_person(
        _record("github", "averyhub", "Avery C", email="AVERY@abhirupghosh.com")
    )

    assert result.person_id == existing.person_id
    assert result.predicate == IdentityPredicate.EMAIL_MATCH
    assert store.source_identifiers[("platform", "github", "averyhub")] == existing.person_id
    assert store.identifiers[("platform", "email", "avery@abhirupghosh.com")] == existing.person_id
    assert store.audit[-2]["operation"] == IdentityPredicate.MANUAL_OVERRIDE.value


@pytest.mark.asyncio
async def test_microsoft_upn_match_resolves_outlook_and_teams() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("outlook", "outlook-1", "Meera Rao", upn="meera@abhirupghosh.com")
    )

    result = await resolver.resolve_person(
        _record("teams", "teams-1", "Meera R", upn="MEERA@abhirupghosh.com")
    )

    assert result.person_id == existing.person_id
    assert result.predicate == IdentityPredicate.MICROSOFT_UPN_MATCH
    assert len(store.people) == 1


@pytest.mark.asyncio
async def test_microsoft_upn_match_resolves_outlook_calendar_email_and_teams_upn() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record(
            IdentitySource.OUTLOOK_CALENDAR,
            "calendar-user-1",
            "Meera Rao",
            email="meera@abhirupghosh.com",
        )
    )

    result = await resolver.resolve_person(
        _record(IdentitySource.TEAMS, "teams-user-1", "Meera R", upn="MEERA@abhirupghosh.com")
    )

    assert result.person_id == existing.person_id
    assert result.predicate == IdentityPredicate.MICROSOFT_UPN_MATCH
    assert store.identifiers[("platform", "microsoft_upn", "meera@abhirupghosh.com")] == (
        existing.person_id
    )
    assert (
        store.source_identifiers[("platform", IdentitySource.OUTLOOK_CALENDAR, "calendar-user-1")]
        == existing.person_id
    )
    assert store.source_identifiers[("platform", IdentitySource.TEAMS, "teams-user-1")] == (
        existing.person_id
    )


@pytest.mark.asyncio
async def test_microsoft_upn_match_resolves_outlook_mailbox_email_and_teams_upn() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record(
            IdentitySource.OUTLOOK_MAILBOX,
            "mailbox-user-1",
            "Avery Chen",
            email="avery@abhirupghosh.com",
        )
    )

    result = await resolver.resolve_person(
        _record(IdentitySource.TEAMS, "teams-user-2", "Avery C", upn="AVERY@abhirupghosh.com")
    )

    assert result.person_id == existing.person_id
    assert result.predicate == IdentityPredicate.MICROSOFT_UPN_MATCH
    assert len(store.people) == 1


@pytest.mark.asyncio
async def test_shared_outlook_mailbox_email_is_not_treated_as_upn() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record(
            IdentitySource.TEAMS, "teams-1", "Support User", upn="person.support@abhirupghosh.com"
        )
    )

    result = await resolver.resolve_person(
        _record(
            IdentitySource.OUTLOOK_MAILBOX,
            "mailbox-1",
            "Support Mailbox",
            email="support@abhirupghosh.com",
        )
    )

    assert result.person_id != existing.person_id
    assert result.action == IdentityResolutionAction.CREATED
    assert result.predicate == IdentityPredicate.CREATED
    assert result.shared_mailbox == "support@abhirupghosh.com"
    assert (
        store.identifiers[("platform", "microsoft_upn", "person.support@abhirupghosh.com")]
        == existing.person_id
    )
    assert ("platform", "microsoft_upn", "support@abhirupghosh.com") not in store.identifiers
    assert not any(
        key[1] == "email" and key[2] == "support@abhirupghosh.com" for key in store.identifiers
    )
    assert len(store.people) == 2
    assert (
        _record("teams", "teams-2", "Support", upn="support@abhirupghosh.com").normalized_upn
        is None
    )


@pytest.mark.asyncio
async def test_phase_1_sources_bind_person_identifier_source_rows() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)

    for index, source in enumerate(
        (
            IdentitySource.TEAMS,
            IdentitySource.OUTLOOK_CALENDAR,
            IdentitySource.OUTLOOK_MAILBOX,
            IdentitySource.FIGMA,
            IdentitySource.RAILWAY,
        ),
        start=1,
    ):
        result = await resolver.resolve_person(
            _record(source, f"{source}-user-{index}", f"Phase One {index}")
        )
        assert store.source_identifiers[("platform", source, f"{source}-user-{index}")] == (
            result.person_id
        )


def test_phase_1_identity_sources_are_enumerated() -> None:
    assert IdentitySource.OUTLOOK_CALENDAR.value == "outlook_calendar"
    assert IdentitySource.OUTLOOK_MAILBOX.value == "outlook_mailbox"
    assert IdentitySource.TEAMS.value == "teams"
    assert IdentitySource.FIGMA.value == "figma"
    assert IdentitySource.RAILWAY.value == "railway"


@pytest.mark.asyncio
async def test_display_name_workspace_match_uses_low_confidence_when_no_conflict() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(_record("slack", "U1", "Priya Shah"))

    result = await resolver.resolve_person(_record("linear", "L1", "Priya Shah"))

    assert result.person_id == existing.person_id
    assert result.predicate == IdentityPredicate.DISPLAY_NAME_WORKSPACE_MATCH
    assert result.confidence == 0.7
    assert len(store.people) == 1


@pytest.mark.asyncio
async def test_shared_mailbox_never_auto_merges_by_email() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("slack", "U1", "Support Bot", email="support@abhirupghosh.com")
    )

    result = await resolver.resolve_person(
        _record("github", "support-user", "Support User", email="support@abhirupghosh.com")
    )

    assert result.person_id != existing.person_id
    assert result.action == IdentityResolutionAction.CREATED
    assert result.shared_mailbox == "support@abhirupghosh.com"
    assert len(store.people) == 2
    assert not any(
        key[1] == "email" and key[2] == "support@abhirupghosh.com" for key in store.identifiers
    )


@pytest.mark.asyncio
async def test_email_change_keeps_source_person_stable_and_audits_context() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("slack", "U1", "Nina Patel", email="nina.old@abhirupghosh.com")
    )

    result = await resolver.resolve_person(
        _record("slack", "U1", "Nina Patel", email="nina.new@abhirupghosh.com")
    )

    assert result.person_id == existing.person_id
    assert result.predicate == IdentityPredicate.SOURCE_IDENTIFIER
    assert (
        store.identifiers[("platform", "email", "nina.new@abhirupghosh.com")] == existing.person_id
    )
    assert store.audit[-1]["email"] == "nina.new@abhirupghosh.com"


@pytest.mark.asyncio
async def test_same_name_same_workspace_with_conflicting_email_creates_ambiguous_record() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("slack", "U1", "Alex Kim", email="alex.one@abhirupghosh.com")
    )

    result = await resolver.resolve_person(
        _record("linear", "L1", "Alex Kim", email="alex.two@abhirupghosh.com")
    )

    assert result.person_id != existing.person_id
    assert result.action == IdentityResolutionAction.AMBIGUOUS_CREATED
    assert result.ambiguous_reference_id == 1
    assert store.ambiguous[0]["candidate_person_ids"] == (existing.person_id, result.person_id)


@pytest.mark.asyncio
async def test_same_name_workspace_reuses_only_non_conflicting_candidate() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    conflicting = await resolver.resolve_person(
        _record("slack", "U1", "Alex Kim", email="alex.old@abhirupghosh.com")
    )
    safe_candidate = await store.create_person(_record("github", "gh-alex", "Alex Kim"))

    result = await resolver.resolve_person(
        _record("linear", "L1", "Alex Kim", email="alex.new@abhirupghosh.com")
    )

    assert result.person_id == safe_candidate.id
    assert result.person_id != conflicting.person_id
    assert result.predicate == IdentityPredicate.DISPLAY_NAME_WORKSPACE_MATCH
    assert result.confidence == 0.7
    assert len(store.people) == 2
    assert store.ambiguous == []
    assert (
        store.identifiers[("platform", "email", "alex.new@abhirupghosh.com")] == safe_candidate.id
    )


@pytest.mark.asyncio
async def test_manual_merge_writes_audit_and_repoints_identifiers() -> None:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    target = await resolver.resolve_person(
        _record("slack", "U1", "Maya Iyer", email="maya@abhirupghosh.com")
    )
    duplicate = await resolver.resolve_person(
        _record("github", "maya-dev", "Maya I", email="maya.dev@abhirupghosh.com")
    )

    result = await resolver.merge_person_entities(
        tenant_id="platform",
        target_person_id=target.person_id,
        merged_person_id=duplicate.person_id,
        actor_user_id="admin-1",
        reason="admin confirmed duplicate",
        source_ref="admin://identity-review/1",
    )

    assert result.person_id == target.person_id
    assert result.action == IdentityResolutionAction.MERGED
    assert store.identifiers[("platform", "email", "maya.dev@abhirupghosh.com")] == target.person_id
    assert store.audit[-1]["operation"] == IdentityPredicate.MANUAL_OVERRIDE.value
    assert store.audit[-1]["actor_user_id"] == "admin-1"
