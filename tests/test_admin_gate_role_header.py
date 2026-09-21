"""Admin gates must not honour the unsigned ``X-User-Role`` header.

Every test here drives a real admin route through the *real*
``api_auth_dependency`` → ``_populate_user_from_proxy`` path rather than
stubbing ``request.state.user``, because the bug being locked out lived
precisely in that population step: it copied ``X-User-Role`` onto the user
object, and only ``X-User-Id`` is HMAC-signed. A caller holding the shared
``API_AUTH_TOKEN`` could therefore pair a validly signed viewer id with
``X-User-Role: admin`` and walk through every ``_require_admin``.

Each route family gets the same pair:

* stored **viewer** + spoofed ``X-User-Role: admin`` → 403
* stored **admin** (header says ``viewer``) → past the gate

The second half matters as much as the first: it proves the gates still let
real admins through, and that the header is not authority in the *other*
direction either.
"""

from __future__ import annotations

import hmac
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.config import get_settings
from neura.db.models.user import User
from neura.server.api_auth import get_rate_limiter, get_read_rate_limiter

SHARED_TOKEN = "shared-api-token"
USER_ID = "better-auth-user-id"


@pytest.fixture(autouse=True)
def _reset_limiters() -> Iterator[None]:
    """Keep the module-level sliding windows from leaking between tests."""
    get_rate_limiter().reset()
    get_read_rate_limiter().reset()
    yield
    get_rate_limiter().reset()
    get_read_rate_limiter().reset()


