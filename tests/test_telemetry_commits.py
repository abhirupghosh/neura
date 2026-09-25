"""``git_commit`` ingestion (project 033): normalization, ``/commits`` and ``/events`` paths."""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.db.repositories.telemetry_commit_repo import TelemetryCommitRepository
from neura.db.repositories.telemetry_repo import BatchResult
from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.server.api_telemetry import telemetry_read_router, telemetry_router
from neura.telemetry.commits import CommitRecord, normalize_commit, repo_key

SHA = "a" * 39 + "b"
T0 = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)
REMOTE = "https://x-access-token:secret@github.com/abhirupghosh/neura.git"


def _item(**kw: Any) -> dict[str, Any]:
    base = {
        "sha": SHA,
        "remote_url": REMOTE,
        "branch": "feat/x",
        "cwd": "/home/u/code/neura",
        "committed_at": "2026-09-20T12:00:00Z",
        "tool": "codex",
        "session_id": "019a-codex-session",
    }
    base.update(kw)
    return base


# ---------------------------------------------------------------- normalize


def test_normalize_full_item():
    r = normalize_commit("u1", _item())
    assert r == CommitRecord(
        repo="abhirupghosh/neura",
        sha=SHA,
        user_id="u1",
        tool="codex",
        session_id="019a-codex-session",
        remote_url="https://github.com/abhirupghosh/neura.git",
        branch="feat/x",
        cwd="/home/u/code/neura",
        committed_at=T0,
    )
    assert "secret" not in (r.remote_url or "")


@pytest.mark.parametrize("sha", ["", "abc1234", "z" * 40, None, 12, "a" * 41])
def test_normalize_rejects_bad_sha(sha):
    assert normalize_commit("u1", _item(sha=sha)) is None


def test_normalize_accepts_sha256_and_uppercase():
    assert normalize_commit("u1", _item(sha="AB" * 32)).sha == "ab" * 32
    assert normalize_commit("u1", _item(sha=SHA.upper())).sha == SHA


def test_normalize_requires_remote_and_time():
    assert normalize_commit("u1", _item(remote_url=None)) is None
    assert normalize_commit("u1", _item(committed_at="nope")) is None
    # The event's own timestamp fills a missing committed_at.
    assert normalize_commit("u1", _item(committed_at=None), default_time=T0).committed_at == T0


def test_normalize_tool_and_session_defaults():
    r = normalize_commit("u1", _item(tool="VIM", session_id=""))
    assert r.tool == "other" and r.session_id is None
    r = normalize_commit(
        "u1", _item(tool=None, session_id=None), default_tool="claude", default_session="ext-1"
    )
    assert (r.tool, r.session_id) == ("claude", "ext-1")
    assert normalize_commit("u1", _item(tool="human", session_id=None)).tool == "human"


def test_repo_key_non_github_remote():
    assert repo_key("git@gitlab.com:Team/Proj.git")[0] == "git@gitlab.com:team/proj.git"
    assert repo_key("git@github.com:Org/Repo.git")[0] == "org/repo"
    assert repo_key(None) == (None, None)


def test_naive_timestamp_is_utc():
    r = normalize_commit("u1", _item(committed_at="2026-09-20T12:00:00"))
    assert r.committed_at == T0


# ---------------------------------------------------------------- repository


async def test_repo_upsert_dedupes_and_never_downgrades():
    db = MagicMock()
    db.execute = AsyncMock(return_value=[])
    repo = TelemetryCommitRepository(db)
    rec = normalize_commit("u1", _item())
    n = await repo.upsert_many([rec, rec])
    assert n == 1
    sql, args = db.execute.await_args.args
    assert "ON CONFLICT (repo, sha, user_id)" in sql
    assert "coalesce(telemetry_commits.session_id, EXCLUDED.session_id)" in sql
    assert "least(telemetry_commits.committed_at" in sql
    assert args[:4] == ("abhirupghosh/neura", SHA, "u1", "codex")


# ---------------------------------------------------------------- routes


@dataclass
class _U:
    id: str = "user-1"
    role: str = "viewer"
    is_active: bool = True


class _CommitRepo:
    def __init__(self) -> None:
        self.rows: list[CommitRecord] = []

    async def upsert_many(self, records):
        self.rows.extend(records)
        return len(records)


