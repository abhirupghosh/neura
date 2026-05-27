"""Tests for :class:`NotionDailyDigest` (Phase 4c of NEURA-615)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from neura.automations.base import ModelConfig, ToolGrants
from neura.automations.kinds.notion_daily_digest import (
    TOP_N_PAGE_CARDS,
    DigestSummaryBlock,
    NotionDailyDigest,
    NotionDailyDigestInputs,
    PageCardBlock,
    WorkspaceTallyBlock,
    _database_parent_id,
    _normalize_id,
    _parse_dt,
)
from neura.automations.observability import (
    AutomationTraceHandle,
    AutomationTraceTags,
)
from neura.automations.types import RunContext

# Side-effect import: patches ``KVStore`` to be runtime_checkable so
# ``RunContext`` can be instantiated in tests.
from tests._automation_helpers import rebuild_run_context

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _RecordingChatHandle:
    """ChatHandle stub that records every call."""

    def __init__(self) -> None:
        self.tool_uses: list[dict[str, Any]] = []
        self.tool_results: list[dict[str, Any]] = []
        self.assistants: list[dict[str, Any]] = []
        self.briefs: list[Any] = []
        self.systems: list[str] = []

    async def write_tool_use(self, *, call_id: str, tool_name: str, arguments: dict) -> None:
        self.tool_uses.append({"call_id": call_id, "tool_name": tool_name, "arguments": arguments})

    async def write_tool_result(
        self,
        *,
        call_id: str,
        result: Any,
        error: dict[str, Any] | None = None,
    ) -> None:
        self.tool_results.append({"call_id": call_id, "result": result, "error": error})

    async def write_assistant(
        self,
        *,
        content: str,
        model: str | None = None,
        finish_reason: str | None = None,
    ) -> None:
        self.assistants.append({"content": content, "model": model, "finish_reason": finish_reason})

    async def write_structured_brief(self, *, brief: Any, model: str | None = None) -> int:
        self.briefs.append(brief)
        return 1

    async def write_system(self, *, content: str) -> None:
        self.systems.append(content)


class _NullKVStore:
    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, value: str, *, ttl_seconds: int | None = None) -> None:
        return None

    async def delete(self, key: str) -> None:
        return None


def _make_ctx(inputs: NotionDailyDigestInputs) -> RunContext:
    """Build a minimal RunContext usable by the kind."""
    rebuild_run_context()
    tags = AutomationTraceTags(
        automation_id="auto-1",
        automation_kind="notion_daily_digest",
        kind_version=1,
        automation_run_id="run-1",
        scope="org",
        owner_user_id="user-1",
        fan_out_person_id=None,
    )
    trace = AutomationTraceHandle(tags=tags, observation=None)
    return RunContext(
        automation_id="auto-1",
        automation_run_id="run-1",
        inputs=inputs,
        model=ModelConfig(),
        tool_grants=ToolGrants(mcp_servers=["notion"], dollar_cap=0.5),
        chat=_RecordingChatHandle(),
        state=_NullKVStore(),
        trace=trace,
        fan_out_context=None,
    )


def _page_payload(
    *,
    page_id: str,
    title: str,
    last_edited: datetime | None,
    database_id: str | None = None,
) -> dict[str, Any]:
    """Build a trimmed-search-result-shaped page record.

    Mirrors what ``NotionClient._request("POST", "/search")`` returns
    when used by :meth:`NotionDailyDigest._paginate_search` — i.e. the
    *raw* Notion shape, since the kind reaches through the trimming
    layer to drive pagination. ``parent.database_id`` is the raw key.
    """
    parent: dict[str, Any]
    if database_id is None:
        parent = {"type": "workspace", "workspace": True}
    else:
        parent = {"type": "database_id", "database_id": database_id}
    return {
        "object": "page",
        "id": page_id,
        "title": title,
        "last_edited_time": last_edited.isoformat().replace("+00:00", "Z") if last_edited else None,
        "parent": parent,
    }


def _fake_client_with_pages(
    pages: list[dict[str, Any]],
    *,
    raise_exc: Exception | None = None,
) -> Any:
    """Build a NotionClient stub whose ``_request`` returns ``pages`` once."""
    client = AsyncMock()
    if raise_exc is not None:
        client._request = AsyncMock(side_effect=raise_exc)
    else:
        # Single page of results, no cursor — the kind walks at most
        # _NOTION_SEARCH_MAX_PAGES so a one-shot return is enough.
        client._request = AsyncMock(
            return_value={
                "results": pages,
                "has_more": False,
                "next_cursor": None,
            }
        )
    return client


def _patch_resolver(monkeypatch: pytest.MonkeyPatch, client: Any | None) -> None:
    """Stub :meth:`NotionDailyDigest._resolve_client` to return ``client``."""

    async def _resolver(self: NotionDailyDigest) -> Any | None:
        return client

    monkeypatch.setattr(NotionDailyDigest, "_resolve_client", _resolver, raising=True)


# ---------------------------------------------------------------------------
# Inputs validation
# ---------------------------------------------------------------------------


class TestInputs:
    def test_defaults(self) -> None:
        inputs = NotionDailyDigestInputs()
        assert inputs.lookback_hours == 24
        assert inputs.include_databases == []

    def test_lookback_hours_non_positive_rejected(self) -> None:
        with pytest.raises(ValidationError):
            NotionDailyDigestInputs(lookback_hours=0)

    def test_lookback_hours_capped_at_one_week(self) -> None:
        ok = NotionDailyDigestInputs(lookback_hours=24 * 7)
        assert ok.lookback_hours == 24 * 7
        with pytest.raises(ValidationError):
            NotionDailyDigestInputs(lookback_hours=24 * 7 + 1)

    def test_inputs_schema_surfaces_fields(self) -> None:
        schema = NotionDailyDigest.inputs_schema.model_json_schema()
        assert "lookback_hours" in schema["properties"]
        assert "include_databases" in schema["properties"]


# ---------------------------------------------------------------------------
# Run path against a stubbed Notion client
# ---------------------------------------------------------------------------


class TestNotionDailyDigestRun:
    async def test_happy_path_builds_expected_blocks(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime.now(UTC)
        pages = [
            _page_payload(
                page_id="p-1",
                title="Sprint plan",
                last_edited=now - timedelta(hours=1),
                database_id="db-alpha",
            ),
            _page_payload(
                page_id="p-2",
                title="Design notes",
                last_edited=now - timedelta(hours=2),
                database_id="db-alpha",
            ),
            _page_payload(
                page_id="p-3",
                title="One-off doc",
                last_edited=now - timedelta(hours=3),
                database_id="db-beta",
            ),
        ]
        client = _fake_client_with_pages(pages)
        _patch_resolver(monkeypatch, client)

        inputs = NotionDailyDigestInputs(lookback_hours=24)
        ctx = _make_ctx(inputs)
        kind = NotionDailyDigest()

        brief = await kind.run(ctx)

        # 1 summary + 3 page cards + 1 tally.
        block_types = [type(b).__name__ for b in brief.blocks]
        assert block_types == [
            "DigestSummaryBlock",
            "PageCardBlock",
            "PageCardBlock",
            "PageCardBlock",
            "WorkspaceTallyBlock",
        ]

        summary = brief.blocks[0]
        assert isinstance(summary, DigestSummaryBlock)
        assert summary.page_count == 3
        assert summary.database_count == 2
        assert summary.window_hours == 24

        # Cards sorted by last_edited_at DESC.
        cards = [b for b in brief.blocks if isinstance(b, PageCardBlock)]
        assert [c.notion_page_id for c in cards] == ["p-1", "p-2", "p-3"]

        # Tally groups by database, sorted by page_count DESC.
        tally = brief.blocks[-1]
        assert isinstance(tally, WorkspaceTallyBlock)
        rows = {row.database: row.page_count for row in tally.rows}
        assert rows == {"db-alpha": 2, "db-beta": 1}
        # First row is the bigger bucket (sorted DESC).
        assert tally.rows[0].database == "db-alpha"

    async def test_empty_window_yields_empty_digest(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        client = _fake_client_with_pages([])
        _patch_resolver(monkeypatch, client)

        ctx = _make_ctx(NotionDailyDigestInputs(lookback_hours=24))
        brief = await NotionDailyDigest().run(ctx)

        # Summary + (empty) tally, no PageCards.
        block_types = [type(b).__name__ for b in brief.blocks]
        assert block_types == ["DigestSummaryBlock", "WorkspaceTallyBlock"]
        summary = brief.blocks[0]
        assert isinstance(summary, DigestSummaryBlock)
        assert summary.page_count == 0
        assert summary.database_count == 0
        assert summary.headline == "No Notion activity in the window"
        tally = brief.blocks[-1]
        assert isinstance(tally, WorkspaceTallyBlock)
        assert tally.rows == []

    async def test_lookback_excludes_older_pages(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime.now(UTC)
        pages = [
            _page_payload(
                page_id="p-fresh",
                title="recent",
                last_edited=now - timedelta(hours=1),
                database_id="db-alpha",
            ),
            _page_payload(
                page_id="p-stale",
                title="ancient",
                last_edited=now - timedelta(hours=48),
                database_id="db-alpha",
            ),
            _page_payload(
                page_id="p-no-time",
                title="missing edit time",
                last_edited=None,
                database_id="db-alpha",
            ),
        ]
        client = _fake_client_with_pages(pages)
        _patch_resolver(monkeypatch, client)

        ctx = _make_ctx(NotionDailyDigestInputs(lookback_hours=24))
        brief = await NotionDailyDigest().run(ctx)

        cards = [b for b in brief.blocks if isinstance(b, PageCardBlock)]
        assert len(cards) == 1
        assert cards[0].notion_page_id == "p-fresh"

    async def test_include_databases_filter_respected(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime.now(UTC)
        pages = [
            _page_payload(
                page_id="p-keep",
                title="kept",
                last_edited=now - timedelta(hours=1),
                database_id="11111111-1111-1111-1111-111111111111",
            ),
            _page_payload(
                page_id="p-drop",
                title="dropped",
                last_edited=now - timedelta(hours=1),
                database_id="22222222-2222-2222-2222-222222222222",
            ),
            _page_payload(
                page_id="p-orphan",
                title="no database",
                last_edited=now - timedelta(hours=1),
                database_id=None,
            ),
        ]
        client = _fake_client_with_pages(pages)
        _patch_resolver(monkeypatch, client)

        # Filter passed *without* dashes — the kind normalizes both
        # sides so a Notion UI-pasted ID still matches.
        inputs = NotionDailyDigestInputs(
            lookback_hours=24,
            include_databases=["11111111111111111111111111111111"],
        )
        brief = await NotionDailyDigest().run(_make_ctx(inputs))

        cards = [b for b in brief.blocks if isinstance(b, PageCardBlock)]
        assert [c.notion_page_id for c in cards] == ["p-keep"]
        tally = brief.blocks[-1]
        assert isinstance(tally, WorkspaceTallyBlock)
        assert [row.database for row in tally.rows] == ["11111111-1111-1111-1111-111111111111"]

    async def test_top_n_cap_documented_in_headline(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime.now(UTC)
        oversized = [
            _page_payload(
                page_id=f"p-{idx}",
                title=f"page {idx}",
                last_edited=now - timedelta(minutes=idx),
                database_id="db-alpha",
            )
            for idx in range(TOP_N_PAGE_CARDS + 3)
        ]
        client = _fake_client_with_pages(oversized)
        _patch_resolver(monkeypatch, client)

        ctx = _make_ctx(NotionDailyDigestInputs(lookback_hours=24))
        brief = await NotionDailyDigest().run(ctx)

        cards = [b for b in brief.blocks if isinstance(b, PageCardBlock)]
        assert len(cards) == TOP_N_PAGE_CARDS
        summary = brief.blocks[0]
        assert isinstance(summary, DigestSummaryBlock)
        assert summary.page_count == TOP_N_PAGE_CARDS + 3
        assert f"top {TOP_N_PAGE_CARDS} cards shown" in summary.headline

    async def test_no_notion_token_emits_empty_digest(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_resolver(monkeypatch, None)

        ctx = _make_ctx(NotionDailyDigestInputs(lookback_hours=24))
        brief = await NotionDailyDigest().run(ctx)

        block_types = [type(b).__name__ for b in brief.blocks]
        assert block_types == ["DigestSummaryBlock", "WorkspaceTallyBlock"]
        summary = brief.blocks[0]
        assert isinstance(summary, DigestSummaryBlock)
        assert summary.page_count == 0

        chat: _RecordingChatHandle = ctx.chat  # type: ignore[assignment]
        no_tokens = [
            r for r in chat.tool_results if (r["error"] or {}).get("type") == "no_notion_token"
        ]
        assert len(no_tokens) == 1

    async def test_notion_api_error_degrades_gracefully(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        client = _fake_client_with_pages([], raise_exc=RuntimeError("boom"))
        _patch_resolver(monkeypatch, client)

        ctx = _make_ctx(NotionDailyDigestInputs(lookback_hours=24))
        brief = await NotionDailyDigest().run(ctx)

        # Empty digest, error surfaced as tool_result.
        block_types = [type(b).__name__ for b in brief.blocks]
        assert block_types == ["DigestSummaryBlock", "WorkspaceTallyBlock"]
        chat: _RecordingChatHandle = ctx.chat  # type: ignore[assignment]
        api_errors = [
            r for r in chat.tool_results if (r["error"] or {}).get("type") == "notion_api_error"
        ]
        assert len(api_errors) == 1


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class TestParseDt:
    def test_zulu(self) -> None:
        dt = _parse_dt("2026-01-01T00:00:00.000Z")
        assert dt is not None
        assert dt.tzinfo is not None

    def test_offset(self) -> None:
        dt = _parse_dt("2026-01-01T00:00:00+00:00")
        assert dt is not None

    def test_garbage_returns_none(self) -> None:
        assert _parse_dt("not a date") is None
        assert _parse_dt(None) is None
        assert _parse_dt("") is None


class TestDatabaseParentId:
    def test_raw_shape(self) -> None:
        item = {"parent": {"type": "database_id", "database_id": "abc-123"}}
        assert _database_parent_id(item) == "abc-123"

    def test_trimmed_shape(self) -> None:
        item = {"parent": {"type": "database_id", "id": "abc-456"}}
        assert _database_parent_id(item) == "abc-456"

    def test_workspace_parent_returns_none(self) -> None:
        item = {"parent": {"type": "workspace", "workspace": True}}
        assert _database_parent_id(item) is None

    def test_missing_parent_returns_none(self) -> None:
        assert _database_parent_id({}) is None
        assert _database_parent_id({"parent": None}) is None


class TestNormalizeId:
    def test_strips_dashes_and_lowercases(self) -> None:
        assert _normalize_id("AAAA-BBBB-CC") == "aaaabbbbcc"
        assert _normalize_id("11111111-1111-1111-1111-111111111111") == "1" * 32


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


class TestRegistryRegistration:
    def test_kind_is_registered(self) -> None:
        from neura.automations.registry import resolve

        cls = resolve("notion_daily_digest", 1)
        assert cls is NotionDailyDigest
