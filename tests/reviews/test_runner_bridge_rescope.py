"""``RunnerBridge.prepare_review`` with a rescope request (stacked PRs, decision 3): the real
mirror fetch over a local git stack, the packer stubbed."""

from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path

import pytest

from neura.reviews import rebase
from neura.reviews import runner_bridge as rb
from tests.reviews.git_stack import Stack, commit, edit

pytest.importorskip("neura_review.runner.job")


@pytest.fixture
def stack(tmp_path: Path) -> Stack:
    return Stack(tmp_path)


@pytest.fixture
def bridge(tmp_path, stack, monkeypatch):
    real_fetch = rb.fetch_mirror
    fetched: list[dict] = []

    def local_fetch(repo, token, dest, refs, *, url=None, optional_refs=()):
        fetched.append({"refs": list(refs), "optional": list(optional_refs)})
        return real_fetch(repo, token, dest, refs, url=str(stack.repo), optional_refs=optional_refs)

    monkeypatch.setattr(rb, "fetch_mirror", local_fetch)
    packs: list[list[str]] = []
    real_run = subprocess.run
    manifest_files: list[str] = []

    def fake_run(argv, *args, **kwargs):
        if "neura_review.packer" in argv:
            out = Path(argv[argv.index("--out") + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / "context-pack.md").write_text("# pack\n")
            (out / "context-pack.manifest.json").write_text(
                json.dumps({"files": [{"path": p} for p in manifest_files]})
            )
            packs.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, b"{}", b"")
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(rb.subprocess, "run", fake_run)

    async def token(installation_id, repo):
        return "unused"

    b = rb.RunnerBridge(token_provider=token, scratch_root=tmp_path / "scratch")
    b.fetched, b.packs, b.manifest_files = fetched, packs, manifest_files  # type: ignore[attr-defined]
    return b


async def _prepare(bridge, base: str, head: str, scope):
    return await bridge.prepare_review(
        job_id=str(uuid.uuid4()),
        repo="acme/widget",
        pr_number=7,
        base_sha=base,
        head_sha=head,
        installation_id=1,
        mode="incremental",
        scope=scope,
    )


async def test_no_own_change_skips_before_packing_and_fetches_the_previous_state(
    bridge, stack
) -> None:
    new_base = stack.squash_parent()
    scope = rebase.ScopeRequest(stack.parent, stack.child, force=True)
    prepared = await _prepare(bridge, new_base, stack.child, scope)
    try:
        assert prepared.skip == rebase.NO_OWN_CHANGE and prepared.job is None
        assert prepared.scope.reason == "retarget" and prepared.mirror is not None
        assert bridge.packs == []
        assert set(bridge.fetched[0]["optional"]) >= {stack.parent, stack.child}
    finally:
        prepared.cleanup()


async def test_a_scoped_pack_lists_only_the_changed_files(bridge, stack) -> None:
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    head = commit(stack.repo, "fix", b__py=edit(stack.child_lines, 20, "b more"))
    bridge.manifest_files.extend(["a.py", "b.py"])
    prepared = await _prepare(
        bridge, new_base, head, rebase.ScopeRequest(stack.parent, stack.child)
    )
    try:
        assert prepared.skip is None and prepared.scope.files == ("b.py",)
        manifest = json.loads((prepared.job.pack_dir / "context-pack.manifest.json").read_text())
        assert manifest["files"] == [{"path": "b.py"}]
        # The scope note is off by default (REVIEW_RESCOPE_NOTE): the text is the packer's.
        assert (prepared.job.pack_dir / "context-pack.md").read_text() == "# pack\n"
    finally:
        prepared.cleanup()


async def test_a_scope_the_pack_does_not_cover_skips_the_review(bridge, stack) -> None:
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    head = commit(stack.repo, "fix", b__py=edit(stack.child_lines, 20, "b more"))
    bridge.manifest_files.append("a.py")  # the packer excluded b.py (generated, say)
    prepared = await _prepare(
        bridge, new_base, head, rebase.ScopeRequest(stack.parent, stack.child)
    )
    try:
        assert prepared.skip == rebase.NO_OWN_CHANGE and prepared.job is None
        assert len(bridge.packs) == 1
    finally:
        prepared.cleanup()


