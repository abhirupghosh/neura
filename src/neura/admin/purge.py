"""Admin purge preview and redaction-record workflow."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from fastapi import HTTPException

PurgeMode = Literal["crypto_shred", "tombstone", "both"]
LegalBasis = Literal[
    "gdpr_erasure_request",
    "user_privacy_request",
    "security_incident",
    "internal_test",
    "other",
]

LEGAL_BASIS_VALUES: frozenset[str] = frozenset(
    {
        "gdpr_erasure_request",
        "user_privacy_request",
        "security_incident",
        "internal_test",
        "other",
    }
)


@dataclass(frozen=True)
class PurgeTargetUser:
    """Minimal user record required by the purge workflow."""

    id: str
    email: str
    name: str
    role: str
    is_active: bool = True
    legacy_user_id: str | None = None


@dataclass(frozen=True)
class PurgeImpactSummary:
    """Counts of rows that would be affected by a purge."""

    entity_count: int
    edge_count: int
    audit_count: int
    projection_count: int
    embedding_count: int
    redaction_count: int


@dataclass(frozen=True)
class PurgePreviewResult:
    """Safe preview payload for an admin purge request."""

    target_user: PurgeTargetUser
    mode: PurgeMode
    impact: PurgeImpactSummary
    safe_to_preview: bool = True


@dataclass(frozen=True)
class PurgeExecuteResult:
    """Result returned after recording an approved purge operation."""

    redaction_id: str
    redaction_ref: str
    target_user: PurgeTargetUser
    mode: PurgeMode
    impact: PurgeImpactSummary


class AdminPurgeRepositoryProtocol(Protocol):
    """Storage contract for purge preview and redaction recording."""

    async def resolve_user(self, user_id_or_email: str) -> PurgeTargetUser | None: ...

    async def preview_impact(
        self,
        *,
        tenant_id: str,
        user_id: str,
        target_email: str,
        mode: PurgeMode,
    ) -> PurgeImpactSummary: ...

    async def get_user_for_password_check(self, user_id: str) -> object | None: ...

    async def verify_admin_password(self, user_id: str, password: str) -> bool: ...

    async def record_redaction(
        self,
        *,
        tenant_id: str,
        target_user: PurgeTargetUser,
        redacted_by_user_id: str,
        mode: PurgeMode,
        legal_basis: str,
        legal_basis_text: str,
        impact: PurgeImpactSummary,
    ) -> str: ...


class AdminPurgeService:
    """Coordinates admin purge preview and execute validation."""

    def __init__(self, repository: AdminPurgeRepositoryProtocol) -> None:
        self._repository = repository

    async def preview(
        self,
        *,
        tenant_id: str,
        user_id: str,
        mode: PurgeMode,
    ) -> PurgePreviewResult:
        """Return a non-mutating impact summary for the target user."""
        target_user = await self._resolve_target_user(user_id)
        impact = await self._repository.preview_impact(
            tenant_id=tenant_id,
            user_id=target_user.id,
            target_email=target_user.email,
            mode=mode,
        )
        return PurgePreviewResult(target_user=target_user, mode=mode, impact=impact)

    async def execute(
        self,
        *,
        tenant_id: str,
        user_id: str,
        mode: PurgeMode,
        confirm_email: str,
        admin_user_id: str,
        admin_password: str,
        legal_basis: str,
        legal_basis_text: str,
    ) -> PurgeExecuteResult:
        """Validate double confirmation and persist a redaction record.

        Execute delegates the actual tombstone and crypto-shred mutations to
        the repository so the service can keep the confirmation checks small.
        """
        target_user = await self._resolve_target_user(user_id)
        _validate_legal_basis(legal_basis, legal_basis_text)
        if confirm_email.strip().lower() != target_user.email.lower():
            raise HTTPException(400, "Confirmation email does not match the target user")
        if not await self._repository.verify_admin_password(admin_user_id, admin_password):
            raise HTTPException(403, "Admin password verification failed")

        impact = await self._repository.preview_impact(
            tenant_id=tenant_id,
            user_id=target_user.id,
            target_email=target_user.email,
            mode=mode,
        )
        redaction_id = await self._repository.record_redaction(
            tenant_id=tenant_id,
            target_user=target_user,
            redacted_by_user_id=admin_user_id,
            mode=mode,
            legal_basis=legal_basis,
            legal_basis_text=legal_basis_text.strip(),
            impact=impact,
        )
        return PurgeExecuteResult(
            redaction_id=redaction_id,
            redaction_ref=f"[REDACTED:{redaction_id}]",
            target_user=target_user,
            mode=mode,
            impact=impact,
        )

    async def _resolve_target_user(self, user_id_or_email: str) -> PurgeTargetUser:
        target_user = await self._repository.resolve_user(user_id_or_email.strip())
        if target_user is None:
            raise HTTPException(404, "Target user not found")
        return target_user


def _validate_legal_basis(legal_basis: str, legal_basis_text: str) -> None:
    if legal_basis not in LEGAL_BASIS_VALUES:
        allowed = ", ".join(sorted(LEGAL_BASIS_VALUES))
        raise HTTPException(400, f"Legal basis must be one of: {allowed}")
    if not legal_basis_text.strip():
        raise HTTPException(400, "Legal basis detail is required")
