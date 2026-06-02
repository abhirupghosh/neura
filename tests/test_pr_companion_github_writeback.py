"""Tests for PR Companion GitHub comment write-back."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from neura.config import get_settings
from neura.ingest.models import IngestEventDraft, IngestEventRecord
from neura.server.adapters.github import build_github_ingest_event
from neura.server.pr_companion_github_writeback import (
    build_github_companion_comment_body,
    companion_link,
    process_pr_companion_github_writeback,
)


class RecordingGithubWritebackDb:
    dialect = "postgres"

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.entities_by_source: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.edges_by_marker: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        self.edges_by_id: dict[str, dict[str, Any]] = {}
        self.pool = _RecordingPool(self)

    async def execute(self, query: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        normalized = " ".join(query.split())
        if normalized.startswith("SELECT id, source_id, source_ref FROM entities"):
            if len(args) != 4:
                return []
            tenant_id, entity_type, source, source_id = args
            row = self.entities_by_source.get((tenant_id, source, source_id))
            if row and row.get("entity_type") == entity_type:
                return [row]
            return []

        if normalized.startswith("INSERT IGNORE INTO edges") or normalized.startswith(
            "INSERT INTO edges"
        ):
            if len(args) != 11:
                return []
            row = {
                "id": args[0],
                "tenant_id": args[1],
                "from_entity_id": args[2],
                "to_entity_id": args[3],
                "edge_type": args[4],
                "source": args[6],
                "source_id": args[7],
                "source_ref": args[8],
                "properties": _loads(args[9]),
                "metadata": _loads(args[10]),
            }
            marker_key = (args[1], args[6], args[7], args[4])
            if marker_key not in self.edges_by_marker:
                self.edges_by_marker[marker_key] = row
                self.edges_by_id[args[0]] = row
            return []

        if normalized.startswith("SELECT id, properties FROM edges"):
            if len(args) != 4:
                return []
            tenant_id, source, source_id, edge_type = args
            row = self.edges_by_marker.get((tenant_id, source, source_id, edge_type))
            if row:
                return [{"id": row["id"], "properties": row["properties"]}]
            return []

        if normalized.startswith("UPDATE edges SET properties"):
            if len(args) != 2:
                return []
            properties, edge_id = args
            self.edges_by_id[edge_id]["properties"] = _loads(properties)
            return []

        return []


class _RecordingPool:
    def __init__(self, db: RecordingGithubWritebackDb) -> None:
        self._db = db

    def acquire(self) -> _RecordingAcquire:
        return _RecordingAcquire(_RecordingConn(self._db))


class _RecordingAcquire:
    def __init__(self, conn: _RecordingConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _RecordingConn:
        return self._conn

    async def __aexit__(self, *args: Any) -> None:
        return None


class _RecordingTransaction:
    def __init__(self, conn: _RecordingConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _RecordingTransaction:
        self._conn.in_transaction = True
        return self

    async def __aexit__(self, *args: Any) -> None:
        self._conn.in_transaction = False


class _RecordingConn:
    def __init__(self, db: RecordingGithubWritebackDb) -> None:
        self._db = db
        self.in_transaction = False

    def transaction(self) -> _RecordingTransaction:
        return _RecordingTransaction(self)

    def is_in_transaction(self) -> bool:
        return self.in_transaction

    async def fetchval(self, _query: str, *_args: Any) -> None:
        return None

    async def execute(self, query: str, *args: Any) -> None:
        await self._db.execute(query, args)


class FakeGitHubClient:
    instances: list[FakeGitHubClient] = []

    def __init__(self) -> None:
        self.post_issue_comment_calls: list[tuple[str, str, int, str]] = []
        self.closed = False
        FakeGitHubClient.instances.append(self)

    async def post_issue_comment(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        body: str,
    ) -> dict[str, Any]:
        self.post_issue_comment_calls.append((owner, repo, issue_number, body))
        return {
            "id": 99,
            "body": body,
            "html_url": "https://github.com/o/r/pull/42#issuecomment-99",
        }

    async def close(self) -> None:
        self.closed = True


def test_github_comment_body_keeps_scope_narrow() -> None:
    body = build_github_companion_comment_body(
        "https://neura.abhirupghosh.com/pr/r/abhirupghosh/neura/42"
    )

    assert (
        body == "Neura PR Companion: https://neura.abhirupghosh.com/pr/r/abhirupghosh/neura/42"
    )


def test_companion_link_uses_repo_aware_frontend_pr_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("FRONTEND_URL", "https://neura.abhirupghosh.com/")
    raw_event = {
        "pull_request": {
            "base": {
                "repo": {
                    "owner": {"login": "abhirupghosh"},
                    "name": "neura",
                    "full_name": "abhirupghosh/neura",
                }
            }
        }
    }
    try:
        assert (
            companion_link(raw_event, number=42)
            == "https://neura.abhirupghosh.com/pr/r/abhirupghosh/neura/42"
        )
    finally:
        get_settings.cache_clear()


def test_companion_link_falls_back_to_repository_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Generic PR webhooks may put owner/repo at the top-level repository field."""
    get_settings.cache_clear()
    monkeypatch.setenv("FRONTEND_URL", "https://neura.abhirupghosh.com")
    raw_event = {
        "repository": {
            "owner": {"login": "abhirupghosh"},
            "name": "design-system-schema",
        }
    }
    try:
        assert (
            companion_link(raw_event, number=97)
            == "https://neura.abhirupghosh.com/pr/r/abhirupghosh/design-system-schema/97"
        )
    finally:
        get_settings.cache_clear()


