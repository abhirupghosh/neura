"""Synthetic reference parsing and transport regressions; no native files are read."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import httpx
import pytest

from neura.sessions import client
from neura.sessions.models import GitBinding, SessionRecord, SnapshotMetadata

SID = "11111111-1111-4111-8111-111111111111"
ROLLOUT = f"rollout-2026-10-16T01-02-03-{SID}"


@pytest.mark.parametrize(
    "reference",
    [
        f"{ROLLOUT}.jsonl.zst",
        f"/home/fixture/.codex/sessions/2026/10/16/{ROLLOUT}.jsonl.zst",
        f"{ROLLOUT}.jsonl",
        f"/home/fixture/.codex/sessions/2026/10/16/{ROLLOUT}.jsonl",
        SID,
        f"/home/fixture/.claude/projects/-fixture/{SID}.jsonl",
    ],
)
def test_external_session_reference_supported_suffixes(reference: str) -> None:
    assert client.external_session_reference(reference) == SID


@pytest.mark.parametrize("prefix", ["", "/home/fixture/.codex/sessions/2026/10/16/"])
def test_resolve_compressed_reference_queries_provider_uuid(
    monkeypatch: pytest.MonkeyPatch, prefix: str
) -> None:
    monkeypatch.setenv("NEURA_API_TOKEN", "fixture-personal-token")
    captured_at = datetime(2026, 10, 16, tzinfo=UTC)
    record = SessionRecord(
        id=UUID("22222222-2222-4222-8222-222222222222"),
        owner_user_id="fixture-owner",
        snapshot_id="a" * 64,
        metadata=SnapshotMetadata(
            provider="codex",
            external_session_id=SID,
            provider_version="0.161.0",
            captured_at=captured_at,
            git=GitBinding(
                repo_url="https://github.com/example/fixture.git",
                commit_sha="b" * 40,
                dirty=False,
                source_cwd="/fixture/repo",
            ),
            complete=True,
            source_hostname="fixture-host",
            source_active=False,
        ),
        created_at=captured_at,
    )
    calls: list[httpx.Request] = []

    def serve(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.method == "GET"
        assert request.url.path == client.SESSION_PATH
        assert request.url.params["text"] == SID
        return httpx.Response(
            200,
            json={"sessions": [record.model_dump(mode="json")], "next_cursor": None},
        )

    with client.SessionClient(transport=httpx.MockTransport(serve)) as connection:
        assert connection.resolve_reference(f"{prefix}{ROLLOUT}.jsonl.zst") == [record]
    assert len(calls) == 1