def _stored_row(role: str) -> User:
    return User(
        id=USER_ID,
        email="person@abhirupghosh.com",
        name="Person",
        password_hash=User.hash_password("placeholder-secret"),
        api_token=None,
        role=role,
        agent_slot=None,
        is_active=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def _headers(*, header_role: str) -> dict[str, str]:
    """Shared-token auth plus a correctly signed ``X-User-Id``.

    The signature is genuine — this is not a forged-identity test. The point
    is that a caller who can legitimately produce it still cannot pick their
    own role.
    """
    signature = hmac.new(SHARED_TOKEN.encode(), USER_ID.encode(), "sha256").hexdigest()
    return {
        "Authorization": f"Bearer {SHARED_TOKEN}",
        "x-user-id": USER_ID,
        "x-user-id-signature": signature,
        "x-user-email": "person@abhirupghosh.com",
        "x-user-name": "Person",
        "x-user-role": header_role,
    }


@contextmanager
def _stored_role(role: str) -> Iterator[AsyncMock]:
    """Patch the users repo so ``users.role`` is *role* for this request."""
    repo = AsyncMock()
    repo.get_by_id.return_value = _stored_row(role)
    with (
        patch("neura.server.api_auth._get_api_auth_token", return_value=SHARED_TOKEN),
        patch("neura.db.repositories.user_repo.UserRepository", return_value=repo),
    ):
        yield repo


def _app(router, ctx_attrs: dict[str, object]) -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    # A truthy db_pool is what sends ``_populate_user_from_proxy`` down the
    # stored-row branch instead of the viewer-pinned fallback dict.
    app.state.ctx = SimpleNamespace(db_pool=object(), **ctx_attrs)
    return app


# ---------------------------------------------------------------------------
# GitHub App admin routes — api_github_app._require_admin
# ---------------------------------------------------------------------------


def _github_app_client() -> TestClient:
    from neura.server.api_github_app import github_app_router

    return TestClient(_app(github_app_router, {}))


_MANIFEST_BODY = {
    "name": "Neura Test",
    "url": "https://neura.abhirupghosh.com",
    "redirect_url": "https://api.example.com/api/github-app/manifest/callback",
}


def test_github_app_admin_rejects_spoofed_role_header() -> None:
    client = _github_app_client()

    with _stored_role("viewer"), patch("neura.server.api_github_app._redis_setex", new=AsyncMock()):
        response = client.post(
            "/api/github-app/admin/manifest",
            headers=_headers(header_role="admin"),
            json=_MANIFEST_BODY,
        )

    assert response.status_code == 403
    assert response.json()["detail"] == "Admin access required"


def test_github_app_admin_allows_stored_admin() -> None:
    client = _github_app_client()

    with _stored_role("admin"), patch("neura.server.api_github_app._redis_setex", new=AsyncMock()):
        response = client.post(
            "/api/github-app/admin/manifest",
            headers=_headers(header_role="viewer"),
            json=_MANIFEST_BODY,
        )

    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Admin purge — api_admin_purge._require_admin
# ---------------------------------------------------------------------------


class _FakePurgeService:
    def __init__(self) -> None:
        self.preview_calls: list[dict] = []

    async def preview(self, **kwargs):
        from neura.admin.purge import PurgeImpactSummary, PurgePreviewResult, PurgeTargetUser

        self.preview_calls.append(kwargs)
        return PurgePreviewResult(
            target_user=PurgeTargetUser(
                id="user-1",
                email="ephemeral@abhirupghosh.com",
                name="Ephemeral User",
                role="viewer",
            ),
            mode=kwargs["mode"],
            impact=PurgeImpactSummary(
                entity_count=0,
                edge_count=0,
                audit_count=0,
                projection_count=0,
                embedding_count=0,
                redaction_count=0,
            ),
        )


def _purge_client() -> tuple[TestClient, _FakePurgeService]:
    from neura.server.api import api_router

    service = _FakePurgeService()
    return TestClient(_app(api_router, {"admin_purge_service": service})), service


_PURGE_BODY = {"user_id": "user-1", "mode": "both"}


def test_admin_purge_rejects_spoofed_role_header() -> None:
    client, service = _purge_client()

    with _stored_role("viewer"):
        response = client.post(
            "/api/admin/purge/preview",
            headers=_headers(header_role="admin"),
            json=_PURGE_BODY,
        )

    assert response.status_code == 403
    assert service.preview_calls == []


def test_admin_purge_allows_stored_admin() -> None:
    client, service = _purge_client()

    with _stored_role("admin"):
        response = client.post(
            "/api/admin/purge/preview",
            headers=_headers(header_role="viewer"),
            json=_PURGE_BODY,
        )

    assert response.status_code == 200
    assert len(service.preview_calls) == 1


# ---------------------------------------------------------------------------
# Telemetry /admin/purge — api_telemetry._require_admin
# ---------------------------------------------------------------------------


def _telemetry_client() -> tuple[TestClient, AsyncMock]:
    from neura.server.api_telemetry import telemetry_router

    events_repo = AsyncMock()
    return (
        TestClient(_app(telemetry_router, {"telemetry_event_repo": events_repo})),
        events_repo,
    )


_TELEMETRY_PURGE_BODY = {"confirm": "PURGE_TELEMETRY"}


def test_telemetry_admin_purge_rejects_spoofed_role_header() -> None:
    client, events_repo = _telemetry_client()

    with _stored_role("viewer"):
        response = client.post(
            "/api/telemetry/admin/purge",
            headers=_headers(header_role="admin"),
            json=_TELEMETRY_PURGE_BODY,
        )

    assert response.status_code == 403
    events_repo.purge_substrate.assert_not_awaited()


def test_telemetry_admin_purge_allows_stored_admin() -> None:
    client, events_repo = _telemetry_client()

    with _stored_role("admin"):
        response = client.post(
            "/api/telemetry/admin/purge",
            headers=_headers(header_role="viewer"),
            json=_TELEMETRY_PURGE_BODY,
        )

    assert response.status_code == 200
    events_repo.purge_substrate.assert_awaited_once()


# ---------------------------------------------------------------------------
# Admin orchestration seed-test-data — api_admin_orchestration._require_admin
# ---------------------------------------------------------------------------


class _FakeSeedService:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def seed_test_data(self, **kwargs):
        self.calls.append(kwargs)
        return {"seed_id": "seed-1", "created": {"projects": 1}}


def _orchestration_client() -> tuple[TestClient, _FakeSeedService]:
    from neura.server.api import api_router

    service = _FakeSeedService()
    return TestClient(_app(api_router, {"e2e_seed_service": service})), service


def test_orchestration_seed_rejects_spoofed_role_header() -> None:
    client, service = _orchestration_client()

    with _stored_role("viewer"):
        response = client.post(
            "/api/proxy/admin/seed-test-data",
            headers=_headers(header_role="admin"),
            json={"scenario": "basic", "args": {}},
        )

    assert response.status_code == 403
    assert service.calls == []


def test_orchestration_seed_allows_stored_admin() -> None:
    client, service = _orchestration_client()

    with _stored_role("admin"):
        response = client.post(
            "/api/proxy/admin/seed-test-data",
            headers=_headers(header_role="viewer"),
            json={"scenario": "basic", "args": {}},
        )

    assert response.status_code == 200
    assert len(service.calls) == 1


def test_orchestration_onboarding_state_rejects_spoofed_role_for_another_user() -> None:
    """The cross-user read at ``/proxy/onboarding/{id}/state`` is role-gated too."""
    from neura.server.api import api_router

    onboarding = AsyncMock()
    client = TestClient(_app(api_router, {"onboarding_proxy_service": onboarding}))

    with _stored_role("viewer"):
        response = client.get(
            "/api/proxy/onboarding/someone-else/state",
            headers=_headers(header_role="admin"),
        )

    assert response.status_code == 403
    onboarding.get_onboarding_state.assert_not_awaited()


# ---------------------------------------------------------------------------
# Automations org-scope create — api_automations._is_admin
# ---------------------------------------------------------------------------


@pytest.fixture
def _automations_enabled(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_TICK_SECRET", "tick")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _automations_client() -> tuple[TestClient, AsyncMock]:
    from neura.server.api_automations import automations_router

    automation_repo = AsyncMock()
    automation_repo.create.return_value = {
        "id": "auto-1",
        "kind": "github_ship_brief",
        "kind_version": 1,
        "scope": "org",
        "owner_user_id": USER_ID,
        "name": "Test",
        "description": None,
        "schedule_cron": "0 9 * * *",
        "schedule_tz": "UTC",
        "next_run_at": datetime(2026, 5, 28, 9, 0, tzinfo=UTC).isoformat(),
        "paused": False,
        "inputs": {"repos": ["a/b"]},
        "model_config": {"provider": "deepseek"},
        "tool_grants": {"mcp_servers": ["github"], "dollar_cap": 1.0},
        "fan_out": None,
        "created_at": datetime(2026, 5, 27, 9, 0, tzinfo=UTC).isoformat(),
        "updated_at": datetime(2026, 5, 27, 9, 0, tzinfo=UTC).isoformat(),
    }
    app = _app(
        automations_router,
        {"automation_repo": automation_repo, "automation_run_repo": AsyncMock()},
    )
    return TestClient(app), automation_repo


_ORG_CREATE_BODY = {
    "kind": "github_ship_brief",
    "kind_version": 1,
    "scope": "org",
    "name": "Test",
    "inputs": {"repos": ["a/b"]},
}


@pytest.mark.usefixtures("_automations_enabled")
def test_automations_org_create_rejects_spoofed_role_header() -> None:
    client, automation_repo = _automations_client()

    with _stored_role("viewer"):
        response = client.post(
            "/api/automations",
            headers=_headers(header_role="admin"),
            json=_ORG_CREATE_BODY,
        )

    assert response.status_code == 403
    assert response.json()["detail"] == "Org-scope automations require admin"
    automation_repo.create.assert_not_awaited()


@pytest.mark.usefixtures("_automations_enabled")
def test_automations_org_create_allows_stored_admin() -> None:
    client, automation_repo = _automations_client()

    with _stored_role("admin"):
        response = client.post(
            "/api/automations",
            headers=_headers(header_role="viewer"),
            json=_ORG_CREATE_BODY,
        )

    assert response.status_code == 201
    automation_repo.create.assert_awaited_once()


# ---------------------------------------------------------------------------
# Identity substitution — the row the request *becomes*
# ---------------------------------------------------------------------------
#
# The gates above ask "what is this user's role?". These two ask the prior
# question: "which stored row is this user?". Only ``X-User-Id`` is signed, so
# the answer must come from it — never from ``X-User-Email``.


def _headers_for(user_id: str, *, email: str) -> dict[str, str]:
    signature = hmac.new(SHARED_TOKEN.encode(), user_id.encode(), "sha256").hexdigest()
    return {
        "Authorization": f"Bearer {SHARED_TOKEN}",
        "x-user-id": user_id,
        "x-user-id-signature": signature,
        "x-user-email": email,
        "x-user-name": "Caller Supplied",
        "x-user-role": "viewer",
    }


@contextmanager
def _stored_admin_reachable_only_by_email() -> Iterator[AsyncMock]:
    """No row for the signed id; an admin row under the asserted email."""
    admin_row = _stored_row("admin")
    admin_row.id = "a0000000-0000-0000-0000-000000000001"
    admin_row.email = "abhirup.ghosh@abhirupghosh.com"
    repo = AsyncMock()
    repo.get_by_id.return_value = None
    repo.get_by_email_any_status.return_value = admin_row
    with (
        patch("neura.server.api_auth._get_api_auth_token", return_value=SHARED_TOKEN),
        patch("neura.db.repositories.user_repo.UserRepository", return_value=repo),
    ):
        yield repo


def test_signed_unused_id_plus_admin_email_cannot_reach_an_admin_route() -> None:
    """Naming an admin's address must not make the caller that admin.

    The signed id is real but unknown to ``users``, so population falls to the
    email branch — where the row is chosen by an unsigned header. Carrying its
    stored role over would hand out the admin privilege that the rest of this
    file is busy protecting.
    """
    client, service = _purge_client()

    with _stored_admin_reachable_only_by_email() as repo:
        response = client.post(
            "/api/admin/purge/preview",
            headers=_headers_for("random-unused-uuid", email="abhirup.ghosh@abhirupghosh.com"),
            json=_PURGE_BODY,
        )

    assert response.status_code == 403
    assert response.json()["detail"] == "Admin access required"
    assert not service.preview_calls
    # The demotion is in memory: the stored row is never written to.
    assert [call[0] for call in repo.mock_calls] == [
        "get_by_id",
        "get_by_email_any_status",
    ]


def test_signed_id_of_a_stored_admin_is_still_that_admin() -> None:
    """The signed id *is* the identity — that is the trust boundary.

    Whoever can produce a valid ``X-User-Id-Signature`` can be any user,
    including an admin. That is why the signing key should not be the shared
    bearer token: see ``PROXY_IDENTITY_SIGNING_KEY`` in ``neura.config`` and
    the residual-risk section of the review record.
    """
    client, service = _purge_client()

    with _stored_role("admin"):
        response = client.post(
            "/api/admin/purge/preview",
            headers=_headers(header_role="viewer"),
            json=_PURGE_BODY,
        )

    assert response.status_code == 200
    assert len(service.preview_calls) == 1
