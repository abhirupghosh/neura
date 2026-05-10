"""Tests for the admin purge service seam."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from fastapi import HTTPException

from neura.admin.purge import (
    AdminPurgeService,
    PurgeImpactSummary,
    PurgeMode,
    PurgeTargetUser,
)


@dataclass
class FakeAdminUser:
    id: str = "admin-1"
    password: str = "correct-password"

    def verify_password(self, password: str) -> bool:
        return password == self.password


@dataclass
class FakePurgeRepository:
    target_user: PurgeTargetUser | None = PurgeTargetUser(
        id="user-1",
        email="ephemeral@abhirupghosh.com",
        name="Ephemeral User",
        role="viewer",
    )
    admin_user: FakeAdminUser | None = field(default_factory=FakeAdminUser)
    impact: PurgeImpactSummary = PurgeImpactSummary(
        entity_count=2,
        edge_count=3,
        audit_count=5,
        projection_count=7,
        embedding_count=0,
        redaction_count=1,
    )
    preview_calls: list[tuple[str, str]] = field(default_factory=list)
    redaction_calls: list[dict] = field(default_factory=list)

    async def resolve_user(self, user_id_or_email: str) -> PurgeTargetUser | None:
        if self.target_user and user_id_or_email in {self.target_user.id, self.target_user.email}:
            return self.target_user
        return None

    async def preview_impact(
        self,
        *,
        tenant_id: str,
        user_id: str,
        target_email: str,
        mode: PurgeMode,
    ) -> PurgeImpactSummary:
        self.preview_calls.append((tenant_id, user_id))
        assert target_email == self.target_user.email
        assert mode in {"crypto_shred", "tombstone", "both"}
        return self.impact

    async def get_user_for_password_check(self, user_id: str) -> object | None:
        return self.admin_user if user_id == "admin-1" else None

    async def verify_admin_password(self, user_id: str, password: str) -> bool:
        admin_user = await self.get_user_for_password_check(user_id)
        verify_password = getattr(admin_user, "verify_password", None)
        return bool(callable(verify_password) and verify_password(password))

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
    ) -> str:
        self.redaction_calls.append(
            {
                "tenant_id": tenant_id,
                "target_user": target_user,
                "redacted_by_user_id": redacted_by_user_id,
                "mode": mode,
                "legal_basis": legal_basis,
                "legal_basis_text": legal_basis_text,
                "impact": impact,
            }
        )
        return "redaction-1"


@pytest.mark.asyncio
async def test_preview_returns_impact_without_recording_redaction() -> None:
    repo = FakePurgeRepository()
    service = AdminPurgeService(repo)

    result = await service.preview(
        tenant_id="platform",
        user_id="ephemeral@abhirupghosh.com",
        mode="crypto_shred",
    )

    assert result.target_user.email == "ephemeral@abhirupghosh.com"
    assert result.impact.entity_count == 2
    assert result.safe_to_preview is True
    assert repo.preview_calls == [("platform", "user-1")]
    assert repo.redaction_calls == []


@pytest.mark.asyncio
async def test_execute_requires_confirm_email_match() -> None:
    service = AdminPurgeService(FakePurgeRepository())

    with pytest.raises(HTTPException) as exc:
        await service.execute(
            tenant_id="platform",
            user_id="user-1",
            mode="both",
            confirm_email="wrong@abhirupghosh.com",
            admin_user_id="admin-1",
            admin_password="correct-password",
            legal_basis="gdpr_erasure_request",
            legal_basis_text="user requested erasure",
        )

    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_execute_requires_legal_basis_detail() -> None:
    service = AdminPurgeService(FakePurgeRepository())

    with pytest.raises(HTTPException) as exc:
        await service.execute(
            tenant_id="platform",
            user_id="user-1",
            mode="both",
            confirm_email="ephemeral@abhirupghosh.com",
            admin_user_id="admin-1",
            admin_password="correct-password",
            legal_basis="gdpr_erasure_request",
            legal_basis_text=" ",
        )

    assert exc.value.status_code == 400
    assert exc.value.detail == "Legal basis detail is required"


@pytest.mark.asyncio
async def test_execute_rejects_unknown_legal_basis_with_allowed_values() -> None:
    service = AdminPurgeService(FakePurgeRepository())

    with pytest.raises(HTTPException) as exc:
        await service.execute(
            tenant_id="platform",
            user_id="user-1",
            mode="both",
            confirm_email="ephemeral@abhirupghosh.com",
            admin_user_id="admin-1",
            admin_password="correct-password",
            legal_basis="",
            legal_basis_text="test purge",
        )

    assert exc.value.status_code == 400
    assert "Legal basis must be one of:" in exc.value.detail


@pytest.mark.asyncio
async def test_execute_requires_admin_password() -> None:
    service = AdminPurgeService(FakePurgeRepository())

    with pytest.raises(HTTPException) as exc:
        await service.execute(
            tenant_id="platform",
            user_id="user-1",
            mode="both",
            confirm_email="ephemeral@abhirupghosh.com",
            admin_user_id="admin-1",
            admin_password="wrong-password",
            legal_basis="gdpr_erasure_request",
            legal_basis_text="user requested erasure",
        )

    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_execute_records_redaction_with_fake_repository() -> None:
    repo = FakePurgeRepository()
    service = AdminPurgeService(repo)

    result = await service.execute(
        tenant_id="platform",
        user_id="user-1",
        mode="tombstone",
        confirm_email="ephemeral@abhirupghosh.com",
        admin_user_id="admin-1",
        admin_password="correct-password",
        legal_basis="gdpr_erasure_request",
        legal_basis_text="user requested erasure",
    )

    assert result.redaction_id == "redaction-1"
    assert result.redaction_ref == "[REDACTED:redaction-1]"
    assert repo.redaction_calls[0]["mode"] == "tombstone"
    assert repo.redaction_calls[0]["impact"] == repo.impact
