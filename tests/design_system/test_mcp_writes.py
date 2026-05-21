"""Tests for the new write + introspection MCP tools.

Sibling of ``test_mcp_server.py`` — covers the 13 new tools added in this
PR (7 block creates + 4 link creates + ``fetch_docs`` + ``list_block_schemas``).
Tests are layered:

- **Tool wiring** (offline): pull each tool off the FastMCP instance and
  invoke it with a mocked auth scope. Asserts the auth gate, writer
  delegation, and error translation.
- **Schema introspection** (offline): exercises ``list_block_schemas``
  and ``fetch_docs`` against the real registry + on-disk doc bundle.
- **Auth integration** (offline): the shared-token rejection path runs
  via the same scope-stash mechanism the bearer middleware uses, so we
  don't need to spin up an HTTP server to verify "writes require
  per-user token".

The repo/writer classes are patched at the module path so each tool
sees a controllable fake. Real-DB parity tests for the writers live in
``test_writers_schema_parity.py``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

import neura.design_system.mcp_server as mcp_module
from neura.config import get_settings
from neura.design_system.config import get_design_system_settings
from neura.design_system.doc_registry import DOC_REGISTRY
from neura.design_system.inputs import ALL_CREATE_INPUTS
from neura.design_system.writers import WriterError

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _settings_isolation(monkeypatch: pytest.MonkeyPatch):
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("API_AUTH_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    yield
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()


def _tool_fn(mcp: Any, name: str):
    for tool in mcp._tool_manager.list_tools():
        if tool.name == name:
            return tool.fn
    raise AssertionError(f"tool not registered: {name}")


def _set_user_scope(monkeypatch: pytest.MonkeyPatch, email: str = "agent@abhirupghosh.com") -> None:
    """Stash an authenticated user context into the request-scope contextvar.

    Mirrors what :class:`BearerAuthASGIMiddleware` does at request entry:
    parses the bearer, classifies it, and writes the auth context under
    ``scope[_scope_key_auth()]`` before forwarding to the MCP handler.
    """
    scope = {
        mcp_module._scope_key_auth(): {
            "kind": "user",
            "client_id": f"user:{email}",
            "user_id": "user-id-123",
            "email": email,
        }
    }
    monkeypatch.setattr(mcp_module, "_current_scope", lambda: scope)


def _set_shared_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same as ``_set_user_scope`` but with the shared-token context."""
    scope = {
        mcp_module._scope_key_auth(): {
            "kind": "shared",
            "client_id": "tok:abc123",
        }
    }
    monkeypatch.setattr(mcp_module, "_current_scope", lambda: scope)


def _set_no_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    """No auth context — simulates a unit test calling the tool directly."""
    monkeypatch.setattr(mcp_module, "_current_scope", lambda: None)


class _FakePool:
    """Minimal asyncpg.Pool stand-in. Tools acquire a connection via
    ``async with pool.acquire() as conn`` — we hand them an async ctx
    manager that yields whatever the test pre-configured.
    """

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def acquire(self) -> Any:
        conn = self._conn

        class _CtxMgr:
            async def __aenter__(self) -> Any:  # noqa: N805 — async ctx mgr protocol
                return conn

            async def __aexit__(self, *_a: Any) -> None:  # noqa: N805
                return None

        return _CtxMgr()

    def is_closing(self) -> bool:
        return False


@pytest.fixture()
def patched_pool(monkeypatch: pytest.MonkeyPatch):
    """A fake pool that yields a dummy connection.

    Tests patch the writer class so the connection is never actually used.
    """
    conn = object()
    pool = _FakePool(conn)

    async def _get() -> Any:
        return pool

    monkeypatch.setattr(mcp_module, "get_pool", _get)
    return pool


def _patch_writer(monkeypatch: pytest.MonkeyPatch, name: str, instance: Any) -> Any:
    """Replace ``mcp_server.<WriterCls>`` with a factory returning ``instance``."""

    def _factory(_conn: Any) -> Any:
        return instance

    monkeypatch.setattr(mcp_module, name, _factory)
    return instance


def _assert_error(result: Any, *, category: str, code: str) -> dict[str, Any]:
    assert isinstance(result, dict)
    assert "error" in result, result
    err = result["error"]
    assert err["category"] == category, err
    assert err["code"] == code, err
    return err


# ===========================================================================
# Write authorization gate
# ===========================================================================


