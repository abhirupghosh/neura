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
        **_block_prose(),
        "surface": "extension",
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
        assert resp.json()["error"] == "unauthorized"

    def test_health_401_with_wrong_token(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert resp.status_code == 401

    def test_health_200_with_correct_token(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/design-system/health",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["transport"] == "streamable_http"
        assert body["tool_count"] >= 15  # 19 tools, leave room to grow
        assert body["db_configured"] is True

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
        assert [item["slug"] for item in page["items"]] == ["c-1", "c-2"]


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

    async def test_get_screen_returns_none_for_unknown(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.full = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, "ScreensRepo", repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_screen")("does-not-exist")
        assert result is None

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

    async def test_get_page(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.full = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, "PagesRepo", repo)
        mcp = mcp_module._build_mcp()
        assert await _tool_fn(mcp, "get_page")("inbox") is None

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

    async def test_get_flow(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.full = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, "FlowsRepo", repo)
        mcp = mcp_module._build_mcp()
        assert await _tool_fn(mcp, "get_flow")("nope") is None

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

    async def test_get_token_returns_none(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.get = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, "TokensRepo", repo)
        mcp = mcp_module._build_mcp()
        assert await _tool_fn(mcp, "get_token")("color", "primary-600") is None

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

    async def test_get_sequence_returns_none_when_missing(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: object,
    ) -> None:
        repo = AsyncMock()
        repo.get = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, "SequencesRepo", repo)
        mcp = mcp_module._build_mcp()
        assert await _tool_fn(mcp, "get_sequence")("missing") is None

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
