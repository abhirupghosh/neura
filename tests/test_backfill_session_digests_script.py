"""Unit tests for ``scripts/backfill_session_digests.py`` (spend gate, flags, exit codes)."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "backfill_session_digests.py"


@pytest.fixture
def script() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("backfill_session_digests_script", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


class _Conn:
    closed = False

    async def close(self) -> None:
        self.closed = True


def _settings(**kw: Any) -> SimpleNamespace:
    base = {
        "TELEMETRY_DIGESTS_ENABLED": True,
        "AI_GATEWAY_API_KEY": "key",
        "TELEMETRY_DIGEST_MODEL": "m",
        "TELEMETRY_DIGEST_IDLE_MINUTES": 120,
        "TELEMETRY_DIGEST_DAILY_TOKEN_BUDGET": 1000,
    }
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture
def wired(script: ModuleType, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    seen: dict[str, Any] = {"conn": _Conn(), "stats": {"status": "completed", "failed": 0}}

    async def connect(*_: Any, **__: Any) -> _Conn:
        return seen["conn"]

    async def fake_backfill(_conn: Any, client: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(client=client, **kwargs)
        return seen["stats"]

    monkeypatch.setenv("TELEMETRY_DATABASE_URL", "postgresql://u:p@localhost:5432/t")
    monkeypatch.setattr(script.asyncpg, "connect", connect)
    monkeypatch.setattr(script, "run_backfill", fake_backfill)
    monkeypatch.setattr(script, "get_settings", lambda: _settings())
    return seen


async def test_refuses_to_spend_while_the_flag_is_off(
    script: ModuleType, wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(script, "get_settings", lambda: _settings(TELEMETRY_DIGESTS_ENABLED=False))
    with pytest.raises(SystemExit, match="TELEMETRY_DIGESTS_ENABLED"):
        await script._amain([])
    # A dry run is free: no flag, no key needed, no client built.
    monkeypatch.setattr(
        script,
        "get_settings",
        lambda: _settings(TELEMETRY_DIGESTS_ENABLED=False, AI_GATEWAY_API_KEY=""),
    )
    assert await script._amain(["--dry-run"]) == 0
    assert wired["client"] is None and wired["dry_run"] is True


async def test_needs_a_gateway_key(
    script: ModuleType, wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(script, "get_settings", lambda: _settings(AI_GATEWAY_API_KEY=""))
    with pytest.raises(SystemExit, match="AI_GATEWAY_API_KEY"):
        await script._amain([])


async def test_needs_a_model(
    script: ModuleType, wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A clean exit message, not a ValueError traceback from the client."""
    monkeypatch.setattr(script, "get_settings", lambda: _settings(TELEMETRY_DIGEST_MODEL=""))
    with pytest.raises(SystemExit, match="TELEMETRY_DIGEST_MODEL"):
        await script._amain([])
    # A dry run needs no model.
    assert await script._amain(["--dry-run"]) == 0


async def test_a_failed_connect_still_closes_the_client(
    script: ModuleType, wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    closed: list[bool] = []
    real_aclose = script.GatewayChatClient.aclose

    async def aclose(self: Any) -> None:
        closed.append(True)
        await real_aclose(self)

    async def refuse(*_: Any, **__: Any) -> None:
        raise OSError("connection refused")

    monkeypatch.setattr(script.GatewayChatClient, "aclose", aclose)
    monkeypatch.setattr(script.asyncpg, "connect", refuse)
    with pytest.raises(OSError):
        await script._amain([])
    assert closed == [True]


async def test_a_missing_dsn_builds_no_client(
    script: ModuleType, wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[bool] = []
    monkeypatch.delenv("TELEMETRY_DATABASE_URL")
    monkeypatch.setattr(script, "GatewayChatClient", lambda *a, **k: built.append(True))
    with pytest.raises(SystemExit, match="TELEMETRY_DATABASE_URL"):
        await script._amain([])
    assert built == []


async def test_flags_reach_run_backfill(script: ModuleType, wired: dict[str, Any]) -> None:
    argv = [
        "--limit",
        "20",
        "--max-tokens",
        "5000",
        "--regenerate",
        "--idle-minutes",
        "30",
        "--retry-failed",
    ]
    assert await script._amain(argv) == 0
    assert wired["retry_failed"] is True
    assert wired["limit"] == 20 and wired["budget_tokens"] == 5000
    assert wired["regenerate"] is True and wired["idle_minutes"] == 30
    assert wired["dry_run"] is False and callable(wired["progress"])
    assert wired["client"].model == "m"
    assert wired["conn"].closed


async def test_defaults_come_from_settings(script: ModuleType, wired: dict[str, Any]) -> None:
    assert await script._amain([]) == 0
    assert wired["limit"] is None and wired["retry_failed"] is False
    assert (wired["budget_tokens"], wired["idle_minutes"]) == (1000, 120)


@pytest.mark.parametrize(
    ("stats", "code"),
    [
        ({"status": "completed", "failed": 0}, 0),
        ({"status": "completed", "failed": 2}, 1),
        ({"status": "locked"}, 1),
        ({"status": "budget_exhausted", "failed": 0}, 3),
        ({"status": "gateway_unavailable", "failed": 0, "deferred": 4}, 1),
        ({"status": "read_timeout", "failed": 0}, 1),
        ({"status": "index_missing"}, 1),
    ],
)
async def test_exit_code(
    script: ModuleType, wired: dict[str, Any], stats: dict[str, Any], code: int
) -> None:
    wired["stats"] = stats
    assert await script._amain([]) == code


@pytest.mark.parametrize("argv", [["--limit", "0"], ["--max-tokens", "-1"]])
def test_rejects_non_positive_numbers(script: ModuleType, argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        script._parse_args(argv)
    assert exc.value.code == 2
