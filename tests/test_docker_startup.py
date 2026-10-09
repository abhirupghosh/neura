"""Execute the Docker CMD with fake migration/server executables, never a live DB."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def startup(tmp_path: Path):
    calls = tmp_path / "calls"
    timeout = tmp_path / "timeout"
    timeout.write_text('#!/bin/sh\nshift\nexec "$@"\n')
    timeout.chmod(0o755)
    python = tmp_path / "python"
    python.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALLS"\n'
        'if [ "$2" = "alembic" ]; then\n'
        '  if [ "$4" = "alembic_telemetry.ini" ]; then\n'
        '    exit "${TELEMETRY_EXIT:-0}"\n'
        "  fi\n"
        '  exit "${MAIN_EXIT:-0}"\n'
        "fi\n"
        'exit "${SERVER_EXIT:-0}"\n'
    )
    python.chmod(0o755)
    command = json.loads(
        next(
            line[4:]
            for line in (ROOT / "Dockerfile").read_text().splitlines()
            if line.startswith("CMD ")
        )
    )

    def run(**overrides: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
        env = {"PATH": str(tmp_path), "CALLS": str(calls), **overrides}
        result = subprocess.run(
            command, executable="/bin/sh", env=env, capture_output=True, text=True, timeout=5
        )
        return result, calls.read_text().splitlines() if calls.exists() else []

    return run


@pytest.mark.parametrize("failure", ["1", "124"])
def test_main_migration_failure_prevents_telemetry_and_server(startup, failure: str) -> None:
    result, calls = startup(MAIN_EXIT=failure, TELEMETRY_DATABASE_URL="local-test-only")
    assert result.returncode != 0
    assert calls == ["-m alembic -c src/neura/db/migrations/alembic.ini upgrade head"]
    assert "refusing to start uvicorn" in result.stdout


@pytest.mark.parametrize("failure", ["1", "124"])
def test_telemetry_migration_failure_prevents_server(startup, failure: str) -> None:
    result, calls = startup(TELEMETRY_EXIT=failure, TELEMETRY_DATABASE_URL="local-test-only")
    assert result.returncode != 0
    assert calls == [
        "-m alembic -c src/neura/db/migrations/alembic.ini upgrade head",
        "-m alembic -c alembic_telemetry.ini upgrade head",
    ]
    assert "refusing to start uvicorn" in result.stdout


@pytest.mark.parametrize("telemetry", ["", "local-test-only"])
def test_successful_migrations_start_server(startup, telemetry: str) -> None:
    result, calls = startup(TELEMETRY_DATABASE_URL=telemetry)
    assert result.returncode == 0
    assert calls[0] == "-m alembic -c src/neura/db/migrations/alembic.ini upgrade head"
    assert (
        calls[-1] == "-m uvicorn neura.main:app --host 0.0.0.0 --port 8080 "
        "--proxy-headers --forwarded-allow-ips *"
    )
    assert len(calls) == (3 if telemetry else 2)
    if telemetry:
        assert calls[1] == "-m alembic -c alembic_telemetry.ini upgrade head"
    else:
        assert "telemetry alembic skipped" in result.stdout


@pytest.mark.parametrize("flag", ["NEURA_SKIP_ALEMBIC", "NEURA_SKIP_DB_LIFESPAN"])
def test_explicit_skip_flags_bypass_both_migrations(startup, flag: str) -> None:
    result, calls = startup(
        **{flag: "1"}, MAIN_EXIT="1", TELEMETRY_EXIT="1", TELEMETRY_DATABASE_URL="local-test-only"
    )
    assert result.returncode == 0
    assert len(calls) == 1
    assert calls[0].startswith("-m uvicorn neura.main:app ")
    assert "alembic skipped for this deployment" in result.stdout


def test_server_arguments_and_exit_status_are_preserved(startup) -> None:
    result, calls = startup(UVICORN_HOST="::", PORT="4321", SERVER_EXIT="7")
    assert result.returncode == 7
    assert (
        calls[-1]
        == "-m uvicorn neura.main:app --host :: --port 4321 --proxy-headers --forwarded-allow-ips *"
    )
