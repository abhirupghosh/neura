"""Tests for ``neura.design_system.repositories``.

We never hit a real DB — every test wires an ``AsyncMock`` that pretends
to be an ``asyncpg.Connection``. The repos accept either a Pool or a
Connection; we pass the mock connection directly so the ``_acquire`` /
``_release`` branch that interacts with pools is exercised only where
appropriate.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from neura.design_system.models import (
    ActionSequence,
    Component,
    ComponentFull,
    Flow,
    Page,
    Prototype,
    Screen,
    Section,
    SequenceStep,
    Token,
)
from neura.design_system.repositories import (
    ComponentsRepo,
    FlowsRepo,
    HealthRepo,
    PagesRepo,
    PrototypesRepo,
    ScreensRepo,
    SectionsRepo,
    SequencesRepo,
    TokensRepo,
)

# ---------------------------------------------------------------------------
# Fixtures + factories
# ---------------------------------------------------------------------------


@pytest.fixture()
def conn() -> AsyncMock:
    """An async-mocked asyncpg connection (no pool involvement)."""
    mock = AsyncMock()
    mock.fetch = AsyncMock(return_value=[])
    mock.fetchrow = AsyncMock(return_value=None)
    return mock


def _block_prose() -> dict[str, str]:
    return {
        "when_used": "x",
        "how_behaves": "x",
        "interactions": "x",
        "information": "x",
    }


def _component_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "slug": "button",
        "name": "Button",
        **_block_prose(),
        "category": "action",
        "tags": ["primary"],
        "component_path": None,
        "props_schema": None,
        "default_props": None,
        "storybook_ref": None,
        "description": None,
        "status": "approved",
        "version": 1,
        "created_by": None,
        "created_at": None,
        "updated_at": None,
        "canonical_prototype_id": None,
    }
    row.update(overrides)
    return row


def _section_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "slug": "topbar",
        "name": "Topbar",
        **_block_prose(),
        "shell_area": "header",
        "layout_config": None,
        "parent_section_id": None,
        "storybook_ref": None,
        "description": None,
        "status": "approved",
        "version": 1,
        "created_by": None,
        "created_at": None,
        "updated_at": None,
        "canonical_prototype_id": None,
    }
    row.update(overrides)
    return row


def _screen_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "slug": "inbox",
        "name": "Inbox",
        **_block_prose(),
        "screen_position": "primary",
        "surface": "workshop",
        "page_id": None,
        "is_default_screen": True,
        "description": None,
        "storybook_ref": None,
        "purpose": None,
        "status": "approved",
        "version": 1,
        "created_by": None,
        "created_at": None,
        "updated_at": None,
        "canonical_prototype_id": None,
    }
    row.update(overrides)
    return row


def _page_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "slug": "inbox",
        "name": "Inbox",
        **_block_prose(),
        "surface": "workshop",
        "parent_page_id": None,
        "route_path": "/inbox",
        "purpose": None,
        "description": None,
        "status": "approved",
        "version": 1,
        "created_by": None,
        "created_at": None,
        "updated_at": None,
        "canonical_prototype_id": None,
    }
    row.update(overrides)
    return row


def _flow_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "slug": "onboarding",
        "name": "Onboarding",
        **_block_prose(),
        "user_persona": "first-time user",
        "success_criteria": None,
        "design_principles": None,
        "anti_patterns": None,
        "feature_area": None,
        "actions_summary": None,
        "use_cases": [],
        "description": None,
        "status": "approved",
        "version": 1,
        "created_by": None,
        "created_at": None,
        "updated_at": None,
        "canonical_prototype_id": None,
    }
    row.update(overrides)
    return row


def _token_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "family": "color",
        "name": "brand/500",
        "value": {"hex": "#4f46e5"},
        "description": None,
        "usage_notes": None,
        "alias_of": None,
        "canonical_prototype_id": None,
        "status": "approved",
        "version": 1,
        "created_at": None,
        "updated_at": None,
    }
    row.update(overrides)
    return row


def _sequence_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "slug": "submit",
        "name": "Submit",
        "description": "desc",
        "feature_area": None,
        "starts_on_kind": None,
        "starts_on_id": None,
        "ends_on_kind": None,
        "ends_on_id": None,
        "when_used": "x",
        "user_goal": "x",
        "preconditions": None,
        "expected_outcome": None,
        "emits_signals": [],
        "canonical_prototype_id": None,
        "status": "approved",
        "version": 1,
        "created_by": None,
        "created_at": None,
        "updated_at": None,
    }
    row.update(overrides)
    return row


def _step_row(sequence_id: str, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "sequence_id": sequence_id,
        "parent_step_id": None,
        "branch_label": None,
        "position": 0,
        "action_id": None,
        "on_kind": "component",
        "on_id": str(uuid4()),
        "precondition_state_id": None,
        "postcondition_state_id": None,
        "branch_condition": None,
        "emits_signal": None,
        "input_example": None,
        "notes": None,
        "created_at": None,
    }
    row.update(overrides)
    return row


def _prototype_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "target_kind": "component",
        "target_id": str(uuid4()),
        "source": "rendered",
        "image_url": "https://cdn/x.png",
        "video_url": None,
        "thumbnail_url": None,
        "is_live_rendition": True,
        "prompt": None,
        "model": None,
        "parent_id": None,
        "notes": None,
        "created_by": None,
        "created_at": None,
    }
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# ComponentsRepo
# ---------------------------------------------------------------------------


class TestComponentsRepo:
    """Tests for the components read repo."""

    async def test_list_returns_components(self, conn: AsyncMock) -> None:
        """``list()`` returns a list of ``Component`` decoded from rows."""
        conn.fetch.return_value = [_component_row(slug="a"), _component_row(slug="b")]
        repo = ComponentsRepo(conn)
        result = await repo.list()
        assert len(result) == 2
        assert all(isinstance(c, Component) for c in result)
        assert {c.slug for c in result} == {"a", "b"}

    async def test_list_no_filters_emits_unfiltered_sql(self, conn: AsyncMock) -> None:
        """No filters → no ``WHERE`` clause, no parameters."""
        repo = ComponentsRepo(conn)
        await repo.list()
        sql, *params = conn.fetch.call_args.args
        assert "WHERE" not in sql
        assert params == []
        assert "ORDER BY slug" in sql

    async def test_list_filters_by_status_when_param_present(self, conn: AsyncMock) -> None:
        """``status="approved"`` adds the right clause + parameter."""
        repo = ComponentsRepo(conn)
        await repo.list(status="approved")
        sql, *params = conn.fetch.call_args.args
        assert "status = $1" in sql
        assert params == ["approved"]

    async def test_list_filters_by_category(self, conn: AsyncMock) -> None:
        """``category="form"`` adds the category filter."""
        repo = ComponentsRepo(conn)
        await repo.list(category="form")
        sql, *params = conn.fetch.call_args.args
        assert "category = $1" in sql
        assert params == ["form"]

    async def test_list_filters_by_search_uses_ilike_quartet(self, conn: AsyncMock) -> None:
        """``search="button"`` adds an ILIKE clause across 4 columns."""
        repo = ComponentsRepo(conn)
        await repo.list(search="button")
        sql, *params = conn.fetch.call_args.args
        assert "ILIKE" in sql
        assert "name ILIKE" in sql
        assert "slug ILIKE" in sql
        assert "when_used ILIKE" in sql
        assert "information ILIKE" in sql
        assert params == ["%button%"]

    async def test_list_combines_all_filters(self, conn: AsyncMock) -> None:
        """Status + category + search all chained with AND."""
        repo = ComponentsRepo(conn)
        await repo.list(status="approved", category="form", search="button")
        sql, *params = conn.fetch.call_args.args
        assert sql.count(" AND ") == 2
        assert params == ["approved", "form", "%button%"]

    async def test_get_returns_component_when_row_present(self, conn: AsyncMock) -> None:
        """``get(slug)`` returns a Component."""
        conn.fetchrow.return_value = _component_row(slug="primary")
        repo = ComponentsRepo(conn)
        result = await repo.get("primary")
        assert isinstance(result, Component)
        assert result.slug == "primary"
        # SQL parameterised on slug
        sql, slug = conn.fetchrow.call_args.args
        assert "WHERE slug = $1" in sql
        assert slug == "primary"

    async def test_get_returns_none_when_missing(self, conn: AsyncMock) -> None:
        """``get(slug)`` returns ``None`` when no row found."""
        conn.fetchrow.return_value = None
        repo = ComponentsRepo(conn)
        result = await repo.get("nope")
        assert result is None

    async def test_full_returns_component_full(self, conn: AsyncMock) -> None:
        """``full(slug)`` validates a materialized-view shape."""
        nested = {
            **_block_prose(),
            "tags": ["x"],
            "component_path": None,
            "props_schema": None,
            "default_props": None,
            "canonical_prototype_id": None,
        }
        conn.fetchrow.return_value = {
            "id": str(uuid4()),
            "slug": "button",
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
        repo = ComponentsRepo(conn)
        result = await repo.full("button")
        assert isinstance(result, ComponentFull)
        sql, slug = conn.fetchrow.call_args.args
        assert "FROM components c" in sql
        assert "to_jsonb(c.*) AS component" in sql
        assert "WHERE c.slug = $1" in sql
        assert "component_full" not in sql
        assert slug == "button"

    async def test_full_returns_none_when_base_row_missing(self, conn: AsyncMock) -> None:
        """``full(slug)`` returns ``None`` when the base ``components`` row is absent."""
        conn.fetchrow.return_value = None
        repo = ComponentsRepo(conn)
        result = await repo.full("nope")
        assert result is None


# ---------------------------------------------------------------------------
# SectionsRepo / ScreensRepo / PagesRepo / FlowsRepo
# ---------------------------------------------------------------------------


class TestSectionsRepo:
    async def test_list_returns_sections(self, conn: AsyncMock) -> None:
        conn.fetch.return_value = [_section_row()]
        repo = SectionsRepo(conn)
        result = await repo.list()
        assert len(result) == 1
        assert isinstance(result[0], Section)

    async def test_list_filters_status_and_search(self, conn: AsyncMock) -> None:
        repo = SectionsRepo(conn)
        await repo.list(status="approved", search="top")
        sql, *params = conn.fetch.call_args.args
        assert "status = $1" in sql
        assert "ILIKE $2" in sql
        assert params == ["approved", "%top%"]

    async def test_get_none(self, conn: AsyncMock) -> None:
        conn.fetchrow.return_value = None
        assert await SectionsRepo(conn).get("nope") is None


class TestScreensRepo:
    async def test_list_ignores_surface_filter_silently(self, conn: AsyncMock) -> None:
        """``surface`` is accepted for API back-compat but never reaches SQL.

        The production ``screens`` table has no ``surface`` column — pushing
        the filter into SQL would raise ``UndefinedColumnError`` against
        the real DB. The repo silently drops the kwarg so existing call
        sites do not crash.
        """
        conn.fetch.return_value = [_screen_row()]
        repo = ScreensRepo(conn)
        result = await repo.list(surface="workshop")
        assert len(result) == 1
        assert isinstance(result[0], Screen)
        sql, *params = conn.fetch.call_args.args
        assert "surface" not in sql
        assert params == []

    async def test_get_returns_screen(self, conn: AsyncMock) -> None:
        conn.fetchrow.return_value = _screen_row(slug="inbox")
        repo = ScreensRepo(conn)
        result = await repo.get("inbox")
        assert isinstance(result, Screen)
        assert result.slug == "inbox"


class TestPagesRepo:
    async def test_list_with_combined_filters(self, conn: AsyncMock) -> None:
        """``surface`` is silently dropped (no such column on ``pages``)."""
        repo = PagesRepo(conn)
        await repo.list(status="approved", surface="workshop", search="inbox")
        sql, *params = conn.fetch.call_args.args
        assert "surface" not in sql
        assert params == ["approved", "%inbox%"]

    async def test_get_returns_page(self, conn: AsyncMock) -> None:
        conn.fetchrow.return_value = _page_row(slug="inbox")
        result = await PagesRepo(conn).get("inbox")
        assert isinstance(result, Page)
        assert result.route_path == "/inbox"


class TestFlowsRepo:
    async def test_list_returns_flows(self, conn: AsyncMock) -> None:
        conn.fetch.return_value = [_flow_row()]
        result = await FlowsRepo(conn).list()
        assert isinstance(result[0], Flow)

    async def test_get_returns_none(self, conn: AsyncMock) -> None:
        conn.fetchrow.return_value = None
        assert await FlowsRepo(conn).get("nope") is None


# ---------------------------------------------------------------------------
# TokensRepo
# ---------------------------------------------------------------------------


class TestTokensRepo:
    async def test_list_families_returns_strings(self, conn: AsyncMock) -> None:
        """``list_families`` returns plain strings."""
        conn.fetch.return_value = [{"family": "color"}, {"family": "spacing"}]
        result = await TokensRepo(conn).list_families()
        assert result == ["color", "spacing"]
        sql, *params = conn.fetch.call_args.args
        assert "DISTINCT family" in sql
        assert params == []

    async def test_list_by_family_returns_tokens(self, conn: AsyncMock) -> None:
        """``list_by_family`` parameterises the family cast."""
        conn.fetch.return_value = [_token_row(), _token_row(name="brand/600")]
        result = await TokensRepo(conn).list_by_family("color")
        assert len(result) == 2
        assert all(isinstance(t, Token) for t in result)
        sql, *params = conn.fetch.call_args.args
        assert "family = $1::token_family" in sql
        assert params == ["color"]

    async def test_get_returns_token(self, conn: AsyncMock) -> None:
        conn.fetchrow.return_value = _token_row()
        result = await TokensRepo(conn).get("color", "brand/500")
        assert isinstance(result, Token)
        sql, family, name = conn.fetchrow.call_args.args
        assert family == "color"
        assert name == "brand/500"

    async def test_get_returns_none_when_missing(self, conn: AsyncMock) -> None:
        conn.fetchrow.return_value = None
        assert await TokensRepo(conn).get("color", "nope") is None


# ---------------------------------------------------------------------------
# SequencesRepo
# ---------------------------------------------------------------------------


class TestSequencesRepo:
    async def test_list_returns_sequences(self, conn: AsyncMock) -> None:
        conn.fetch.return_value = [_sequence_row(slug="a"), _sequence_row(slug="b")]
        result = await SequencesRepo(conn).list()
        assert len(result) == 2
        assert all(isinstance(s, ActionSequence) for s in result)

    async def test_list_filters_by_status(self, conn: AsyncMock) -> None:
        repo = SequencesRepo(conn)
        await repo.list(status="approved")
        sql, *params = conn.fetch.call_args.args
        assert "status = $1" in sql
        assert params == ["approved"]

    async def test_get_returns_sequence(self, conn: AsyncMock) -> None:
        conn.fetchrow.return_value = _sequence_row(slug="submit")
        result = await SequencesRepo(conn).get("submit")
        assert isinstance(result, ActionSequence)
        assert result.slug == "submit"

    async def test_get_returns_none(self, conn: AsyncMock) -> None:
        conn.fetchrow.return_value = None
        assert await SequencesRepo(conn).get("nope") is None

    async def test_steps_returns_ordered_steps(self, conn: AsyncMock) -> None:
        """``steps(sequence_id)`` parameterises the FK and returns models."""
        seq_id = str(uuid4())
        conn.fetch.return_value = [_step_row(seq_id, position=0), _step_row(seq_id, position=1)]
        result = await SequencesRepo(conn).steps(seq_id)
        assert len(result) == 2
        assert all(isinstance(s, SequenceStep) for s in result)
        sql, *params = conn.fetch.call_args.args
        assert "sequence_id = $1" in sql
        assert params == [seq_id]


# ---------------------------------------------------------------------------
# PrototypesRepo
# ---------------------------------------------------------------------------


class TestPrototypesRepo:
    async def test_list_for_parameterises_target_kind_and_id(self, conn: AsyncMock) -> None:
        """``list_for`` parameterises both ``target_kind`` and ``target_id``."""
        target_id = uuid4()
        conn.fetch.return_value = [_prototype_row(), _prototype_row(is_live_rendition=False)]
        result = await PrototypesRepo(conn).list_for("component", target_id)
        assert len(result) == 2
        assert all(isinstance(p, Prototype) for p in result)
        sql, *params = conn.fetch.call_args.args
        assert "target_kind = $1::block_kind" in sql
        assert "target_id = $2" in sql
        assert params == ["component", target_id]

    async def test_canonical_returns_prototype(self, conn: AsyncMock) -> None:
        """``canonical`` filters by ``is_live_rendition = TRUE``."""
        target_id = uuid4()
        conn.fetchrow.return_value = _prototype_row(is_live_rendition=True)
        result = await PrototypesRepo(conn).canonical("component", target_id)
        assert isinstance(result, Prototype)
        sql, kind, tid = conn.fetchrow.call_args.args
        assert "is_live_rendition = TRUE" in sql
        assert kind == "component"
        assert tid == target_id

    async def test_canonical_returns_none(self, conn: AsyncMock) -> None:
        conn.fetchrow.return_value = None
        assert await PrototypesRepo(conn).canonical("component", uuid4()) is None


# ---------------------------------------------------------------------------
# HealthRepo
# ---------------------------------------------------------------------------


class TestHealthRepo:
    async def test_row_counts_returns_dict_of_table_to_count(self, conn: AsyncMock) -> None:
        """``row_counts`` queries every table in ``_COUNT_TABLES``."""
        from neura.design_system.repositories import _COUNT_TABLES

        # Return a count for every table the repo asks about.
        per_table = {table: i for i, table in enumerate(_COUNT_TABLES)}
        seen: list[str] = []

        async def _fetchrow(sql: str) -> dict[str, int]:
            # Find which table the SQL refers to.
            for table in _COUNT_TABLES:
                if f"FROM {table}" in sql:
                    seen.append(table)
                    return {"c": per_table[table]}
            return {"c": 0}

        conn.fetchrow = AsyncMock(side_effect=_fetchrow)
        result = await HealthRepo(conn).row_counts()
        assert set(seen) == set(_COUNT_TABLES)
        assert result == {table: per_table[table] for table in _COUNT_TABLES}

    async def test_row_counts_treats_missing_row_as_zero(self, conn: AsyncMock) -> None:
        """A ``None`` from fetchrow becomes 0 in the output dict."""
        conn.fetchrow = AsyncMock(return_value=None)
        result = await HealthRepo(conn).row_counts()
        assert all(v == 0 for v in result.values())
