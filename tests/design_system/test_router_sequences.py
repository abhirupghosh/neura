"""Focused regression coverage for ``GET /api/design-system/sequences``.

The follow-up bug under NEURA-542 surfaced as:

  "Index probe failed: Design-system request failed: 500."

…on https://neura.abhirupghosh.com/design-system/sequences while
``action_sequences`` was empty. The user-visible empty state still rendered
(SWR keeps previous data), but the call returned an unhandled-exception 500.

Investigation showed the existing pool-handling helper
:func:`neura.design_system.router._pool_or_503` only catches
:class:`DesignSystemNotConfiguredError`. Any other exception leaking out of
:func:`neura.design_system.pool.get_pool` (e.g. ``asyncpg.PostgresError``,
``ConnectionRefusedError``, ``socket.gaierror``) propagates as a 500.

This module locks down three things:

1. The empty-DB happy path returns ``200`` with ``[]``.
2. When the pool layer raises a *configured* failure
   (``DesignSystemNotConfiguredError``) we surface ``503`` — already covered
   in ``test_router.py``; we keep one assertion here so the sequences
   contract is colocated.
3. When the pool layer raises a *transient* failure (DB unreachable, pool
   exhausted, DNS hiccup, …) we surface a structured ``503`` rather than a
   bare ``500``. That is the regression the production warning report
   describes — fixing the symptom keeps the lens "still usable" even when
   the backing pool blips.
"""

from __future__ import annotations

import sys
from typing import Any
from unittest.mock import AsyncMock

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import neura.design_system.router  # noqa: F401 — populate sys.modules
from neura.design_system.config import get_design_system_settings
from neura.design_system.pool import DesignSystemNotConfiguredError

ds_router = sys.modules["neura.design_system.router"]


# ---------------------------------------------------------------------------
# Shared fixtures (mirror test_router.py — kept local so this module is
# fully self-contained and runnable in isolation via ``pytest -k sequences``)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_design_system_settings_cache(monkeypatch: pytest.MonkeyPatch) -> Any:
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    monkeypatch.delenv("DESIGN_SYSTEM_STORYBOOK_URL", raising=False)
    yield
    get_design_system_settings.cache_clear()


@pytest.fixture()
def _unconfigured_client() -> TestClient:
    """Client WITHOUT the ``_pool_or_503`` shim so the real helper runs."""
    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.include_router(ds_router.router)
    return TestClient(app)


@pytest.fixture()
def _shimmed_client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Client WITH the pool helper stubbed — for happy-path tests."""
    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    sentinel = object()

    async def _fake_pool_or_503() -> object:
        return sentinel

    monkeypatch.setattr(ds_router, "_pool_or_503", _fake_pool_or_503)

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.include_router(ds_router.router)
    return TestClient(app)


def _patch_sequences_repo(monkeypatch: pytest.MonkeyPatch, repo: AsyncMock) -> None:
    """Swap the ``SequencesRepo`` constructor so the router's call hits ``repo``."""
    monkeypatch.setattr(ds_router, "SequencesRepo", lambda _pool: repo)


# ---------------------------------------------------------------------------
# 1. Happy path — empty DB returns []
# ---------------------------------------------------------------------------


class TestEmptyDatabaseHappyPath:
    """Production state today: ``action_sequences`` is empty.

    The endpoint MUST return ``200`` + ``[]`` so the empty-state hero
    renders and the FootnoteBlock does not flag the probe as failed.
    """

    def test_list_sequences_empty_table_returns_200_and_empty_array(
        self, _shimmed_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[])
        _patch_sequences_repo(monkeypatch, repo)

        resp = _shimmed_client.get("/api/design-system/sequences")

        assert resp.status_code == 200
        assert resp.json() == []
        repo.list.assert_awaited_once_with(status=None)

    def test_list_sequences_with_status_filter_threads_through(
        self, _shimmed_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[])
        _patch_sequences_repo(monkeypatch, repo)

        resp = _shimmed_client.get("/api/design-system/sequences?status=approved")

        assert resp.status_code == 200
        repo.list.assert_awaited_once_with(status="approved")


# ---------------------------------------------------------------------------
# 2. Configured-pool 503 path (regression guard for the canonical case)
# ---------------------------------------------------------------------------


class TestPoolNotConfiguredReturns503:
    def test_returns_structured_503(
        self, _unconfigured_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _raises() -> Any:
            raise DesignSystemNotConfiguredError(
                "DESIGN_SYSTEM_DATABASE_URL is not configured."
            )

        monkeypatch.setattr(ds_router, "get_pool", _raises)

        resp = _unconfigured_client.get("/api/design-system/sequences")

        assert resp.status_code == 503
        assert resp.json()["detail"]["error"] == "design_system_not_configured"


# ---------------------------------------------------------------------------
# 3. Transient pool-creation failure — the NEURA-542 follow-up bug
# ---------------------------------------------------------------------------


class TestTransientPoolFailureSurfacesAsServiceUnavailable:
    """When the design-system Postgres is unreachable, the endpoint MUST
    NOT 500.

    Before the fix:
        ``_pool_or_503`` only caught ``DesignSystemNotConfiguredError``. Any
        other exception escaping ``get_pool`` (``asyncpg.PostgresError``,
        ``OSError``, ``ConnectionRefusedError``, …) propagated and FastAPI's
        default handler responded with ``500`` — which is what the user saw
        in production.

    After the fix:
        Unexpected pool-layer exceptions are caught and surfaced as a
        structured ``503`` so the empty-state lens stays usable and Sentry /
        structlog capture the underlying cause.
    """

    @pytest.mark.parametrize(
        "exc",
        [
            ConnectionRefusedError("Connection refused"),
            OSError("DNS lookup failed"),
            asyncpg.exceptions.PostgresConnectionError("server closed the connection"),
            RuntimeError("pool initialisation failed"),
        ],
    )
    def test_transient_pool_error_returns_503_not_500(
        self,
        _unconfigured_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        exc: BaseException,
    ) -> None:
        async def _raises() -> Any:
            raise exc

        monkeypatch.setattr(ds_router, "get_pool", _raises)

        resp = _unconfigured_client.get("/api/design-system/sequences")

        # The contract: every unexpected pool failure surfaces as 503 with
        # a structured detail payload. We deliberately do NOT pin the
        # exact ``error`` slug for this branch because the frontend only
        # uses the HTTP status to decide which empty-state to render —
        # but the detail MUST be a dict so callers can introspect later.
        assert resp.status_code == 503, (
            f"transient pool error ({type(exc).__name__}) leaked as "
            f"{resp.status_code} — fix _pool_or_503 to catch wider failures"
        )
        body = resp.json()
        assert isinstance(body.get("detail"), dict)
        assert body["detail"].get("error") in {
            "design_system_unavailable",
            "design_system_not_configured",
        }
