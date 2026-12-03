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
        "get_by_auth_user_id",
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


# ---------------------------------------------------------------------------
# Telemetry read scopes — api_telemetry._is_org_admin
# ---------------------------------------------------------------------------
#
# The gates above all answer "may this caller act?". These answer "whose rows
# may this caller read?" — and they are the ones the identity-substitution
# fix could have been silently undone by.
#
# ``_is_org_admin`` used to re-read ``users.role`` through
# ``ctx.user_repo.get_by_id`` keyed by the signed id. That was the right
# defence while the unsigned ``X-User-Role`` header could overwrite the
# in-memory role. Once ``api_auth`` stopped honouring the header and started
# *demoting* an admin row adopted by the unsigned ``X-User-Email``
# (``_drop_admin_on_unverified_email_link``), the re-read inverted: it
# returned the stored ``admin`` and threw the demotion away. An attacker who
# signed an unused id and sent an admin's address would have been demoted to
# viewer for every ``_require_admin`` route in this file, and then handed
# ``scope=org`` and every other user's telemetry anyway.
#
# So these drive the real ``api_auth_dependency``, exactly like the rest of
# the file — a stub on ``request.state.user`` cannot express the bug.


def _telemetry_read_client() -> tuple[TestClient, AsyncMock]:
    from neura.db.repositories.telemetry_agg_repo import TelemetryAggregateRepository
    from neura.server.api_telemetry import telemetry_read_router

    real = TelemetryAggregateRepository(db=None)  # type: ignore[arg-type]
    agg_repo = AsyncMock(spec=TelemetryAggregateRepository)
    agg_repo.spec.side_effect = real.spec
    agg_repo.kind_supports_group_by.side_effect = real.kind_supports_group_by
    agg_repo.query.return_value = ([], False)
    app = _app(telemetry_read_router, {"telemetry_agg_repo": agg_repo})
    return TestClient(app), agg_repo


