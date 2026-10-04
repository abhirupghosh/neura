"""Read-time re-redaction of stored digests (``telemetry_session_digest_repo.scrub_row``).

A row stored under an older ``REDACTION_VERSION`` is served from GET /digest,
session-list titles and the MCP tool before the hourly re-scrub reaches it, so
the read path must redact it again; a current row is only decoded.
"""

from __future__ import annotations

import json

import pytest

from neura.db.repositories.telemetry_session_digest_repo import (
    TelemetrySessionDigestRepository,
    scrub_row,
)
from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.session_digest import scrub_stored_digest
from neura.telemetry.session_digest_rules import EXCLUDED_CLASSES, MAX_ATTEMPTS, STATE_LAST_RUN
from neura.telemetry.session_text_derivation import MAX_ATTEMPTS as L1_MAX_ATTEMPTS

GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"


def stored(version: str) -> dict[str, object]:
    return {
        "family_root_session_id": "root",
        "redaction_version": version,
        "title": f"Rotate {GHP}",
        "goal": f"Stop leaking {GHP}",
        "outcome": "shipped",
        "summary_md": f"# Rotate\n\nThe key {GHP} leaked.",
        "decisions": json.dumps(
            [{"what": "rotate", "why": f"because {GHP} leaked", "alternatives_rejected": [GHP]}]
        ),
        "dead_ends": json.dumps([{"tried": GHP, "why_failed": "x"}]),
        "gotchas": json.dumps([{"symptom": "s", "cause": GHP, "fix": "f"}]),
        "follow_ups": json.dumps([f"revoke {GHP}"]),
        "artifacts": json.dumps(
            {"files_touched": [f"/tmp/{GHP}/a.py", "src/neura/x.py"], "prs": [], "commits": []}
        ),
    }


def test_a_stale_row_is_redacted_everywhere_and_decoded() -> None:
    out = scrub_row(stored("0"))
    assert GHP not in json.dumps(out, ensure_ascii=False)
    assert isinstance(out["decisions"], list) and out["decisions"][0]["what"] == "rotate"
    assert "[REDACTED:" in out["decisions"][0]["why"]
    assert isinstance(out["follow_ups"], list) and "[REDACTED:" in out["follow_ups"][0]
    # Artifacts are structural: the shaped secret goes, plain paths stay.
    files = out["artifacts"]["files_touched"]
    assert GHP not in files[0] and files[1] == "src/neura/x.py"
    assert out["outcome"] == "shipped" and out["family_root_session_id"] == "root"


def test_a_current_row_is_decoded_but_not_rewritten() -> None:
    row = stored(REDACTION_VERSION)
    out = scrub_row(row)
    # Stored rows are already redacted under the current rules: served as stored.
    assert out["title"] == row["title"]
    assert out["decisions"] == json.loads(row["decisions"])  # type: ignore[arg-type]
    assert out["artifacts"]["files_touched"][0] == f"/tmp/{GHP}/a.py"


def test_a_partial_row_only_touches_its_columns() -> None:
    out = scrub_row({"id": "root", "title": f"Rotate {GHP}", "outcome": "partial"})
    assert set(out) == {"id", "title", "outcome"}
    assert GHP not in out["title"]


def test_read_path_and_rescrub_share_one_definition() -> None:
    row = stored("0")
    scrubbed, hits = scrub_stored_digest(row)
    assert scrub_row(row) == scrubbed
    assert hits == 9  # eight text fields plus one structural artifact path


# ---------------------------------------------------------------- missing_reason


class UndefinedTableError(Exception):
    """Stands in for asyncpg's ``UndefinedTableError`` (matched by name)."""


class _ReasonRepo(TelemetrySessionDigestRepository):
    """``missing_reason`` over a canned flag row (or a raised error), no database."""

    def __init__(self, row: dict[str, object] | None = None, error: Exception | None = None):
        self.row = row
        self.error = error
        self.calls: list[tuple[str, tuple]] = []

    async def _execute(self, query, args=()):  # type: ignore[override]
        self.calls.append((query, args))
        if self.error is not None:
            raise self.error
        return [] if self.row is None else [self.row]


def flags(**kw: bool) -> dict[str, object]:
    base = {
        "projected": True,
        "excluded": False,
        "has_human": True,
        "job_ran": True,
        "gave_up": False,
        "member_blocked": False,
    }
    return {**base, **kw}


