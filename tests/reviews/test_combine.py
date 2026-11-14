"""Carrying held findings to a newer head, and the combined document (``neura.reviews.combine``)."""

from __future__ import annotations

import copy
import subprocess
from pathlib import Path

import pytest

from neura.reviews import combine as cb
from neura.reviews.fingerprint import fingerprint
from neura.reviews.validation import review_errors
from tests.reviews.helpers import finding, review_doc

PATH = "apps/api/src/app/workers/temporal/__init__.py"
CODE = "    redis_url = config.services.cache"


def _held(start: int = 41, end: int = 41, **anchor) -> dict:
    f = finding(0, start_line=start, end_line=end, **anchor)
    f["fingerprint"] = fingerprint(f)
    return f


def _file_with_code_at(line: int, total: int = 80) -> str:
    lines = [f"line {i}" for i in range(1, total + 1)]
    lines[line - 1] = CODE
    return "\n".join(lines) + "\n"


def _reader(text: str | None):
    return lambda path: text if path == PATH else None


# ----------------------------------------------------------------- diff parsing


def test_parse_unified_zero_reads_hunks_deletions_and_new_files() -> None:
    text = (
        f"diff --git a/{PATH} b/{PATH}\n"
        "index 1..2 100644\n"
        f"--- a/{PATH}\n+++ b/{PATH}\n"
        "@@ -10,2 +10,5 @@ def f():\n+x\n"
        "@@ -50 +53,0 @@\n-y\n"
        "diff --git a/gone.py b/gone.py\ndeleted file mode 100644\n"
        "--- a/gone.py\n+++ /dev/null\n@@ -1,3 +0,0 @@\n"
        "diff --git a/new.py b/new.py\nnew file mode 100644\n"
        "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1,2 @@\n"
    )
    delta = cb.parse_unified_zero(text)
    assert delta[PATH].hunks == [cb.Hunk(10, 2, 10, 5), cb.Hunk(50, 1, 53, 0)]
    assert delta["gone.py"].deleted
    assert "new.py" not in delta


@pytest.mark.parametrize(
    ("hunks", "span", "expected"),
    [
        ([cb.Hunk(10, 2, 10, 5)], (41, 41), (44, 44)),  # 3 lines added above
        ([cb.Hunk(10, 4, 9, 0)], (41, 42), (37, 38)),  # 4 lines removed above
        ([cb.Hunk(60, 1, 60, 3)], (41, 41), (41, 41)),  # change below
        ([cb.Hunk(41, 1, 41, 1)], (41, 41), None),  # the anchored line changed
        ([cb.Hunk(39, 5, 39, 2)], (41, 41), None),  # a hunk covers it
        ([cb.Hunk(41, 0, 42, 2)], (40, 43), None),  # insertion inside the span
        ([cb.Hunk(43, 0, 44, 2)], (40, 43), (40, 43)),  # insertion right after the span
        ([cb.Hunk(39, 0, 40, 2)], (40, 43), (42, 45)),  # insertion right before it
        ([cb.Hunk(0, 0, 1, 3)], (5, 5), (8, 8)),  # insertion at the top of the file
    ],
)
def test_shift_span(hunks, span, expected) -> None:
    assert cb.shift_span(*span, cb.FileDelta(hunks=hunks)) == expected


# ----------------------------------------------------------------- carry forward


def test_untouched_file_keeps_the_finding_as_it_was() -> None:
    held = _held()
    report = cb.carry_forward([held], {}, _reader(_file_with_code_at(41)))
    assert report.kept == [held] and report.dropped == []


def test_lines_above_shift_the_anchor_and_keep_the_fingerprint() -> None:
    held = _held()
    delta = {PATH: cb.FileDelta(hunks=[cb.Hunk(10, 0, 11, 3)])}
    report = cb.carry_forward([held], delta, _reader(_file_with_code_at(44)))
    (kept,) = report.kept
    assert (kept["anchor"]["start_line"], kept["anchor"]["end_line"]) == (44, 44)
    assert fingerprint(kept) == held["fingerprint"]


@pytest.mark.parametrize(
    ("delta", "text", "reason"),
    [
        ({PATH: cb.FileDelta(hunks=[cb.Hunk(41, 1, 41, 1)])}, None, "code_changed"),
        ({PATH: cb.FileDelta(deleted=True)}, None, "file_removed"),
        ({}, _file_with_code_at(30), "anchor_code_missing"),
        ({}, None, "anchor_code_missing"),
    ],
)
def test_changed_code_drops_the_finding(delta, text, reason) -> None:
    report = cb.carry_forward([_held()], delta, _reader(text))
    assert report.kept == []
    assert report.dropped[0]["reason"] == reason
    assert report.dropped[0]["fingerprint"] == _held()["fingerprint"]