def test_companion_link_falls_back_to_legacy_when_repo_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If owner or repo cannot be derived, keep emitting the legacy URL shape."""
    get_settings.cache_clear()
    monkeypatch.setenv("FRONTEND_URL", "https://neura.abhirupghosh.com")
    try:
        assert companion_link({}, number=42) == "https://neura.abhirupghosh.com/pr/42"
    finally:
        get_settings.cache_clear()


def test_companion_link_explicit_override_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pre-baked companion_url overrides MUST still take precedence over derivation."""
    get_settings.cache_clear()
    monkeypatch.setenv("FRONTEND_URL", "https://neura.abhirupghosh.com")
    raw_event = {
        "companion_url": "https://override.example/pr/1",
        "pull_request": {
            "base": {
                "repo": {
                    "owner": {"login": "abhirupghosh"},
                    "name": "neura",
                }
            }
        },
    }
    try:
        assert companion_link(raw_event, number=42) == "https://override.example/pr/1"
    finally:
        get_settings.cache_clear()


def test_companion_link_uses_public_url_not_localhost_frontend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: in prod FRONTEND_URL is a localhost origin (committed .env is
    shared with local-dev OAuth callbacks). The public companion link posted to
    GitHub must use FRONTEND_PUBLIC_URL and never leak a localhost link."""
    get_settings.cache_clear()
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:7891")
    monkeypatch.delenv("FRONTEND_PUBLIC_URL", raising=False)
    raw_event = {
        "repository": {
            "owner": {"login": "abhirupghosh"},
            "name": "document-intelligence",
        }
    }
    try:
        url = companion_link(raw_event, number=114)
        assert (
            url == "https://neura.abhirupghosh.com/pr/r/abhirupghosh/document-intelligence/114"
        )
        assert "localhost" not in url
    finally:
        get_settings.cache_clear()


def test_companion_link_public_url_falls_back_to_frontend_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When FRONTEND_PUBLIC_URL is explicitly blank, fall back to FRONTEND_URL."""
    get_settings.cache_clear()
    monkeypatch.setenv("FRONTEND_PUBLIC_URL", "")
    monkeypatch.setenv("FRONTEND_URL", "https://staging.neura.abhirupghosh.com")
    raw_event = {
        "repository": {
            "owner": {"login": "abhirupghosh"},
            "name": "document-intelligence",
        }
    }
    try:
        assert (
            companion_link(raw_event, number=114)
            == "https://staging.neura.abhirupghosh.com/pr/r/abhirupghosh/document-intelligence/114"
        )
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_writeback_posts_top_level_pr_comment_once_on_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = RecordingGithubWritebackDb()
    db.entities_by_source[("tenant-e2e", "github", "github-pr:abhirupghosh/neura#42")] = {
        "id": "pr-entity-42",
        "entity_type": "artifact",
        "source_id": "github-pr:abhirupghosh/neura#42",
        "source_ref": "https://github.com/abhirupghosh/neura/pull/42",
    }
    ctx = SimpleNamespace(db_pool=db)
    draft = _github_pr_draft()

    FakeGitHubClient.instances = []

    async def fake_resolve(owner: str) -> FakeGitHubClient:
        assert owner == "abhirupghosh"
        return FakeGitHubClient()

    monkeypatch.setattr(
        "neura.server.pr_companion_github_writeback._github_client_for_owner",
        fake_resolve,
    )

    first = await process_pr_companion_github_writeback(ctx, _record(draft))
    second = await process_pr_companion_github_writeback(ctx, _record(draft))

    assert first.posted == 1
    assert second.skipped == 1
    create_calls = [
        call for client in FakeGitHubClient.instances for call in client.post_issue_comment_calls
    ]
    assert create_calls == [
        (
            "abhirupghosh",
            "neura",
            42,
            "Neura PR Companion: https://neura.abhirupghosh.com/pr/42",
        )
    ]
    # The fixture supplies an explicit ``companion_url`` so the override
    # is honored verbatim; a separate test exercises the repo-aware
    # derivation path with no override.
    assert all(client.closed for client in FakeGitHubClient.instances)
    marker = next(iter(db.edges_by_marker.values()))
    assert marker["from_entity_id"] == "pr-entity-42"
    assert marker["to_entity_id"] != "pr-entity-42"
    assert marker["properties"]["status"] == "posted"
    assert marker["metadata"]["writeback"] == "github_pr_comment"