def _client(commit_repo: Any, *, sessions: Any = None, events: Any = None) -> TestClient:
    app = FastAPI()
    app.include_router(telemetry_router)
    app.include_router(telemetry_read_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.dependency_overrides[read_rate_limit_dependency] = lambda: None

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = _U()
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(
        telemetry_commit_repo=commit_repo,
        telemetry_session_repo=sessions,
        telemetry_event_repo=events,
        telemetry_device_repo=None,
        database_view_repo=None,
    )
    return TestClient(app)


def test_commits_route_stores_valid_and_counts_rejected():
    repo = _CommitRepo()
    r = _client(repo).post(
        "/api/telemetry/commits", json={"commits": [_item(), _item(sha="short")]}
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"accepted": 1, "rejected": 1}
    assert repo.rows[0].user_id == "user-1" and repo.rows[0].tool == "codex"


def test_commits_route_503_without_repo():
    r = _client(None).post("/api/telemetry/commits", json={"commits": [_item()]})
    assert r.status_code == 503


def _commit_event(**kw: Any) -> dict[str, Any]:
    return {
        "external_session_id": None,
        "tool": "human",
        "type": "git_commit",
        "occurred_at": T0.isoformat(),
        "idempotency_key": "c" * 40,
        "payload": _item(tool=None, session_id=None, **kw),
    }


def test_events_route_commit_only_batch_short_circuits():
    repo = _CommitRepo()
    sessions, events = AsyncMock(), AsyncMock()
    r = _client(repo, sessions=sessions, events=events).post(
        "/api/telemetry/events", json={"events": [_commit_event(), _commit_event(sha="bad")]}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["commits"], body["rejected"], body["accepted"]) == (1, 1, 0)
    # tool='human' is not a session tool, but the commit is stored with it.
    assert repo.rows[0].tool == "human"
    sessions.upsert.assert_not_awaited()
    events.insert_batch.assert_not_awaited()


def test_events_route_mixed_batch_ingests_both():
    repo = _CommitRepo()
    sessions, events = AsyncMock(), AsyncMock()
    sessions.upsert.return_value = {"id": "internal-A", "tool": "claude"}
    sessions.existing_edge_keys.return_value = set()
    events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
    session_event = {
        "external_session_id": "sess-A",
        "tool": "claude",
        "type": "user_message",
        "occurred_at": T0.isoformat(),
        "idempotency_key": "k" * 40,
        "payload": {},
    }
    commit = _commit_event()
    commit["tool"] = "claude"
    commit["external_session_id"] = "sess-A"
    r = _client(repo, sessions=sessions, events=events).post(
        "/api/telemetry/events", json={"events": [session_event, commit]}
    )
    assert r.status_code == 200, r.text
    assert r.json()["commits"] == 1 and r.json()["accepted"] == 1
    assert (repo.rows[0].tool, repo.rows[0].session_id) == ("claude", "sess-A")
    # The commit event is not stored as a session event.
    assert len(events.insert_batch.await_args.args[0]) == 1


# ---------------------------------------------------------------- migration


def _migration(monkeypatch):
    path = (
        Path(__file__).resolve().parents[1]
        / "src/neura/db/migrations_telemetry/versions/023_commit_attribution.py"
    )
    spec = importlib.util.spec_from_file_location("telemetry_migration_023", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    op = MagicMock()
    op.get_bind.return_value.dialect.name = "postgresql"
    monkeypatch.setattr(module, "op", op)
    return module, op


def test_migration_chain_and_lock_timeout(monkeypatch):
    module, op = _migration(monkeypatch)
    assert (module.revision, module.down_revision) == ("023_commits", "022_coach")
    module.upgrade()
    calls = [c[0] for c in op.method_calls]
    fk = calls.index("create_foreign_key")
    assert "execute" in calls[:fk]
    tables = [c.args[0] for c in op.method_calls if c[0] == "create_table"]
    assert tables == ["telemetry_commits", "telemetry_session_commits"]


def test_long_remote_is_rejected_not_truncated_with_credentials():
    remote = "https://" + "X" * 3000 + "@github.com/org/repo"
    assert normalize_commit("u1", _item(remote_url=remote)) is None
    remote = "https://" + "X" * 1200 + "@github.com/org/repo"
    r = normalize_commit("u1", _item(remote_url=remote))
    assert r.repo == "org/repo" and "XXXX" not in (r.remote_url or "")


async def test_repo_upsert_only_amends_own_rows():
    db = MagicMock()
    db.execute = AsyncMock(return_value=[])
    await TelemetryCommitRepository(db).upsert_many([normalize_commit("u1", _item())])
    assert "ON CONFLICT (repo, sha, user_id)" in db.execute.await_args.args[0]


def test_nul_bytes_reject_the_item_not_the_batch():
    assert normalize_commit("u1", _item(branch="main\x00bad")) is None
    assert normalize_commit("u1", _item(session_id="s\x00")) is None