def test_a_finding_the_newer_review_restated_is_left_to_the_newer_copy() -> None:
    held = _held()
    newer = copy.deepcopy(held)
    newer["mechanism_key"] = newer["mechanism_key"] + "-again"  # drifted fingerprint
    newer["fingerprint"] = fingerprint(newer)
    report = cb.carry_forward([held], {}, _reader(_file_with_code_at(41)), newer=[newer])
    assert report.kept == [] and report.dropped[0]["reason"] == "restated_by_newer_review"

    same = cb.carry_forward([held], {}, _reader(_file_with_code_at(41)), newer=[held])
    assert same.dropped[0]["reason"] == "restated_by_newer_review"


def test_left_side_findings_follow_the_base() -> None:
    held = _held(side="LEFT")
    assert cb.carry_forward([held], {PATH: cb.FileDelta(deleted=True)}, _reader(None)).kept
    moved = cb.carry_forward([held], {}, _reader(None), same_base=False)
    assert moved.dropped[0]["reason"] == "base_moved"


# ----------------------------------------------------------------- combined document


def test_combined_document_is_a_valid_review_on_the_newest_head() -> None:
    held_doc = review_doc(run_id="run-ensemble", head_sha="c" * 40, number=7)
    newest = review_doc(run_id="run-follow", head_sha="d" * 40, number=7, findings=[])
    newest["coverage"] = [{"path": "other.py", "status": "reviewed", "reason": None}]
    report = cb.CarryReport(kept=list(held_doc["findings"]))
    report.drop(
        {"fingerprint": "f" * 16, "title": "Gone", "anchor": {"path": "x.py"}}, "code_changed"
    )
    doc = cb.combined_document(
        newest, [cb.HeldPart("r1", held_doc, report)], run_id="run-follow.combined"
    )
    assert review_errors(doc) == []
    assert doc["head_sha"] == "d" * 40 and doc["run_id"] == "run-follow.combined"
    assert [f["id"] for f in doc["findings"]] == [
        f"f-run-follow.combined-{n}" for n in range(1, len(held_doc["findings"]) + 1)
    ]
    assert {f["fingerprint"] for f in doc["findings"]} == {
        f["fingerprint"] for f in held_doc["findings"]
    }
    paths = [c["path"] for c in doc["coverage"]]
    assert "other.py" in paths and PATH in paths
    assert "Gone" in doc["summary"] and "code changed" in doc["summary"]
    assert "`cccccccccccc`" in doc["summary"] and "`dddddddddddd`" in doc["summary"]


def test_combined_document_keeps_one_copy_and_turns_degraded_when_a_part_was() -> None:
    held_doc = review_doc(run_id="run-e", head_sha="c" * 40)
    held_doc["status"], held_doc["status_reason"] = "degraded", "timeout"
    newest = review_doc(run_id="run-f", head_sha="d" * 40)
    report = cb.CarryReport(kept=list(held_doc["findings"]))
    doc = cb.combined_document(newest, [cb.HeldPart("r1", held_doc, report)], run_id="run-f.c")
    assert len(doc["findings"]) == len(newest["findings"])
    assert doc["status"] == "degraded" and doc["status_reason"] == "timeout"
    assert review_errors(doc) == []


def test_combined_summary_is_capped() -> None:
    held_doc = review_doc(run_id="run-e", head_sha="c" * 40)
    held_doc["summary"] = "x" * 19_000
    newest = review_doc(run_id="run-f", head_sha="d" * 40)
    newest["summary"] = "y" * 19_000
    doc = cb.combined_document(
        newest, [cb.HeldPart("r1", held_doc, cb.CarryReport())], run_id="run-f.c"
    )
    assert len(doc["summary"]) <= cb.SUMMARY_MAX and review_errors(doc) == []


# ----------------------------------------------------------------- git helpers


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return out.stdout.strip()


def test_git_helpers_on_a_real_repository(tmp_path: Path) -> None:
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    target = repo / PATH
    target.parent.mkdir(parents=True)
    target.write_text(_file_with_code_at(41))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "held head")
    held_head = _git(repo, "rev-parse", "HEAD")
    lines = target.read_text().splitlines()
    target.write_text("\n".join(["new 1", "new 2", *lines]) + "\n")
    _git(repo, "commit", "-q", "-am", "newer push")
    new_head = _git(repo, "rev-parse", "HEAD")

    assert cb.is_ancestor(repo, held_head, new_head)
    assert not cb.is_ancestor(repo, new_head, held_head)
    delta = cb.git_delta(repo, held_head, new_head)
    report = cb.carry_forward([_held()], delta, cb.git_reader(repo, new_head))
    assert [f["anchor"]["start_line"] for f in report.kept] == [43]
    assert cb.git_reader(repo, new_head)("missing.py") is None
