"""Claude workflow runs (``wf_<id>``) are ``workflow_run``, never human sessions.

The pure rule (:func:`session_kind_from_external_id`, the journal-line shape,
:func:`session_identity_from_payloads`), the reader clause, and migration 029's
statements. Behaviour against a database is in
``tests/test_telemetry_migration_029.py``, ``tests/test_telemetry_repo.py``
(``TestWorkflowRunKind``) and ``tests/test_telemetry_session_text_integration.py``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from neura.db.repositories.telemetry_repo import _roll_up_children_clause
from neura.telemetry.chat_network import (
    CLAUDE_WORKFLOW_RUN_PREFIX,
    claude_workflow_run_sql,
    edges_from_payload,
    is_workflow_journal_line,
    session_identity_from_payloads,
    session_kind_from_external_id,
    session_kind_from_payload,
    stronger_kind,
)
from neura.telemetry.session_lineage import launched_sql

# Real journal.jsonl line shapes (key values shortened).
STARTED = {"type": "started", "key": "v2:59f1", "agentId": "acaefc5d3f2b4404d"}
STARTED_LABELLED = {
    "type": "started",
    "key": "v2:84b0",
    "agentId": "a73614d19598e2cae",
    "label": "build:G",
    "phase": "Implement",
}
RESULT = {"type": "result", "key": "v2:59f1", "agentId": "acaefc5d3f2b4404d", "result": "done"}
FAILED = {"type": "failed", "key": "v2:4627", "agentId": "a36e6a450dd882d45"}
LAUNCHED = {"type": "launched"}

# A line of an ``agent-<id>.jsonl`` transcript in the same workflow directory.
AGENT_LINE = {
    "type": "user",
    "isSidechain": True,
    "agentId": "acaefc5d3f2b4404d",
    "sessionId": "bed5f243-bc78-4ac4-81eb-f9514597b3eb",
    "uuid": "0b0c0d0e-0000-4000-8000-000000000001",
    "message": {"role": "user", "content": "You are the builder for this change."},
}


class TestExternalIdRule:
    def test_claude_wf_id_is_a_workflow_run(self) -> None:
        assert session_kind_from_external_id("claude", "wf_00e559de-19a") == "workflow_run"

    @pytest.mark.parametrize(
        ("tool", "external_id"),
        [
            # The agent transcripts beside the journal are named by agent id.
            ("claude", "acaefc5d3f2b4404d"),
            ("claude", "bed5f243-bc78-4ac4-81eb-f9514597b3eb"),
            # Not a prefix match: no underscore, or the prefix is elsewhere.
            ("claude", "wf-123"),
            ("claude", "wfx_123"),
            ("claude", "agent-wf_123"),
            # Grok's ``wf_`` directories carry their run id in state.json.
            ("grok", "wf_123"),
            ("codex", "wf_123"),
            ("claude", None),
            (None, "wf_123"),
        ],
    )
    def test_anything_else_proves_nothing(self, tool: str | None, external_id: str | None) -> None:
        assert session_kind_from_external_id(tool, external_id) is None

    def test_sql_twin_matches_the_prefix(self) -> None:
        assert CLAUDE_WORKFLOW_RUN_PREFIX == "wf_"
        sql = claude_workflow_run_sql("s.tool", "s.external_session_id")
        assert sql == "(s.tool = 'claude' AND starts_with(s.external_session_id, 'wf_'))"
        # No LIKE wildcard to escape, no ``%`` for a ``%s`` driver to misread.
        assert "%" not in sql and "LIKE" not in sql


class TestJournalLineShape:
    @pytest.mark.parametrize("line", [STARTED, STARTED_LABELLED, RESULT, FAILED])
    def test_agent_lines_are_recognised(self, line: dict) -> None:
        assert is_workflow_journal_line(line)
        assert session_kind_from_payload(line) == "workflow_run"

    def test_launched_line_is_left_to_the_external_id(self) -> None:
        assert not is_workflow_journal_line(LAUNCHED)
        assert session_kind_from_payload(LAUNCHED) == "human_root"

    @pytest.mark.parametrize(
        "line",
        [
            AGENT_LINE,
            # A transcript line that happens to carry ``key`` / ``agentId``.
            {**STARTED, "sessionId": "s"},
            {**RESULT, "message": {"content": "x"}},
            {**FAILED, "uuid": "u"},
            # Missing or empty identifiers.
            {"type": "started", "agentId": "a"},
            {"type": "started", "key": "", "agentId": "a"},
            {"type": "result", "key": "v2:1"},
            {"type": "result", "key": "v2:1", "agentId": 7},
            # Claude SDK stream-json result line.
            {"type": "result", "subtype": "success", "session_id": "s", "result": "ok"},
            {"type": "progress", "key": "v2:1", "agentId": "a"},
        ],
    )
    def test_lookalikes_are_not(self, line: dict) -> None:
        assert not is_workflow_journal_line(line)

    def test_a_journal_line_draws_no_edge(self) -> None:
        for line in (STARTED, RESULT, FAILED, LAUNCHED):
            assert edges_from_payload(line, atomic_id="wf_1", tool="claude") == []


class TestSessionIdentity:
    def test_journal_batch_under_wf_id_is_a_workflow_run(self) -> None:
        ident = session_identity_from_payloads(
            [LAUNCHED, STARTED, RESULT, FAILED], atomic_id="wf_1", tool="claude"
        )
        assert ident["kind"] == "workflow_run"
        assert ident["parent_external_id"] is None
        assert ident["first_prompt_preview"] is None

    def test_launched_only_batch_is_a_workflow_run_by_id_alone(self) -> None:
        ident = session_identity_from_payloads([LAUNCHED], atomic_id="wf_1", tool="claude")
        assert ident["kind"] == "workflow_run"
        # Before the fix this batch was a human root.
        legacy = session_identity_from_payloads([LAUNCHED], atomic_id="wf_1")
        assert legacy["kind"] == "human_root"

    def test_empty_batch_under_wf_id_is_a_workflow_run(self) -> None:
        ident = session_identity_from_payloads([], atomic_id="wf_1", tool="claude")
        assert ident["kind"] == "workflow_run"

    def test_agent_transcript_in_a_workflow_dir_is_untouched(self) -> None:
        with_tool = session_identity_from_payloads(
            [AGENT_LINE], atomic_id="acaefc5d3f2b4404d", tool="claude"
        )
        without_tool = session_identity_from_payloads([AGENT_LINE], atomic_id="acaefc5d3f2b4404d")
        assert with_tool == without_tool
        assert with_tool["kind"] == "human_root"
        assert with_tool["parent_external_id"] == AGENT_LINE["sessionId"]

    def test_other_tools_keep_content_rules(self) -> None:
        state = {"state": {"run_id": "wf_9"}}
        ident = session_identity_from_payloads([LAUNCHED], atomic_id="wf_9", tool="grok")
        assert ident["kind"] == "human_root"
        ident = session_identity_from_payloads([state], atomic_id="wf_9", tool="grok")
        assert ident["kind"] == "workflow_run"

    def test_the_id_can_only_raise_the_kind(self) -> None:
        # workflow_run is the strongest rank, so no payload can lower it ...
        for payload in (
            {"kind": "human_root"},
            {"kind": "spawned_subagent"},
            {"session_kind": "subagent"},
            {"workflow_id": "wf_1"},
            AGENT_LINE,
        ):
            ident = session_identity_from_payloads([payload], atomic_id="wf_1", tool="claude")
            assert ident["kind"] == "workflow_run", payload
        # ... and stronger_kind never downgrades it either way round.
        for kind in ("human_root", "spawned_subagent", "workflow_agent"):
            assert stronger_kind("workflow_run", kind) == "workflow_run"
            assert stronger_kind(kind, "workflow_run") == "workflow_run"


class TestRolledUpListClause:
    def test_workflow_runs_are_never_rows_of_the_human_list(self) -> None:
        """A run is something a script launched: off the list people read.

        With a captured parent it folds under that parent; without one it is
        an orphan, listed only by the orphans view (``orphans=True``).
        """
        clause, args = _roll_up_children_clause()
        assert f"NOT {launched_sql('s')}" in clause
        assert "'workflow_run'" in launched_sql("s")
        # Only the outer row is judged; the parent probe is not narrowed by
        # kind, so the agents a run spawned fold under it.
        assert "lp.kind" not in clause
        assert args == []

    def test_the_orphans_view_lists_a_run_with_no_captured_parent(self) -> None:
        clause, _ = _roll_up_children_clause(orphans=True)
        assert f"NOT {launched_sql('s')}" not in clause
        assert launched_sql("s") in clause


# ---------------------------------------------------------------- migration 029

_MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "src/neura/db/migrations_telemetry/versions/029_workflow_run_kind.py"
)


@pytest.fixture
def migration(monkeypatch: pytest.MonkeyPatch):
    spec = importlib.util.spec_from_file_location("telemetry_migration_029", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    recorder = MagicMock()
    recorder.get_bind.return_value.dialect.name = "postgresql"
    monkeypatch.setattr(module, "op", recorder)
    return module, recorder


def _statements(op: MagicMock) -> list[tuple[str, str]]:
    out = []
    for call in op.method_calls:
        if call[0] == "get_bind":
            continue
        out.append((call[0], str(call.args[0]) if call.args else ""))
    return out


def test_migration_chain(migration) -> None:
    module, _ = migration
    assert (module.revision, module.down_revision) == (
        "029_workflow_run_kind",
        "028_session_repo_inference",
    )


def test_upgrade_is_bounded_and_reclassifies_with_an_audit(migration) -> None:
    module, op = migration
    module.upgrade()
    calls = _statements(op)
    assert calls[0] == ("execute", "SET lock_timeout = '5s'")
    assert calls[1] == ("execute", "SET statement_timeout = '60s'")
    assert calls[-2:] == [
        ("execute", "SET lock_timeout = DEFAULT"),
        ("execute", "SET statement_timeout = DEFAULT"),
    ]
    assert [n for n, _ in calls].index("create_table") == 2
    update = next(s for n, s in calls if "UPDATE telemetry_sessions" in s)
    assert "tool = 'claude'" in update
    assert "external_session_id LIKE :pattern" in update
    assert "kind = 'human_root' OR kind IS NULL" in update
    assert "INSERT INTO telemetry_session_kind_corrections" in update
    assert module._WF_PATTERN == "wf\\_%"


def test_downgrade_restores_only_audited_rows(migration) -> None:
    module, op = migration
    module.downgrade()
    calls = _statements(op)
    restore = next(s for n, s in calls if "UPDATE telemetry_sessions" in s)
    assert "FROM telemetry_session_kind_corrections c" in restore
    assert "s.kind = c.new_kind" in restore
    assert ("execute", "DROP TABLE IF EXISTS telemetry_session_kind_corrections") in calls
    assert calls[-1] == ("execute", "SET statement_timeout = DEFAULT")


def test_not_postgres_is_a_no_op(migration) -> None:
    module, op = migration
    op.get_bind.return_value.dialect.name = "sqlite"
    module.upgrade()
    module.downgrade()
    assert _statements(op) == []
