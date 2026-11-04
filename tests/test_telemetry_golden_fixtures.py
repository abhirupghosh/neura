"""Per-provider golden-file derivation fixtures (Project 031, Lane C).

``tests/test_telemetry_derivation.py`` covers the same code path, but
its inputs are inline dict literals and — per its own docstring — each
test "sets only the fields it cares about; the rest of the
``FactEvent`` is allowed to be at defaults". A vendor that starts
nulling a column nobody asserts on therefore stays invisible.

This module closes that gap:

* ``tests/fixtures/telemetry/<provider>/<name>.json`` — one checked-in
  input per representative event, shaped exactly like the
  ``EventUpload`` the daemon posts: ``{event_type, provider, payload}``.
* ``tests/fixtures/telemetry/expected/<provider>__<name>.json`` — the
  **full** derived fact, all 32 persisted columns, NULLs included. The
  NULLs are the point: they are what catches a silent regression.

Every input is synthetic. No real prompt text, repo path, branch name,
hostname, email or token — a fixture that needs a path uses
``/work/example-repo/src/app.py`` and a branch uses ``feature/example``.
UUIDs are deterministic literals.

Pure Python: no DB, no network. Runs in CI where no telemetry DSN is
set.

Regenerating after an intentional derivation change::

    NEURA_UPDATE_GOLDEN=1 GITHUB_WEBHOOK_SECRET=x \\
        uv run pytest tests/test_telemetry_golden_fixtures.py --no-cov

Without that env var the tests only ever assert — they never write.
Read the resulting diff before committing it: a golden diff you did
*not* intend is the signal that a vendor changed its JSONL shape.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from neura.telemetry.derivation import FactEvent, TaxonomyEntry, derive

_REPO_ROOT = Path(__file__).resolve().parents[1]
_FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "telemetry"
_EXPECTED_DIR = _FIXTURE_ROOT / "expected"
_MIGRATION_003 = (
    _REPO_ROOT
    / "src"
    / "neura"
    / "db"
    / "migrations_telemetry"
    / "versions"
    / "003_tool_taxonomy.py"
)

_PROVIDERS = ("claude", "codex", "grok")

# The 32 columns ``TelemetryEventRepository._insert_fact_events``
# actually persists, in the order that INSERT lists them. The private
# ``_tool_input`` scratch attribute is deliberately absent — ``derive``
# clears it before returning and it never reaches the DB.
_FACT_COLUMNS: tuple[str, ...] = (
    "session_id",
    "user_id",
    "repo_name",
    "branch",
    "occurred_at",
    "event_type",
    "provider",
    "gen_ai_system",
    "gen_ai_operation_name",
    "gen_ai_request_model",
    "gen_ai_response_model",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_create_tokens",
    "tool_call_id",
    "tool_name_raw",
    "tool_name_canonical",
    "tool_call_input_hash",
    "skill_name",
    "skill_source",
    "error_type",
    "file_path",
    "bash_command_class",
    "subagent_type",
    "slash_command",
    "hook_outcome",
    "denied_reason",
    "parent_event_id",
    "is_sidechain",
    "source_event_id",
    "speaker",
    "gen_ai_response_id",
)

# Identity columns the harness pins, so a golden record stays a
# statement about the *derivation*, not about the caller's arguments.
_EVENT_UUID = "00000000-0000-0000-0000-000000000bbb"
_SESSION_UUID = "00000000-0000-0000-0000-000000000aaa"
_USER_ID = "user-x"
_REPO_NAME = "example-repo"
_BRANCH = "feature/example"
_OCCURRED_AT = datetime(2026, 5, 30, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def taxonomy() -> dict[tuple[str, str], TaxonomyEntry]:
    """Mirror of the ``tests/test_telemetry_derivation.py`` subset.

    Extended with every raw name the golden inputs exercise.
    ``test_fixture_tools_are_in_the_migration_seed`` keeps this honest
    against the migration-003 seed.
    """
    return {
        ("claude", "Bash"): TaxonomyEntry("shell", "shell"),
        ("claude", "Read"): TaxonomyEntry("file_read", "filesystem"),
        ("claude", "Edit"): TaxonomyEntry("file_edit", "filesystem"),
        ("claude", "Write"): TaxonomyEntry("file_write", "filesystem"),
        ("claude", "Glob"): TaxonomyEntry("search", "search"),
        ("claude", "TaskCreate"): TaxonomyEntry("subagent_spawn", "agent"),
        ("claude", "Skill"): TaxonomyEntry("skill_invoke", "agent"),
        ("claude", "WebFetch"): TaxonomyEntry("web_fetch", "network"),
        ("codex", "exec_command"): TaxonomyEntry("shell", "shell"),
        ("codex", "spawn_agent"): TaxonomyEntry("subagent_spawn", "agent"),
        ("codex", "view_image"): TaxonomyEntry("file_read", "filesystem"),
        ("grok", "read_file"): TaxonomyEntry("file_read", "filesystem"),
    }


# ---------------------------------------------------------------------------
# Fixture discovery
# ---------------------------------------------------------------------------


def _input_files() -> list[Path]:
    """Every golden input, discovered by glob — never a hand-kept list."""
    found: list[Path] = []
    for provider in _PROVIDERS:
        found.extend(sorted((_FIXTURE_ROOT / provider).glob("*.json")))
    return found


def _case_id(path: Path) -> str:
    """``claude/hook_blocking.json`` → ``claude__hook_blocking``."""
    return f"{path.parent.name}__{path.stem}"


def _expected_path(path: Path) -> Path:
    return _EXPECTED_DIR / f"{_case_id(path)}.json"


def _to_row(fact: FactEvent) -> dict[str, Any]:
    """Serialize a ``FactEvent`` over exactly the persisted columns."""
    raw = asdict(fact)
    row: dict[str, Any] = {}
    for column in _FACT_COLUMNS:
        value = raw[column]
        row[column] = value.isoformat() if isinstance(value, datetime) else value
    return row


def _load_migration(path: Path, name: str) -> ModuleType:
    """Import a migration file by path (filenames start with digits)."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# The golden assertion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("input_path", _input_files(), ids=_case_id)