async def test_a_linear_push_packs_the_whole_pr_as_today(bridge, stack) -> None:
    head = commit(stack.repo, "more", b__py=edit(stack.child_lines, 25, "b push"))
    bridge.manifest_files.append("b.py")
    prepared = await _prepare(
        bridge, stack.parent, head, rebase.ScopeRequest(stack.parent, stack.child)
    )
    try:
        assert prepared.skip is None and not prepared.scope.applies
        manifest = json.loads((prepared.job.pack_dir / "context-pack.manifest.json").read_text())
        assert "rescope" not in manifest
    finally:
        prepared.cleanup()


@pytest.mark.parametrize(
    "error",
    [
        subprocess.TimeoutExpired(["git", "diff"], 180),
        subprocess.CalledProcessError(128, ["git", "ls-tree"]),
        RuntimeError("boom"),
    ],
)
async def test_a_failing_scope_decision_falls_back_to_the_unscoped_review(
    bridge, stack, monkeypatch, error
) -> None:
    from neura.reviews import rebase as rebase_mod

    def boom(*a, **kw):
        raise error

    monkeypatch.setattr(rebase_mod, "decide_scope", boom)
    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)
    bridge.manifest_files.extend(["a.py", "b.py"])
    prepared = await _prepare(
        bridge, new_base, head, rebase.ScopeRequest(stack.parent, stack.child)
    )
    try:
        assert prepared.skip is None and prepared.job is not None
        assert (prepared.scope.applies, prepared.scope.reason) == (False, "rescope_failed")
        manifest = json.loads((prepared.job.pack_dir / "context-pack.manifest.json").read_text())
        assert len(manifest["files"]) == 2 and "rescope" not in manifest
    finally:
        prepared.cleanup()


async def test_a_failing_pack_narrowing_leaves_the_pack_whole(bridge, stack, monkeypatch) -> None:
    from neura.reviews import rebase as rebase_mod

    def boom(*a, **kw):
        raise ValueError("bad manifest")

    monkeypatch.setattr(rebase_mod, "restrict_pack", boom)
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    head = commit(stack.repo, "fix", b__py=edit(stack.child_lines, 20, "b more"))
    bridge.manifest_files.extend(["a.py", "b.py"])
    prepared = await _prepare(
        bridge, new_base, head, rebase.ScopeRequest(stack.parent, stack.child)
    )
    try:
        assert prepared.skip is None and prepared.scope.reason == "rescope_failed"
        manifest = json.loads((prepared.job.pack_dir / "context-pack.manifest.json").read_text())
        assert len(manifest["files"]) == 2
    finally:
        prepared.cleanup()


async def test_an_ensemble_pack_has_every_pass_narrowed(bridge, stack, monkeypatch) -> None:
    """A stacked staging child rebased under an ensemble policy: all pass packs are scoped."""
    real = rb.subprocess.run

    def with_passes(argv, *a, **kw):
        out = real(argv, *a, **kw)
        if "neura_review.packer" in argv:
            root = Path(argv[argv.index("--out") + 1])
            for i in range(2):
                d = root / "ensemble" / str(i)
                d.mkdir(parents=True, exist_ok=True)
                (d / "context-pack.md").write_text("# pass\n")
                (d / "context-pack.manifest.json").write_text(
                    json.dumps({"files": [{"path": "a.py"}, {"path": "b.py"}]})
                )
        return out

    monkeypatch.setattr(rb.subprocess, "run", with_passes)
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    head = commit(stack.repo, "fix", b__py=edit(stack.child_lines, 20, "b more"))
    bridge.manifest_files.extend(["a.py", "b.py"])
    prepared = await _prepare(
        bridge, new_base, head, rebase.ScopeRequest(stack.parent, stack.child)
    )
    try:
        for i in range(2):
            d = prepared.job.pack_dir / "ensemble" / str(i)
            assert json.loads((d / "context-pack.manifest.json").read_text())["files"] == [
                {"path": "b.py"}
            ]
    finally:
        prepared.cleanup()
