"""Tests for the Notion identity auto-linker (PR G).

Replaces the manual ``POST /api/identities/notion/begin`` +
``POST /api/identities/notion/verify`` flow. The auto-linker is fired
fire-and-forget from the auth layer the first time we materialise a
Neura ``users`` row for a Better Auth identity.

Key invariants we pin here:

1. **A single match writes a verified row** with the workspace person's
   UUID + the user's email.
2. **No match is a silent no-op** — sign-in is not blocked, no row
   lands.
3. **An ambiguous (>1) match is a silent no-op** — guessing would link
   the wrong person.
4. **Notion API failure (NotionError) is swallowed** — we log a
   warning but never raise into the auth path.
5. **Generic exceptions are swallowed too** — anything from the
   underlying httpx call, asyncio cancellation, etc. must not surface.
6. **Missing inputs no-op cleanly** — empty email, missing repo,
   missing token each return None without raising.
7. **Bots are ignored** even when their entry shape happens to look
   like a person.
8. **Email match is case-insensitive** to match Notion's normalisation.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.notion import NotionError
from neura.notion.identity_auto_linker import auto_link_notion_identity


class _FakeNotionClient:
    """In-memory stand-in for :class:`neura.notion.NotionClient`.

    The auto-linker only calls ``list_users``; we drive it with a list
    of pre-baked pages that mirror the real ``{results, next_cursor,
    has_more}`` shape.
    """

    def __init__(
        self,
        pages: list[dict[str, Any]] | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self._pages = list(pages or [])
        self._error = error
        self.calls = 0

    async def list_users(self, **_: Any) -> dict[str, Any]:
        self.calls += 1
        if self._error is not None:
            raise self._error
        if not self._pages:
            return {"results": [], "next_cursor": None, "has_more": False}
        return self._pages.pop(0)


def _client_factory(client: _FakeNotionClient):
    """Build a factory the auto-linker can call with ``token=...``."""

    def _factory(*, token: str) -> _FakeNotionClient:
        assert token  # auto-linker bails before calling the factory when empty
        return client

    return _factory


def _person(notion_id: str, email: str, name: str = "Test") -> dict[str, Any]:
    return {"id": notion_id, "type": "person", "name": name, "email": email}


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


class TestMatch:
    async def test_single_match_writes_link(self) -> None:
        repo = AsyncMock()
        repo.link = AsyncMock(
            return_value={
                "id": "link-1",
                "user_id": "user-1",
                "provider": "notion",
                "external_id": "notion-uuid-1",
                "external_email": "abhirup@abhirupghosh.com",
            }
        )
        notion = _FakeNotionClient(
            [
                {
                    "results": [_person("notion-uuid-1", "abhirup@abhirupghosh.com", "Abhirup")],
                    "next_cursor": None,
                    "has_more": False,
                }
            ]
        )

        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="notion-secret",
            client_factory=_client_factory(notion),
        )

        assert result is not None
        assert result["external_id"] == "notion-uuid-1"
        repo.link.assert_awaited_once_with(
            user_id="user-1",
            provider="notion",
            external_id="notion-uuid-1",
            external_email="abhirup@abhirupghosh.com",
        )

    async def test_email_match_is_case_insensitive(self) -> None:
        repo = AsyncMock()
        repo.link = AsyncMock(return_value={"id": "link-1"})
        notion = _FakeNotionClient(
            [
                {
                    "results": [_person("nid", "ABHIRUP@ABHIRUPGHOSH.COM")],
                    "next_cursor": None,
                    "has_more": False,
                }
            ]
        )

        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="t",
            client_factory=_client_factory(notion),
        )

        assert result == {"id": "link-1"}
        repo.link.assert_awaited_once()

    async def test_paginates_until_match(self) -> None:
        repo = AsyncMock()
        repo.link = AsyncMock(return_value={"id": "link-1"})
        notion = _FakeNotionClient(
            [
                {
                    "results": [_person("other", "other@example.com")],
                    "next_cursor": "cursor-2",
                    "has_more": True,
                },
                {
                    "results": [_person("target", "abhirup@abhirupghosh.com")],
                    "next_cursor": None,
                    "has_more": False,
                },
            ]
        )

        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="t",
            client_factory=_client_factory(notion),
        )

        assert result is not None
        assert notion.calls == 2
        assert repo.link.await_args.kwargs["external_id"] == "target"

    async def test_ignores_bots(self) -> None:
        repo = AsyncMock()
        repo.link = AsyncMock(return_value={"id": "link-1"})
        notion = _FakeNotionClient(
            [
                {
                    "results": [
                        {"id": "bot-1", "type": "bot", "name": "Some Bot"},
                        _person("person-1", "abhirup@abhirupghosh.com"),
                    ],
                    "next_cursor": None,
                    "has_more": False,
                }
            ]
        )

        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="t",
            client_factory=_client_factory(notion),
        )

        assert result is not None
        assert repo.link.await_args.kwargs["external_id"] == "person-1"


# ---------------------------------------------------------------------------
# Silent no-ops
# ---------------------------------------------------------------------------


class TestNoOp:
    async def test_no_match_returns_none(self) -> None:
        repo = AsyncMock()
        notion = _FakeNotionClient(
            [
                {
                    "results": [_person("other", "other@example.com")],
                    "next_cursor": None,
                    "has_more": False,
                }
            ]
        )

        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="t",
            client_factory=_client_factory(notion),
        )

        assert result is None
        repo.link.assert_not_called()

    async def test_ambiguous_match_returns_none(self) -> None:
        repo = AsyncMock()
        notion = _FakeNotionClient(
            [
                {
                    "results": [
                        _person("a", "abhirup@abhirupghosh.com", "A"),
                        _person("b", "abhirup@abhirupghosh.com", "B"),
                    ],
                    "next_cursor": None,
                    "has_more": False,
                }
            ]
        )

        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="t",
            client_factory=_client_factory(notion),
        )

        assert result is None
        repo.link.assert_not_called()

    async def test_missing_email_returns_none(self) -> None:
        repo = AsyncMock()
        notion = _FakeNotionClient([])
        result = await auto_link_notion_identity(
            user_id="user-1",
            email=None,
            identity_repo=repo,
            notion_token="t",
            client_factory=_client_factory(notion),
        )
        assert result is None
        assert notion.calls == 0
        repo.link.assert_not_called()

    async def test_missing_token_returns_none(self) -> None:
        repo = AsyncMock()
        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token=None,
            client_factory=_client_factory(_FakeNotionClient([])),
        )
        assert result is None
        repo.link.assert_not_called()

    async def test_missing_repo_returns_none(self) -> None:
        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=None,
            notion_token="t",
            client_factory=_client_factory(_FakeNotionClient([])),
        )
        assert result is None

    async def test_missing_user_id_returns_none(self) -> None:
        repo = AsyncMock()
        result = await auto_link_notion_identity(
            user_id="",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="t",
            client_factory=_client_factory(_FakeNotionClient([])),
        )
        assert result is None
        repo.link.assert_not_called()


# ---------------------------------------------------------------------------
# Failure modes — never raise
# ---------------------------------------------------------------------------


class TestFailureSafety:
    async def test_notion_error_is_swallowed(self) -> None:
        repo = AsyncMock()
        notion = _FakeNotionClient(error=NotionError("boom", status_code=500))

        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="t",
            client_factory=_client_factory(notion),
        )

        assert result is None
        repo.link.assert_not_called()

    async def test_generic_exception_is_swallowed(self) -> None:
        repo = AsyncMock()
        notion = _FakeNotionClient(error=RuntimeError("network blip"))

        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="t",
            client_factory=_client_factory(notion),
        )

        assert result is None
        repo.link.assert_not_called()

    async def test_repo_write_failure_is_swallowed(self) -> None:
        """If the link-row insert blows up, the auto-linker still returns None."""
        repo = AsyncMock()
        repo.link = AsyncMock(side_effect=RuntimeError("db gone"))
        notion = _FakeNotionClient(
            [
                {
                    "results": [_person("nid", "abhirup@abhirupghosh.com")],
                    "next_cursor": None,
                    "has_more": False,
                }
            ]
        )

        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="t",
            client_factory=_client_factory(notion),
        )

        assert result is None

    async def test_match_without_id_is_noop(self) -> None:
        repo = AsyncMock()
        notion = _FakeNotionClient(
            [
                {
                    "results": [
                        {
                            "id": "",
                            "type": "person",
                            "name": "Empty",
                            "email": "abhirup@abhirupghosh.com",
                        }
                    ],
                    "next_cursor": None,
                    "has_more": False,
                }
            ]
        )

        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="t",
            client_factory=_client_factory(notion),
        )

        assert result is None
        repo.link.assert_not_called()


# ---------------------------------------------------------------------------
# Page-scan ceiling — defensive bound against a misbehaving Notion
# ---------------------------------------------------------------------------


class TestPaginationCeiling:
    async def test_scan_stops_at_max_pages(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from neura.notion import identity_auto_linker as mod

        monkeypatch.setattr(mod, "_NOTION_USER_SCAN_MAX_PAGES", 3)

        # An endlessly-paginating Notion that never returns the target.
        class _EndlessClient:
            def __init__(self) -> None:
                self.calls = 0

            async def list_users(self, **_: Any) -> dict[str, Any]:
                self.calls += 1
                return {
                    "results": [_person(f"other-{self.calls}", f"other-{self.calls}@example.com")],
                    "next_cursor": f"cursor-{self.calls + 1}",
                    "has_more": True,
                }

        endless = _EndlessClient()
        repo = AsyncMock()

        result = await auto_link_notion_identity(
            user_id="user-1",
            email="abhirup@abhirupghosh.com",
            identity_repo=repo,
            notion_token="t",
            client_factory=lambda *, token: endless,
        )

        assert result is None
        assert endless.calls == 3
        repo.link.assert_not_called()
