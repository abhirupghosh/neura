"""Retargets and rebases of a reviewed stacked PR (owner decision 3), over real git repos."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from neura.reviews import rebase as rb
from tests.reviews.git_stack import B, Stack, commit, edit, git


@pytest.fixture
def stack(tmp_path: Path) -> Stack:
    return Stack(tmp_path)


# ----------------------------------------------------------------- scope decisions


@pytest.mark.parametrize("merge", ["squash_parent", "merge_parent", "rebase_merge_parent"])
def test_a_retarget_after_the_parent_merged_reviews_nothing(stack: Stack, merge: str) -> None:
    new_base = getattr(stack, merge)()
    req = rb.ScopeRequest(stack.parent, stack.child, force=True)
    d = rb.decide_scope(stack.repo, req, new_base, stack.child)
    assert d.applies and d.reason == "retarget"
    assert d.files == () and d.skip == rb.NO_OWN_CHANGE


@pytest.mark.parametrize("merge", ["squash_parent", "rebase_merge_parent"])
def test_the_rebase_push_after_the_parent_merged_reviews_nothing(stack: Stack, merge: str) -> None:
    new_base = getattr(stack, merge)()
    head = stack.rebase_child_onto(new_base)
    d = rb.decide_scope(stack.repo, stack.prev, new_base, head)
    # The old head is not an ancestor of the rebased one (a non-ancestor since-SHA).
    assert d.applies and d.reason == "rebased" and not d.ancestor
    assert d.files == () and d.skip == rb.NO_OWN_CHANGE


def test_merge_commit_parent_then_merging_staging_in_is_base_moved(stack: Stack) -> None:
    new_base = stack.merge_parent()
    stack.checkout("staging")
    new_base = commit(stack.repo, "more staging", c__py=["c"])
    stack.checkout("child")
    git(stack.repo, "merge", "-q", "--no-ff", "-m", "merge staging", "staging")
    head = git(stack.repo, "rev-parse", "HEAD")
    d = rb.decide_scope(stack.repo, stack.prev, new_base, head)
    assert d.applies and d.reason == "base_moved" and d.ancestor
    assert d.files == ()


def test_a_rebase_that_changes_the_childs_own_code_reviews_that_file(stack: Stack) -> None:
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    head = commit(stack.repo, "fix during rebase", b__py=edit(stack.child_lines, 20, "b more"))
    d = rb.decide_scope(stack.repo, stack.prev, new_base, head)
    assert d.files == ("b.py",) and d.skip is None


def test_a_retarget_onto_a_branch_without_the_parent_reviews_the_new_code(stack: Stack) -> None:
    # Retargeted to staging while the parent is still unmerged: a.py's parent change is new to
    # this PR's diff and has not landed on the new base, so it is reviewed.
    d = rb.decide_scope(
        stack.repo, rb.ScopeRequest(stack.parent, stack.child, True), stack.base0, stack.child
    )
    assert d.files == ("a.py",)
    # The unmerged parent's code is new to this PR: a finding on it is kept, not dropped.
    doc = {"head_sha": stack.child, "findings": [_finding("a.py", 5, "a parent change", "fp")]}
    out, dropped = rb.filter_findings(stack.repo, doc, d)
    assert [f["fingerprint"] for f in out["findings"]] == ["fp"] and dropped == []


def test_a_plain_push_on_the_same_base_keeps_todays_review(stack: Stack) -> None:
    head = commit(stack.repo, "more", b__py=edit(stack.child_lines, 25, "b push"))
    d = rb.decide_scope(stack.repo, stack.prev, stack.parent, head)
    assert not d.applies and d.reason == "linear_push"


# ----------------------------------------------------------------- delta-only rounds (A9)


def _push(stack: Stack, **req) -> rb.ScopeRequest:
    return rb.ScopeRequest(stack.parent, stack.child, delta=True, **req)


def test_a_plain_push_narrows_to_the_files_whose_diff_changed(stack: Stack) -> None:
    head = commit(stack.repo, "add c", c__py=["c one", "c two"])
    d = rb.decide_scope(stack.repo, _push(stack), stack.parent, head)
    assert d.applies and d.reason == rb.PUSH and d.ancestor
    assert d.files == ("c.py",) and d.skip is None  # b.py's diff is the one reviewed before
    head = commit(stack.repo, "edit b", b__py=edit(stack.child_lines, 25, "b push"))
    d = rb.decide_scope(stack.repo, _push(stack), stack.parent, head)
    assert d.files == ("b.py", "c.py")


def test_a_plain_push_after_the_base_branch_moved_on_is_still_a_push(stack: Stack) -> None:
    # The base branch tip moves without being merged in: the merge base is unchanged.
    stack.checkout("parent")
    tip = commit(stack.repo, "parent moves on", a__py=edit(stack.parent_lines, 25, "a later"))
    stack.checkout("child")
    head = commit(stack.repo, "add c", c__py=["c one"])
    d = rb.decide_scope(stack.repo, _push(stack), tip, head)
    assert d.reason == rb.PUSH and d.files == ("c.py",)


def test_a_push_that_moves_an_identical_edit_is_still_reviewed(stack: Stack) -> None:
    # The same added line, first after line 25 and then after line 30: the PR diff's +/- lines
    # are identical, but the file changed, so the push must review it.
    lines = stack.child_lines
    first = commit(stack.repo, "insert", b__py=[*lines[:25], "inserted", *lines[25:]])
    moved = commit(stack.repo, "move it", b__py=[*lines[:30], "inserted", *lines[30:]])
    d = rb.decide_scope(
        stack.repo, rb.ScopeRequest(stack.parent, first, delta=True), stack.parent, moved
    )
    assert d.reason == rb.PUSH and d.files == ("b.py",) and d.skip is None


def test_a_push_that_only_flips_the_executable_bit_is_reviewed(stack: Stack) -> None:
    git(stack.repo, "update-index", "--chmod=+x", "b.py")
    git(stack.repo, "commit", "-q", "-m", "make b executable")
    head = git(stack.repo, "rev-parse", "HEAD")
    d = rb.decide_scope(stack.repo, _push(stack), stack.parent, head)
    assert d.reason == rb.PUSH and d.files == ("b.py",)


def test_a_plain_push_with_no_change_of_its_own_reviews_nothing(stack: Stack) -> None:
    git(stack.repo, "commit", "-q", "--allow-empty", "-m", "empty")
    head = git(stack.repo, "rev-parse", "HEAD")
    d = rb.decide_scope(stack.repo, _push(stack), stack.parent, head)
    assert d.applies and d.reason == rb.PUSH
    assert d.files == () and d.skip == rb.NO_OWN_CHANGE


def test_the_same_head_is_not_a_push(stack: Stack) -> None:
    d = rb.decide_scope(stack.repo, _push(stack), stack.parent, stack.child)
    assert not d.applies and d.reason == "linear_push"


def test_a_push_after_a_partial_review_adds_the_files_it_did_not_review(stack: Stack) -> None:
    head = commit(stack.repo, "add c", c__py=["c one"])
    # gone.py is no longer in the PR diff
    req = _push(stack, missed=("b.py", "gone.py"), covered=frozenset({"b.py", "gone.py"}))
    d = rb.decide_scope(stack.repo, req, stack.parent, head)
    assert d.files == ("b.py", "c.py") and d.missed == ("b.py",)
    assert d.record()["missed_count"] == 1


def test_a_partial_review_is_not_narrowed_after_a_rebase(stack: Stack) -> None:
    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)
    d = rb.decide_scope(stack.repo, _push(stack, missed=("b.py",)), new_base, head)
    assert not d.applies and d.reason == rb.BASELINE_DEGRADED


def test_a_partial_review_that_left_a_file_out_of_its_coverage_is_not_narrowed(
    stack: Stack,
) -> None:
    """coverage_failed can hide an output_check failure: a file with no coverage entry at all
    was not reviewed, so the push round must not treat it as reviewed before."""
    head = commit(stack.repo, "add c", c__py=["c one"])
    req = _push(stack, missed=("x.py",), covered=frozenset({"x.py"}))  # b.py is not listed
    d = rb.decide_scope(stack.repo, req, stack.parent, head)
    assert not d.applies and d.reason == rb.BASELINE_DEGRADED


def test_coverage_paths_lists_every_status() -> None:
    doc = {
        "coverage": [
            {"path": "a.py", "status": "reviewed"},
            {"path": "b.py", "status": "failed", "reason": "x"},
            {"status": "reviewed"},
        ]
    }
    assert rb.coverage_paths(doc) == frozenset({"a.py", "b.py"})
    assert rb.coverage_paths(None) == frozenset()


def test_a_push_keeps_findings_in_the_files_it_changed_and_drops_the_rest(stack: Stack) -> None:
    head = commit(stack.repo, "edit b", b__py=edit(stack.child_lines, 25, "b push"))
    d = rb.decide_scope(stack.repo, _push(stack), stack.parent, head)
    doc = {
        "head_sha": head,
        "findings": [
            _finding("b.py", 25, "b push", "fp-new"),
            _finding("b.py", 10, "b child change", "fp-own"),
            _finding("b.py", 2, "b line 2", "fp-base"),
            _finding("a.py", 5, "a parent change", "fp-outside"),
        ],
    }
    out, dropped = rb.filter_findings(stack.repo, doc, d, keep_base_code=False)
    # An unchanged line of a changed file stays: the push may have broken it.
    assert [f["fingerprint"] for f in out["findings"]] == ["fp-new", "fp-own", "fp-base"]
    assert {x["fingerprint"] for x in dropped} == {"fp-outside"}


def test_missed_files_reads_only_a_coverage_failed_review() -> None:
    cov = [
        {"path": "a.py", "status": "reviewed"},
        {"path": "b.py", "status": "failed", "reason": "over the shard ceiling"},
        {"path": "c.py", "status": "excluded", "reason": "generated"},
    ]
    doc = {"status_reason": "coverage_failed", "coverage": cov}
    assert rb.missed_files("degraded", doc) == ("b.py",)
    assert rb.missed_files("completed", doc) is None
    assert rb.missed_files("failed", doc) is None
    assert rb.missed_files("degraded", {**doc, "status_reason": "timeout"}) is None
    assert rb.missed_files("degraded", {**doc, "coverage": cov[:1]}) is None
    assert rb.missed_files("degraded", None) is None


def test_delta_rounds_flag_defaults_on() -> None:
    assert rb.delta_rounds_enabled({})
    assert rb.delta_rounds_enabled({"REVIEW_DELTA_ROUNDS": "on"})
    for off in ("off", "0", "false", "OFF "):
        assert not rb.delta_rounds_enabled({"REVIEW_DELTA_ROUNDS": off})


def test_the_push_summary_names_the_previous_head(stack: Stack) -> None:
    head = commit(stack.repo, "add c", c__py=["c one"])
    req = _push(stack, missed=("b.py",), covered=frozenset({"b.py"}))
    d = rb.decide_scope(stack.repo, req, stack.parent, head)
    summary = rb.scope_summary({"summary": "ok"}, d)["summary"]
    assert "Incremental review: reviewed the 2 file(s)" in summary
    assert f"`{stack.child[:12]}`" in summary and "did not get to (1)" in summary
    assert "Base change" not in summary


def test_the_push_scope_note_says_new_commits(tmp_path: Path) -> None:
    md = rb.scope_markdown("pack", ["c.py"], rb.PUSH)
    assert md.startswith("## 0. Review scope") and "New commits were pushed" in md
    assert "stacked on merged" not in md


def test_missing_previous_commits_fall_back_to_todays_review(stack: Stack) -> None:
    d = rb.decide_scope(
        stack.repo, rb.ScopeRequest("f" * 40, stack.child), stack.parent, stack.child
    )
    assert not d.applies and d.reason == "previous_state_unavailable"


def test_staging_moving_the_parents_file_reviews_it_but_drops_parent_line_findings(
    stack: Stack,
) -> None:
    new_base = stack.squash_parent()
    new_base = commit(stack.repo, "other work", a__py=edit(stack.parent_lines, 25, "a other"))
    # Not rebased: GitHub retargets the child to staging.
    req = rb.ScopeRequest(stack.parent, stack.child, force=True)
    d = rb.decide_scope(stack.repo, req, new_base, stack.child)
    assert d.files == ("a.py",)
    doc = {
        "head_sha": stack.child,
        "summary": "review",
        "findings": [
            _finding("a.py", 5, "a parent change", "fp-parent"),
            _finding("b.py", 10, "b child change", "fp-child"),
        ],
    }
    out, dropped = rb.filter_findings(stack.repo, doc, d)
    assert [f["fingerprint"] for f in out["findings"]] == []
    assert {x["fingerprint"] for x in dropped} == {"fp-parent", "fp-child"}
    assert "not raised again" in out["summary"]


def test_filter_keeps_findings_on_new_code_of_scoped_files(stack: Stack) -> None:
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    head = commit(stack.repo, "fix", b__py=edit(stack.child_lines, 20, "b more"))
    d = rb.decide_scope(stack.repo, stack.prev, new_base, head)
    doc = {
        "head_sha": head,
        "findings": [
            _finding("b.py", 20, "b more", "fp-new"),
            _finding("b.py", 10, "b child change", "fp-old-own"),
            _finding("b.py", 2, "b line 2", "fp-context"),
            _finding("a.py", 5, "a parent change", "fp-parent"),
        ],
    }
    out, dropped = rb.filter_findings(stack.repo, doc, d)
    assert [f["fingerprint"] for f in out["findings"]] == ["fp-new", "fp-old-own"]
    assert {x["fingerprint"] for x in dropped} == {"fp-context", "fp-parent"}


def _finding(path: str, line: int, code: str, fp: str) -> dict:
    return {
        "fingerprint": fp,
        "title": fp,
        "anchor": {
            "path": path,
            "start_line": line,
            "end_line": line,
            "side": "RIGHT",
            "existing_code": code,
        },
    }


# ----------------------------------------------------------------- stored findings


def test_reanchor_rows_shifts_rows_across_a_non_ancestor_rebase(stack: Stack) -> None:
    stack.checkout("staging")
    new_base = commit(stack.repo, "insert", b__py=["new 1", "new 2", *B])
    head = stack.rebase_child_onto(new_base)
    rows = [
        {
            "id": "r1",
            "fingerprint": "f1",
            "path": "b.py",
            "start_line": 10,
            "end_line": 10,
            "side": "RIGHT",
            "existing_code": "b child change",
        },
        {
            "id": "r2",
            "fingerprint": "f2",
            "path": "b.py",
            "start_line": 3,
            "end_line": 3,
            "side": "LEFT",
            "existing_code": "b line 3",
        },
        {
            "id": "r3",
            "fingerprint": "f3",
            "path": "b.py",
            "start_line": 1,
            "end_line": 1,
            "side": "RIGHT",
            "existing_code": "vanished",
        },
    ]
    report = rb.reanchor_rows(stack.repo, rows, stack.child, head)
    assert report.moved == [rb.RowMove("r1", 12, 12)]
    assert report.unchanged == 1 and report.lost == ["f3"]
    # A LEFT row is left as it is, never verified at the new head.
    assert report.verified == []


def test_reanchor_rows_is_a_no_op_for_the_same_head(stack: Stack) -> None:
    report = rb.reanchor_rows(stack.repo, [{"id": "r"}], stack.child, stack.child)
    assert report.moved == [] and report.unchanged == 1


# ----------------------------------------------------------------- pack and parsing


def _pack(root: Path, files=("a.py", "b.py")) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / rb.PACK_MANIFEST).write_text(
        json.dumps({"files": [{"path": p} for p in files], "diff": {"head": "x"}})
    )
    (root / rb.PACK_MD).write_text("# Context pack\n")


def test_restrict_pack_narrows_the_manifest_and_leaves_the_text_by_default(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("REVIEW_RESCOPE_NOTE", raising=False)
    _pack(tmp_path)
    assert rb.restrict_pack(tmp_path, ["b.py", "gone.py"], "rebased") == 1
    manifest = json.loads((tmp_path / rb.PACK_MANIFEST).read_text())
    assert manifest["files"] == [{"path": "b.py"}]
    # Nothing but the narrowed list reaches the pack (the decision is in the job result).
    assert "rescope" not in manifest and set(manifest) == {"files", "diff"}
    assert (tmp_path / rb.PACK_MD).read_text() == "# Context pack\n"  # unmeasured text off


def test_the_scope_note_is_behind_a_flag(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("REVIEW_RESCOPE_NOTE", "on")
    _pack(tmp_path)
    rb.restrict_pack(tmp_path, ["b.py"], "rebased")
    md = (tmp_path / rb.PACK_MD).read_text()
    assert md.startswith("## 0. Review scope") and "| 1 | `b.py` |" in md
    assert md.rstrip().endswith("# Context pack")


def test_every_ensemble_pass_pack_is_narrowed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("REVIEW_RESCOPE_NOTE", raising=False)
    _pack(tmp_path)
    for i in range(3):
        _pack(tmp_path / "ensemble" / str(i))
    assert rb.restrict_pack(tmp_path, ["b.py"], "retarget") == 1
    for d in [tmp_path, *(tmp_path / "ensemble" / str(i) for i in range(3))]:
        assert json.loads((d / rb.PACK_MANIFEST).read_text())["files"] == [{"path": "b.py"}]


def test_a_broken_pass_manifest_leaves_every_pack_untouched(tmp_path: Path) -> None:
    _pack(tmp_path)
    _pack(tmp_path / "ensemble" / "0")
    (tmp_path / "ensemble" / "1").mkdir(parents=True)
    (tmp_path / "ensemble" / "1" / rb.PACK_MANIFEST).write_text("{not json")
    before = (tmp_path / rb.PACK_MANIFEST).read_text()
    with pytest.raises(json.JSONDecodeError):
        rb.restrict_pack(tmp_path, ["b.py"], "rebased")
    assert (tmp_path / rb.PACK_MANIFEST).read_text() == before
    assert (
        len(json.loads((tmp_path / "ensemble" / "0" / rb.PACK_MANIFEST).read_text())["files"]) == 2
    )


def test_parse_patches_ignores_positions_and_context() -> None:
    one = "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -3 +3 @@\n-old\n+new\n"
    two = "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -30 +31 @@ ctx\n-old\n+new\n"
    assert rb.parse_patches(one)["x"].signature() == rb.parse_patches(two)["x"].signature()
    gone = (
        "diff --git a/y b/y\ndeleted file mode 100644\n--- a/y\n+++ /dev/null\n@@ -1 +0,0 @@\n-y\n"
    )
    assert rb.parse_patches(gone)["y"].lines == ["-y"]
    binary = (
        "diff --git a/i.png b/i.png\nindex 1..2 100644\nBinary files a/i.png and b/i.png differ\n"
    )
    assert rb.parse_patches(binary)["i.png"].binary


def test_retarget_job_keys() -> None:
    key = rb.retarget_dedupe_key("o/r", 3, "a" * 40, "b" * 40)
    assert rb.is_retarget_job({"dedupe_key": key})
    assert not rb.is_retarget_job({"dedupe_key": "review:o/r#3@" + "a" * 40})


def test_enabled_flag(monkeypatch) -> None:
    assert rb.enabled({})
    assert not rb.enabled({"REVIEW_RETARGET": "off"})


def test_parse_patches_keeps_content_lines_that_look_like_headers() -> None:
    text = (
        "diff --git a/x.sql b/x.sql\n--- a/x.sql\n+++ b/x.sql\n@@ -1 +1 @@\n"
        "--- a comment\n+++ counter\n"
    )
    patch = rb.parse_patches(text)
    assert list(patch) == ["x.sql"]
    assert patch["x.sql"].lines == ["--- a comment", "+++ counter"]


def test_a_changed_path_with_a_space_is_kept_in_scope(stack) -> None:
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    (stack.repo / "dir").mkdir()
    (stack.repo / "dir" / "a b.py").write_text("x = 1\n")
    git(stack.repo, "add", "-A")
    git(stack.repo, "commit", "-q", "-m", "spaced file")
    head = git(stack.repo, "rev-parse", "HEAD")
    d = rb.decide_scope(stack.repo, stack.prev, new_base, head)
    assert d.files == ("dir/a b.py",)


def test_noop_skips_keep_the_pr_reviewed() -> None:
    assert rb.is_noop_skip("skipped", rb.NO_OWN_CHANGE)
    assert not rb.is_noop_skip("skipped", "retarget_no_previous_review")
    assert rb.is_noop_skip("skipped", "retarget_previous_state_unavailable")
    assert rb.is_noop_skip("skipped", "retarget_rescope_failed")
    assert not rb.is_noop_skip("skipped", "retarget_base_unknown")
    assert not rb.is_noop_skip("skipped", "already_reviewed")
    assert not rb.is_noop_skip("failed", rb.NO_OWN_CHANGE)


def test_a_failed_write_restores_every_pack_file(tmp_path: Path, monkeypatch) -> None:
    _pack(tmp_path)
    _pack(tmp_path / "ensemble" / "0")
    before = {p: p.read_text() for p in tmp_path.rglob("*.json")}
    real = Path.write_text
    calls = {"n": 0}

    def flaky(self, text, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk full")
        return real(self, text, *a, **kw)

    monkeypatch.setattr(Path, "write_text", flaky)
    with pytest.raises(OSError):
        rb.restrict_pack(tmp_path, ["b.py"], "rebased", note=False)
    monkeypatch.setattr(Path, "write_text", real)
    assert {p: p.read_text() for p in tmp_path.rglob("*.json")} == before


def test_append_note_keeps_the_note_when_the_summary_is_full() -> None:
    from neura.reviews.combine import SUMMARY_MAX, append_note

    out = append_note("x" * SUMMARY_MAX, "the note")
    assert out.endswith("the note") and len(out) <= SUMMARY_MAX
    assert "[summary truncated]" in out


def test_keep_base_code_keeps_findings_on_an_open_parents_lines(stack: Stack) -> None:
    new_base = stack.squash_parent()
    new_base = commit(stack.repo, "other work", a__py=edit(stack.parent_lines, 25, "a other"))
    req = rb.ScopeRequest(stack.parent, stack.child, force=True)
    d = rb.decide_scope(stack.repo, req, new_base, stack.child)
    doc = {
        "head_sha": stack.child,
        "summary": "review",
        "findings": [_finding("a.py", 5, "a parent change", "fp-parent")],
    }
    out, dropped = rb.filter_findings(stack.repo, doc, d, keep_base_code=True)
    assert [f["fingerprint"] for f in out["findings"]] == ["fp-parent"] and dropped == []