@pytest.mark.asyncio
async def test_writeback_emits_repo_aware_companion_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the payload omits an explicit companion_url, the bot must derive a
    repo-prefixed URL (``/pr/r/{owner}/{repo}/{number}``) so PR numbers stay
    unambiguous across repos."""
    get_settings.cache_clear()
    monkeypatch.setenv("FRONTEND_URL", "https://neura.abhirupghosh.com")
    db = RecordingGithubWritebackDb()
    db.entities_by_source[
        ("tenant-e2e", "github", "github-pr:abhirupghosh/design-system-schema#97")
    ] = {
        "id": "pr-entity-97",
        "entity_type": "artifact",
        "source_id": "github-pr:abhirupghosh/design-system-schema#97",
        "source_ref": "https://github.com/abhirupghosh/design-system-schema/pull/97",
    }
    ctx = SimpleNamespace(db_pool=db)
    draft = build_github_ingest_event(
        {"x-github-event": "pull_request", "x-github-delivery": "delivery-github-2"},
        {
            "action": "opened",
            "repository": {
                "owner": {"login": "abhirupghosh"},
                "name": "design-system-schema",
                "full_name": "abhirupghosh/design-system-schema",
            },
            "sender": {"login": "codex"},
            "pull_request": {
                "id": 2002,
                "number": 97,
                "title": "Schema v2.4",
                "body": "",
                "state": "open",
                "html_url": "https://github.com/abhirupghosh/design-system-schema/pull/97",
                "base": {
                    "repo": {
                        "owner": {"login": "abhirupghosh"},
                        "name": "design-system-schema",
                        "full_name": "abhirupghosh/design-system-schema",
                    }
                },
            },
        },
        tenant_id="tenant-e2e",
    )

    FakeGitHubClient.instances = []

    async def fake_resolve(owner: str) -> FakeGitHubClient:
        return FakeGitHubClient()

    monkeypatch.setattr(
        "neura.server.pr_companion_github_writeback._github_client_for_owner",
        fake_resolve,
    )

    try:
        result = await process_pr_companion_github_writeback(ctx, _record(draft))
    finally:
        get_settings.cache_clear()

    assert result.posted == 1
    posted_bodies = [
        call[3] for client in FakeGitHubClient.instances for call in client.post_issue_comment_calls
    ]
    assert posted_bodies == [
        "Neura PR Companion: https://neura.abhirupghosh.com/pr/r/abhirupghosh/design-system-schema/97"
    ]


@pytest.mark.asyncio
async def test_writeback_skips_without_github_installation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = RecordingGithubWritebackDb()
    db.entities_by_source[("tenant-e2e", "github", "github-pr:abhirupghosh/neura#42")] = {
        "id": "pr-entity-42",
        "entity_type": "artifact",
        "source_id": "github-pr:abhirupghosh/neura#42",
        "source_ref": "https://github.com/abhirupghosh/neura/pull/42",
    }
    ctx = SimpleNamespace(db_pool=db)

    async def fake_resolve(owner: str) -> None:
        assert owner == "abhirupghosh"
        return None

    monkeypatch.setattr(
        "neura.server.pr_companion_github_writeback._github_client_for_owner",
        fake_resolve,
    )

    result = await process_pr_companion_github_writeback(ctx, _record(_github_pr_draft()))

    assert result.skipped == 1
    assert db.edges_by_marker == {}


def _github_pr_draft() -> IngestEventDraft:
    return build_github_ingest_event(
        {"x-github-event": "pull_request", "x-github-delivery": "delivery-github-1"},
        {
            "action": "opened",
            "companion_url": "https://neura.abhirupghosh.com/pr/42",
            "repository": {
                "full_name": "abhirupghosh/neura",
                "html_url": "https://github.com/abhirupghosh/neura",
            },
            "sender": {"login": "codex"},
            "pull_request": {
                "id": 1001,
                "number": 42,
                "title": "Ship PR Companion",
                "body": "",
                "state": "open",
                "html_url": "https://github.com/abhirupghosh/neura/pull/42",
                "base": {"repo": {"full_name": "abhirupghosh/neura"}},
            },
        },
        tenant_id="tenant-e2e",
    )


def _record(draft: IngestEventDraft) -> IngestEventRecord:
    return IngestEventRecord(
        id=1,
        tenant_id=draft.tenant_id,
        source=draft.source,
        source_event_id=draft.source_event_id,
        source_ref=draft.source_ref,
        event_type=draft.event_type,
        idempotency_key=draft.idempotency_key,
        payload=draft.payload,
        provenance=draft.provenance,
        status=draft.status,
    )


def _loads(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value
