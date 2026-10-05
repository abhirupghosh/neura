"""CLI tests for ``scripts/backfill_session_repo_attribution.py`` (no database, no gateway)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

import neura.telemetry.repo_attribution as ra

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_session_repo_attribution.py"
_spec = importlib.util.spec_from_file_location("backfill_session_repo_attribution", _SCRIPT)
assert _spec and _spec.loader
script = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = script
_spec.loader.exec_module(script)


@pytest.mark.parametrize(
    "argv",
    [
        ["--evaluate", "5", "--dry-run"],
        ["--evaluate", "5", "--normalize-only"],
        ["--rescore", "x.json", "--limit", "3"],
        ["--normalize-only", "--limit", "3"],
        ["--normalize-only", "--only-unattributed"],
        ["--primary-min-p", "0.8"],
        ["--answers-out", "x.json"],
        ["--evaluate", "5", "--primary-min-p", "1.5"],
        ["--evaluate", "5", "--secondary-min-p", "0"],
    ],
)
def test_rejects_incompatible_flags(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        script._parse_args(argv)


def test_accepts_the_documented_forms() -> None:
    a = script._parse_args(["--normalize-only", "--dry-run"])
    assert a.normalize_only and a.dry_run
    e = script._parse_args(
        ["--evaluate", "50", "--answers-out", "/tmp/x.json", "--primary-min-p", "0.8"]
    )
    assert (e.evaluate, e.answers_out, e.primary_min_p) == (50, "/tmp/x.json", 0.8)
    r = script._parse_args(["--rescore", "/tmp/x.json", "--secondary-min-p", "0.9"])
    assert (r.rescore, r.secondary_min_p) == ("/tmp/x.json", 0.9)


def _row(full_p: float, touched: float) -> dict[str, Any]:
    label = "abhirupghosh/neura"
    other = "abhirupghosh/neura-frontend"
    return {
        "root": "r1",
        "question_set": ra.QUESTION_SET_KEY,
        "label": "neura",
        "labels": ["neura-frontend", "neura"],
        "full": {
            "candidates": [
                {"label": label, "owner": "abhirupghosh", "name": "neura"},
                {"label": other, "owner": "abhirupghosh", "name": "neura-frontend"},
            ],
            "answers": {
                ra.PRIMARY_QUESTION: {
                    "type": "choice",
                    "choice": label,
                    "probabilities": {label: full_p, other: 0.0, "none": 1 - full_p},
                },
                f"touched::{label}": {"type": "boolean", "probability": 0.99},
                f"touched::{other}": {"type": "boolean", "probability": touched},
            },
        },
        "blind": {"error": "jev request rejected status=400"},
    }


def test_rescore_reads_a_saved_run_without_a_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TELEMETRY_DATABASE_URL", raising=False)
    saved = tmp_path / "eval.json"
    saved.write_text(json.dumps({"families": [_row(0.82, 0.8)]}))

    code = script.main_exit_code(
        ["--rescore", str(saved), "--primary-min-p", "0.7", "--secondary-min-p", "0.75"]
    )

    report = json.loads(capsys.readouterr().out)
    assert code == 0
    assert report["mode"] == "rescore"
    assert report["thresholds"] == {"primary_min_p": 0.7, "secondary_min_p": 0.75}
    assert report["full"]["primary_decided_precision"] == 1.0
    assert report["full"]["multi_repo_recall"] == 1.0
    assert report["blind"]["families"] == 0  # the failed call is not scored
    at = {r["p"]: r for r in report["sweep"]["full"]}
    assert at[0.8]["primary_decided_rate"] == 1.0 and at[0.9]["primary_decided_rate"] == 0.0
    assert at[0.7]["multi_repo_recall"] == 1.0 and at[0.9]["multi_repo_recall"] == 0.5


def test_normalize_only_needs_no_gateway_key_and_no_spend_flag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class _Settings:
        TELEMETRY_REPO_INFERENCE_ENABLED = False
        AI_GATEWAY_API_KEY = ""
        TELEMETRY_REPO_INFERENCE_DAILY_TOKEN_BUDGET = 1
        TELEMETRY_REPO_INFERENCE_IDLE_MINUTES = 120
        JEV_MODEL = "typesafe-ai/jev"

    class _Conn:
        async def close(self) -> None:
            return None

    calls: list[dict[str, Any]] = []

    async def connect(*_a: Any, **_k: Any) -> _Conn:
        return _Conn()

    async def run_normalize(_conn: Any, *, dry_run: bool = False) -> dict[str, Any]:
        calls.append({"dry_run": dry_run})
        return {"status": "completed", "mode": "normalize_dry_run", "failed": 0}

    monkeypatch.setenv("TELEMETRY_DATABASE_URL", "postgresql://u:p@localhost:5432/t")
    monkeypatch.setattr(script, "get_settings", lambda: _Settings())
    monkeypatch.setattr(script.asyncpg, "connect", connect)
    monkeypatch.setattr(script, "run_normalize", run_normalize)

    code = script.main_exit_code(["--normalize-only", "--dry-run"])

    assert code == 0 and calls == [{"dry_run": True}]
    assert json.loads(capsys.readouterr().out)["mode"] == "normalize_dry_run"
