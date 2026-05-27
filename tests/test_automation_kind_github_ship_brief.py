"""Tests for :class:`GitHubShipBrief` (the canary automation kind)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from neura.automations.base import ModelConfig, ToolGrants  # noqa: E402
from neura.automations.kinds.github_ship_brief import (  # noqa: E402
    AuthorTally,
    GitHubShipBrief,
    PRCard,
    ShipBriefInputs,
    ShipSummaryBlock,
    _parse_repo,
)
from neura.automations.observability import (  # noqa: E402
    AutomationTraceHandle,
    AutomationTraceTags,
)
from neura.automations.types import RunContext  # noqa: E402
from neura.github.client import PaginatedResult  # noqa: E402

# Side-effect import: patches ``KVStore`` to be runtime_checkable so
# ``RunContext`` can be instantiated in tests. Must precede any import
# of ``RunContext`` itself.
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


def _make_ctx(inputs: ShipBriefInputs) -> RunContext:
    """Build a minimal RunContext usable by the kind."""
    rebuild_run_context()
    tags = AutomationTraceTags(
        automation_id="auto-1",
        automation_kind="github_ship_brief",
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
        tool_grants=ToolGrants(mcp_servers=["github"], dollar_cap=1.0),
        chat=_RecordingChatHandle(),
        state=_NullKVStore(),
        trace=trace,
        fan_out_context=None,
    )


def _pr_payload(
    *,
    number: int,
    title: str,
    author: str,
    merged_at: datetime | None,
    additions: int = 0,
    deletions: int = 0,
) -> dict[str, Any]:
    return {
        "number": number,
        "title": title,
        "user": {"login": author},
        "merged_at": merged_at.isoformat().replace("+00:00", "Z") if merged_at else None,
        "additions": additions,
        "deletions": deletions,
        "body": "",
    }


# ---------------------------------------------------------------------------
# Inputs validation
# ---------------------------------------------------------------------------


class TestShipBriefInputs:
    def test_empty_repos_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ShipBriefInputs(repos=[])

    def test_lookback_hours_non_positive_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ShipBriefInputs(repos=["a/b"], lookback_hours=0)

    def test_lookback_hours_capped_at_one_week(self) -> None:
        # 168 hours = 7 days allowed.
        inputs = ShipBriefInputs(repos=["a/b"], lookback_hours=24 * 7)
        assert inputs.lookback_hours == 24 * 7
        with pytest.raises(ValidationError):
            ShipBriefInputs(repos=["a/b"], lookback_hours=24 * 7 + 1)

    def test_inputs_schema_json_schema_includes_fields(self) -> None:
        schema = GitHubShipBrief.inputs_schema.model_json_schema()
        # The generator surfaces both user-facing properties.
        assert "repos" in schema["properties"]
        assert "lookback_hours" in schema["properties"]


# ---------------------------------------------------------------------------
# Happy / sad paths against a mocked GitHub client
# ---------------------------------------------------------------------------


class TestGitHubShipBriefRun:
    async def test_happy_path_builds_expected_blocks(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        merged_at = datetime.now(UTC) - timedelta(hours=1)
        prs = [
            _pr_payload(
                number=1,
                title="feat(core): add cool thing",
                author="alice",
                merged_at=merged_at,
                additions=120,
                deletions=10,
            ),
            _pr_payload(
                number=2,
                title="fix(api): tidy up",
                author="bob",
                merged_at=merged_at,
                additions=20,
                deletions=5,
            ),
        ]

        client = AsyncMock()
        client._paginate = AsyncMock(return_value=PaginatedResult(items=prs, has_more=False))

        async def _fake_resolver(owner: str) -> Any:
            return client

        monkeypatch.setattr(
            "neura.github.app_auth.resolve_github_client_for_repo",
            _fake_resolver,
        )

        inputs = ShipBriefInputs(repos=["a/b"], lookback_hours=24)
        ctx = _make_ctx(inputs)
        kind = GitHubShipBrief()

        brief = await kind.run(ctx)

        # 1 ship summary + 2 PR cards + 1 author tally.
        block_types = [type(b).__name__ for b in brief.blocks]
        assert block_types == ["ShipSummaryBlock", "PRCard", "PRCard", "AuthorTally"]

        ship_summary = brief.blocks[0]
        assert isinstance(ship_summary, ShipSummaryBlock)
        assert ship_summary.pr_count == 2
        assert ship_summary.contributor_count == 2

        # PR cards: sorted by additions+deletions DESC → #1 first.
        assert isinstance(brief.blocks[1], PRCard)
        assert brief.blocks[1].pr_number == 1
        assert brief.blocks[2].pr_number == 2

        # Tally collapses by author.
        tally = brief.blocks[-1]
        assert isinstance(tally, AuthorTally)
        authors = {row.author for row in tally.rows}
        assert authors == {"alice", "bob"}

    async def test_no_installation_writes_error_and_skips_repo(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def _missing(owner: str) -> Any:
            return None

        monkeypatch.setattr(
            "neura.github.app_auth.resolve_github_client_for_repo",
            _missing,
        )

        inputs = ShipBriefInputs(repos=["nobody/nada"], lookback_hours=24)
        ctx = _make_ctx(inputs)
        kind = GitHubShipBrief()
        brief = await kind.run(ctx)

        # Even with no installation the brief still emits a ship summary.
        assert isinstance(brief.blocks[0], ShipSummaryBlock)
        assert brief.blocks[0].pr_count == 0

        # The chat handle saw a no_installation tool_result for the repo.
        chat: _RecordingChatHandle = ctx.chat  # type: ignore[assignment]
        no_install = [
            r for r in chat.tool_results if (r["error"] or {}).get("type") == "no_installation"
        ]
        assert len(no_install) == 1

    async def test_lookback_excludes_older_prs(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime.now(UTC)
        prs = [
            # In-window:
            _pr_payload(
                number=10,
                title="recent",
                author="alice",
                merged_at=now - timedelta(hours=1),
                additions=5,
                deletions=2,
            ),
            # Out-of-window (older than 24h):
            _pr_payload(
                number=11,
                title="ancient",
                author="bob",
                merged_at=now - timedelta(hours=48),
                additions=50,
                deletions=20,
            ),
            # Never-merged PR (closed-not-merged):
            _pr_payload(
                number=12,
                title="abandoned",
                author="carol",
                merged_at=None,
            ),
        ]

        client = AsyncMock()
        client._paginate = AsyncMock(return_value=PaginatedResult(items=prs, has_more=False))

        async def _fake_resolver(owner: str) -> Any:
            return client

        monkeypatch.setattr(
            "neura.github.app_auth.resolve_github_client_for_repo",
            _fake_resolver,
        )

        inputs = ShipBriefInputs(repos=["a/b"], lookback_hours=24)
        ctx = _make_ctx(inputs)
        kind = GitHubShipBrief()
        brief = await kind.run(ctx)

        # Only PR #10 should appear as a card.
        pr_cards = [b for b in brief.blocks if isinstance(b, PRCard)]
        assert len(pr_cards) == 1
        assert pr_cards[0].pr_number == 10

    async def test_bad_repo_string_skipped(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Even though the kind's first arg never reaches the resolver,
        # we stub it so a stray call would surface in the log/results.
        async def _fake_resolver(owner: str) -> Any:
            return None

        monkeypatch.setattr(
            "neura.github.app_auth.resolve_github_client_for_repo",
            _fake_resolver,
        )

        # ShipBriefInputs only requires non-empty; "no-slash" passes
        # Pydantic validation but should be reported as bad_repo at
        # parse time inside run().
        inputs = ShipBriefInputs(repos=["no-slash"], lookback_hours=24)
        ctx = _make_ctx(inputs)
        kind = GitHubShipBrief()
        brief = await kind.run(ctx)

        chat: _RecordingChatHandle = ctx.chat  # type: ignore[assignment]
        bad_results = [r for r in chat.tool_results if (r["error"] or {}).get("type") == "bad_repo"]
        assert len(bad_results) == 1
        # Brief still synthesises an (empty) ship summary.
        assert isinstance(brief.blocks[0], ShipSummaryBlock)
        assert brief.blocks[0].pr_count == 0


class TestParseRepo:
    def test_valid_split(self) -> None:
        assert _parse_repo("owner/repo") == ("owner", "repo")

    def test_missing_slash_raises(self) -> None:
        with pytest.raises(ValueError):
            _parse_repo("noslash")

    def test_empty_side_raises(self) -> None:
        with pytest.raises(ValueError):
            _parse_repo("/repo")
        with pytest.raises(ValueError):
            _parse_repo("owner/")


class TestRegistryRegistration:
    def test_canary_kind_is_registered(self) -> None:
        from neura.automations.registry import resolve

        cls = resolve("github_ship_brief", 1)
        assert cls is GitHubShipBrief
