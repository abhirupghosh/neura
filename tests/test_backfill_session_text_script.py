"""Unit tests for ``scripts/backfill_session_text.py`` (argument rules, exit codes)."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "backfill_session_text.py"


@pytest.fixture
def script() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("backfill_session_text_script", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


@pytest.mark.parametrize(
    ("argv", "flag"),
    [
        (["--incremental", "--rebuild"], "--rebuild"),
        (["--incremental", "--since", "2026-09-01"], "--since"),
        (["--incremental", "--restart"], "--restart"),
    ],
)
def test_incremental_refuses_backfill_flags(
    script: ModuleType, argv: list[str], flag: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        script._parse_args(argv)
    assert exc.value.code == 2
    assert flag in capsys.readouterr().err


def test_flags_parse_on_their_own(script: ModuleType) -> None:
    assert script._parse_args(["--incremental"]).incremental is True
    args = script._parse_args(["--rebuild", "--restart", "--since", "2026-09-01"])
    assert args.rebuild and args.restart and str(args.since) == "2026-09-01"


class _Conn:
    closed = False

    async def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize(
    ("argv", "stats", "code"),
    [
        ([], {"status": "completed", "errors": 0}, 0),
        ([], {"status": "completed", "errors": 2}, 1),
        ([], {"status": "locked"}, 1),
        (["--incremental"], {"status": "completed", "errors": 0}, 0),
        (["--incremental"], {"status": "partial", "errors": 0}, 1),
    ],
)
async def test_exit_code(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    stats: dict[str, Any],
    code: int,
) -> None:
    conn = _Conn()
    calls: list[str] = []

    async def connect(*_: Any, **__: Any) -> _Conn:
        return conn

    async def fake_backfill(_conn: Any, **_: Any) -> dict[str, Any]:
        calls.append("backfill")
        return stats

    async def fake_incremental(_conn: Any, **_: Any) -> dict[str, Any]:
        calls.append("incremental")
        return stats

    monkeypatch.setenv("TELEMETRY_DATABASE_URL", "postgresql://u:p@localhost:5432/t")
    monkeypatch.setattr(script.asyncpg, "connect", connect)
    monkeypatch.setattr(script, "run_backfill", fake_backfill)
    monkeypatch.setattr(script, "run_incremental", fake_incremental)
    assert await script._amain(argv) == code
    assert calls == (["incremental"] if "--incremental" in argv else ["backfill"])
    assert conn.closed


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        ([], {"since": None, "batch_size": 50, "rebuild": False, "restart": False}),
        (["--rebuild", "--restart"], {"since": None, "rebuild": True, "restart": True}),
        (
            ["--since", "2026-09-01", "--batch-size", "7"],
            {"since": datetime(2026, 9, 1, tzinfo=UTC), "batch_size": 7, "rebuild": False},
        ),
        (
            ["--rebuild", "--since", "2026-09-01"],
            {"since": datetime(2026, 9, 1, tzinfo=UTC), "rebuild": True, "restart": False},
        ),
    ],
)
async def test_backfill_flags_reach_run_backfill(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    expected: dict[str, Any],
) -> None:
    """Review round 3: a dropped ``--rebuild`` / ``--restart`` / ``--since`` must fail here."""
    seen: dict[str, Any] = {}

    async def connect(*_: Any, **__: Any) -> _Conn:
        return _Conn()

    async def fake_backfill(_conn: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return {"status": "completed", "errors": 0}

    monkeypatch.setenv("TELEMETRY_DATABASE_URL", "postgresql://u:p@localhost:5432/t")
    monkeypatch.setattr(script.asyncpg, "connect", connect)
    monkeypatch.setattr(script, "run_backfill", fake_backfill)
    assert await script._amain(argv) == 0
    for key, value in expected.items():
        assert seen[key] == value, key
    assert callable(seen["progress"])


async def test_incremental_flags_reach_run_incremental(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    async def connect(*_: Any, **__: Any) -> _Conn:
        return _Conn()

    async def fake_incremental(_conn: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return {"status": "completed", "errors": 0}

    monkeypatch.setenv("TELEMETRY_DATABASE_URL", "postgresql://u:p@localhost:5432/t")
    monkeypatch.setattr(script.asyncpg, "connect", connect)
    monkeypatch.setattr(script, "run_incremental", fake_incremental)
    argv = ["--incremental", "--lookback-hours", "5", "--batch-size", "9"]
    assert await script._amain(argv) == 0
    assert seen == {"lookback_hours": 5, "batch_size": 9}
