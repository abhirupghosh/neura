"""Tests for the hosted MCP server at ``/mcp/design-system``.

We test on three layers:

1. **ASGI bearer-auth** — mount the MCP app on a fresh FastAPI app and
   hit the endpoint without/with the right/wrong token.
2. **Tools** — pull each registered tool off the FastMCP instance and
   invoke its underlying ``fn`` directly with monkeypatched repos. This
   avoids needing an MCP client just to exercise the read paths.
3. **Resources** — read the URI through ``FastMCP.read_resource`` to
   confirm the committed docs are reachable.

The repo classes referenced by ``mcp_server.py`` are patched at the
module path so each tool sees a controllable fake. The pool is replaced
with a sentinel because the repos never actually use it (we stub
``get_pool`` too).
"""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import neura.design_system.mcp_server  # noqa: F401 — populate sys.modules
from neura.config import get_settings
from neura.design_system.config import get_design_system_settings

mcp_module = sys.modules["neura.design_system.mcp_server"]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _settings_isolation(monkeypatch: pytest.MonkeyPatch):
    """Each test starts from a deterministic settings snapshot."""
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("API_AUTH_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    yield
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()


@pytest.fixture()
def fake_pool() -> object:
    """Sentinel pool — repos are mocked so it's never touched."""

    class _FakePool:
        pass

    return _FakePool()


@pytest.fixture()
async def patched_pool(monkeypatch: pytest.MonkeyPatch, fake_pool: object):
    """Stub ``get_pool`` in the MCP module so tools don't dial the DB."""

    async def _fake_get_pool() -> object:
        return fake_pool

    monkeypatch.setattr(mcp_module, "get_pool", _fake_get_pool)
    return fake_pool


@pytest.fixture()
def app_with_mcp() -> FastAPI:
    """Fresh FastAPI app with only the MCP server mounted (no other routes)."""
    app = FastAPI()
    mcp_module.register_design_system_mcp(app)
    return app


@pytest.fixture()
def client(app_with_mcp: FastAPI) -> TestClient:
    return TestClient(app_with_mcp)


# ---------------------------------------------------------------------------
# Tool helpers
# ---------------------------------------------------------------------------


def _tool_fn(mcp: Any, name: str):
    """Return the raw async callable behind a registered MCP tool."""
    for tool in mcp._tool_manager.list_tools():
        if tool.name == name:
            return tool.fn
    raise AssertionError(f"tool not registered: {name}")


def _patch_repo(monkeypatch: pytest.MonkeyPatch, name: str, instance: Any) -> Any:
    """Replace ``mcp_server.<RepoCls>`` with a factory returning ``instance``."""

    def _factory(_pool: Any) -> Any:
        return instance

    monkeypatch.setattr(mcp_module, name, _factory)
    return instance


def _assert_error(
    result: Any,
    *,
    category: str,
    code: str,
    has_retry: bool | None = None,
) -> dict[str, Any]:
    """Assert ``result`` is the structured error envelope and return its body."""
    assert isinstance(result, dict), f"expected dict, got {type(result).__name__}"
    assert "error" in result, f"missing 'error' key in {result}"
    err = result["error"]
    assert err["category"] == category, f"category={err['category']}, want {category}"
    assert err["code"] == code, f"code={err['code']}, want {code}"
    assert isinstance(err["message"], str) and err["message"]
    # All tool errors carry a correlation_id from the @_instrumented decorator.
    assert "correlation_id" in err
    if has_retry is True:
        assert "retry_after_s" in err
    elif has_retry is False:
        assert "retry_after_s" not in err
    return err


# ---------------------------------------------------------------------------
# Model factories (mirrors the patterns used in tests/design_system/test_router.py)
# ---------------------------------------------------------------------------


def _block_prose() -> dict[str, str]:
    return {
        "when_used": "Used as a primary CTA when the user must commit to an action.",
        "how_behaves": "Solid fill, hover lifts elevation, focus shows ring.",
        "interactions": "Enter/Space activates; Tab focuses; 44px touch target.",
        "information": "Renders a label, optional leading icon.",
    }


def _make_component(**overrides: Any):
    from neura.design_system.models import Component

    row: dict[str, Any] = {
        "id": uuid4(),
        "slug": "button",
        "name": "Button",
        **_block_prose(),
        "category": "action",
        "tags": [],
        "status": "approved",
        "version": 1,
    }
    row.update(overrides)
    return Component.model_validate(row)


def _make_section(**overrides: Any):
    from neura.design_system.models import Section

    row: dict[str, Any] = {
        "id": uuid4(),
        "slug": "topbar",
        "name": "Topbar",
        **_block_prose(),
        "shell_area": "header",
        "status": "approved",
        "version": 1,
    }
    row.update(overrides)
    return Section.model_validate(row)


def _make_screen(**overrides: Any):
    from neura.design_system.models import Screen

    row: dict[str, Any] = {
        "id": uuid4(),
        "slug": "inbox",
        "name": "Inbox",
        **_block_prose(),
        "surface": "workshop",
        "status": "approved",
        "version": 1,
    }
    row.update(overrides)
    return Screen.model_validate(row)


def _make_page(**overrides: Any):
    from neura.design_system.models import Page

    row: dict[str, Any] = {
        "id": uuid4(),
        "slug": "inbox",
        "name": "Inbox",
        **_block_prose(),
        "surface": "workshop",
        "status": "approved",
        "version": 1,
    }
    row.update(overrides)
    return Page.model_validate(row)


def _make_flow(**overrides: Any):
    from neura.design_system.models import Flow

    row: dict[str, Any] = {
        "id": uuid4(),
        "slug": "onboarding",
        "name": "Onboarding",
        "user_persona": "first-time user",
        "status": "approved",
        "version": 1,
    }
    row.update(overrides)
    return Flow.model_validate(row)


def _make_sequence(**overrides: Any):
    from neura.design_system.models import ActionSequence

    row: dict[str, Any] = {
        "id": uuid4(),
        "slug": "submit-reply",
        "name": "Submit reply",
        "description": "Agent reviews and submits an AI-suggested reply.",
        "when_used": "Auto-reply confidence above 80%.",
        "user_goal": "Send the reply.",
        "emits_signals": [],
        "status": "approved",
        "version": 1,
    }
    row.update(overrides)
    return ActionSequence.model_validate(row)


def _make_prototype(**overrides: Any):
    from neura.design_system.models import Prototype

    row: dict[str, Any] = {
        "id": uuid4(),
        "target_kind": "component",
        "target_id": uuid4(),
        "source": "rendered",
        "image_url": "https://cdn/x.png",
        "thumbnail_url": "https://cdn/x_thumb.png",
        "is_live_rendition": True,
        "model": "storybook_capture",
    }
    row.update(overrides)
    return Prototype.model_validate(row)


def _full_component_row(slug: str = "button") -> dict[str, Any]:
    nested = {
        **_block_prose(),
        "tags": ["x"],
        "component_path": None,
        "props_schema": None,
        "default_props": None,
        "canonical_prototype_id": None,
    }
    return {
        "id": str(uuid4()),
        "slug": slug,
        "name": "Button",
        "category": "action",
        "status": "approved",
        "version": 1,
        "component": nested,
        "states": None,
        "prototypes": json.dumps([]),
        "actions": None,
        "animations": None,
        "revisions": None,
    }


# ===========================================================================
# Bearer auth — ASGI middleware
# ===========================================================================


class TestBearerAuth:
    """The MCP mount is gated by ``Authorization: Bearer <API_AUTH_TOKEN>``."""

    def test_health_401_without_token(self, client: TestClient) -> None:
        resp = client.get("/mcp/design-system/health")
        assert resp.status_code == 401
        # Structured error envelope (audit item #4)
        body = resp.json()
        assert body["error"]["category"] == "client"
        assert body["error"]["code"] == "unauthorized"

    def test_health_401_with_wrong_token(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert resp.status_code == 401

    def test_health_200_with_correct_token(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With a healthy mocked pool, /health reports status=healthy."""
        # Mock the DB ping so we don't dial a real Postgres.
        fake_pool = AsyncMock()
        fake_pool.fetchval = AsyncMock(return_value=1)
        fake_pool.is_closing = lambda: False

        async def _fake_get_pool() -> object:
            return fake_pool

        monkeypatch.setattr(mcp_module, "get_pool", _fake_get_pool)

        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "healthy"
        assert body["transport"] == "streamable_http"
        assert body["tool_count"] >= 15
        assert body["checks"]["db_pool"]["status"] == "healthy"
        assert "latency_ms" in body["checks"]["db_pool"]
        assert body["checks"]["schema_docs"]["status"] == "healthy"
        assert body["checks"]["schema_docs"]["field_count"] > 0
        # checked_at is ISO 8601 (ends in Z or +00:00)
        assert body["checked_at"].endswith("Z") or "+" in body["checked_at"]

    def test_mcp_endpoint_401_without_token(self, client: TestClient) -> None:
        """Even a malformed POST to the MCP endpoint gets 401 first."""
        resp = client.post("/mcp/design-system/", json={})
        assert resp.status_code == 401
        # The middleware advertises the realm in WWW-Authenticate
        assert "Bearer" in resp.headers.get("WWW-Authenticate", "")

    def test_bearer_with_no_value_rejected(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Bearer "},
        )
        assert resp.status_code == 401

    def test_non_bearer_scheme_rejected(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Basic dGVzdDp0ZXN0"},
        )
        assert resp.status_code == 401


# ===========================================================================
# Tools — happy paths via direct fn invocation
# ===========================================================================


class TestComponentTools:
    async def test_search_components_returns_summaries(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[_make_component()])
        _patch_repo(monkeypatch, "ComponentsRepo", repo)

        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "search_components")(query="primary CTA")

        assert isinstance(result, list)
        assert result[0]["slug"] == "button"
        assert result[0]["category"] == "action"
        # Status default should be 'approved' per AGENT_DB_GUIDE.md
        repo.list.assert_awaited_once()
        kwargs = repo.list.call_args.kwargs
        assert kwargs["status"] == "approved"
        assert kwargs["search"] == "primary CTA"

    async def test_search_components_status_override(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[])
        _patch_repo(monkeypatch, "ComponentsRepo", repo)
        mcp = mcp_module._build_mcp()

        await _tool_fn(mcp, "search_components")(query="x", status=None)
        assert repo.list.call_args.kwargs["status"] is None

    async def test_get_component_uses_full_view(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        from neura.design_system.models import ComponentFull

        full = ComponentFull.model_validate(_full_component_row())
        repo = AsyncMock()
        repo.full = AsyncMock(return_value=full)
        _patch_repo(monkeypatch, "ComponentsRepo", repo)

        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_component")("button")

        assert result is not None
        assert result["slug"] == "button"
        repo.full.assert_awaited_once_with("button")

    async def test_list_components_paginates(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        rows = [_make_component(slug=f"c-{i}", name=f"Comp {i}") for i in range(5)]
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=rows)
        _patch_repo(monkeypatch, "ComponentsRepo", repo)

        mcp = mcp_module._build_mcp()
        page = await _tool_fn(mcp, "list_components")(limit=2, offset=1)
        assert page["total"] == 5
        assert page["limit"] == 2
        assert page["offset"] == 1
        # Audit item #9 — pagination envelope shape (next_offset present).
        assert page["next_offset"] == 3
        assert [item["slug"] for item in page["items"]] == ["c-1", "c-2"]

    async def test_list_components_last_page_next_offset_null(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        """On the final page, ``next_offset`` is None."""
        rows = [_make_component(slug=f"c-{i}", name=f"Comp {i}") for i in range(5)]
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=rows)
        _patch_repo(monkeypatch, "ComponentsRepo", repo)

        mcp = mcp_module._build_mcp()
        page = await _tool_fn(mcp, "list_components")(limit=10, offset=0)
        assert page["total"] == 5
        assert page["next_offset"] is None


class TestSectionScreenPageFlowTools:
    async def test_get_section(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        section = _make_section()
        repo = AsyncMock()
        repo.full = AsyncMock(return_value=section)
        _patch_repo(monkeypatch, "SectionsRepo", repo)

        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_section")("topbar")
        assert result is not None
        assert result["slug"] == "topbar"

    async def test_list_sections(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[_make_section()])
        _patch_repo(monkeypatch, "SectionsRepo", repo)
        mcp = mcp_module._build_mcp()
        page = await _tool_fn(mcp, "list_sections")()
        assert page["items"][0]["slug"] == "topbar"

    async def test_get_screen_returns_not_found_for_unknown(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        """Missing slug → structured ``client:not_found`` (audit item #4)."""
        repo = AsyncMock()
        repo.full = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, "ScreensRepo", repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_screen")("does-not-exist")
        _assert_error(result, category="client", code="not_found")

    async def test_list_screens(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[_make_screen()])
        _patch_repo(monkeypatch, "ScreensRepo", repo)
        mcp = mcp_module._build_mcp()
        page = await _tool_fn(mcp, "list_screens")()
        assert page["total"] == 1

    async def test_get_page_not_found(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.full = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, "PagesRepo", repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_page")("inbox")
        _assert_error(result, category="client", code="not_found")

    async def test_list_pages(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[_make_page()])
        _patch_repo(monkeypatch, "PagesRepo", repo)
        mcp = mcp_module._build_mcp()
        page = await _tool_fn(mcp, "list_pages")()
        assert page["items"][0]["slug"] == "inbox"

    async def test_get_flow_not_found(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.full = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, "FlowsRepo", repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_flow")("nope")
        _assert_error(result, category="client", code="not_found")

    async def test_list_flows(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[_make_flow()])
        _patch_repo(monkeypatch, "FlowsRepo", repo)
        mcp = mcp_module._build_mcp()
        page = await _tool_fn(mcp, "list_flows")()
        assert page["items"][0]["slug"] == "onboarding"


class TestTokenTools:
    async def test_list_tokens_returns_empty_when_no_family(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        """Without a family filter we cheaply short-circuit to []."""
        repo = AsyncMock()
        repo.list_by_family = AsyncMock(return_value=[])
        _patch_repo(monkeypatch, "TokensRepo", repo)

        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_tokens")()
        assert result == []
        repo.list_by_family.assert_not_awaited()

    async def test_list_tokens_empty_for_unseeded_family(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        """The table is empty today — every family returns [] gracefully."""
        repo = AsyncMock()
        repo.list_by_family = AsyncMock(return_value=[])
        _patch_repo(monkeypatch, "TokensRepo", repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_tokens")(family="color")
        assert result == []

    async def test_get_token_missing_returns_not_found_envelope(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        """``get_token`` on a missing row returns the standard error envelope.

        Previously the tool returned a bare ``None``, which the FastMCP
        serializer wrapped as ``{"result": null}`` while every other
        ``get_*`` tool surfaced a flat ``{"error": ...}`` envelope. Clients
        had to special-case ``get_token`` — see SAI bug fix. Now uniform.
        """
        repo = AsyncMock()
        repo.get = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, "TokensRepo", repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_token")("color", "primary-600")
        _assert_error(result, category="client", code="not_found")

    async def test_list_token_families(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.list_families = AsyncMock(return_value=[])
        _patch_repo(monkeypatch, "TokensRepo", repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_token_families")()
        assert result == []


class TestSequenceTools:
    async def test_list_sequences(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[_make_sequence()])
        _patch_repo(monkeypatch, "SequencesRepo", repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_sequences")()
        assert len(result) == 1
        assert result[0]["slug"] == "submit-reply"

    async def test_get_sequence_not_found(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.get = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, "SequencesRepo", repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_sequence")("missing")
        _assert_error(result, category="client", code="not_found")

    async def test_get_sequence_includes_steps(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        from neura.design_system.models import SequenceStep

        seq = _make_sequence()
        step = SequenceStep.model_validate(
            {
                "id": uuid4(),
                "sequence_id": seq.id,
                "position": 1,
                "on_kind": "screen",
                "on_id": uuid4(),
            }
        )
        repo = AsyncMock()
        repo.get = AsyncMock(return_value=seq)
        repo.steps = AsyncMock(return_value=[step])
        _patch_repo(monkeypatch, "SequencesRepo", repo)

        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_sequence")("submit-reply")
        assert result is not None
        assert result["slug"] == "submit-reply"
        assert len(result["steps"]) == 1
        assert result["steps"][0]["position"] == 1


class TestIncludeDraftsFlag:
    """Tests for the ``include_drafts`` opt-in on list/search tools.

    Production today carries ``status='draft'`` on every block. The MCP
    surface defaults to ``status='approved'`` per the AGENT_DB_GUIDE
    safety rule, so agents that want to see draft rows must opt in. These
    tests pin the wire contract and the repo plumbing:

    1. ``include_drafts`` appears on every tool's input schema (so MCP
       clients can discover it).
    2. ``include_drafts=True`` widens the status filter to
       ``['approved', 'draft']`` at the repo call site — NOT to all
       statuses, and NOT overriding an explicit ``status=...``.
    """

    LIST_TOOLS_WITH_REPO: list[tuple[str, str]] = [
        ("list_components", "ComponentsRepo"),
        ("list_sections", "SectionsRepo"),
        ("list_screens", "ScreensRepo"),
        ("list_pages", "PagesRepo"),
        ("list_flows", "FlowsRepo"),
        ("list_sequences", "SequencesRepo"),
    ]

    @pytest.mark.parametrize(
        "tool_name",
        [
            "search_components",
            "list_components",
            "list_sections",
            "list_screens",
            "list_pages",
            "list_flows",
            "list_sequences",
        ],
    )
    def test_tool_schema_exposes_include_drafts(self, tool_name: str) -> None:
        """The MCP tool definition advertises the ``include_drafts`` param."""
        mcp = mcp_module._build_mcp()
        tools = mcp._tool_manager.list_tools()  # type: ignore[attr-defined]
        tool = next((t for t in tools if t.name == tool_name), None)
        assert tool is not None, f"{tool_name} not registered"
        schema_props = tool.parameters.get("properties", {})  # type: ignore[attr-defined]
        assert "include_drafts" in schema_props, (
            f"{tool_name} must expose ``include_drafts`` in its input schema"
        )
        # Schema must reflect the safe default.
        assert schema_props["include_drafts"].get("default") is False

    @pytest.mark.parametrize(("tool_name", "repo_attr"), LIST_TOOLS_WITH_REPO)
    async def test_include_drafts_true_widens_repo_status_filter(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
        tool_name: str,
        repo_attr: str,
    ) -> None:
        """``include_drafts=True`` plumbs ``status=['approved', 'draft']`` to the repo."""
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[])
        _patch_repo(monkeypatch, repo_attr, repo)
        mcp = mcp_module._build_mcp()
        await _tool_fn(mcp, tool_name)(include_drafts=True)
        repo.list.assert_awaited_once()
        assert repo.list.call_args.kwargs["status"] == ["approved", "draft"]

    @pytest.mark.parametrize(("tool_name", "repo_attr"), LIST_TOOLS_WITH_REPO)
    async def test_include_drafts_false_keeps_approved_default(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
        tool_name: str,
        repo_attr: str,
    ) -> None:
        """``include_drafts=False`` (the default) preserves ``status='approved'``."""
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[])
        _patch_repo(monkeypatch, repo_attr, repo)
        mcp = mcp_module._build_mcp()
        await _tool_fn(mcp, tool_name)()
        repo.list.assert_awaited_once()
        assert repo.list.call_args.kwargs["status"] == "approved"

    async def test_explicit_status_wins_over_include_drafts(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        """An explicit ``status=...`` always wins over ``include_drafts=True``."""
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[])
        _patch_repo(monkeypatch, "ComponentsRepo", repo)
        mcp = mcp_module._build_mcp()
        # Explicit "rejected" plus the flag — the flag must NOT widen.
        await _tool_fn(mcp, "list_components")(status="rejected", include_drafts=True)
        assert repo.list.call_args.kwargs["status"] == "rejected"

    async def test_explicit_status_none_wins_over_include_drafts(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        """``status=None`` is the escape hatch; the flag must not re-narrow it."""
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[])
        _patch_repo(monkeypatch, "ComponentsRepo", repo)
        mcp = mcp_module._build_mcp()
        await _tool_fn(mcp, "list_components")(status=None, include_drafts=True)
        assert repo.list.call_args.kwargs["status"] is None

    async def test_search_components_include_drafts_plumbs_through(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        """``search_components`` honours ``include_drafts`` the same way."""
        repo = AsyncMock()
        repo.list = AsyncMock(return_value=[])
        _patch_repo(monkeypatch, "ComponentsRepo", repo)
        mcp = mcp_module._build_mcp()
        await _tool_fn(mcp, "search_components")(query="card", include_drafts=True)
        assert repo.list.call_args.kwargs["status"] == ["approved", "draft"]


class TestCanonicalImage:
    async def test_returns_image_for_known_component(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        comp = _make_component()
        proto = _make_prototype(target_id=comp.id)

        comp_repo = AsyncMock()
        comp_repo.get = AsyncMock(return_value=comp)
        _patch_repo(monkeypatch, "ComponentsRepo", comp_repo)

        proto_repo = AsyncMock()
        proto_repo.canonical = AsyncMock(return_value=proto)
        _patch_repo(monkeypatch, "PrototypesRepo", proto_repo)

        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_canonical_image")("component", "button")

        assert result is not None
        assert result["image_url"] == "https://cdn/x.png"
        assert result["thumbnail_url"] == "https://cdn/x_thumb.png"
        assert result["target_kind"] == "component"
        # round-trip through UUID() to confirm a parseable value
        assert UUID(result["target_id"]) == comp.id
        proto_repo.canonical.assert_awaited_once()

    async def test_returns_none_for_unknown_slug(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        comp_repo = AsyncMock()
        comp_repo.get = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, "ComponentsRepo", comp_repo)

        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_canonical_image")("component", "ghost")
        assert result is None

    async def test_returns_none_for_unknown_kind(
        self,
        patched_pool: object,
    ) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_canonical_image")("widget", "any")
        assert result is None


class TestSchemaDocsTools:
    async def test_search_finds_components_when_used(self) -> None:
        mcp = mcp_module._build_mcp()
        results = await _tool_fn(mcp, "search_schema_docs")(query="when_used", limit=50)
        assert any(r["table"] == "components" and r["field"] == "when_used" for r in results), (
            "expected components.when_used field in schema docs"
        )

    async def test_search_respects_limit(self) -> None:
        mcp = mcp_module._build_mcp()
        results = await _tool_fn(mcp, "search_schema_docs")(query="id", limit=3)
        assert len(results) <= 3

    async def test_get_schema_field_returns_record(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_schema_field")("components", "when_used")
        assert result is not None
        assert result["table"] == "components"
        assert result["field"] == "when_used"

    async def test_get_schema_field_returns_none_for_unknown(self) -> None:
        mcp = mcp_module._build_mcp()
        assert await _tool_fn(mcp, "get_schema_field")("nope", "nope") is None


# ===========================================================================
# Resources — committed docs
# ===========================================================================


class TestResources:
    async def test_schema_doc_resource(self) -> None:
        mcp = mcp_module._build_mcp()
        contents = await mcp.read_resource("design-system://schema-doc")
        body = _resource_text(contents)
        # The schema_v2.md document starts with a top-level heading.
        assert body.startswith("# ")
        assert "design_system" in body

    async def test_agent_guide_resource(self) -> None:
        mcp = mcp_module._build_mcp()
        contents = await mcp.read_resource("design-system://agent-guide")
        body = _resource_text(contents)
        assert "agent navigation guide" in body

    async def test_field_docs_resource(self) -> None:
        mcp = mcp_module._build_mcp()
        contents = await mcp.read_resource("design-system://field-docs")
        body = _resource_text(contents)
        parsed = json.loads(body)
        assert "tables" in parsed
        assert "components" in parsed["tables"]


def _resource_text(contents: Any) -> str:
    """Coerce ``FastMCP.read_resource`` output to a single text body.

    The SDK returns an iterable of content parts; we flatten them.
    """
    if isinstance(contents, str):
        return contents
    if isinstance(contents, bytes):
        return contents.decode("utf-8")
    parts: list[str] = []
    for part in contents:
        if hasattr(part, "content"):
            value = part.content
        elif isinstance(part, dict):
            value = part.get("content") or part.get("text") or ""
        else:
            value = str(part)
        if isinstance(value, bytes):
            value = value.decode("utf-8")
        parts.append(str(value))
    return "".join(parts)


# ===========================================================================
# Registration
# ===========================================================================


class TestRegistration:
    def test_register_design_system_mcp_returns_fastmcp_with_tools(self) -> None:
        app = FastAPI()
        mcp = mcp_module.register_design_system_mcp(app)
        tools = mcp._tool_manager.list_tools()
        names = {t.name for t in tools}
        expected = {
            "search_components",
            "get_component",
            "list_components",
            "get_section",
            "list_sections",
            "get_screen",
            "list_screens",
            "get_page",
            "list_pages",
            "get_flow",
            "list_flows",
            "list_tokens",
            "get_token",
            "list_token_families",
            "list_sequences",
            "get_sequence",
            "get_canonical_image",
            "search_schema_docs",
            "get_schema_field",
        }
        assert expected.issubset(names)

    def test_mount_path_present_on_app(self, app_with_mcp: FastAPI) -> None:
        paths = {getattr(r, "path", "") for r in app_with_mcp.routes}
        assert any("/mcp/design-system" in p for p in paths)

    def test_every_tool_advertises_read_capability(self) -> None:
        """Audit item #2 — capability tag on every tool.

        Originally every tool was read-only and carried
        ``read:design_system``. With the write surface added in PR
        feat/mcp-writes-and-docs, create_* / add_* tools instead carry
        ``write:design_system``. The ``refresh_views`` tool added in
        feat/refresh-views-and-sequence-step-density carries
        ``refresh:design_system``. The invariant the audit cares about
        is "every tool advertises a design-system capability" — any of
        the three flavours is acceptable.
        """
        from neura.design_system.mcp_server import (
            CAP_READ_DESIGN_SYSTEM,
            CAP_REFRESH_DESIGN_SYSTEM,
            CAP_WRITE_DESIGN_SYSTEM,
        )

        app = FastAPI()
        mcp = mcp_module.register_design_system_mcp(app)
        valid = {CAP_READ_DESIGN_SYSTEM, CAP_WRITE_DESIGN_SYSTEM, CAP_REFRESH_DESIGN_SYSTEM}
        for tool in mcp._tool_manager.list_tools():
            caps = (tool.meta or {}).get("capabilities") or []
            assert any(c in valid for c in caps), (
                f"tool {tool.name} advertises no design-system capability "
                f"(meta.capabilities={caps})"
            )


# ===========================================================================
# Audit-required additions (items #2 input caps, #3 fail-safe, #4 errors,
# #5 perf, #6 observability, #7 health upgrade)
# ===========================================================================


class TestInputValidation:
    """Pydantic-enforced hard caps on user input (audit item #2 / #5)."""

    async def test_limit_above_cap_rejected(self) -> None:
        """``limit=999`` must trip the Pydantic ``le=200`` validator."""
        from mcp.server.fastmcp.exceptions import ToolError

        mcp = mcp_module._build_mcp()
        tool = next(t for t in mcp._tool_manager.list_tools() if t.name == "search_components")
        with pytest.raises(ToolError, match="less_than_equal|less than or equal"):
            await tool.run({"query": "x", "limit": 999})

    async def test_negative_offset_rejected(self) -> None:
        from mcp.server.fastmcp.exceptions import ToolError

        mcp = mcp_module._build_mcp()
        tool = next(t for t in mcp._tool_manager.list_tools() if t.name == "list_components")
        with pytest.raises(ToolError):
            await tool.run({"offset": -1})

    async def test_empty_query_rejected(self) -> None:
        """``query=""`` must trip the Pydantic ``min_length=1`` validator."""
        from mcp.server.fastmcp.exceptions import ToolError

        mcp = mcp_module._build_mcp()
        tool = next(t for t in mcp._tool_manager.list_tools() if t.name == "search_components")
        with pytest.raises(ToolError):
            await tool.run({"query": ""})

    async def test_oversized_query_rejected(self) -> None:
        """501-char query exceeds the 500-char cap."""
        from mcp.server.fastmcp.exceptions import ToolError

        mcp = mcp_module._build_mcp()
        tool = next(t for t in mcp._tool_manager.list_tools() if t.name == "search_components")
        with pytest.raises(ToolError):
            await tool.run({"query": "x" * 501})

    def test_schema_describes_caps(self) -> None:
        """The MCP tool schema must surface the caps so clients can validate locally."""
        mcp = mcp_module._build_mcp()
        tool = next(t for t in mcp._tool_manager.list_tools() if t.name == "search_components")
        props = tool.parameters["properties"]
        assert props["query"]["maxLength"] == 500
        assert props["query"]["minLength"] == 1
        assert props["limit"]["maximum"] == 200
        assert props["limit"]["minimum"] == 1


class TestCircuitBreakerAndFailSafe:
    """Pool-disconnected + missing schema docs (audit items #3 and #4)."""

    async def test_pool_closing_yields_db_unavailable(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A closing pool short-circuits to ``external:db_unavailable``."""
        closing_pool = AsyncMock()
        closing_pool.is_closing = lambda: True

        async def _fake_get_pool() -> object:
            return closing_pool

        monkeypatch.setattr(mcp_module, "get_pool", _fake_get_pool)

        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_components")()
        err = _assert_error(result, category="external", code="db_unavailable")
        assert err["retry_after_s"] >= 1

    async def test_unconfigured_pool_yields_db_not_configured(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``DesignSystemNotConfiguredError`` → ``external:db_not_configured``."""
        from neura.design_system.pool import DesignSystemNotConfiguredError

        async def _fake_get_pool() -> object:
            raise DesignSystemNotConfiguredError("DSN missing in env")

        monkeypatch.setattr(mcp_module, "get_pool", _fake_get_pool)

        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_components")()
        _assert_error(result, category="external", code="db_not_configured")

    async def test_unexpected_exception_wraps_as_internal_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        """A raw asyncpg-style exception must NOT leak. Wrapped as ``server:internal_error``."""
        repo = AsyncMock()
        repo.list = AsyncMock(side_effect=RuntimeError("SELECT * FROM secret"))
        _patch_repo(monkeypatch, "ComponentsRepo", repo)

        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_components")()
        err = _assert_error(result, category="server", code="internal_error")
        # Raw exception text MUST NOT be in the user-facing message.
        assert "SELECT" not in err["message"]
        assert "secret" not in err["message"]
        # Correlation ID is in both the message and the explicit field.
        assert err["correlation_id"] in err["message"]

    async def test_schema_docs_missing_degrades_search(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """If schema_docs.json failed to load, search returns [] instead of crashing."""
        # Override the cached index with a "not loaded" shape.
        mcp_module._schema_docs_index.cache_clear()
        monkeypatch.setattr(
            mcp_module,
            "_schema_docs_index",
            lambda: {"raw": None, "fields": [], "loaded": False},
        )

        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "search_schema_docs")(query="anything")
        assert result == []

    async def test_schema_docs_missing_returns_none_for_get_field(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        mcp_module._schema_docs_index.cache_clear()
        monkeypatch.setattr(
            mcp_module,
            "_schema_docs_index",
            lambda: {"raw": None, "fields": [], "loaded": False},
        )
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_schema_field")("components", "when_used")
        assert result is None

    def test_schema_docs_loader_tolerates_missing_file(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        """A bad path must NOT crash module import. ``loaded=False`` is the signal."""
        monkeypatch.setattr(mcp_module, "_SCHEMA_DOCS_JSON_PATH", tmp_path / "nonexistent.json")
        mcp_module._schema_docs_index.cache_clear()
        try:
            idx = mcp_module._schema_docs_index()
        finally:
            mcp_module._schema_docs_index.cache_clear()
        assert idx["loaded"] is False
        assert idx["fields"] == []


class TestHealthSnapshot:
    """Upgraded /health and /ready behavior (audit item #7)."""

    def test_health_degraded_when_db_ping_fails(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """SELECT 1 raising → status=degraded but HTTP 200."""

        async def _bad_fetchval(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("connection refused")

        fake_pool = AsyncMock()
        fake_pool.fetchval = _bad_fetchval
        fake_pool.is_closing = lambda: False

        async def _fake_get_pool() -> object:
            return fake_pool

        monkeypatch.setattr(mcp_module, "get_pool", _fake_get_pool)
        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "degraded"
        assert body["checks"]["db_pool"]["status"] == "degraded"
        assert "RuntimeError" in body["checks"]["db_pool"]["error"]

    def test_health_degraded_when_pool_unconfigured(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from neura.design_system.pool import DesignSystemNotConfiguredError

        async def _fake_get_pool() -> object:
            raise DesignSystemNotConfiguredError("DSN missing")

        monkeypatch.setattr(mcp_module, "get_pool", _fake_get_pool)
        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "degraded"
        assert "DSN missing" in body["checks"]["db_pool"]["error"]

    def test_ready_returns_503_when_degraded(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from neura.design_system.pool import DesignSystemNotConfiguredError

        async def _fake_get_pool() -> object:
            raise DesignSystemNotConfiguredError("DSN missing")

        monkeypatch.setattr(mcp_module, "get_pool", _fake_get_pool)
        resp = client.get(
            "/mcp/design-system/ready",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 503
        assert resp.json()["status"] == "degraded"

    def test_ready_returns_200_when_healthy(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fake_pool = AsyncMock()
        fake_pool.fetchval = AsyncMock(return_value=1)
        fake_pool.is_closing = lambda: False

        async def _fake_get_pool() -> object:
            return fake_pool

        monkeypatch.setattr(mcp_module, "get_pool", _fake_get_pool)
        resp = client.get(
            "/mcp/design-system/ready",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "healthy"

    def test_ready_401_without_token(self, client: TestClient) -> None:
        resp = client.get("/mcp/design-system/ready")
        assert resp.status_code == 401


class TestAuthLogging:
    """Audit item #2 — auth failure produces a structured log line."""

    def test_missing_token_is_logged(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Auth-denied requests must emit a structured warning that includes
        ``method=auth``, ``result=denied``, the failure reason, and the
        client IP. We swap the module logger for a recording stub so the
        assertion isn't coupled to structlog's stdlib bridge.
        """
        records: list[tuple[str, dict[str, Any]]] = []

        class _RecordingLogger:
            def warning(self, event: str, **fields: Any) -> None:
                records.append((event, fields))

            def info(self, event: str, **fields: Any) -> None:  # pragma: no cover
                pass

            def exception(self, event: str, **fields: Any) -> None:  # pragma: no cover
                pass

        monkeypatch.setattr(mcp_module, "logger", _RecordingLogger())

        resp = client.get("/mcp/design-system/health")
        assert resp.status_code == 401

        auth_events = [r for r in records if r[0] == "design_system_mcp.auth"]
        assert auth_events, f"no auth log emitted, got events: {[r[0] for r in records]}"
        _, fields = auth_events[0]
        assert fields["method"] == "auth"
        assert fields["result"] == "denied"
        assert fields["reason"] == "missing"
        # ts is ISO 8601
        assert fields["ts"].endswith("Z")

    def test_wrong_token_logged_as_invalid(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        records: list[tuple[str, dict[str, Any]]] = []

        class _RecordingLogger:
            def warning(self, event: str, **fields: Any) -> None:
                records.append((event, fields))

            def info(self, event: str, **fields: Any) -> None:  # pragma: no cover
                pass

            def exception(self, event: str, **fields: Any) -> None:  # pragma: no cover
                pass

        monkeypatch.setattr(mcp_module, "logger", _RecordingLogger())

        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert resp.status_code == 401
        auth_events = [r for r in records if r[0] == "design_system_mcp.auth"]
        assert auth_events
        assert auth_events[0][1]["reason"] == "invalid"


class TestClassifyBearer:
    """Direct unit tests for the bearer outcome classifier.

    ``_classify_bearer`` is async and returns a ``(outcome, ctx)`` tuple.
    """

    async def test_missing_header(self) -> None:
        outcome, ctx = await mcp_module._classify_bearer({"type": "http", "headers": []})
        assert outcome == "missing"
        assert ctx is None

    async def test_malformed(self) -> None:
        scope = {"type": "http", "headers": [(b"authorization", b"NotBearer xyz")]}
        outcome, ctx = await mcp_module._classify_bearer(scope)
        assert outcome == "malformed"
        assert ctx is None

    async def test_invalid_token(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("API_AUTH_TOKEN", "right")
        get_settings.cache_clear()
        scope: dict[str, Any] = {
            "type": "http",
            "headers": [(b"authorization", b"Bearer wrong")],
        }
        outcome, ctx = await mcp_module._classify_bearer(scope)
        assert outcome == "invalid"
        assert ctx is None

    async def test_ok_shared(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("API_AUTH_TOKEN", "shared-secret")
        get_settings.cache_clear()
        scope: dict[str, Any] = {
            "type": "http",
            "headers": [(b"authorization", b"Bearer shared-secret")],
        }
        outcome, ctx = await mcp_module._classify_bearer(scope)
        assert outcome == "ok_shared"
        assert ctx is not None
        assert ctx["kind"] == "shared"
        # client_id starts with "tok:" + 12 hex chars
        assert ctx["client_id"].startswith("tok:")
        assert len(ctx["client_id"]) == len("tok:") + 12
        # scope was mutated so downstream consumers see the same ctx.
        assert scope[mcp_module._scope_key_auth()] is ctx


class TestPerUserTokenAuth:
    """Per-user API token fallback against ``users.api_token``.

    Mirrors :func:`neura.server.api_auth.api_auth_dependency`: shared
    token first, then DB lookup. Inactive users always reject. A
    missing DB pool never crashes the auth path.
    """

    def _make_scope(
        self,
        *,
        token: str = "user-token-value",
        app: Any = None,
    ) -> dict[str, Any]:
        from datetime import UTC, datetime

        scope: dict[str, Any] = {
            "type": "http",
            "headers": [(b"authorization", f"Bearer {token}".encode("latin-1"))],
        }
        if app is not None:
            scope["app"] = app
        # Stash a no-op now to keep parity with ASGI-real scope shape.
        scope["__test_ts"] = datetime.now(UTC).isoformat()
        return scope

    def _app_with_pool(self, pool: Any) -> Any:
        """Build a stub object with the same attribute path the real
        FastAPI app exposes: ``app.state.ctx.db_pool``.
        """

        class _Ctx:
            db_pool = pool

        class _State:
            ctx = _Ctx()

        class _App:
            state = _State()

        return _App()

    async def test_valid_per_user_token_accepts_and_stashes_identity(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A valid per-user token returns ``ok_user`` and writes the
        resolved user id + email into the scope's auth context."""
        monkeypatch.setenv("API_AUTH_TOKEN", "shared-not-this")
        get_settings.cache_clear()

        user = SimpleNamespace(
            id="user-uuid-123",
            email="abhirup.ghosh@abhirupghosh.com",
            is_active=True,
        )

        async def _fake_lookup(_scope: Any, _token: str) -> Any:
            return user

        monkeypatch.setattr(mcp_module, "_lookup_user_by_token", _fake_lookup)

        scope = self._make_scope(token="user-personal-token")
        outcome, ctx = await mcp_module._classify_bearer(scope)

        assert outcome == "ok_user"
        assert ctx is not None
        assert ctx["kind"] == "user"
        assert ctx["user_id"] == "user-uuid-123"
        assert ctx["email"] == "abhirup.ghosh@abhirupghosh.com"
        assert ctx["client_id"] == "user:user-uuid-123"
        # Scope mutation — downstream consumers see the same dict.
        assert scope[mcp_module._scope_key_auth()] is ctx

    async def test_inactive_user_rejected_even_if_token_matches(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An ``is_active=False`` user must NOT authenticate.

        Defensive check: ``UserRepository.get_by_api_token`` already
        filters by ``is_active=TRUE``, but we keep this branch in
        ``_classify_bearer`` so a future repo widening can't quietly
        let inactive users in.
        """
        monkeypatch.setenv("API_AUTH_TOKEN", "shared-not-this")
        get_settings.cache_clear()

        inactive = SimpleNamespace(
            id="user-uuid-deactivated",
            email="ex.employee@abhirupghosh.com",
            is_active=False,
        )

        async def _fake_lookup(_scope: Any, _token: str) -> Any:
            return inactive

        monkeypatch.setattr(mcp_module, "_lookup_user_by_token", _fake_lookup)

        scope = self._make_scope(token="dormant-token")
        outcome, ctx = await mcp_module._classify_bearer(scope)
        assert outcome == "invalid"
        assert ctx is None
        # Scope must NOT carry an auth context on reject.
        assert mcp_module._scope_key_auth() not in scope

    async def test_inactive_user_emits_structured_warning(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("API_AUTH_TOKEN", "shared-not-this")
        get_settings.cache_clear()
        inactive = SimpleNamespace(
            id="u-1",
            email="ex@example.com",
            is_active=False,
        )

        async def _fake_lookup(_scope: Any, _token: str) -> Any:
            return inactive

        monkeypatch.setattr(mcp_module, "_lookup_user_by_token", _fake_lookup)

        records: list[tuple[str, dict[str, Any]]] = []

        class _RecordingLogger:
            def warning(self, event: str, **fields: Any) -> None:
                records.append((event, fields))

            def info(self, *a: Any, **k: Any) -> None:  # pragma: no cover
                pass

            def exception(self, *a: Any, **k: Any) -> None:  # pragma: no cover
                pass

        monkeypatch.setattr(mcp_module, "logger", _RecordingLogger())
        await mcp_module._classify_bearer(self._make_scope())

        auth_events = [r for r in records if r[0] == "design_system_mcp.auth"]
        assert auth_events
        _, fields = auth_events[0]
        assert fields["result"] == "denied"
        assert fields["reason"] == "inactive_user"
        assert fields["auth_method"] == "user_token"
        assert fields["user_id"] == "u-1"
        assert fields["email"] == "ex@example.com"

    async def test_unknown_token_rejected_with_invalid(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Token not found in DB AND doesn't match shared → ``invalid``."""
        monkeypatch.setenv("API_AUTH_TOKEN", "shared-not-this")
        get_settings.cache_clear()

        async def _fake_lookup(_scope: Any, _token: str) -> Any:
            return None

        monkeypatch.setattr(mcp_module, "_lookup_user_by_token", _fake_lookup)
        outcome, ctx = await mcp_module._classify_bearer(self._make_scope(token="ghost-token"))
        assert outcome == "invalid"
        assert ctx is None

    async def test_missing_db_pool_falls_through_to_invalid(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """No DB pool (``ctx.db_pool=None`` or ``scope['app']`` absent)
        means we skip the DB fallback entirely instead of crashing.
        With no shared match either, the outcome is ``invalid``.
        """
        monkeypatch.setenv("API_AUTH_TOKEN", "shared-not-this")
        get_settings.cache_clear()
        scope = self._make_scope(token="any", app=self._app_with_pool(None))
        outcome, ctx = await mcp_module._classify_bearer(scope)
        assert outcome == "invalid"
        assert ctx is None

    async def test_db_lookup_exception_does_not_crash(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A raised exception in the DB lookup must NOT propagate.

        Validates :func:`_lookup_user_by_token` swallows the error and
        logs it. We exercise the real function (not the mocked one)
        with a UserRepository that raises.
        """
        monkeypatch.setenv("API_AUTH_TOKEN", "shared-not-this")
        get_settings.cache_clear()

        class _BoomRepo:
            def __init__(self, *_a: Any, **_k: Any) -> None:
                pass

            async def get_by_api_token(self, _token: str) -> Any:
                raise RuntimeError("connection refused")

        monkeypatch.setattr(
            "neura.db.repositories.user_repo.UserRepository",
            _BoomRepo,
        )
        scope = self._make_scope(
            token="any",
            app=self._app_with_pool(object()),  # truthy pool sentinel
        )
        outcome, ctx = await mcp_module._classify_bearer(scope)
        assert outcome == "invalid"
        assert ctx is None

    async def test_shared_token_still_works(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Regression: the shared-token fast path keeps its previous behavior."""
        monkeypatch.setenv("API_AUTH_TOKEN", "exactly-this")
        get_settings.cache_clear()

        # DB lookup must NOT be reached on the shared-token path.
        async def _should_not_run(_s: Any, _t: str) -> Any:
            raise AssertionError("DB lookup should not run for shared-token auth")

        monkeypatch.setattr(mcp_module, "_lookup_user_by_token", _should_not_run)

        scope = self._make_scope(token="exactly-this")
        outcome, ctx = await mcp_module._classify_bearer(scope)
        assert outcome == "ok_shared"
        assert ctx is not None
        assert ctx["kind"] == "shared"
        assert ctx["client_id"].startswith("tok:")

    async def test_per_user_client_id_flows_into_instrumentation(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        """End-to-end: per-user auth → tool log records ``client_id=user:<id>``.

        Mounts a fresh MCP server, runs a tool with a scope pre-loaded
        with the per-user auth context (the same shape the middleware
        writes), captures the structured log emitted by ``@_instrumented``.
        """
        records: list[tuple[str, dict[str, Any]]] = []

        class _RecordingLogger:
            def info(self, event: str, **fields: Any) -> None:
                records.append((event, fields))

            def warning(self, *a: Any, **k: Any) -> None:  # pragma: no cover
                pass

            def exception(self, *a: Any, **k: Any) -> None:  # pragma: no cover
                pass

        monkeypatch.setattr(mcp_module, "logger", _RecordingLogger())

        # Build a scope as the middleware would: auth context stashed.
        scope: dict[str, Any] = {
            "type": "http",
            "headers": [(b"authorization", b"Bearer xyz")],
            mcp_module._scope_key_auth(): {
                "kind": "user",
                "client_id": "user:abhirup-1",
                "user_id": "abhirup-1",
                "email": "abhirup.ghosh@abhirupghosh.com",
            },
        }
        token_var = mcp_module._request_scope_var.set(scope)
        try:
            repo = AsyncMock()
            repo.list = AsyncMock(return_value=[])
            _patch_repo(monkeypatch, "ComponentsRepo", repo)

            mcp = mcp_module._build_mcp()
            await _tool_fn(mcp, "list_components")()
        finally:
            mcp_module._request_scope_var.reset(token_var)

        tool_events = [r for r in records if r[0] == "design_system_mcp.tool"]
        assert tool_events, "no design_system_mcp.tool log emitted"
        _, fields = tool_events[0]
        assert fields["client_id"] == "user:abhirup-1"
        assert fields["success"] is True

    async def test_shared_token_client_id_stays_token_hash(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        """Regression: shared-token auth keeps the ``tok:<hash>`` client_id."""
        records: list[tuple[str, dict[str, Any]]] = []

        class _RecordingLogger:
            def info(self, event: str, **fields: Any) -> None:
                records.append((event, fields))

            def warning(self, *a: Any, **k: Any) -> None:  # pragma: no cover
                pass

            def exception(self, *a: Any, **k: Any) -> None:  # pragma: no cover
                pass

        monkeypatch.setattr(mcp_module, "logger", _RecordingLogger())

        scope: dict[str, Any] = {
            "type": "http",
            "headers": [(b"authorization", b"Bearer shared-xyz")],
            mcp_module._scope_key_auth(): {
                "kind": "shared",
                "client_id": "tok:abcdef012345",
            },
        }
        token_var = mcp_module._request_scope_var.set(scope)
        try:
            repo = AsyncMock()
            repo.list = AsyncMock(return_value=[])
            _patch_repo(monkeypatch, "ComponentsRepo", repo)
            mcp = mcp_module._build_mcp()
            await _tool_fn(mcp, "list_components")()
        finally:
            mcp_module._request_scope_var.reset(token_var)

        tool_events = [r for r in records if r[0] == "design_system_mcp.tool"]
        assert tool_events
        assert tool_events[0][1]["client_id"] == "tok:abcdef012345"


class TestPerUserAuthViaHTTP:
    """End-to-end through the FastAPI test client.

    Verifies the live `/health` route accepts a per-user token when the
    app's bootstrap ``ctx.db_pool`` is reachable from the scope.
    """

    def _attach_fake_ctx(
        self,
        app: FastAPI,
        user: Any | None,
        monkeypatch: pytest.MonkeyPatch,
        *,
        raises: Exception | None = None,
    ) -> None:
        """Stash a ``ctx.db_pool`` and a fake ``UserRepository`` factory."""

        class _Ctx:
            db_pool = object()  # truthy sentinel

        app.state.ctx = _Ctx()

        class _FakeRepo:
            def __init__(self, *_a: Any, **_k: Any) -> None:
                pass

            async def get_by_api_token(self, _token: str) -> Any:
                if raises is not None:
                    raise raises
                return user

        # Patch the import site that `_lookup_user_by_token` uses.
        # Routed through monkeypatch so the original class is restored after
        # the test — otherwise the global mutation leaks across files (e.g.
        # tests/server/test_api_me.py picks up the fake and explodes).
        monkeypatch.setattr("neura.db.repositories.user_repo.UserRepository", _FakeRepo)

    def test_per_user_token_accepted_at_health(
        self,
        app_with_mcp: FastAPI,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """`/health` with a per-user token succeeds and shows status=healthy."""
        user = SimpleNamespace(
            id="user-abhirup",
            email="abhirup.ghosh@abhirupghosh.com",
            is_active=True,
        )
        self._attach_fake_ctx(app_with_mcp, user, monkeypatch)

        fake_pool = AsyncMock()
        fake_pool.fetchval = AsyncMock(return_value=1)
        fake_pool.is_closing = lambda: False

        async def _fake_get_pool() -> object:
            return fake_pool

        monkeypatch.setattr(mcp_module, "get_pool", _fake_get_pool)

        client = TestClient(app_with_mcp)
        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Bearer user-personal-token"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "healthy"

    def test_per_user_token_inactive_is_rejected_at_health(
        self,
        app_with_mcp: FastAPI,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        inactive = SimpleNamespace(
            id="u-i",
            email="x@y.com",
            is_active=False,
        )
        self._attach_fake_ctx(app_with_mcp, inactive, monkeypatch)

        client = TestClient(app_with_mcp)
        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Bearer dormant-token"},
        )
        assert resp.status_code == 401

    def test_unknown_token_rejected_at_health(
        self,
        app_with_mcp: FastAPI,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._attach_fake_ctx(app_with_mcp, None, monkeypatch)
        client = TestClient(app_with_mcp)
        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Bearer never-issued"},
        )
        assert resp.status_code == 401


class TestErrorEnvelopeShape:
    """Audit item #4 — every error path returns the structured shape."""

    def test_to_response_includes_correlation_id(self) -> None:
        err = mcp_module.MCPToolError(
            category="external",
            code="db_unavailable",
            message="x",
            retry_after_s=5,
        )
        body = err.to_response(correlation_id="abc123")
        assert body == {
            "error": {
                "category": "external",
                "code": "db_unavailable",
                "message": "x",
                "retry_after_s": 5,
                "correlation_id": "abc123",
            }
        }

    def test_to_response_without_retry(self) -> None:
        err = mcp_module.MCPToolError(category="client", code="not_found", message="missing")
        body = err.to_response(correlation_id="abc")
        assert "retry_after_s" not in body["error"]


class TestPublicSetupEndpoint:
    """The public unauthenticated MCP-setup guide.

    Solves the chicken-and-egg problem of a remote agent needing the
    guide to learn how to mint a bearer token — the guide itself must
    therefore be readable without one. These tests confirm:

    1. The route returns 200 without any ``Authorization`` header.
    2. The route ignores invalid bearer headers (does not 401).
    3. The body contains the agent callout and the token-mint URL.
    4. The well-known alias serves the same body.
    5. When the markdown failed to load at import time, the route
       degrades to a 503 plain-text body.
    6. The route does NOT pass through :class:`BearerAuthASGIMiddleware` —
       it emits no ``design_system_mcp.auth`` log line on an unauth'd
       request.
    """

    def test_setup_returns_200_without_auth(self, client: TestClient) -> None:
        resp = client.get("/mcp/design-system/setup")
        assert resp.status_code == 200
        assert resp.text.startswith("# Neura Design-System MCP Server")
        assert resp.headers["content-type"].startswith("text/markdown")
        # Cache + no-index hints
        assert "max-age=300" in resp.headers.get("cache-control", "")
        assert resp.headers.get("x-robots-tag") == "noindex"

    def test_setup_ignores_invalid_bearer(self, client: TestClient) -> None:
        """An invalid bearer must NOT trigger a 401 — the public route
        bypasses the auth middleware entirely."""
        resp = client.get(
            "/mcp/design-system/setup",
            headers={"Authorization": "Bearer not-a-real-token"},
        )
        assert resp.status_code == 200
        assert resp.text.startswith("# Neura Design-System MCP Server")

    def test_setup_body_contains_agent_callout_and_mint_url(
        self,
        client: TestClient,
    ) -> None:
        """The progressive-disclosure rewrite (2026-05) replaced the
        "Reading this as an agent?" blockquote with a 30-second
        orientation section. The contract this test enforces is the
        same: an agent landing on /setup must (a) see an early
        readability signal that the doc is task-shaped and (b) find
        the mint URL within easy reach. The exact phrasing is allowed
        to evolve; what must not regress is the mint URL being
        present in the body.
        """
        resp = client.get("/mcp/design-system/setup")
        assert resp.status_code == 200
        # Orientation block must appear near the top.
        assert "30-second orientation" in resp.text
        # Agent-facing token-mint URL must be reachable.
        assert "https://neura.abhirupghosh.com/settings/api-keys" in resp.text

    def test_well_known_alias_returns_same_body(self, client: TestClient) -> None:
        primary = client.get("/mcp/design-system/setup")
        alias = client.get("/.well-known/mcp/design-system")
        assert primary.status_code == 200
        assert alias.status_code == 200
        assert alias.text == primary.text
        assert alias.headers["content-type"].startswith("text/markdown")

    def test_setup_503_when_markdown_missing(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """If the bundled markdown failed to load (None at import), the
        route serves a 503 plain-text error rather than a markdown 200.
        """
        monkeypatch.setattr(mcp_module, "_PUBLIC_SETUP_MD", None)
        monkeypatch.setattr(
            mcp_module,
            "_PUBLIC_SETUP_ERROR",
            "FileNotFoundError: missing",
        )

        resp = client.get("/mcp/design-system/setup")
        assert resp.status_code == 503
        assert resp.headers["content-type"].startswith("text/plain")
        assert "setup guide unavailable" in resp.text
        assert "FileNotFoundError" in resp.text

    def test_setup_does_not_trip_bearer_auth_middleware(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """No ``design_system_mcp.auth`` log line is emitted on an
        unauthenticated GET to the public setup URL — confirming the
        FastAPI route is matched before the mount and the bearer-auth
        middleware never runs.
        """
        records: list[tuple[str, dict[str, Any]]] = []

        class _RecordingLogger:
            def warning(self, event: str, **fields: Any) -> None:
                records.append((event, fields))

            def info(self, event: str, **fields: Any) -> None:
                records.append((event, fields))

            def exception(self, event: str, **fields: Any) -> None:  # pragma: no cover
                records.append((event, fields))

        monkeypatch.setattr(mcp_module, "logger", _RecordingLogger())

        resp = client.get("/mcp/design-system/setup")
        assert resp.status_code == 200

        auth_events = [r for r in records if r[0] == "design_system_mcp.auth"]
        assert auth_events == [], (
            "public setup route must not go through BearerAuthASGIMiddleware, "
            f"but got auth events: {auth_events}"
        )
