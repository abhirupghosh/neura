"""Tests for :class:`neura.workbench.evidence_repo.EvidenceRepo`.

Model / key / fake-pool cases always run. Live-Postgres cases skip when
no workbench DSN is configured (same gate as the rest of ``tests/workbench``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import asyncpg
import pytest

from neura.agent_workbench.storage import _build_evidence_key
from neura.workbench.evidence_repo import (
    EvidenceRepo,
    _validate_link_shape,
    new_evidence_id,
)
from neura.workbench.models import EvidenceInput

from .conftest import requires_pg


class _FakeConn:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.last_sql = ""
        self.last_args: tuple[Any, ...] = ()

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        self.last_sql = sql
        self.last_args = args
        return self.rows[0] if self.rows else None

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self.last_sql = sql
        self.last_args = args
        return list(self.rows)

    async def __aenter__(self) -> _FakeConn:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakePool:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.conn = _FakeConn(rows)

    def acquire(self) -> _FakeConn:
        return self.conn


def _row(**overrides: Any) -> dict[str, Any]:
    now = datetime(2026, 8, 13, tzinfo=UTC)
    base: dict[str, Any] = {
        "id": "11111111-1111-1111-1111-111111111111",
        "agent_id": "claude-test",
        "kind": "screenshot",
        "status": "ready",
        "title": "Login screen",
        "description": None,
        "filename": "login.png",
        "content_type": "image/png",
        "size_bytes": 128,
        "checksum_sha256": "a" * 64,
        "r2_key": "evidence/11111111-1111-1111-1111-111111111111/login.png",
        "public_url": None,
        "tags": ["login"],
        "metadata": {"viewport": "390x844"},
        "created_by": "agent@abhirupghosh.com",
        "created_at": now,
        "updated_at": now,
        "_total": 1,
    }
    base.update(overrides)
    return base


def _input(**overrides: Any) -> EvidenceInput:
    defaults: dict[str, Any] = {
        "agent_id": "claude-test",
        "kind": "screenshot",
        "title": "Login screen",
        "filename": "login.png",
        "content_type": "image/png",
        "tags": ["login"],
        "metadata": {"viewport": "390x844"},
    }
    defaults.update(overrides)
    return EvidenceInput(**defaults)


async def _insert(
    repo: EvidenceRepo,
    inp: EvidenceInput,
    *,
    r2_key: str | None = None,
    created_by: str = "agent@abhirupghosh.com",
) -> Any:
    row_id = inp.id or new_evidence_id()
    key = r2_key or f"evidence/{row_id}/{inp.filename}"
    return await repo.insert(
        inp.model_copy(update={"id": row_id}),
        r2_key=key,
        public_url=None,
        size_bytes=128,
        checksum_sha256="a" * 64,
        created_by=created_by,
        evidence_id=row_id,
    )


class TestEvidenceHelpers:
    def test_new_evidence_id_is_uuid(self) -> None:
        UUID(new_evidence_id())

    def test_input_does_not_require_github_fields(self) -> None:
        inp = _input()
        assert inp.agent_id == "claude-test"
        assert not hasattr(inp, "repo")
        assert not hasattr(inp, "pr_number")

    def test_build_evidence_key_sanitizes_filename(self) -> None:
        key = _build_evidence_key("abc-id", "../login.png")
        assert key == "evidence/abc-id/login.png"

    def test_link_shape_github_pr_requires_number(self) -> None:
        with pytest.raises(ValueError, match="pr_number"):
            _validate_link_shape(
                "github_pr", repo="owner/repo", pr_number=None, issue_number=None, branch=None
            )


class TestEvidenceRepoFakePool:
    async def test_insert_without_pr(self) -> None:
        allocated = "11111111-1111-1111-1111-111111111111"
        pool = _FakePool([_row(id=allocated)])
        repo = EvidenceRepo(pool)  # type: ignore[arg-type]
        row = await repo.insert(
            _input(id=allocated),
            r2_key=f"evidence/{allocated}/login.png",
            public_url=None,
            size_bytes=128,
            checksum_sha256="a" * 64,
            created_by="agent@abhirupghosh.com",
            evidence_id=allocated,
        )
        assert row.id == allocated
        assert row.agent_id == "claude-test"
        assert row.r2_key == f"evidence/{allocated}/login.png"
        assert "agent_workbench.evidence" in pool.conn.last_sql
        assert "repo" not in pool.conn.last_sql
        assert "pr_number" not in pool.conn.last_sql

    async def test_list_by_agent_id(self) -> None:
        pool = _FakePool([_row(agent_id="claude-test", _total=2)])
        repo = EvidenceRepo(pool)  # type: ignore[arg-type]
        page, total = await repo.list(agent_id="claude-test", limit=50, offset=0)
        assert total == 2
        assert page[0].agent_id == "claude-test"
        assert "e.agent_id" in pool.conn.last_sql
        assert pool.conn.last_args[0] == "claude-test"
        assert "evidence_link" not in pool.conn.last_sql

    async def test_merge_transcode_if_not_status_in_sql(self) -> None:
        allocated = "11111111-1111-1111-1111-111111111111"
        pool = _FakePool([_row(id=allocated)])
        repo = EvidenceRepo(pool)  # type: ignore[arg-type]
        await repo.merge_transcode(
            allocated,
            {"status": "failed", "error": "loser"},
            if_not_status="ready",
        )
        assert "IS DISTINCT FROM $4::text" in pool.conn.last_sql
        assert pool.conn.last_args[0] == allocated
        assert pool.conn.last_args[1] == {"status": "failed", "error": "loser"}
        assert pool.conn.last_args[3] == "ready"


@requires_pg
class TestEvidenceRepo:
    async def test_insert_without_pr(self, pg_pool: asyncpg.Pool) -> None:
        repo = EvidenceRepo(pg_pool)
        allocated = new_evidence_id()
        row = await _insert(
            repo,
            _input(id=allocated),
            r2_key=f"evidence/{allocated}/login.png",
        )
        assert row.id == allocated
        assert row.agent_id == "claude-test"
        assert row.kind == "screenshot"
        assert row.status == "ready"
        assert row.r2_key == f"evidence/{allocated}/login.png"
        assert row.filename == "login.png"
        assert row.metadata == {"viewport": "390x844"}
        assert row.created_by == "agent@abhirupghosh.com"

        fetched = await repo.get(row.id)
        assert fetched is not None
        assert fetched.id == row.id
        assert fetched.r2_key == row.r2_key

        links = await repo.list_links(row.id)
        assert links == []

    async def test_merge_transcode_preserves_mp4_key(self, pg_pool: asyncpg.Pool) -> None:
        repo = EvidenceRepo(pg_pool)
        allocated = new_evidence_id()
        await _insert(
            repo,
            _input(id=allocated, filename="clip.webm"),
            r2_key=f"evidence/{allocated}/committed/clip.webm",
        )
        await repo.merge_transcode(
            allocated,
            {
                "status": "ready",
                "mp4_r2_key": f"evidence/{allocated}/derived.mp4",
            },
        )
        failed = await repo.merge_transcode(
            allocated,
            {"status": "failed", "error": "ffmpeg exploded", "enqueue_error": "x"},
        )
        assert failed is not None
        assert failed.metadata["transcode"]["status"] == "failed"
        assert failed.metadata["transcode"]["mp4_r2_key"] == f"evidence/{allocated}/derived.mp4"
        cleared = await repo.merge_transcode(
            allocated,
            {"status": "pending"},
            drop_keys=("enqueue_error", "error"),
        )
        assert cleared is not None
        assert "enqueue_error" not in cleared.metadata["transcode"]
        assert "error" not in cleared.metadata["transcode"]
        assert cleared.metadata["transcode"]["mp4_r2_key"] == f"evidence/{allocated}/derived.mp4"

    async def test_merge_transcode_failed_does_not_clobber_ready(
        self, pg_pool: asyncpg.Pool
    ) -> None:
        repo = EvidenceRepo(pg_pool)
        allocated = new_evidence_id()
        await _insert(
            repo,
            _input(id=allocated, filename="clip.webm"),
            r2_key=f"evidence/{allocated}/committed/clip.webm",
        )
        await repo.merge_transcode(
            allocated,
            {
                "status": "ready",
                "mp4_r2_key": f"evidence/{allocated}/derived.mp4",
            },
        )
        skipped = await repo.merge_transcode(
            allocated,
            {"status": "failed", "error": "loser retry"},
            if_not_status="ready",
        )
        assert skipped is None
        current = await repo.get(allocated)
        assert current is not None
        assert current.metadata["transcode"]["status"] == "ready"
        assert current.metadata["transcode"]["mp4_r2_key"] == (f"evidence/{allocated}/derived.mp4")
        assert "error" not in current.metadata["transcode"]

    async def test_list_by_agent_id(self, pg_pool: asyncpg.Pool) -> None:
        repo = EvidenceRepo(pg_pool)
        await _insert(repo, _input(agent_id="claude-test", filename="a.png"))
        await _insert(repo, _input(agent_id="claude-test", filename="b.png"))
        await _insert(repo, _input(agent_id="codex-test", filename="c.png"))

        page, total = await repo.list(agent_id="claude-test", limit=50, offset=0)
        assert total == 2
        assert {item.filename for item in page} == {"a.png", "b.png"}
        assert all(item.agent_id == "claude-test" for item in page)

        other, other_total = await repo.list(agent_id="codex-test")
        assert other_total == 1
        assert other[0].filename == "c.png"

    async def test_attach_link_then_list_by_pr(self, pg_pool: asyncpg.Pool) -> None:
        repo = EvidenceRepo(pg_pool)
        row = await _insert(repo, _input(agent_id="claude-test"))
        link = await repo.attach_link(row.id, kind="github_pr", repo="owner/repo", pr_number=42)
        again = await repo.attach_link(row.id, kind="github_pr", repo="owner/repo", pr_number=42)
        assert again.id == link.id
        assert again.kind == "github_pr"
        assert again.pr_number == 42

        page, total = await repo.list(repo="owner/repo", pr_number=42)
        assert total == 1
        assert page[0].id == row.id

        empty, empty_total = await repo.list(repo="owner/repo", pr_number=99)
        assert empty_total == 0
        assert empty == []

    async def test_list_defaults_to_ready(self, pg_pool: asyncpg.Pool) -> None:
        repo = EvidenceRepo(pg_pool)
        ready = await _insert(repo, _input(filename="ready.png"))
        pending = await repo.insert(
            _input(filename="pending.webm", content_type="video/webm", status="pending"),
            r2_key=f"evidence/{new_evidence_id()}/pending.webm",
            public_url=None,
            size_bytes=0,
            checksum_sha256="0" * 64,
            created_by="agent@abhirupghosh.com",
            status="pending",
        )
        page, total = await repo.list(agent_id="claude-test")
        assert total == 1
        assert page[0].id == ready.id
        all_rows, all_total = await repo.list(agent_id="claude-test", status=None)
        assert all_total == 2
        assert {row.id for row in all_rows} == {ready.id, pending.id}

    async def test_mark_ready_only_updates_pending(self, pg_pool: asyncpg.Pool) -> None:
        repo = EvidenceRepo(pg_pool)
        ready = await _insert(repo, _input(filename="already.png"))
        assert await repo.mark_ready(ready.id, size_bytes=1, checksum_sha256="b" * 64) is None
        pending = await repo.insert(
            _input(filename="next.webm", content_type="video/webm", status="pending"),
            r2_key=f"evidence/{new_evidence_id()}/next.webm",
            public_url=None,
            size_bytes=0,
            checksum_sha256="0" * 64,
            created_by="agent@abhirupghosh.com",
            status="pending",
        )
        updated = await repo.mark_ready(
            pending.id,
            size_bytes=9,
            checksum_sha256="c" * 64,
            r2_key=f"evidence/{pending.id}/committed/next.webm",
        )
        assert updated is not None
        assert updated.status == "ready"
        assert updated.size_bytes == 9
        assert updated.r2_key.endswith("/committed/next.webm")
