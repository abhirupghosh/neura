"""Static lock checks for migration ``076_github_pr_comment_facts``.

The new table's foreign keys lock the hot ``github_pr_comments`` /
``github_prs`` tables (``SHARE ROW EXCLUSIVE``), so the DDL must run under a
transaction-local ``lock_timeout`` — same recorder pattern as the ``075``
migration test.
"""

from __future__ import annotations

import importlib

import pytest

from tests.db.test_github_pr_details_migration import _Recorder


def _run(direction: str, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, object]]:
    module = importlib.import_module("neura.db.migrations.versions.076_github_pr_comment_facts")
    recorder = _Recorder()
    monkeypatch.setattr(module, "op", recorder)
    getattr(module, direction)()
    return [(kind, payload) for kind, _auto, payload in recorder.events]


def test_upgrade_sets_local_lock_timeout_before_fk_ddl(monkeypatch: pytest.MonkeyPatch) -> None:
    events = _run("upgrade", monkeypatch)
    kind, first = events[0]
    assert kind == "sql"
    assert "SET LOCAL lock_timeout = '5s'" in str(first)
    assert any(k == "create_table" for k, _ in events[1:])


def test_downgrade_sets_local_lock_timeout_first(monkeypatch: pytest.MonkeyPatch) -> None:
    events = _run("downgrade", monkeypatch)
    kind, first = events[0]
    assert kind == "sql"
    assert "SET LOCAL lock_timeout" in str(first)