def test_capabilities_denies_org_read_to_an_unverified_email_link() -> None:
    """The signed id is unknown; the admin row is reached by email alone.

    ``/capabilities`` is what the dashboard branches on, so it has to report
    the demotion rather than the stored row — otherwise the UI offers an
    org-wide preset that the enforcing gate will 403.
    """
    client, _ = _telemetry_read_client()

    with _stored_admin_reachable_only_by_email() as repo:
        response = client.get(
            "/api/telemetry/capabilities",
            headers=_headers_for("random-unused-uuid", email="abhirup.ghosh@abhirupghosh.com"),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_admin"] is False
    assert body["can_read_org"] is False
    # Identity was resolved once, by the signed id then the email — the read
    # scope gate adds no lookup of its own, which is the whole point.
    assert [call[0] for call in repo.mock_calls] == [
        "get_by_id",
        "get_by_auth_user_id",
        "get_by_email_any_status",
    ]


def test_scope_org_rejects_an_unverified_email_link() -> None:
    """The enforcing half of the same question: no cross-user rows."""
    client, agg_repo = _telemetry_read_client()

    with _stored_admin_reachable_only_by_email():
        response = client.get(
            "/api/telemetry/agg/sessions?scope=org",
            headers=_headers_for("random-unused-uuid", email="abhirup.ghosh@abhirupghosh.com"),
        )

    assert response.status_code == 403
    assert "admin" in response.json()["detail"].lower()
    agg_repo.query.assert_not_awaited()


def test_capabilities_allows_a_genuine_stored_admin() -> None:
    """Signed id == ``users.id`` of an admin row → the real thing."""
    client, _ = _telemetry_read_client()

    with _stored_role("admin"):
        response = client.get(
            "/api/telemetry/capabilities",
            headers=_headers(header_role="viewer"),
        )

    assert response.status_code == 200, response.text
    assert response.json()["is_admin"] is True
    assert response.json()["can_read_org"] is True


def test_scope_org_allows_a_genuine_stored_admin() -> None:
    client, agg_repo = _telemetry_read_client()

    with _stored_role("admin"):
        response = client.get(
            "/api/telemetry/agg/sessions?scope=org",
            headers=_headers(header_role="viewer"),
        )

    assert response.status_code == 200, response.text
    agg_repo.query.assert_awaited_once()
    # ``scope=org`` means no user predicate at all — the admin read really
    # did widen, so the 403 above is denying something real.
    assert agg_repo.query.await_args.kwargs["user_id"] is None


def test_spoofed_role_header_cannot_buy_an_org_read() -> None:
    """The original bug, restated at the scope gate rather than a 403 route."""
    client, agg_repo = _telemetry_read_client()

    with _stored_role("viewer"):
        response = client.get(
            "/api/telemetry/agg/sessions?scope=org",
            headers=_headers(header_role="admin"),
        )

    assert response.status_code == 403
    agg_repo.query.assert_not_awaited()


# ---------------------------------------------------------------------------
# Operator-verified Better Auth link — users.auth_user_id
# ---------------------------------------------------------------------------


@contextmanager
def _stored_admin_linked_to(auth_user_id: str | None) -> Iterator[AsyncMock]:
    """Admin row reached by email whose ``auth_user_id`` an operator set."""
    admin_row = _stored_row("admin")
    admin_row.id = "a0000000-0000-0000-0000-000000000001"
    admin_row.email = "abhirup.ghosh@abhirupghosh.com"
    admin_row.auth_user_id = auth_user_id
    repo = AsyncMock()
    repo.get_by_id.return_value = None
    repo.get_by_auth_user_id.side_effect = lambda value: (
        admin_row if auth_user_id and value == auth_user_id else None
    )
    repo.get_by_email_any_status.return_value = admin_row
    with (
        patch("neura.server.api_auth._get_api_auth_token", return_value=SHARED_TOKEN),
        patch("neura.db.repositories.user_repo.UserRepository", return_value=repo),
    ):
        yield repo


def test_verified_auth_link_keeps_the_stored_admin_role() -> None:
    client, service = _purge_client()

    with _stored_admin_linked_to("better-auth-id-123"):
        response = client.post(
            "/api/admin/purge/preview",
            headers=_headers_for("better-auth-id-123", email="abhirup.ghosh@abhirupghosh.com"),
            json=_PURGE_BODY,
        )

    assert response.status_code == 200
    assert len(service.preview_calls) == 1


@pytest.mark.parametrize("linked", [None, "", "someone-else"])
def test_email_link_without_a_matching_auth_id_still_drops_admin(linked) -> None:
    client, service = _purge_client()

    with _stored_admin_linked_to(linked):
        response = client.post(
            "/api/admin/purge/preview",
            headers=_headers_for("better-auth-id-123", email="abhirup.ghosh@abhirupghosh.com"),
            json=_PURGE_BODY,
        )

    assert response.status_code == 403
    assert not service.preview_calls


def test_verified_link_is_found_without_consulting_the_email_header() -> None:
    client, service = _purge_client()

    with _stored_admin_linked_to("better-auth-id-123") as repo:
        response = client.post(
            "/api/admin/purge/preview",
            headers=_headers_for("better-auth-id-123", email="someone-else@abhirupghosh.com"),
            json=_PURGE_BODY,
        )

    assert response.status_code == 200
    assert len(service.preview_calls) == 1
    repo.get_by_email_any_status.assert_not_called()


def test_unverified_email_link_cannot_mint_an_api_token() -> None:
    """Minting would turn the unsigned email link into a durable credential.

    A token authenticates as the stored row directly (with its stored role), so
    minting one through an email-adopted request would undo the demotion.
    """
    from neura.server.api_me import me_router

    token_repo = AsyncMock()
    client = TestClient(_app(me_router, {"user_api_token_repo": token_repo}))

    with _stored_admin_reachable_only_by_email():
        response = client.post(
            "/api/me/api-tokens",
            headers=_headers_for("random-unused-uuid", email="abhirup.ghosh@abhirupghosh.com"),
            json={},
        )

    assert response.status_code == 403
    token_repo.create.assert_not_called()


def test_row_to_user_ignores_columns_the_dataclass_does_not_know() -> None:
    from neura.db.repositories.user_repo import _row_to_user

    row = {f: getattr(_stored_row("viewer"), f) for f in User.__dataclass_fields__}
    row["column_added_by_a_future_migration"] = "x"

    assert _row_to_user(row).id == USER_ID


@pytest.mark.parametrize(
    ("router_path", "attr", "method", "path", "body"),
    [
        (
            "neura.server.api_identities",
            "identities_router",
            "get",
            "/api/identities/github/begin",
            None,
        ),
        (
            "neura.server.api_identities",
            "identities_router",
            "delete",
            "/api/identities/github",
            None,
        ),
        (
            "neura.server.api_identities",
            "identities_router",
            "post",
            "/api/identities/complete",
            {"token": "t"},
        ),
        (
            "neura.server.api_codex_credentials",
            "codex_credentials_router",
            "post",
            "/api/codex/credentials",
            {"consent": True, "auth_json": {}},
        ),
        (
            "neura.server.api_codex_credentials",
            "codex_credentials_router",
            "delete",
            "/api/codex/credentials",
            None,
        ),
    ],
)
def test_unverified_email_link_cannot_write_credentials_or_identities(
    router_path, attr, method, path, body
) -> None:
    import importlib

    router = getattr(importlib.import_module(router_path), attr)
    client = TestClient(_app(router, {}), raise_server_exceptions=False)

    with _stored_admin_reachable_only_by_email():
        kwargs = {
            "headers": _headers_for("random-unused-uuid", email="abhirup.ghosh@abhirupghosh.com")
        }
        if body is not None:
            kwargs["json"] = body
        response = getattr(client, method)(path, **kwargs)

    assert response.status_code == 403
    assert "verified account link" in response.json()["detail"]


async def test_auth_link_lookup_tolerates_the_column_not_existing_yet() -> None:
    from neura.db.repositories.user_repo import UserRepository

    class _UndefinedColumnError(Exception):
        sqlstate = "42703"

    repo = UserRepository(db=object())
    repo._execute = AsyncMock(
        side_effect=_UndefinedColumnError('column "auth_user_id" does not exist')
    )

    assert await repo.get_by_auth_user_id("better-auth-id-123") is None
