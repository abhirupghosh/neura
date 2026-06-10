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

    # Composition write tools (create_section/screen/page/flow/sequence/action,
    # add_*, set_children, seed_block_graph) removed 2026-06-10: those MCP tools
    # were unregistered (see PR #279). Only the registry/lifecycle/prototype
    # write tools remain gated here.
    @pytest.mark.parametrize(
        "tool_name",
        [
            "create_component",
            "create_token",
            "update_token",
            "submit_for_review",
            "promote_prototype_to_canonical",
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
            "create_token",
            "update_token",
            "submit_for_review",
            "promote_prototype_to_canonical",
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
        ComponentCreate,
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
    if tool_name == "create_token":
        return TokenCreate(family="color", name="x", value={"hex": "#000"})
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


# Composition-surface tests removed 2026-06-10: the create_section /
# create_screen / create_page / create_flow / create_sequence MCP tools were
# unregistered (see PR #279). Their writers remain (@deprecated) and are
# unit-tested in test_rest_block_writers.py / test_writers_schema_parity.py.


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


# Composition-surface tests removed 2026-06-10: the link-create / batch
# composition MCP tools (add_section_component / add_screen_section /
# add_flow_page / add_flow_flow / create_action / add_sequence_step /
# set_children) were unregistered (see PR #279). Their writers remain
# (@deprecated) and are unit-tested in test_rest_junction_writers.py /
# test_set_children_writer.py / test_writers_schema_parity.py.
#
# The two pure input-model validator tests below are kept: the composition
# input models still live in ``neura.design_system.inputs`` (surfaced via
# ALL_CREATE_INPUTS for ``list_block_schemas``), so their validators remain
# live code worth guarding — independent of the (now-gone) MCP tools.


class TestCompositionInputModelValidators:
    """Validator coverage for composition input models still exported via
    ``ALL_CREATE_INPUTS`` even though their MCP write tools were unmounted
    (PR #279)."""

    def test_flow_flow_self_parent_rejected(self) -> None:
        """``FlowFlowAdd`` rejects a self-parent at construction time."""
        from pydantic import ValidationError

        from neura.design_system.inputs import FlowFlowAdd

        with pytest.raises(ValidationError):
            FlowFlowAdd(parent_slug="same", child_slug="same", position=1)

    def test_set_children_invalid_pair_rejected(self) -> None:
        """``SetChildrenInput`` rejects an unsupported (parent, child) pair."""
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
        result = await _tool_fn(mcp, "update_token")(_minimal_payload_for("update_token"))
        assert result["description"] == "updated"
        writer.update.assert_awaited_once()

    async def test_empty_patch_error_translated(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        _set_user_scope(monkeypatch)
        writer = AsyncMock()
        writer.update = AsyncMock(
            side_effect=WriterError(category="client", code="empty_patch", message="empty")
        )
        _patch_writer(monkeypatch, "UpdateTokenWriter", writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "update_token")(_minimal_payload_for("update_token"))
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
        result = await _tool_fn(mcp, "update_token")(_minimal_payload_for("update_token"))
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
        result = await _tool_fn(mcp, "submit_for_review")(_minimal_payload_for("submit_for_review"))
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
        result = await _tool_fn(mcp, "submit_for_review")(_minimal_payload_for("submit_for_review"))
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


# Composition-surface tests removed 2026-06-10: the seed_block_graph MCP tool
# was unregistered (see PR #279). SeedBlockGraphWriter remains (@deprecated)
# and is unit-tested in test_writers_schema_parity.py.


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
        """Sanity: the composition-deprecated surface is exactly 28 tools.

        Composition system retired 2026-06-10 (PR #279): the section / screen /
        page / flow / sequence / action reads + writes, every junction add/
        remove, ``set_children``, and ``seed_block_graph`` were unregistered,
        taking the MCP surface from 62 → 28 tools. What remains is the
        registry + infra surface:

        - 9 reads: ``search_components``, ``get_component``, ``list_components``,
          ``list_tokens``, ``get_token``, ``list_token_families``,
          ``get_canonical_image``, ``search_schema_docs``, ``get_schema_field``.
        - 5 block_code / shotgun reads: ``get_block_code``, ``list_block_code``,
          ``list_block_code_history``, ``get_shotgun_run``, ``list_shotgun_runs``,
          ``list_prototype_feedback`` (6 — block_code 3 + shotgun 3).
        - 2 introspection: ``fetch_docs``, ``list_block_schemas``.
        - writes: ``create_component``, ``create_token``, ``update_token``,
          ``submit_for_review``, ``promote_prototype_to_canonical``,
          ``set_block_code``, ``trigger_shotgun``, ``submit_prototype_feedback``.
        - deletes: ``delete_component``, ``delete_token``.
        - 1 refresh: ``refresh_views``.

        If a new tool lands (or a composition tool is restored) without updating
        this count, the test fires — it guards the deprecation itself.
        """
        mcp = mcp_module._build_mcp()
        tools = mcp._tool_manager.list_tools()
        assert len(tools) == 28, [t.name for t in tools]

    def test_write_tools_carry_write_capability(self) -> None:
        mcp = mcp_module._build_mcp()
        tools = mcp._tool_manager.list_tools()
        # Mounted write tools only — the composition write/junction/seed tools
        # were unregistered 2026-06-10 (PR #279).
        write_names = {
            "create_component",
            "create_token",
            "update_token",
            "submit_for_review",
            "promote_prototype_to_canonical",
            "set_block_code",
            "trigger_shotgun",
            "submit_prototype_feedback",
            "delete_component",
            "delete_token",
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