def test_golden_fixture_derives_to_expected_record(input_path: Path, taxonomy) -> None:
    """Drive the real ``derive`` and compare the whole 32-column row."""
    case = json.loads(input_path.read_text())
    fact = derive(
        event_id=_EVENT_UUID,
        session_id=_SESSION_UUID,
        user_id=_USER_ID,
        repo_name=_REPO_NAME,
        branch=_BRANCH,
        occurred_at=_OCCURRED_AT,
        event_type=case["event_type"],
        provider=case["provider"],
        payload=case["payload"],
        taxonomy=taxonomy,
    )
    actual = _to_row(fact)

    expected_path = _expected_path(input_path)
    if os.environ.get("NEURA_UPDATE_GOLDEN") == "1":
        expected_path.parent.mkdir(parents=True, exist_ok=True)
        expected_path.write_text(json.dumps(actual, indent=2) + "\n")
        return

    assert expected_path.exists(), (
        f"missing golden record {expected_path.name}; regenerate with NEURA_UPDATE_GOLDEN=1"
    )
    expected = json.loads(expected_path.read_text())
    assert actual == expected


# ---------------------------------------------------------------------------
# Guards on the fixture set itself
# ---------------------------------------------------------------------------


def test_every_input_has_an_expected_record_and_vice_versa() -> None:
    """No orphan on either side of the input ↔ expected pairing."""
    inputs = {_case_id(path) for path in _input_files()}
    expected = {path.stem for path in sorted(_EXPECTED_DIR.glob("*.json"))}
    assert inputs == expected


def test_every_provider_is_covered() -> None:
    """Deleting a provider's fixtures has to fail loudly, not silently."""
    covered = {path.stem.split("__")[0] for path in _EXPECTED_DIR.glob("*.json")}
    assert covered == set(_PROVIDERS)


