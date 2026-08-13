"""Unit tests for sticky evidence comments and PR-open bind."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from neura.github.client import GitHubAPIError
from neura.workbench import github_evidence_comment as gec


def test_render_comment_includes_player_and_companion() -> None:
    body = gec.render_evidence_comment(
        repo="acme/widgets",
        target_kind="github_pr",
        number=12,
        items=[{"id": "abc", "title": "Auth flow", "filename": "a.webm"}],
    )
    assert "<!-- neura-evidence:acme/widgets:pr:12 -->" in body
    assert "/evidence/abc" in body
    assert "/pr/r/acme/widgets/12#evidence-abc" in body


def test_render_issue_comment_omits_companion() -> None:
    body = gec.render_evidence_comment(
        repo="acme/widgets",
        target_kind="github_issue",
        number=9,
        items=[{"id": "abc", "filename": "a.webm"}],
    )
    assert "neura-evidence:acme/widgets:issue:9" in body
    assert "PR Companion" not in body


@pytest.mark.asyncio
async def test_refresh_updates_existing_comment(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Client:
        def __init__(self) -> None:
            self.patched: list[tuple[int, str]] = []

        async def update_issue_comment(
            self, owner: str, repo: str, comment_id: int, body: str
        ) -> dict[str, object]:
            self.patched.append((comment_id, body))
            return {"id": comment_id, "html_url": "https://github.com/x"}

        async def post_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            raise AssertionError("should update, not create")

    client = _Client()

    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            row = SimpleNamespace(
                model_dump=lambda mode="json": {
                    "id": "e1",
                    "title": "clip",
                    "filename": "c.webm",
                }
            )
            return [row], 1

    async def _pool() -> object:
        return object()

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())

    async def _get_row(*_a: object, **_k: object) -> dict[str, str]:
        return {"github_comment_id": "99"}

    async def _upsert(*_a: object, **_k: object) -> None:
        return None

    monkeypatch.setattr(gec, "_get_comment_row", _get_row)
    monkeypatch.setattr(gec, "_upsert_comment_row", _upsert)

    result = await gec.refresh_sticky_comment(
        repo="acme/widgets",
        target_kind="github_pr",
        number=3,
        client=client,  # type: ignore[arg-type]
    )
    assert result["status"] == "updated"
    assert client.patched[0][0] == 99


@pytest.mark.asyncio
async def test_refresh_recreates_on_404(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Client:
        async def update_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            raise GitHubAPIError(404, "gone")

        async def post_issue_comment(self, *_a: object, **_k: object) -> dict[str, object]:
            return {"id": 7, "html_url": "https://github.com/x"}

    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            return [], 0

    async def _pool() -> object:
        return object()

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())

    async def _get_row(*_a: object, **_k: object) -> dict[str, str]:
        return {"github_comment_id": "1"}

    async def _upsert(*_a: object, **_k: object) -> None:
        return None

    monkeypatch.setattr(gec, "_get_comment_row", _get_row)
    monkeypatch.setattr(gec, "_upsert_comment_row", _upsert)

    result = await gec.refresh_sticky_comment(
        repo="acme/widgets",
        target_kind="github_pr",
        number=3,
        client=_Client(),  # type: ignore[arg-type]
    )
    assert result["status"] == "created"
    assert result["comment_id"] == 7


@pytest.mark.asyncio
async def test_refresh_missing_app_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Repo:
        async def list(self, **_kwargs: object) -> tuple[list[object], int]:
            return [], 0

    async def _pool() -> object:
        return object()

    async def _no_client(_owner: str) -> None:
        return None

    stored: list[str] = []

    async def _err(*_a: object, **kwargs: object) -> None:
        stored.append(str(kwargs.get("error")))

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())
    monkeypatch.setattr(gec, "resolve_github_client_for_repo", _no_client)
    monkeypatch.setattr(gec, "_store_comment_error", _err)

    result = await gec.refresh_sticky_comment(
        repo="acme/widgets", target_kind="github_issue", number=4
    )
    assert result["status"] == "skipped"
    assert stored == ["github_app_not_installed"]


@pytest.mark.asyncio
async def test_bind_branch_attaches_pr(monkeypatch: pytest.MonkeyPatch) -> None:
    attached: list[tuple[str, int]] = []

    class _Repo:
        async def list_ids_for_branch(self, *, repo: str, branch: str) -> list[str]:
            assert repo == "acme/widgets"
            assert branch == "feat/x"
            return ["e1", "e2"]

        async def attach_link(self, evidence_id: str, **kwargs: object) -> None:
            attached.append((evidence_id, int(kwargs["pr_number"])))  # type: ignore[arg-type]

    async def _pool() -> object:
        return object()

    refreshed: list[int] = []

    async def _refresh(**kwargs: object) -> dict[str, object]:
        refreshed.append(int(kwargs["number"]))  # type: ignore[arg-type]
        return {"status": "updated"}

    monkeypatch.setattr(gec, "get_pool", _pool)
    monkeypatch.setattr(gec, "EvidenceRepo", lambda _p: _Repo())
    monkeypatch.setattr(gec, "refresh_sticky_comment", _refresh)

    result = await gec.bind_branch_to_pr(repo="acme/widgets", branch="feat/x", pr_number=88)
    assert result["bound"] == 2
    assert attached == [("e1", 88), ("e2", 88)]
    assert refreshed == [88]
