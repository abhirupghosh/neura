"""Phase 0 D11 spike regression: identity-resolution accuracy."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from neura.identity import IdentityPredicate, IdentityResolutionAction, IdentityResolver
from tests.identity.test_identity_resolver import InMemoryPersonIdentityStore, _record

IDENTITY_ACCURACY_THRESHOLD = 0.95

IdentityCase = Callable[[], Awaitable[bool]]


async def test_identity_resolution_fixture_meets_phase_0_accuracy_threshold() -> None:
    """Pin deterministic accuracy across merge predicates and negative cases."""
    cases: tuple[IdentityCase, ...] = (
        _alias_match_is_correct,
        _email_match_is_correct,
        _microsoft_upn_match_is_correct,
        _display_workspace_match_is_correct,
        _manual_override_merge_is_correct,
        _shared_mailbox_negative_is_correct,
        _conflicting_email_negative_is_correct,
    )

    outcomes = [await case() for case in cases]
    accuracy = sum(outcomes) / len(outcomes)

    assert accuracy >= IDENTITY_ACCURACY_THRESHOLD
    assert all(outcomes)


async def _alias_match_is_correct() -> bool:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("slack", "U1", "Sapna Gupta", aliases=("sapna g",))
    )
    result = await resolver.resolve_person(
        _record("linear", "L1", "S. Gupta", email="sapna@abhirupghosh.com", aliases=("sapna g",))
    )
    return (
        result.person_id == existing.person_id and result.predicate == IdentityPredicate.ALIAS_MATCH
    )


async def _email_match_is_correct() -> bool:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("slack", "U2", "Avery Chen", email="avery@abhirupghosh.com")
    )
    result = await resolver.resolve_person(
        _record("github", "averyhub", "Avery C", email="AVERY@abhirupghosh.com")
    )
    return (
        result.person_id == existing.person_id and result.predicate == IdentityPredicate.EMAIL_MATCH
    )


async def _microsoft_upn_match_is_correct() -> bool:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("outlook", "O1", "Meera Rao", upn="meera@abhirupghosh.com")
    )
    result = await resolver.resolve_person(
        _record("teams", "T1", "Meera R", upn="MEERA@abhirupghosh.com")
    )
    return (
        result.person_id == existing.person_id
        and result.predicate == IdentityPredicate.MICROSOFT_UPN_MATCH
    )


async def _display_workspace_match_is_correct() -> bool:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(_record("slack", "U3", "Priya Shah"))
    result = await resolver.resolve_person(_record("linear", "L3", "Priya Shah"))
    return (
        result.person_id == existing.person_id
        and result.predicate == IdentityPredicate.DISPLAY_NAME_WORKSPACE_MATCH
        and result.confidence == 0.7
    )


async def _manual_override_merge_is_correct() -> bool:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    target = await resolver.resolve_person(
        _record("slack", "U4", "Maya Iyer", email="maya@abhirupghosh.com")
    )
    duplicate = await resolver.resolve_person(
        _record("github", "maya-dev", "Maya I", email="maya.dev@abhirupghosh.com")
    )
    result = await resolver.merge_person_entities(
        tenant_id="platform",
        target_person_id=target.person_id,
        merged_person_id=duplicate.person_id,
        actor_user_id="admin-1",
        reason="spike ground truth duplicate",
    )
    return (
        result.person_id == target.person_id
        and result.predicate == IdentityPredicate.MANUAL_OVERRIDE
    )


async def _shared_mailbox_negative_is_correct() -> bool:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("slack", "U5", "Support Bot", email="support@abhirupghosh.com")
    )
    result = await resolver.resolve_person(
        _record("github", "support-user", "Support User", email="support@abhirupghosh.com")
    )
    return (
        result.person_id != existing.person_id
        and result.action == IdentityResolutionAction.CREATED
        and result.shared_mailbox == "support@abhirupghosh.com"
    )


async def _conflicting_email_negative_is_correct() -> bool:
    store = InMemoryPersonIdentityStore()
    resolver = IdentityResolver(store)
    existing = await resolver.resolve_person(
        _record("slack", "U6", "Alex Kim", email="alex.one@abhirupghosh.com")
    )
    result = await resolver.resolve_person(
        _record("linear", "L6", "Alex Kim", email="alex.two@abhirupghosh.com")
    )
    return (
        result.person_id != existing.person_id
        and result.action == IdentityResolutionAction.AMBIGUOUS_CREATED
        and result.ambiguous_reference_id == 1
    )
