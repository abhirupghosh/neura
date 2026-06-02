from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


def _load_module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "measure_payload_fixtures.py"
    spec = importlib.util.spec_from_file_location("measure_payload_fixtures", path)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


fixtures = _load_module()


def test_fixture_measurements_record_required_telemetry_metrics() -> None:
    rows = fixtures._measurements()

    telemetry_sessions = next(row for row in rows if row.name == "telemetry_sessions")
    telemetry_events = next(row for row in rows if row.name == "telemetry_events")

    assert fixtures._failures(rows) == []
    assert telemetry_sessions.summary_rows == "1"
    assert telemetry_sessions.summary_backend_bytes == str(telemetry_sessions.summary_bytes)
    assert telemetry_sessions.summary_projection_mode == "sessions:summary"
    assert telemetry_events.summary_rows == "1"
    assert telemetry_events.summary_backend_bytes == str(telemetry_events.summary_bytes)
    assert telemetry_events.summary_projection_mode == "events:summary"


def test_fixture_measurements_record_required_non_telemetry_metrics() -> None:
    rows = fixtures._measurements()
    non_telemetry_rows = [row for row in rows if not row.name.startswith("telemetry_")]

    assert non_telemetry_rows
    assert fixtures._failures(rows) == []
    for row in non_telemetry_rows:
        assert row.full_rows
        assert row.summary_rows
        assert row.summary_backend_bytes == str(row.summary_bytes)
        assert row.full_projection_mode == f"{row.name}:full"
        assert row.summary_projection_mode == f"{row.name}:summary"


def test_fixture_failures_reject_missing_required_telemetry_metrics() -> None:
    row = fixtures.Measurement(
        name="telemetry_sessions",
        full_path="/api/telemetry/sessions",
        summary_path="/api/telemetry/sessions?view=summary",
        full_bytes=100,
        summary_bytes=50,
        reduction_bytes=50,
        reduction_pct=50.0,
        full_status=200,
        summary_status=200,
        full_elapsed_ms=1.0,
        summary_elapsed_ms=1.0,
        summary_rows="1",
        summary_backend_bytes="50",
    )

    assert fixtures._failures([row]) == [row]


def test_fixture_failures_reject_missing_body_derived_metrics() -> None:
    row = fixtures.Measurement(
        name="project_tasks",
        full_path="/api/projects/p-1/tasks",
        summary_path="/api/projects/p-1/tasks?view=summary",
        full_bytes=100,
        summary_bytes=50,
        reduction_bytes=50,
        reduction_pct=50.0,
        full_status=200,
        summary_status=200,
        full_elapsed_ms=1.0,
        summary_elapsed_ms=1.0,
        full_rows="1",
        summary_rows="1",
        summary_backend_bytes="50",
    )

    assert fixtures._failures([row]) == [row]


def test_fixture_main_writes_canonical_success_artifact(
    tmp_path: Path,
    monkeypatch,
) -> None:
    output = tmp_path / "fixture-measurements.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["measure_payload_fixtures.py", "--output", str(output)],
    )

    assert fixtures.main() == 0

    payload = json.loads(output.read_text())
    rows = payload["rows"]

    assert payload["measurement_kind"] == "route_fixture"
    assert payload["failures"] == []
    assert [row["name"] for row in rows] == [route.name for route in fixtures.ROUTES]
    assert all(row["full_status"] < 400 for row in rows)
    assert all(row["summary_status"] < 400 for row in rows)
    assert all(row["summary_bytes"] < row["full_bytes"] for row in rows)
