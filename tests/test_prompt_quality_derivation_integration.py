"""Integration tests for the prompt-quality derivation (project 033 §2-3).

Opt in with ``TELEMETRY_TEST_DATABASE_URL`` pointing at a TimescaleDB with the
telemetry Alembic tree at head (migration 020). Seeds raw sessions / events and
the fact rows the rules read (file access, agent questions, session shape),
runs :func:`run_backfill` / :func:`run_incremental`, and checks the rows,
idempotency, resume and the retry queue.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio

import neura.telemetry.prompt_quality_derivation as pqd
from neura.telemetry.prompt_quality_derivation import (
    STATE_BACKFILL_CURSOR,
    run_backfill,
    run_incremental,
)
from neura.telemetry.session_failure_modes import RULE_VERSIONS

_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)

T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
USER = "user-pq-1"


def m(n: float) -> datetime:
    return T0 + timedelta(minutes=n)


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    assert _DSN is not None
    c = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        await c.execute(
            "TRUNCATE telemetry_sessions, telemetry_devices, telemetry_productivity_state CASCADE"
        )
        yield c
    finally:
        await c.close()


class _Seeder:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self.conn = conn
        self.seq: dict[str, int] = {}

    async def session(self, *, tool: str = "claude", originator: str | None = None) -> str:
        sid = await self.conn.fetchval(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at, "
            "last_event_at, originator, repo_name, cwd) "
            "VALUES ($1, $2, $3, $4, $5, $6, 'neura', '/code/neura') RETURNING id::text",
            USER,
            tool,
            f"ext-{uuid.uuid4()}",
            T0,
            T0 + timedelta(hours=1),
            originator,
        )
        self.seq[sid] = 0
        return sid

    async def event(self, sid: str, typ: str, at: datetime, payload: dict) -> str:
        self.seq[sid] += 1
        return await self.conn.fetchval(
            "INSERT INTO telemetry_events (session_id, seq, idempotency_key, type, payload, "
            "occurred_at) VALUES ($1::uuid, $2, $3, $4, $5::jsonb, $6) RETURNING id::text",
            sid,
            self.seq[sid],
            str(uuid.uuid4()),
            typ,
            json.dumps(payload),
            at,
        )


def _human(text: str) -> dict:
    return {"type": "user", "userType": "external", "message": {"role": "user", "content": text}}


def _bash(cid: str, command: str) -> dict:
    return {
        "type": "assistant",
        "message": {
            "content": [
                {"type": "tool_use", "id": cid, "name": "Bash", "input": {"command": command}}
            ]
        },
    }


def _result(cid: str, text: str, is_error: bool) -> dict:
    return {
        "type": "user",
        "userType": "external",
        "message": {
            "content": [
                {"type": "tool_result", "tool_use_id": cid, "content": text, "is_error": is_error}
            ]
        },
    }


def _text(text: str) -> dict:
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


async def _seed_claude(seed: _Seeder) -> tuple[str, dict[str, str]]:
    sid = await seed.session()
    ids: dict[str, str] = {}
    await seed.event(
        sid,
        "user_message",
        m(0),
        _human(
            "Fix the retry in src/neura/queue/worker.py. It should back off. "
            "Run `uv run pytest tests/test_queue_worker.py` to verify."
        ),
    )
    for i in range(3):
        await seed.event(sid, "assistant_message", m(1 + i), _bash(f"toolu_{i:04d}", "pytest -x"))
        await seed.event(
            sid, "user_message", m(1.5 + i), _result(f"toolu_{i:04d}", "FAILED x", True)
        )
    ids["claim"] = await seed.event(sid, "assistant_message", m(5), _text("All tests pass now."))
    await seed.event(sid, "user_message", m(6), _human("no, they are still failing"))
    edit = await seed.event(
        sid,
        "assistant_message",
        m(7),
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_edit",
                        "name": "Edit",
                        "input": {
                            "file_path": "/code/neura/src/neura/server/api.py",
                            "old_string": "a = 1",
                            "new_string": "a = 2",
                        },
                    }
                ]
            },
        },
    )
    ids["edit"] = edit
    for path in ("src/neura/server/api.py", "frontend/app/page.tsx", "src/neura/queue/worker.py"):
        await seed.conn.execute(
            "INSERT INTO telemetry_fact_file_access (source_event_id, session_id, user_id, "
            "provider, occurred_at, path_rel, access, via) "
            "VALUES ($1::uuid, $2::uuid, $3, 'claude', $4, $5, 'edit', 'claude.Edit')",
            edit,
            sid,
            USER,
            m(7),
            path,
        )
    await seed.conn.execute(
        "INSERT INTO telemetry_fact_sessions (session_id, user_id, provider, started_at, "
        "interruption_count, tool_denial_count, session_outcome) "
        "VALUES ($1::uuid, $2, 'claude', $3, 2, 0, 'completed')",
        sid,
        USER,
        T0,
    )
    return sid, ids


async def _seed_codex(seed: _Seeder) -> str:
    sid = await seed.session(tool="codex")
    msg = {"type": "event_msg", "payload": {"type": "user_message", "message": "fix it"}}
    await seed.event(sid, "user_message", m(0), msg)
    for i in range(11):
        call = {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "call_id": f"call_{i:06d}",
                "arguments": json.dumps({"cmd": f"cat src/f{i}.py"}),
            },
        }
        await seed.event(sid, "tool_call", m(1 + i / 10), call)
    return sid


async def _seed_headless(seed: _Seeder) -> str:
    sid = await seed.session(tool="codex", originator="codex_exec")
    msg = {"type": "event_msg", "payload": {"type": "user_message", "message": "no, redo"}}
    await seed.event(sid, "user_message", m(0), msg)
    return sid


async def _rows(conn: asyncpg.Connection, sql: str, *args) -> list[dict]:
    return [dict(r) for r in await conn.fetch(sql, *args)]


async def test_backfill_writes_features_modes_and_stamps(conn):
    seed = _Seeder(conn)
    claude, ids = await _seed_claude(seed)
    codex = await _seed_codex(seed)
    headless = await _seed_headless(seed)

    stats = await run_backfill(conn, batch_size=2)
    assert stats["status"] == "completed" and stats["errors"] == 0
    assert stats["sessions"] == 3 and stats["interactive"] == 2

    feats = await _rows(
        conn,
        "SELECT session_id::text AS sid, prompt_index, path_refs, verification, "
        "specificity_score, rule_version, matches FROM telemetry_fact_prompt_features "
        "ORDER BY session_id, prompt_index",
    )
    by_sid = {}
    for f in feats:
        by_sid.setdefault(f["sid"], []).append(f)
    assert [f["prompt_index"] for f in by_sid[claude]] == [1, 2]
    first = by_sid[claude][0]
    assert first["path_refs"] == 2 and first["verification"] >= 1
    assert first["specificity_score"] >= 40 and first["rule_version"] == "prompt_features.v2"
    assert "src/neura/queue/worker.py" in json.loads(first["matches"])["path_refs"]
    assert by_sid[codex][0]["specificity_score"] == 0
    assert headless not in by_sid

    modes = await _rows(
        conn,
        "SELECT session_id::text AS sid, mode, count, rule_version, "
        "evidence_event_ids::text[] AS ev, details FROM telemetry_fact_session_failure_modes",
    )
    got = {(r["sid"], r["mode"]): r for r in modes}
    assert got[(claude, "retry_spiral")]["count"] == 1
    assert got[(claude, "correction_loop")]["count"] == 1
    assert got[(claude, "false_progress")]["ev"] == [ids["claim"]]
    assert got[(claude, "interruption")]["count"] == 2
    scope = got[(claude, "scope_creep")]
    assert json.loads(scope["details"])["unmentioned_files"] == [
        "src/neura/server/api.py",
        "frontend/app/page.tsx",
    ]
    assert got[(codex, "search_loop")]["count"] == 1
    assert all(r["rule_version"] == RULE_VERSIONS[r["mode"]] for r in modes)
    assert not any(r["sid"] == headless for r in modes)

    stamps = {
        r["sid"]: r
        for r in await _rows(
            conn,
            "SELECT session_id::text AS sid, session_class, prompts, detections "
            "FROM telemetry_prompt_quality_sessions",
        )
    }
    assert stamps[headless]["session_class"] == "headless_agent"
    assert stamps[claude]["prompts"] == 2 and stamps[claude]["detections"] == len(
        [k for k in got if k[0] == claude]
    )
    assert (
        await conn.fetchval(
            "SELECT count(*) FROM telemetry_productivity_state WHERE key = $1",
            STATE_BACKFILL_CURSOR,
        )
        == 0
    )


async def test_rerun_is_idempotent(conn):
    seed = _Seeder(conn)
    await _seed_claude(seed)
    await _seed_codex(seed)
    await run_backfill(conn)
    q = (
        "SELECT (SELECT count(*) FROM telemetry_fact_prompt_features), "
        "(SELECT count(*) FROM telemetry_fact_session_failure_modes), "
        "(SELECT count(*) FROM telemetry_prompt_quality_sessions)"
    )
    before = tuple(await conn.fetchrow(q))
    await run_backfill(conn, restart=True)
    await run_incremental(conn)
    assert tuple(await conn.fetchrow(q)) == before


async def test_backfill_resumes_from_cursor(conn, monkeypatch):
    seed = _Seeder(conn)
    sids = sorted([await _seed_codex(seed) for _ in range(3)])
    real = pqd._derive_and_settle
    calls = {"n": 0}

    async def flaky(c, page, jev=None, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("connection dropped")
        return await real(c, page, jev, **kw)

    monkeypatch.setattr(pqd, "_derive_and_settle", flaky)
    with pytest.raises(RuntimeError):
        await run_backfill(conn, batch_size=1)
    saved = await conn.fetchval(
        "SELECT details->>'after' FROM telemetry_productivity_state WHERE key = $1",
        STATE_BACKFILL_CURSOR,
    )
    assert saved == sids[0]
    monkeypatch.setattr(pqd, "_derive_and_settle", real)
    stats = await run_backfill(conn, batch_size=1)
    assert stats["resumed"] is True and stats["sessions"] == 3
    assert await conn.fetchval("SELECT count(*) FROM telemetry_prompt_quality_sessions") == 3


async def test_failed_session_is_queued_then_retried(conn, monkeypatch):
    seed = _Seeder(conn)
    sid = await _seed_codex(seed)

    def boom(**kw):
        raise ValueError("rule bug")

    monkeypatch.setattr(pqd, "detect_failure_modes", boom)
    stats = await run_backfill(conn)
    assert stats["errors"] == 1 and stats["pending_retry"] == 1
    assert (
        await conn.fetchval(
            "SELECT count(*) FROM telemetry_prompt_quality_sessions WHERE session_id = $1::uuid",
            sid,
        )
        == 0
    )
    monkeypatch.undo()
    stats = await run_incremental(conn, lookback_hours=0)
    assert stats["retried_sessions"] == 1 and stats["pending_retry"] == 0
    assert await conn.fetchval("SELECT count(*) FROM telemetry_prompt_quality_sessions") == 1


async def test_incremental_lock_is_exclusive(conn):
    assert _DSN is not None
    other = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        assert await pqd.try_lock(other)
        assert (await run_incremental(conn))["status"] == "locked"
    finally:
        await pqd.unlock(other)
        await other.close()


def _load_export_script():
    script = Path(__file__).resolve().parents[1] / "scripts" / "export_labeling_sample.py"
    spec = importlib.util.spec_from_file_location("export_labeling_sample", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["export_labeling_sample"] = module
    spec.loader.exec_module(module)
    return module


async def test_export_labeling_sample_end_to_end(conn, monkeypatch, tmp_path):
    export = _load_export_script()
    seed = _Seeder(conn)
    claude, _ids = await _seed_claude(seed)
    await _seed_codex(seed)
    await run_backfill(conn)
    assert _DSN is not None
    monkeypatch.setenv("TELEMETRY_DATABASE_URL", _DSN)
    out = tmp_path / "export"
    assert await export._amain(["--out", str(out), "--negatives-per-mode", "2"]) == 0

    prompts = [json.loads(x) for x in (out / "prompts.jsonl").read_text().splitlines()]
    assert len(prompts) == 3
    first = next(p for p in prompts if p["session_id"] == claude and p["prompt_index"] == 1)
    assert first["text"].startswith("Fix the retry in src/neura/queue/worker.py")
    assert first["pred_path_ref"] == 1 and first["a_path_ref"] == ""
    modes = [json.loads(x) for x in (out / "modes.jsonl").read_text().splitlines()]
    assert {m["mode"] for m in modes if m["pred"] == 1} >= {"retry_spiral", "search_loop"}
    assert any(m["pred"] == 0 for m in modes)
    assert (out / "prompts.csv").exists() and (out / "modes.csv").exists()
    assert out.stat().st_mode & 0o777 == 0o700
    for name in ("prompts.csv", "prompts.jsonl", "modes.csv", "modes.jsonl"):
        assert (out / name).stat().st_mode & 0o777 == 0o600
    assert all(m["weight"] >= 1.0 for m in modes)