@pytest.mark.parametrize(
    ("row", "generation_enabled", "reason"),
    [
        # Headless / subagent root: never, whatever the switch says.
        (flags(excluded=True), True, "not_digestible"),
        (flags(excluded=True, job_ran=False), False, "not_digestible"),
        # Projected, but no human prompt anywhere in the family.
        (flags(has_human=False), True, "not_digestible"),
        # Not projected yet: no human unit is not evidence of anything.
        (flags(projected=False, has_human=False), True, "pending"),
        # Generation off here and nothing has ever written a digest.
        (flags(job_ran=False), False, "disabled"),
        # Generation off in this process, but the worker has run: pending.
        (flags(job_ran=True), False, "pending"),
        # Generation on: pending even before the first run.
        (flags(job_ran=False), True, "pending"),
        # The job gave up on the family (MAX_ATTEMPTS, no activity since).
        (flags(gave_up=True), True, "failed"),
        (flags(gave_up=True), False, "failed"),
        # A member's projection failed past the L1 cap: never digested.
        (flags(member_blocked=True), True, "failed"),
        # Never digestible wins over failed; disabled wins when nothing ever ran.
        (flags(excluded=True, gave_up=True), True, "not_digestible"),
        (flags(job_ran=False, member_blocked=True), False, "disabled"),
        # No row at all (should not happen): the safe default for the switch.
        (None, True, "pending"),
        (None, False, "disabled"),
    ],
)
async def test_missing_reason_maps_the_flags(
    row: dict[str, object] | None, generation_enabled: bool, reason: str
) -> None:
    repo = _ReasonRepo(row)
    assert await repo.missing_reason("s1", generation_enabled=generation_enabled) == reason
    ((_, args),) = repo.calls
    assert args[0] == args[1] == "s1"
    assert args[2] == args[3] == list(EXCLUDED_CLASSES)
    assert args[4] == MAX_ATTEMPTS and args[5] == L1_MAX_ATTEMPTS
    assert args[6] == STATE_LAST_RUN


@pytest.mark.parametrize("error", [RuntimeError("boom"), UndefinedTableError("no relation")])
@pytest.mark.parametrize(("generation_enabled", "reason"), [(True, "pending"), (False, "disabled")])
async def test_missing_reason_falls_back_on_any_error(
    error: Exception, generation_enabled: bool, reason: str
) -> None:
    repo = _ReasonRepo(error=error)
    assert await repo.missing_reason("s1", generation_enabled=generation_enabled) == reason


def test_the_missing_reason_query_binds_one_value_per_placeholder() -> None:
    from neura.db.repositories.telemetry_session_digest_repo import _MISSING_REASON_SQL

    assert _MISSING_REASON_SQL.count("%s") == 7
    # The job's give-up rule: the attempt cap, unless there was activity since.
    assert "ds.attempts >= %s" in _MISSING_REASON_SQL
    assert "> ds.last_attempt_at" in _MISSING_REASON_SQL
    assert "fs.last_error IS NOT NULL AND fs.attempts >= %s" in _MISSING_REASON_SQL


# ---------------------------------------------------------------- get_for_session / titles_for


class _RowsRepo(TelemetrySessionDigestRepository):
    """``_execute`` returns canned rows (or raises), no database."""

    def __init__(self, rows: list[dict[str, object]] | None = None, error: Exception | None = None):
        self.rows = rows or []
        self.error = error
        self.calls: list[tuple[str, tuple]] = []

    async def _execute(self, query, args=()):  # type: ignore[override]
        self.calls.append((query, args))
        if self.error is not None:
            raise self.error
        return self.rows


async def test_get_for_session_is_none_before_025_is_applied() -> None:
    repo = _RowsRepo(error=UndefinedTableError('relation "telemetry_session_digests" missing'))
    assert await repo.get_for_session("s1") is None


async def test_get_for_session_raises_any_other_error() -> None:
    repo = _RowsRepo(error=RuntimeError("connection reset"))
    with pytest.raises(RuntimeError):
        await repo.get_for_session("s1")


async def test_get_for_session_is_none_without_a_row() -> None:
    repo = _RowsRepo([])
    assert await repo.get_for_session("s1") is None
    ((_, args),) = repo.calls
    assert args == ("s1", "s1")


async def test_get_for_session_re_redacts_a_stale_row() -> None:
    repo = _RowsRepo([stored("0")])
    row = await repo.get_for_session("s1")
    assert row is not None
    assert GHP not in json.dumps(row, ensure_ascii=False)
    assert isinstance(row["decisions"], list)


@pytest.mark.parametrize("ids", [[], [None], [""], [None, ""]])
async def test_titles_for_issues_no_query_without_ids(ids: list) -> None:
    repo = _RowsRepo(error=AssertionError("must not query"))
    assert await repo.titles_for(ids) == {}
    assert repo.calls == []


@pytest.mark.parametrize("error", [RuntimeError("boom"), UndefinedTableError("no relation")])
async def test_titles_for_never_raises(error: Exception) -> None:
    repo = _RowsRepo(error=error)
    assert await repo.titles_for(["s1"]) == {}


async def test_titles_for_scrubs_a_stale_title_and_dedupes_ids() -> None:
    repo = _RowsRepo(
        [
            {"id": "s1", "title": f"Rotate {GHP}", "outcome": "shipped", "redaction_version": "0"},
            {
                "id": "s2",
                "title": "Fix the head",
                "outcome": "partial",
                "redaction_version": REDACTION_VERSION,
            },
        ]
    )
    out = await repo.titles_for(["s2", "s1", "s1", None])
    assert set(out) == {"s1", "s2"}
    assert GHP not in out["s1"]["title"] and "[REDACTED:" in out["s1"]["title"]
    assert out["s2"] == {"title": "Fix the head", "outcome": "partial"}
    ((_, args),) = repo.calls
    assert args == (["s1", "s2"],)
