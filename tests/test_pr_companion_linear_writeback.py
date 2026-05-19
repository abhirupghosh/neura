"""Tests for PR Companion Linear comment write-back."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.config import get_settings
from neura.ingest.models import IngestEventDraft, IngestEventRecord
from neura.linear.errors import LinearAPIError
from neura.server.adapters.github import build_github_ingest_event
from neura.server.app import _safe_enqueue_ingest_event
from neura.server.pr_companion_linear_writeback import (
    build_linear_comment_body,
    extract_explicit_linear_issue_references,
)


class RecordingWritebackDb:
    dialect = "postgres"

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.entities_by_source: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.entities_by_slug: dict[tuple[str, str, str], dict[str, Any]] = {}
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

        if normalized.startswith("INSERT INTO entities") or normalized.startswith(
            "INSERT IGNORE INTO entities"
        ):
            if len(args) != 13:
                return []
            row = {
                "id": args[0],
                "tenant_id": args[1],
                "entity_type": args[2],
                "slug": args[3],
                "display_name": args[4],
                "properties": _loads(args[6]),
                "metadata": _loads(args[7]),
                "source": args[8],
                "source_id": args[9],
                "source_ref": args[10],
                "visibility_scope": _loads(args[11]),
            }
            self.entities_by_slug[(args[1], args[2], args[3])] = row
            self.entities_by_source[(args[1], args[8], args[9])] = row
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
    def __init__(self, db: RecordingWritebackDb) -> None:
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
    def __init__(self, db: RecordingWritebackDb) -> None:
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


class SuccessfulIngestRepository:
    def __init__(self, db: RecordingWritebackDb) -> None:
        self._db = db

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventRecord:
        return _record(event)


class FakeLinearClient:
    instances: list[FakeLinearClient] = []
    fail_next_comment = False

    def __init__(self, token: str, **kwargs: Any) -> None:
        self.token = token
        self.kwargs = kwargs
        self.get_issue_calls: list[str] = []
        self.create_comment_calls: list[tuple[str, str]] = []
        FakeLinearClient.instances.append(self)

    async def __aenter__(self) -> FakeLinearClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def get_issue(self, issue_id: str) -> dict[str, Any]:
        self.get_issue_calls.append(issue_id)
        return {"id": f"uuid-{issue_id}", "identifier": issue_id}

    async def create_comment(self, issue_id: str, body: str) -> dict[str, Any]:
        self.create_comment_calls.append((issue_id, body))
        if FakeLinearClient.fail_next_comment:
            FakeLinearClient.fail_next_comment = False
            raise LinearAPIError("temporary outage")
        return {"success": True, "comment": {"id": f"comment-{issue_id}", "body": body}}


def test_extract_explicit_linear_refs_from_pr_fields_without_guessing_bare_ticket() -> None:
    refs = extract_explicit_linear_issue_references(
        {
            "pull_request": {
                "title": "NEURA-12 appears here but should not count",
                "body": "Linear: NEURA-42\nAlso https://linear.app/platform/issue/NEURA-43/title",
                "labels": [{"name": "linear:NEURA-44"}, {"name": "NEURA-45"}],
                "metadata": {"linear_issue": "NEURA-46"},
            }
        }
    )

    assert [ref.lookup for ref in refs] == ["NEURA-42", "NEURA-43", "NEURA-44", "NEURA-46"]


def test_comment_body_keeps_scope_narrow_and_adds_available_links() -> None:
    body = build_linear_comment_body(
        42,
        "https://github.com/abhirupghosh/neura/pull/42",
        "https://neura.abhirupghosh.com/pr/42",
    )

    assert body.startswith("PR #42 opens against this ticket.")
    assert "GitHub: https://github.com/abhirupghosh/neura/pull/42" in body
    assert "Companion: https://neura.abhirupghosh.com/pr/42" in body


@pytest.mark.asyncio
async def test_webhook_writeback_posts_once_on_replay(monkeypatch) -> None:
    monkeypatch.setenv("FRONTEND_URL", "https://neura.abhirupghosh.com")
    get_settings.cache_clear()
    db = RecordingWritebackDb()
    config_repo = SimpleNamespace(get_workspace_api_key=AsyncMock(return_value="linear-token"))
    ctx = SimpleNamespace(db_pool=db, linear_oauth_config_repo=config_repo)
    draft = _github_pr_draft()

    FakeLinearClient.instances = []
    monkeypatch.setattr(
        "neura.server.pr_companion_linear_writeback.LinearGraphQLClient",
        FakeLinearClient,
    )

    await _safe_enqueue_ingest_event(SuccessfulIngestRepository(db), draft, ctx)
    await _safe_enqueue_ingest_event(SuccessfulIngestRepository(db), draft, ctx)

    assert len(FakeLinearClient.instances) == 2
    assert FakeLinearClient.instances[0].kwargs == {"authorization_scheme": "raw"}
    create_calls = [
        call for client in FakeLinearClient.instances for call in client.create_comment_calls
    ]
    assert create_calls == [
        (
            "uuid-NEURA-42",
            (
                "PR #42 opens against this ticket.\n\n"
                "GitHub: https://github.com/abhirupghosh/neura/pull/42\n"
                "Companion: https://neura.abhirupghosh.com/pr/r/abhirupghosh/neura/42"
            ),
        )
    ]
    marker = next(iter(db.edges_by_marker.values()))
    assert marker["properties"]["status"] == "posted"
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_failed_writeback_marker_can_be_reclaimed_on_retry(monkeypatch) -> None:
    monkeypatch.setenv("FRONTEND_URL", "https://neura.abhirupghosh.com")
    get_settings.cache_clear()
    db = RecordingWritebackDb()
    config_repo = SimpleNamespace(get_workspace_api_key=AsyncMock(return_value="linear-token"))
    ctx = SimpleNamespace(db_pool=db, linear_oauth_config_repo=config_repo)
    draft = _github_pr_draft()

    FakeLinearClient.instances = []
    FakeLinearClient.fail_next_comment = True
    monkeypatch.setattr(
        "neura.server.pr_companion_linear_writeback.LinearGraphQLClient",
        FakeLinearClient,
    )

    await _safe_enqueue_ingest_event(SuccessfulIngestRepository(db), draft, ctx)
    marker = next(iter(db.edges_by_marker.values()))
    assert marker["properties"]["status"] == "failed"

    await _safe_enqueue_ingest_event(SuccessfulIngestRepository(db), draft, ctx)

    create_calls = [
        call for client in FakeLinearClient.instances for call in client.create_comment_calls
    ]
    assert len(create_calls) == 2
    assert marker["properties"]["status"] == "posted"
    get_settings.cache_clear()


def _github_pr_draft() -> IngestEventDraft:
    return build_github_ingest_event(
        {"x-github-event": "pull_request", "x-github-delivery": "delivery-linear-1"},
        {
            "action": "opened",
            "repository": {
                "full_name": "abhirupghosh/neura",
                "html_url": "https://github.com/abhirupghosh/neura",
            },
            "sender": {"login": "codex"},
            "pull_request": {
                "id": 1001,
                "number": 42,
                "title": "Ship PR Companion",
                "body": "Linear: NEURA-42",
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