class TestWriteAuthorizationGate:
    """``_authorize_write_or_raise`` and every create_* tool reject
    shared / missing scopes the same way.
    """

    @pytest.mark.parametrize(
        "tool_name",
        [
            "create_component",
            "create_section",
            "create_screen",
            "create_page",
            "create_flow",
            "create_sequence",
            "create_token",
            "create_action",
            "add_section_component",
            "add_screen_section",
            "add_flow_page",
            "add_flow_flow",
            "add_sequence_step",
            "set_children",
            "update_token",
            "submit_for_review",
            "promote_prototype_to_canonical",
            "seed_block_graph",
        ],
    )
    async def test_shared_token_rejected(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tool_name: str,
    ) -> None:
        """Every write tool refuses the shared service token."""
        _set_shared_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        fn = _tool_fn(mcp, tool_name)
        # The Pydantic input model on every tool — we don't care about the
        # body, the auth gate fires first. Use the registered input class.
        # All registered tools take a single payload arg; pass the bare
        # dict — Pydantic will coerce it before the body runs but the
        # @_instrumented decorator catches WriterError/MCPToolError.
        result = await fn(_minimal_payload_for(tool_name))
        _assert_error(result, category="client", code="write_requires_user_token")

    @pytest.mark.parametrize(
        "tool_name",
        [
            "create_component",
            "create_section",
            "create_screen",
            "create_page",
            "create_flow",
            "create_sequence",
            "create_token",
            "create_action",
            "add_section_component",
            "add_screen_section",
            "add_flow_page",
            "add_flow_flow",
            "add_sequence_step",
            "set_children",
            "update_token",
            "submit_for_review",
            "promote_prototype_to_canonical",
            "seed_block_graph",
        ],
    )
    async def test_missing_scope_rejected(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tool_name: str,
    ) -> None:
        """No auth context at all (e.g. a test) → write_requires_user_token."""
        _set_no_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        fn = _tool_fn(mcp, tool_name)
        result = await fn(_minimal_payload_for(tool_name))
        _assert_error(result, category="client", code="write_requires_user_token")

    async def test_user_scope_without_email_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A user scope missing ``email`` is rejected defensively."""
        scope = {
            mcp_module._scope_key_auth(): {
                "kind": "user",
                "client_id": "user:abc",
                # email deliberately omitted
            }
        }
        monkeypatch.setattr(mcp_module, "_current_scope", lambda: scope)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_component")(_minimal_payload_for("create_component"))
        _assert_error(result, category="client", code="write_requires_user_token")


def _minimal_payload_for(tool_name: str) -> Any:
    """Return a minimal valid payload model for each tool.

    Auth-gate tests don't care about the body, but Pydantic still
    validates inputs before the tool body runs, so the payload must
    parse cleanly.
    """
    from uuid import uuid4

    from neura.design_system.inputs import (
        ActionCreate,
        ComponentCreate,
        FlowCreate,
        FlowFlowAdd,
        FlowPageAdd,
        PageCreate,
        ScreenCreate,
        ScreenSectionAdd,
        SectionComponentAdd,
        SectionCreate,
        SequenceCreate,
        SequenceStepAdd,
        SetChildrenInput,
        TokenCreate,
    )

    prose = {
        "when_used": "test prose long enough for validation 20 chars",
        "how_behaves": "test prose long enough for validation 20 chars",
        "interactions": "test prose long enough for validation 20 chars",
        "information": "test prose long enough for validation 20 chars",
    }
    if tool_name == "create_component":
        return ComponentCreate(slug="c", name="C", **prose)
    if tool_name == "create_section":
        return SectionCreate(slug="s", name="S", **prose)
    if tool_name == "create_screen":
        return ScreenCreate(slug="sc", name="Sc", **prose)
    if tool_name == "create_page":
        return PageCreate(slug="p", name="P", **prose)
    if tool_name == "create_flow":
        # ``user_persona`` is required post-v2.3 (NOT-NULL in the live DB).
        return FlowCreate(
            slug="f",
            name="F",
            description="long enough description.",
            user_persona="first-time user",
        )
    if tool_name == "create_sequence":
        return SequenceCreate(
            slug="q",
            name="Q",
            description="long enough description.",
            user_goal="long enough user goal text.",
            when_used="long enough when_used text.",
        )
    if tool_name == "create_token":
        return TokenCreate(family="color", name="x", value={"hex": "#000"})
    if tool_name == "create_action":
        return ActionCreate(
            owner_kind="component",
            owner_slug="c",
            name="submit",
            kind="submit",
        )
    if tool_name == "add_section_component":
        return SectionComponentAdd(section_slug="s", component_slug="c", position=1)
    if tool_name == "add_screen_section":
        return ScreenSectionAdd(screen_slug="sc", section_slug="s", position=1)
    if tool_name == "add_flow_page":
        return FlowPageAdd(flow_slug="f", page_slug="p", position=1)
    if tool_name == "add_flow_flow":
        return FlowFlowAdd(parent_slug="f", child_slug="f2", position=1)
    if tool_name == "add_sequence_step":
        return SequenceStepAdd(
            sequence_slug="q",
            position=1,
            action_id=uuid4(),
            on_kind="component",
            on_id=uuid4(),
        )
    if tool_name == "set_children":
        # Minimal valid payload: empty children for a supported pair.
        return SetChildrenInput(
            parent_kind="section",
            parent_slug="s",
            child_kind="component",
            children=[],
        )
    if tool_name == "update_token":
        from neura.design_system.inputs import TokenUpdate

        return TokenUpdate(
            family="color",
            name="primary",
            patch={"description": "x"},
        )
    if tool_name == "submit_for_review":
        from neura.design_system.inputs import SubmitForReview

        return SubmitForReview(target_kind="component", slug="c")
    if tool_name == "promote_prototype_to_canonical":
        from neura.design_system.inputs import PromotePrototypeToCanonical

        return PromotePrototypeToCanonical(prototype_id=uuid4())
    if tool_name == "seed_block_graph":
        from neura.design_system.inputs import SeedBlockGraph

        return SeedBlockGraph()
    raise AssertionError(f"unhandled tool: {tool_name}")


# ===========================================================================
# Create tools — happy paths via writer mocks
# ===========================================================================


class TestCreateComponentTool:
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch, email="a@b.com")
        writer = AsyncMock()
        writer.create = AsyncMock(
            return_value={"id": "00000000-0000-0000-0000-000000000001", "slug": "btn"}
        )
        _patch_writer(monkeypatch, "ComponentsWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_component")(_minimal_payload_for("create_component"))
        assert result["slug"] == "btn"
        # created_by must be the email from the auth context.
        writer.create.assert_awaited_once()
        assert writer.create.call_args.kwargs["created_by"] == "a@b.com"

    async def test_slug_already_exists_passthrough(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(
            side_effect=WriterError(
                category="client",
                code="slug_already_exists",
                message="dupe",
            )
        )
        _patch_writer(monkeypatch, "ComponentsWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_component")(_minimal_payload_for("create_component"))
        _assert_error(result, category="client", code="slug_already_exists")


class TestCreateSectionTool:
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(return_value={"slug": "sec"})
        _patch_writer(monkeypatch, "SectionsWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_section")(_minimal_payload_for("create_section"))
        assert result["slug"] == "sec"

    async def test_parent_section_not_found(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(
            side_effect=WriterError(
                category="client",
                code="foreign_key_not_found",
                message="missing",
            )
        )
        _patch_writer(monkeypatch, "SectionsWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_section")(_minimal_payload_for("create_section"))
        _assert_error(result, category="client", code="foreign_key_not_found")


class TestCreateScreenTool:
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(return_value={"slug": "scr"})
        _patch_writer(monkeypatch, "ScreensWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_screen")(_minimal_payload_for("create_screen"))
        assert result["slug"] == "scr"


class TestCreatePageTool:
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(return_value={"slug": "pg"})
        _patch_writer(monkeypatch, "PagesWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_page")(_minimal_payload_for("create_page"))
        assert result["slug"] == "pg"


class TestCreateFlowTool:
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(return_value={"slug": "flw"})
        _patch_writer(monkeypatch, "FlowsWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_flow")(_minimal_payload_for("create_flow"))
        assert result["slug"] == "flw"


class TestCreateSequenceTool:
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(return_value={"slug": "seq"})
        _patch_writer(monkeypatch, "SequencesWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_sequence")(_minimal_payload_for("create_sequence"))
        assert result["slug"] == "seq"

    async def test_invalid_endpoint_passthrough(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(
            side_effect=WriterError(category="client", code="invalid_endpoint", message="x")
        )
        _patch_writer(monkeypatch, "SequencesWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_sequence")(_minimal_payload_for("create_sequence"))
        _assert_error(result, category="client", code="invalid_endpoint")


class TestCreateTokenTool:
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(
            return_value={"family": "color", "name": "x", "value": {"hex": "#000"}}
        )
        _patch_writer(monkeypatch, "TokensWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_token")(_minimal_payload_for("create_token"))
        assert result["family"] == "color"

    async def test_duplicate_token_rejected(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(
            side_effect=WriterError(category="client", code="token_already_exists", message="dup")
        )
        _patch_writer(monkeypatch, "TokensWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_token")(_minimal_payload_for("create_token"))
        _assert_error(result, category="client", code="token_already_exists")


# ===========================================================================
# Link create tools
# ===========================================================================


class TestAddSectionComponentTool:
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(return_value={"position": 1})
        _patch_writer(monkeypatch, "SectionComponentWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "add_section_component")(
            _minimal_payload_for("add_section_component")
        )
        assert result["position"] == 1

    async def test_position_taken_passthrough(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(
            side_effect=WriterError(category="client", code="position_taken", message="x")
        )
        _patch_writer(monkeypatch, "SectionComponentWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "add_section_component")(
            _minimal_payload_for("add_section_component")
        )
        _assert_error(result, category="client", code="position_taken")

    async def test_position_not_dense_passthrough(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(
            side_effect=WriterError(category="client", code="position_not_dense", message="gap")
        )
        _patch_writer(monkeypatch, "SectionComponentWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "add_section_component")(
            _minimal_payload_for("add_section_component")
        )
        _assert_error(result, category="client", code="position_not_dense")


class TestAddScreenSectionTool:
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(return_value={"position": 1})
        _patch_writer(monkeypatch, "ScreenSectionWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "add_screen_section")(
            _minimal_payload_for("add_screen_section")
        )
        assert result["position"] == 1


class TestAddFlowPageTool:
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(return_value={"position": 1})
        _patch_writer(monkeypatch, "FlowPageWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "add_flow_page")(_minimal_payload_for("add_flow_page"))
        assert result["position"] == 1


class TestAddFlowFlowTool:
    """``add_flow_flow`` wires a child flow under a parent (v2.3 / migration 003).

    Mirrors :class:`TestAddScreenSectionTool` — the writer mock just has to
    return; the test asserts the tool is wired and the response flows
    through the @_instrumented decorator without losing the writer payload.
    """

    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(
            return_value={"position": 1, "branch_label": None, "parent_id": "p", "child_id": "c"}
        )
        _patch_writer(monkeypatch, "FlowFlowWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "add_flow_flow")(_minimal_payload_for("add_flow_flow"))
        assert result["position"] == 1
        # Writer was called exactly once and the input payload reached it.
        writer.create.assert_awaited_once()

    async def test_self_parent_rejected_before_writer(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        """Self-parent is a Pydantic-layer rejection — the writer never runs."""
        from pydantic import ValidationError

        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock()  # would fail loudly if called
        _patch_writer(monkeypatch, "FlowFlowWriter", writer)
        # The input model raises during construction; this happens before
        # the tool body, so the writer never sees the call.
        with pytest.raises(ValidationError):
            from neura.design_system.inputs import FlowFlowAdd

            FlowFlowAdd(parent_slug="same", child_slug="same", position=1)
        writer.create.assert_not_awaited()


class TestCreateActionTool:
    """``create_action`` adds a named event row to ``actions``.

    Actions are NOT slug-keyed — uniqueness is ``(owner_kind, owner_id, name)``.
    The tool layer surfaces writer errors via the @_instrumented decorator
    in the same shape as every other create tool.
    """

    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(
            return_value={
                "id": "00000000-0000-0000-0000-000000000001",
                "name": "submit",
                "kind": "submit",
                "owner_kind": "component",
            }
        )
        _patch_writer(monkeypatch, "ActionsWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_action")(_minimal_payload_for("create_action"))
        assert result["name"] == "submit"
        assert result["kind"] == "submit"
        writer.create.assert_awaited_once()
        # ``created_by`` from the auth context flows through.
        assert writer.create.call_args.kwargs["created_by"] == "agent@abhirupghosh.com"

    async def test_duplicate_action_passthrough(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        """``action_already_exists`` from the writer surfaces verbatim."""
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(
            side_effect=WriterError(
                category="client",
                code="action_already_exists",
                message="dup",
            )
        )
        _patch_writer(monkeypatch, "ActionsWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_action")(_minimal_payload_for("create_action"))
        _assert_error(result, category="client", code="action_already_exists")

    async def test_unknown_owner_passthrough(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        """``foreign_key_not_found`` from the writer surfaces verbatim."""
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(
            side_effect=WriterError(
                category="client",
                code="foreign_key_not_found",
                message="missing owner",
            )
        )
        _patch_writer(monkeypatch, "ActionsWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "create_action")(_minimal_payload_for("create_action"))
        _assert_error(result, category="client", code="foreign_key_not_found")


class TestAddSequenceStepTool:
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.create = AsyncMock(return_value={"position": 1})
        _patch_writer(monkeypatch, "SequenceStepWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "add_sequence_step")(_minimal_payload_for("add_sequence_step"))
        assert result["position"] == 1


class TestSetChildrenTool:
    """``set_children`` is the batch composition write — same auth gate, but
    its writer surface is different (one ``reconcile`` method, not the
    ``create`` shape that the per-step tools use)."""

    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.reconcile = AsyncMock(
            return_value={
                "added": [{"id": "00000000-0000-0000-0000-000000000001", "position": 1}],
                "updated": [],
                "removed": [],
                "reordered": True,
                "dry_run": False,
                "parent": {"id": "00000000-0000-0000-0000-000000000002", "slug": "sec"},
            }
        )
        _patch_writer(monkeypatch, "SetChildrenWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "set_children")(_minimal_payload_for("set_children"))
        assert result["dry_run"] is False
        assert len(result["added"]) == 1
        writer.reconcile.assert_awaited_once()

    async def test_unknown_parent_error_translated(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.reconcile = AsyncMock(
            side_effect=WriterError(
                category="client",
                code="foreign_key_not_found",
                message="No section found for slug='ghost'.",
            )
        )
        _patch_writer(monkeypatch, "SetChildrenWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "set_children")(_minimal_payload_for("set_children"))
        _assert_error(result, category="client", code="foreign_key_not_found")

    async def test_invalid_pair_at_input_layer(self) -> None:
        """Pydantic validator on SetChildrenInput rejects unsupported pairs
        BEFORE the tool body runs — the writer is never reached."""
        from pydantic import ValidationError

        from neura.design_system.inputs import SetChildrenInput

        with pytest.raises(ValidationError):
            SetChildrenInput(
                parent_kind="page",  # type: ignore[arg-type]
                parent_slug="p",
                child_kind="screen",  # type: ignore[arg-type]
                children=[],
            )


# ===========================================================================
# Audit-gap MCP tools (NEURA-558/559/560/561)
# ===========================================================================


class TestUpdateTokenTool:
    """``update_token`` — natural-key wrapper over the REST token PATCH."""

    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.update = AsyncMock(
            return_value={
                "id": "00000000-0000-0000-0000-000000000001",
                "family": "color",
                "name": "primary-500",
                "description": "updated",
            }
        )
        _patch_writer(monkeypatch, "UpdateTokenWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "update_token")(
            _minimal_payload_for("update_token")
        )
        assert result["description"] == "updated"
        writer.update.assert_awaited_once()

    async def test_empty_patch_error_translated(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.update = AsyncMock(
            side_effect=WriterError(
                category="client", code="empty_patch", message="empty"
            )
        )
        _patch_writer(monkeypatch, "UpdateTokenWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "update_token")(
            _minimal_payload_for("update_token")
        )
        _assert_error(result, category="client", code="empty_patch")

    async def test_unknown_token_error_translated(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.update = AsyncMock(
            side_effect=WriterError(category="client", code="not_found", message="x")
        )
        _patch_writer(monkeypatch, "UpdateTokenWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "update_token")(
            _minimal_payload_for("update_token")
        )
        _assert_error(result, category="client", code="not_found")


class TestSubmitForReviewTool:
    """``submit_for_review`` — draft → proposed lifecycle move."""

    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.submit = AsyncMock(
            return_value={
                "id": "00000000-0000-0000-0000-000000000001",
                "slug": "btn",
                "status": "proposed",
            }
        )
        _patch_writer(monkeypatch, "SubmitForReviewWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "submit_for_review")(
            _minimal_payload_for("submit_for_review")
        )
        assert result["status"] == "proposed"
        writer.submit.assert_awaited_once()

    async def test_invalid_state_translated(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.submit = AsyncMock(
            side_effect=WriterError(
                category="client",
                code="invalid_state",
                message="status='proposed'",
            )
        )
        _patch_writer(monkeypatch, "SubmitForReviewWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "submit_for_review")(
            _minimal_payload_for("submit_for_review")
        )
        _assert_error(result, category="client", code="invalid_state")

    def test_token_kind_rejected_at_input_layer(self) -> None:
        """``target_kind='token'`` is rejected by Pydantic before the writer."""
        from pydantic import ValidationError

        from neura.design_system.inputs import SubmitForReview

        with pytest.raises(ValidationError):
            SubmitForReview(target_kind="token", slug="primary-500")  # type: ignore[arg-type]


class TestPromotePrototypeToCanonicalTool:
    """``promote_prototype_to_canonical`` — wrapper over the existing writer."""

    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.promote_to_canonical = AsyncMock(
            return_value={
                "id": "00000000-0000-0000-0000-000000000001",
                "is_live_rendition": True,
            }
        )
        _patch_writer(monkeypatch, "PrototypeWriter", writer)
        # The handler opens a ``conn.transaction()`` — give the fake conn one.
        from contextlib import asynccontextmanager

        class _FakeConn:
            def transaction(self) -> Any:
                @asynccontextmanager
                async def _tx() -> Any:
                    yield None

                return _tx()

        patched_pool._conn = _FakeConn()  # type: ignore[attr-defined]
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "promote_prototype_to_canonical")(
            _minimal_payload_for("promote_prototype_to_canonical")
        )
        assert result["is_live_rendition"] is True
        writer.promote_to_canonical.assert_awaited_once()

    async def test_not_found_translated(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.promote_to_canonical = AsyncMock(
            side_effect=WriterError(category="client", code="not_found", message="x")
        )
        _patch_writer(monkeypatch, "PrototypeWriter", writer)
        from contextlib import asynccontextmanager

        class _FakeConn:
            def transaction(self) -> Any:
                @asynccontextmanager
                async def _tx() -> Any:
                    yield None

                return _tx()

        patched_pool._conn = _FakeConn()  # type: ignore[attr-defined]
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "promote_prototype_to_canonical")(
            _minimal_payload_for("promote_prototype_to_canonical")
        )
        _assert_error(result, category="client", code="not_found")


class TestSeedBlockGraphTool:
    """``seed_block_graph`` — bulk seed with idempotency."""

    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.seed = AsyncMock(
            return_value={
                "tokens": {"added": [], "updated": [], "unchanged": []},
                "components": {"added": [], "updated": [], "unchanged": []},
                "sections": {"added": [], "updated": [], "unchanged": []},
                "screens": {"added": [], "updated": [], "unchanged": []},
                "pages": {"added": [], "updated": [], "unchanged": []},
                "flows": {"added": [], "updated": [], "unchanged": []},
                "sequences": {"added": [], "updated": [], "unchanged": []},
                "section_components": {"added": [], "updated": [], "unchanged": []},
                "screen_sections": {"added": [], "updated": [], "unchanged": []},
                "flow_pages": {"added": [], "updated": [], "unchanged": []},
                "flow_flows": {"added": [], "updated": [], "unchanged": []},
                "dry_run": False,
                "idempotency_key": None,
            }
        )
        _patch_writer(monkeypatch, "SeedBlockGraphWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "seed_block_graph")(
            _minimal_payload_for("seed_block_graph")
        )
        assert result["dry_run"] is False
        writer.seed.assert_awaited_once()

    async def test_fk_error_translated(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.seed = AsyncMock(
            side_effect=WriterError(
                category="client",
                code="foreign_key_not_found",
                message="ghost",
            )
        )
        _patch_writer(monkeypatch, "SeedBlockGraphWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "seed_block_graph")(
            _minimal_payload_for("seed_block_graph")
        )
        _assert_error(result, category="client", code="foreign_key_not_found")


# ===========================================================================
# Pydantic input validation
# ===========================================================================


class TestInputValidation:
    """Pydantic enforces slug regex, prose length, and rejects extras."""

    def test_invalid_slug_format_rejected(self) -> None:
        from pydantic import ValidationError

        from neura.design_system.inputs import ComponentCreate

        with pytest.raises(ValidationError):
            ComponentCreate(
                slug="INVALID_UPPER",
                name="X",
                when_used="x" * 25,
                how_behaves="x" * 25,
                interactions="x" * 25,
                information="x" * 25,
            )

    def test_underscore_in_slug_rejected(self) -> None:
        from pydantic import ValidationError

        from neura.design_system.inputs import ComponentCreate

        with pytest.raises(ValidationError):
            ComponentCreate(
                slug="bad_slug",
                name="X",
                when_used="x" * 25,
                how_behaves="x" * 25,
                interactions="x" * 25,
                information="x" * 25,
            )

    def test_short_prose_rejected(self) -> None:
        from pydantic import ValidationError

        from neura.design_system.inputs import ComponentCreate

        with pytest.raises(ValidationError):
            ComponentCreate(
                slug="ok",
                name="X",
                when_used="too short",
                how_behaves="x" * 25,
                interactions="x" * 25,
                information="x" * 25,
            )

    def test_extra_status_field_rejected(self) -> None:
        """``status`` is NOT on any input model; extra='forbid' blocks it."""
        from pydantic import ValidationError

        from neura.design_system.inputs import ComponentCreate

        with pytest.raises(ValidationError) as exc:
            ComponentCreate(
                slug="ok",
                name="X",
                when_used="x" * 25,
                how_behaves="x" * 25,
                interactions="x" * 25,
                information="x" * 25,
                status="approved",  # type: ignore[call-arg]
            )
        assert "status" in str(exc.value).lower() or "extra" in str(exc.value).lower()

    def test_position_zero_rejected(self) -> None:
        from pydantic import ValidationError

        from neura.design_system.inputs import SectionComponentAdd

        with pytest.raises(ValidationError):
            SectionComponentAdd(section_slug="s", component_slug="c", position=0)


# ===========================================================================
# fetch_docs
# ===========================================================================


class TestFetchDocs:
    async def test_index_returns_six_entries(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "fetch_docs")()
        assert "docs" in result
        slugs = [d["slug"] for d in result["docs"]]
        # Six bundled docs.
        assert set(slugs) == {
            "schema_overview",
            "agent_db_guide",
            "field_docs",
            "mcp_client_setup",
            "sequence_proposal",
            "seed_first_sequence",
        }

    async def test_index_carries_content_type(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "fetch_docs")()
        for entry in result["docs"]:
            assert entry["content_type"] in {"text/markdown", "application/json"}

    async def test_index_carries_length(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "fetch_docs")()
        # Every bundled doc is non-empty in this repo.
        for entry in result["docs"]:
            assert entry["length_chars"] > 0, entry

    async def test_index_with_empty_slug(self) -> None:
        """An empty-string slug behaves the same as no slug."""
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "fetch_docs")(slug="")
        assert "docs" in result
        assert len(result["docs"]) == len(DOC_REGISTRY)

    async def test_seed_first_sequence_starts_with_h1(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "fetch_docs")(slug="seed_first_sequence")
        assert result["slug"] == "seed_first_sequence"
        assert result["content_type"] == "text/markdown"
        assert result["content"].startswith("# Seed the first sequence")

    async def test_sequence_proposal_returns_markdown(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "fetch_docs")(slug="sequence_proposal")
        assert result["content_type"] == "text/markdown"
        assert result["content"].startswith("#")

    async def test_field_docs_returns_json(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "fetch_docs")(slug="field_docs")
        assert result["content_type"] == "application/json"
        import json

        parsed = json.loads(result["content"])
        assert "tables" in parsed

    async def test_mcp_client_setup_returns_markdown(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "fetch_docs")(slug="mcp_client_setup")
        assert result["content_type"] == "text/markdown"
        # The setup doc references the MCP server.
        assert "mcp" in result["content"].lower()

    async def test_unknown_slug_rejected(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "fetch_docs")(slug="__nope__")
        _assert_error(result, category="client", code="not_found")

    async def test_source_path_is_basename(self) -> None:
        """The response surfaces only the filename, not the absolute path,
        so it doesn't leak the build layout.
        """
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "fetch_docs")(slug="schema_overview")
        assert "/" not in result["source_path"]


# ===========================================================================
# list_block_schemas
# ===========================================================================


class TestListBlockSchemas:
    async def test_all_kinds_returned(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_block_schemas")()
        assert "schemas" in result
        kinds = set(result["schemas"].keys())
        assert kinds == set(ALL_CREATE_INPUTS.keys())
        # 8 blocks (component, section, screen, page, flow, sequence, token,
        # action) + 5 link tables (section_component, screen_section,
        # flow_page, flow_flow, sequence_step) = 13.
        assert len(kinds) == 13

    async def test_single_kind_lookup(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_block_schemas")(kind="component")
        assert result["kind"] == "component"
        assert "properties" in result["schema"]
        # The component schema surfaces the prose fields.
        props = result["schema"]["properties"]
        assert "when_used" in props
        assert "how_behaves" in props
        assert "interactions" in props
        assert "information" in props

    async def test_link_kind_lookup(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_block_schemas")(kind="section_component")
        props = result["schema"]["properties"]
        assert "section_slug" in props
        assert "component_slug" in props
        assert "position" in props

    async def test_status_field_not_advertised(self) -> None:
        """``status`` is internal — must not appear in any input schema."""
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_block_schemas")()
        for _kind, schema in result["schemas"].items():
            assert "status" not in schema.get("properties", {})

    async def test_unknown_kind_rejected(self) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_block_schemas")(kind="not-a-kind")
        _assert_error(result, category="client", code="not_found")

    async def test_empty_kind_returns_all(self) -> None:
        """An empty-string ``kind`` is treated as 'no filter'."""
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_block_schemas")(kind="")
        assert set(result["schemas"].keys()) == set(ALL_CREATE_INPUTS.keys())

    async def test_required_fields_marked(self) -> None:
        """JSON Schema marks ``slug`` + prose as required for blocks."""
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_block_schemas")(kind="component")
        required = set(result["schema"].get("required", []))
        expected = {
            "slug",
            "name",
            "when_used",
            "how_behaves",
            "interactions",
            "information",
        }
        assert expected <= required


# ===========================================================================
# Tool registration count
# ===========================================================================


class TestRegistration:
    def test_total_tool_count(self) -> None:
        """Sanity: 26 read + 21 write + 7 delete + 4 remove + 2 introspection
        + 1 refresh = 62 tools.

        The v2.3 surface adds two reads (``list_actions``, ``get_action``) and
        two writes (``create_action``, ``add_flow_flow``). The deletes/removes
        cohort adds 7 delete + 4 remove tools. ``refresh_views`` is the lone
        operational tool. Migration 007 (block_code) adds three reads
        (``get_block_code``, ``list_block_code``, ``list_block_code_history``)
        and one write (``set_block_code``). The audit-dropped
        ``get_block_code_by_id`` is no longer registered; callers that need
        UUID-keyed access use the REST `/api/design-system/code/{code_id}`
        endpoint. Migration 008 (prototype shotgun) adds three reads
        (``get_shotgun_run``, ``list_shotgun_runs``, ``list_prototype_feedback``)
        and two writes (``trigger_shotgun``, ``submit_prototype_feedback``).
        NEURA-557 adds one batch composition write (``set_children``) — the
        canonical path for editing a parent's child list.
        NEURA-558/559/560/561 add four writes: ``update_token`` (natural-key
        token patch), ``submit_for_review`` (draft → proposed lifecycle),
        ``promote_prototype_to_canonical`` (shotgun winner promotion), and
        ``seed_block_graph`` (bulk-seed a block tree in one transaction).
        If a new tool lands without updating this count, the test fires.
        """
        mcp = mcp_module._build_mcp()
        tools = mcp._tool_manager.list_tools()
        assert len(tools) == 62, [t.name for t in tools]

    def test_write_tools_carry_write_capability(self) -> None:
        mcp = mcp_module._build_mcp()
        tools = mcp._tool_manager.list_tools()
        write_names = {
            "create_component",
            "create_section",
            "create_screen",
            "create_page",
            "create_flow",
            "create_sequence",
            "create_token",
            "create_action",
            "add_section_component",
            "add_screen_section",
            "add_flow_page",
            "add_flow_flow",
            "add_sequence_step",
            "delete_component",
            "delete_section",
            "delete_screen",
            "delete_page",
            "delete_flow",
            "delete_sequence",
            "delete_token",
            "remove_section_component",
            "remove_screen_section",
            "remove_flow_page",
            "remove_sequence_step",
            "set_children",
            "trigger_shotgun",
            "submit_prototype_feedback",
            "update_token",
            "submit_for_review",
            "promote_prototype_to_canonical",
            "seed_block_graph",
        }
        for tool in tools:
            if tool.name in write_names:
                caps = (tool.meta or {}).get("capabilities", [])
                assert "write:design_system" in caps, tool.name

    def test_read_tools_carry_read_capability(self) -> None:
        mcp = mcp_module._build_mcp()
        tools = mcp._tool_manager.list_tools()
        for tool in tools:
            caps = (tool.meta or {}).get("capabilities", [])
            assert caps, f"tool {tool.name} carries no capabilities"

    def test_refresh_tool_carries_refresh_capability(self) -> None:
        """`refresh_views` advertises its own capability (not `write`)."""
        mcp = mcp_module._build_mcp()
        for tool in mcp._tool_manager.list_tools():
            if tool.name == "refresh_views":
                caps = (tool.meta or {}).get("capabilities", [])
                assert "refresh:design_system" in caps, caps
                # Must NOT double-advertise write — splitting the tag is
                # the whole point of having a separate capability.
                assert "write:design_system" not in caps, caps
                return
        raise AssertionError("refresh_views tool not registered")


# ===========================================================================
# refresh_views — operational tool
# ===========================================================================


class _RecordingConn:
    """Fake asyncpg connection whose ``execute`` records each statement.

    Tests pre-configure ``raise_on`` to a mapping ``{view_name: exception}``
    so a specific view's first execute raises that exception; the other
    views land in ``calls`` like normal.
    """

    def __init__(
        self,
        *,
        raise_on: dict[str, Exception] | None = None,
        feature_not_supported_views: set[str] | None = None,
    ) -> None:
        self.calls: list[str] = []
        self._raise_on = raise_on or {}
        self._feature_not_supported_views = feature_not_supported_views or set()

    async def execute(self, sql: str) -> None:
        self.calls.append(sql)
        # Identify the view name by quoted token presence; the SQL
        # is always `REFRESH MATERIALIZED VIEW [CONCURRENTLY] "view"`.
        for v in self._raise_on:
            if f'"{v}"' in sql:
                raise self._raise_on[v]
        for v in self._feature_not_supported_views:
            if f'"{v}"' in sql and "CONCURRENTLY" in sql:
                # asyncpg's FeatureNotSupportedError matches what
                # Postgres throws when the view has no unique index.
                import asyncpg

                raise asyncpg.exceptions.FeatureNotSupportedError(
                    f'cannot refresh materialized view "{v}" concurrently — needs a unique index'
                )


class _RecordingPool:
    """Fake pool that hands out a fresh ``_RecordingConn`` per ``acquire``.

    All connections share the same ``calls`` list so the test can assert
    the full call sequence in order.
    """

    def __init__(
        self,
        *,
        raise_on: dict[str, Exception] | None = None,
        feature_not_supported_views: set[str] | None = None,
    ) -> None:
        self.calls: list[str] = []
        self._raise_on = raise_on or {}
        self._feature_not_supported_views = feature_not_supported_views or set()

    def acquire(self) -> Any:
        conns_list = self.calls  # shared list across acquires
        outer = self

        class _CtxMgr:
            async def __aenter__(self) -> Any:
                inner = _RecordingConn(
                    raise_on=outer._raise_on,
                    feature_not_supported_views=outer._feature_not_supported_views,
                )
                # Mirror inner calls into the shared pool-level list.
                orig_execute = inner.execute

                async def _execute(sql: str) -> None:
                    conns_list.append(sql)
                    return await orig_execute(sql)

                inner.execute = _execute  # type: ignore[assignment]
                return inner

            async def __aexit__(self, *_a: Any) -> None:
                return None

        return _CtxMgr()

    def is_closing(self) -> bool:
        return False


@pytest.fixture()
def recording_pool(monkeypatch: pytest.MonkeyPatch) -> _RecordingPool:
    """A pool whose connections record every SQL statement they execute."""
    pool = _RecordingPool()

    async def _get() -> Any:
        return pool

    monkeypatch.setattr(mcp_module, "get_pool", _get)
    return pool


class TestRefreshViewsAuth:
    """Per-user-token gate is enforced exactly like the write tools."""

    async def test_shared_token_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_shared_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        fn = _tool_fn(mcp, "refresh_views")
        result = await fn()
        _assert_error(result, category="client", code="write_requires_user_token")

    async def test_missing_scope_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_no_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        fn = _tool_fn(mcp, "refresh_views")
        result = await fn()
        _assert_error(result, category="client", code="write_requires_user_token")


class TestRefreshViewsHappyPath:
    """All five views refresh successfully against a fake pool."""

    async def test_default_refreshes_all_five(
        self,
        monkeypatch: pytest.MonkeyPatch,
        recording_pool: _RecordingPool,
    ) -> None:
        _set_user_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "refresh_views")()
        # Top-level shape.
        assert set(result.keys()) == {"refreshed", "total_ms", "refreshed_at"}
        assert isinstance(result["total_ms"], int)
        assert result["total_ms"] >= 0
        assert result["refreshed_at"].endswith("Z")
        # All five views appear, in registry order, each successfully.
        kinds = [row["kind"] for row in result["refreshed"]]
        views = [row["view"] for row in result["refreshed"]]
        assert kinds == ["component", "section", "screen", "page", "flow"]
        assert views == [
            "component_full",
            "section_full",
            "screen_full",
            "page_full",
            "flow_full",
        ]
        for row in result["refreshed"]:
            assert row["status"] == "ok", row
            assert row["mode"] == "concurrent", row
            assert isinstance(row["duration_ms"], int)
            assert "error" not in row
        # The pool saw exactly five CONCURRENTLY statements, one per view.
        assert len(recording_pool.calls) == 5
        for call in recording_pool.calls:
            assert "CONCURRENTLY" in call

    async def test_subset_refreshes_only_requested(
        self,
        monkeypatch: pytest.MonkeyPatch,
        recording_pool: _RecordingPool,
    ) -> None:
        _set_user_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "refresh_views")(kinds=["component"])
        assert [row["kind"] for row in result["refreshed"]] == ["component"]
        assert result["refreshed"][0]["view"] == "component_full"
        assert result["refreshed"][0]["status"] == "ok"
        # Only one DB call.
        assert len(recording_pool.calls) == 1
        assert '"component_full"' in recording_pool.calls[0]

    async def test_subset_deduplicates_repeats(
        self,
        monkeypatch: pytest.MonkeyPatch,
        recording_pool: _RecordingPool,
    ) -> None:
        """Duplicate kind names refresh the view only once."""
        _set_user_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "refresh_views")(kinds=["page", "page"])
        assert [row["kind"] for row in result["refreshed"]] == ["page"]
        assert len(recording_pool.calls) == 1


class TestRefreshViewsInputValidation:
    """Defensive caps on the ``kinds`` argument."""

    async def test_empty_kinds_rejected(
        self,
        monkeypatch: pytest.MonkeyPatch,
        recording_pool: _RecordingPool,
    ) -> None:
        _set_user_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "refresh_views")(kinds=[])
        _assert_error(result, category="client", code="invalid_input")


class TestRefreshViewsErrorHandling:
    """A single failing view doesn't block the others."""

    async def test_one_view_errors_others_succeed(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """If one view raises, the others still refresh and the total is set."""
        _set_user_scope(monkeypatch)
        # Make screen_full's CONCURRENTLY raise a generic DB error.
        import asyncpg

        pool = _RecordingPool(
            raise_on={"screen_full": asyncpg.exceptions.PostgresError("boom")},
        )

        async def _get() -> Any:
            return pool

        monkeypatch.setattr(mcp_module, "get_pool", _get)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "refresh_views")()
        # Top-level shape preserved.
        assert "total_ms" in result and isinstance(result["total_ms"], int)
        assert len(result["refreshed"]) == 5
        # Exactly one error, four oks.
        statuses = [row["status"] for row in result["refreshed"]]
        assert statuses.count("ok") == 4
        assert statuses.count("error") == 1
        # And the error row carries the expected metadata.
        err_row = next(row for row in result["refreshed"] if row["status"] == "error")
        assert err_row["kind"] == "screen"
        assert err_row["view"] == "screen_full"
        assert err_row["error"]["type"] == "PostgresError"
        assert "boom" in err_row["error"]["message"]

    async def test_concurrent_falls_back_to_non_concurrent(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """When the view lacks a unique index, we fall back to the blocking refresh."""
        _set_user_scope(monkeypatch)
        pool = _RecordingPool(feature_not_supported_views={"flow_full"})

        async def _get() -> Any:
            return pool

        monkeypatch.setattr(mcp_module, "get_pool", _get)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "refresh_views")(kinds=["flow"])
        row = result["refreshed"][0]
        assert row["status"] == "ok"
        assert row["mode"] == "non_concurrent"
        # The pool received TWO statements for flow_full — the failed
        # CONCURRENTLY attempt followed by the plain REFRESH.
        flow_calls = [c for c in pool.calls if '"flow_full"' in c]
        assert len(flow_calls) == 2
        assert "CONCURRENTLY" in flow_calls[0]
        assert "CONCURRENTLY" not in flow_calls[1]
