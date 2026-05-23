"""Tests for the shotgun prompt builder.

Two pure-function entry points get exercised here:

- :func:`build_prompt_context` against a mocked asyncpg pool so we can
  assert the snapshot shape without spinning up Postgres.
- :func:`render_prompt` for variant-distinctness and bounded length.

Database parity for the SQL inside ``build_prompt_context`` is covered
by integration tests elsewhere; this file focuses on the contract.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from neura.design_system.shotgun.prompt import (
    build_prompt_context,
    render_prompt,
    variant_directive_for,
)


class _FakeConn:
    def __init__(
        self,
        *,
        block_row: Any,
        sub_rows: list[Any],
        parent_row: Any,
        token_rows: list[Any],
        page_id: Any = None,
    ) -> None:
        self._block_row = block_row
        self._sub_rows = sub_rows
        self._parent_row = parent_row
        self._token_rows = token_rows
        self._page_id = page_id

    async def fetchrow(self, sql: str, *args: Any) -> Any:
        if (
            "FROM components" in sql
            or "FROM sections" in sql
            or "FROM screens" in sql
            or "FROM pages" in sql
            or "FROM flows" in sql
        ):
            if "WHERE slug" in sql:
                # Parent lookup
                return self._parent_row
            return self._block_row
        return None

    async def fetch(self, sql: str, *args: Any) -> list[Any]:
        if "FROM design_tokens" in sql:
            return self._token_rows
        if "section_components" in sql or "screen_sections" in sql:
            return self._sub_rows
        return []

    async def fetchval(self, sql: str, *args: Any) -> Any:
        if "page_id FROM screens" in sql:
            return self._page_id
        return None


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    def acquire(self) -> Any:
        outer = self

        class _Ctx:
            async def __aenter__(self) -> _FakeConn:
                return outer._conn

            async def __aexit__(self, *_a: Any) -> None:
                return None

        return _Ctx()


def _row(**fields: Any) -> dict[str, Any]:
    """asyncpg.Record stand-in — dict access mirrors the fetchrow result."""
    return fields


async def test_build_prompt_context_component_minimal() -> None:
    """A component lookup snapshots block + tokens with empty sub-blocks."""
    block = _row(
        slug="button",
        name="Button",
        kind="component",
        status="approved",
        when_used="primary user actions",
        how_behaves="hover lifts, focus ring",
        interactions="enter and space activate",
        information="label + optional icon",
    )
    tokens = [
        _row(family="color", name="brand-500", value={"hex": "#5B21B6"}),
        _row(family="typography", name="display-1", value={"font": "Inter"}),
    ]
    pool = _FakePool(_FakeConn(block_row=block, sub_rows=[], parent_row=None, token_rows=tokens))
    ctx = await build_prompt_context(target_kind="component", target_id=uuid4(), pool=pool)
    assert ctx["block"]["slug"] == "button"
    assert ctx["sub_components"] == []
    assert ctx["parent_block"] is None
    assert "color" in ctx["tokens"]
    assert ctx["tokens"]["color"][0]["name"] == "brand-500"


async def test_build_prompt_context_section_lists_subcomponents() -> None:
    block = _row(
        slug="card",
        name="Card",
        kind="section",
        status="approved",
        when_used="container",
        how_behaves="static",
        interactions="none",
        information="children",
    )
    sub_rows = [
        _row(slug="button", name="Button", when_used="primary user actions"),
        _row(slug="icon", name="Icon", when_used="visual accent"),
    ]
    pool = _FakePool(_FakeConn(block_row=block, sub_rows=sub_rows, parent_row=None, token_rows=[]))
    ctx = await build_prompt_context(target_kind="section", target_id=uuid4(), pool=pool)
    assert [s["slug"] for s in ctx["sub_components"]] == ["button", "icon"]


async def test_build_prompt_context_unknown_block_returns_empty_shape() -> None:
    pool = _FakePool(_FakeConn(block_row=None, sub_rows=[], parent_row=None, token_rows=[]))
    ctx = await build_prompt_context(target_kind="component", target_id=uuid4(), pool=pool)
    assert ctx["block"] is None
    assert ctx["sub_components"] == []
    assert ctx["tokens"] == {}


def test_render_prompt_includes_block_prose() -> None:
    context = {
        "block": {
            "slug": "button",
            "name": "Button",
            "kind": "component",
            "when_used": "primary actions across the product",
            "how_behaves": "hover lifts, focus ring lands",
            "interactions": "enter / space trigger",
            "information": "label, optional leading icon",
        },
        "sub_components": [],
        "parent_block": None,
        "tokens": {},
    }
    prompt = render_prompt(context=context, focus_prompt=None, variant_seed=0)
    assert "Button" in prompt
    assert "primary actions" in prompt
    assert "no annotations" in prompt  # the canonical tail
    assert len(prompt) < 3000


def test_render_prompt_varies_per_seed() -> None:
    """Five different seeds produce five different variant directives."""
    context = {
        "block": {
            "slug": "x",
            "name": "X",
            "kind": "component",
            "when_used": "use case",
            "how_behaves": "behavior",
            "interactions": "interact",
            "information": "info",
        },
        "sub_components": [],
        "parent_block": None,
        "tokens": {},
    }
    prompts = [render_prompt(context=context, focus_prompt=None, variant_seed=s) for s in range(5)]
    # All five render distinct prompts because the variant directive cycles.
    assert len(set(prompts)) == 5


def test_render_prompt_threads_focus_prompt() -> None:
    context = {
        "block": {
            "slug": "x",
            "name": "X",
            "kind": "component",
            "when_used": "use case",
            "how_behaves": "behavior",
            "interactions": "interact",
            "information": "info",
        },
        "sub_components": [],
        "parent_block": None,
        "tokens": {},
    }
    prompt = render_prompt(
        context=context,
        focus_prompt="make it feel premium",
        variant_seed=0,
    )
    assert "premium" in prompt


def test_variant_directive_cycle() -> None:
    """The directive index wraps modulo the directive list length."""
    a = variant_directive_for(0)
    b = variant_directive_for(5)
    c = variant_directive_for(10)
    assert a == b == c


def test_render_prompt_clips_long_prose() -> None:
    """A 10kB prose field gets capped well below the 3k char budget."""
    long_text = "x" * 10_000
    context = {
        "block": {
            "slug": "x",
            "name": "X",
            "kind": "component",
            "when_used": long_text,
            "how_behaves": long_text,
            "interactions": long_text,
            "information": long_text,
        },
        "sub_components": [],
        "parent_block": None,
        "tokens": {},
    }
    prompt = render_prompt(context=context, focus_prompt=None, variant_seed=0)
    assert len(prompt) < 3000


# Silence unused-import warning when the AsyncMock / MagicMock helpers
# aren't called above; they're imported for future test extensions.
_ = (AsyncMock, MagicMock)