def test_fact_columns_match_the_insert_statement() -> None:
    """``_FACT_COLUMNS`` must be the INSERT's column list, in order.

    ``_to_row`` KeyErrors when a column is *removed* from
    ``FactEvent``, but a column *added* to
    ``TelemetryEventRepository._insert_fact_events`` would simply never
    appear in a golden record — silently reopening the blind spot this
    module exists to close. Source-text check: no DB, no import of the
    repository module (which needs a configured pool).
    """
    source = (
        _REPO_ROOT / "src" / "neura" / "db" / "repositories" / "telemetry_repo.py"
    ).read_text()
    match = re.search(r"\n        columns = \(\n(.*?)\n        \)\n", source, re.DOTALL)
    assert match is not None, "could not locate the fact-events INSERT column list"
    joined = "".join(re.findall(r'"([^"]*)"', match.group(1)))
    assert tuple(part.strip() for part in joined.split(",")) == _FACT_COLUMNS


def test_expected_records_enumerate_every_persisted_column() -> None:
    """A golden record that drops a column would hide that column."""
    for path in sorted(_EXPECTED_DIR.glob("*.json")):
        record = json.loads(path.read_text())
        assert tuple(record) == _FACT_COLUMNS, f"{path.name} column drift"


def test_identity_columns_are_pinned() -> None:
    """The caller-supplied columns stay constant across every record."""
    for path in sorted(_EXPECTED_DIR.glob("*.json")):
        record = json.loads(path.read_text())
        assert record["session_id"] == _SESSION_UUID
        assert record["user_id"] == _USER_ID
        assert record["source_event_id"] == _EVENT_UUID
        assert record["occurred_at"] == _OCCURRED_AT.isoformat()
        assert record["repo_name"] == _REPO_NAME
        assert record["branch"] == _BRANCH


# ---------------------------------------------------------------------------
# Taxonomy alignment
# ---------------------------------------------------------------------------

# ``(provider, raw_name)`` pairs the golden inputs exercise that the
# migration-003 seed does *not* carry. Grok has no seed block at all
# today, so every grok tool falls through ``_fallback_canonical`` to
# ``'other'`` — the golden records above record that truthfully. When a
# grok seed migration lands, this set shrinks and the test below fails
# until it is updated (and the goldens regenerated).
_KNOWN_TAXONOMY_SEED_GAPS: frozenset[tuple[str, str]] = frozenset({("grok", "read_file")})


def _exercised_tool_names() -> set[tuple[str, str]]:
    """Every ``(provider, raw_name)`` the golden inputs actually name."""
    exercised: set[tuple[str, str]] = set()
    for path in _input_files():
        case = json.loads(path.read_text())
        provider = case["provider"]
        payload = case["payload"]
        inner = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
        for candidate in (payload.get("tool"), payload.get("tool_name"), inner.get("name")):
            if isinstance(candidate, str):
                exercised.add((provider, candidate))
        message = payload.get("message")
        blocks = message.get("content") if isinstance(message, dict) else None
        for block in blocks if isinstance(blocks, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                name = block.get("name")
                if isinstance(name, str):
                    exercised.add((provider, name))
        for call in payload.get("tool_calls") or []:
            if isinstance(call, dict) and isinstance(call.get("name"), str):
                exercised.add((provider, call["name"]))
    return exercised


def test_fixture_tools_are_in_the_migration_seed() -> None:
    """A taxonomy rename in migration 003 has to fail here too."""
    migration = _load_migration(_MIGRATION_003, "telemetry_migration_003")
    seeded = {(provider, raw) for provider, raw, _canonical, _cat in migration._TAXONOMY_SEED}
    exercised = _exercised_tool_names()
    assert exercised, "fixtures exercise no tool names — discovery is broken"
    assert exercised - seeded == _KNOWN_TAXONOMY_SEED_GAPS & exercised


def test_taxonomy_fixture_matches_the_migration_seed(taxonomy) -> None:
    """The in-test taxonomy must not invent canonical names."""
    migration = _load_migration(_MIGRATION_003, "telemetry_migration_003")
    seeded = {
        (provider, raw): (canonical, category)
        for provider, raw, canonical, category in migration._TAXONOMY_SEED
    }
    for key, entry in taxonomy.items():
        if key in _KNOWN_TAXONOMY_SEED_GAPS:
            continue
        assert key in seeded, f"{key} is not in the migration-003 seed"
        assert (entry.canonical, entry.category) == seeded[key], f"{key} drifted from the seed"
