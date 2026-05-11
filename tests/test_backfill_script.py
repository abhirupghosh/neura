"""Tests for the generic backfill CLI shim."""

from __future__ import annotations

import json

from scripts import backfill


def test_backfill_script_outlook_dry_run_without_token_is_deterministic(
    capsys,
    monkeypatch,
) -> None:
    monkeypatch.delenv("OUTLOOK_GRAPH_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("TEAMS_GRAPH_ACCESS_TOKEN", raising=False)

    backfill.main(["--source", "outlook", "--dry-run"])

    output = json.loads(capsys.readouterr().out)
    assert output == {
        "source": "outlook_calendar",
        "dry_run": True,
        "user_id": "me",
        "full_history": False,
        "window_days": 90,
        "window_start": None,
        "window_end": None,
        "fetched_events": 0,
        "enqueued_events": 0,
        "event_ids": [],
        "note": "no token supplied",
    }


def test_backfill_script_teams_dry_run_without_token_remains_compatible(
    capsys,
    monkeypatch,
) -> None:
    monkeypatch.delenv("TEAMS_GRAPH_ACCESS_TOKEN", raising=False)

    backfill.main(["--source", "teams", "--dry-run"])

    output = json.loads(capsys.readouterr().out)
    assert output == {
        "source": "teams",
        "dry_run": True,
        "partitions": 0,
        "fetched_events": 0,
        "enqueued_events": 0,
        "event_ids": [],
        "note": "no token or partitions supplied",
    }


def test_backfill_script_outlook_mailbox_dry_run_without_token_is_reachable(
    capsys,
    monkeypatch,
) -> None:
    monkeypatch.delenv("OUTLOOK_GRAPH_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("TEAMS_GRAPH_ACCESS_TOKEN", raising=False)

    backfill.main(
        [
            "--source",
            "outlook_mailbox",
            "--dry-run",
            "--now",
            "2026-05-10T12:00:00Z",
        ]
    )

    output = json.loads(capsys.readouterr().out)
    assert output == {
        "source": "outlook_mailbox",
        "dry_run": True,
        "full_mailbox": False,
        "partitions": 1,
        "fetched_events": 0,
        "enqueued_events": 0,
        "received_since": "2026-02-09T12:00:00Z",
        "event_ids": [],
        "note": "no token supplied",
    }
