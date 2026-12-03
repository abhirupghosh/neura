"""The worker packs with the image's baked inputs, requires them, and records what it used."""

from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from neura.reviews import runner_bridge as rb
from tests.reviews.helpers import make_review_inputs


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return out.stdout.strip()


@pytest.fixture
def local_mirror(tmp_path: Path, monkeypatch) -> tuple[str, str]:
    work = tmp_path / "src"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "t@example.com")
    _git(work, "config", "user.name", "t")
    (work / "app.py").write_text("def f(x):\n    return x\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "base")
    base = _git(work, "rev-parse", "HEAD")
    (work / "app.py").write_text("def f(x):\n    return x.y\n")
    _git(work, "commit", "-q", "-am", "head")
    head = _git(work, "rev-parse", "HEAD")
    real = rb.fetch_mirror
    monkeypatch.setattr(
        rb,
        "fetch_mirror",
        lambda repo, token, dest, refs, *, url=None: real(repo, token, dest, refs, url=str(work)),
    )
    return base, head


async def _token(installation_id: int, repo: str) -> str:
    return "unused"


async def _prepare(bridge: rb.RunnerBridge, repo: str, base: str, head: str):
    return await bridge.prepare_review(
        job_id=str(uuid.uuid4()),
        repo=repo,
        pr_number=3,
        base_sha=base,
        head_sha=head,
        installation_id=1,
    )


# ------------------------------------------------------------------ flags


def test_flags_name_every_input_and_require_the_ones_present(tmp_path: Path) -> None:
    make_review_inputs(tmp_path)
    kb, taxonomy = tmp_path / "codebase-knowledge", tmp_path / rb.TAXONOMY_REL
    common = ["--kb-root", str(kb), "--taxonomy", str(taxonomy), "--no-corpus", "--no-themes"]
    assert rb.pack_input_args("acme/widget", tmp_path) == [
        *common,
        "--require",
        "taxonomy",
        "--require",
        "kb",
    ]
    # A repo the KB has no folder for is reviewed without KB sections, not refused.
    assert rb.pack_input_args("acme/other", tmp_path) == [*common, "--require", "taxonomy"]


def test_a_missing_kb_checkout_or_taxonomy_is_refused(tmp_path: Path) -> None:
    with pytest.raises(rb.PackInputsMissingError, match="knowledge base checkout missing"):
        rb.pack_input_args("acme/widget", tmp_path)
    make_review_inputs(tmp_path)
    (tmp_path / rb.TAXONOMY_REL).unlink()
    with pytest.raises(rb.PackInputsMissingError, match="taxonomy missing"):
        rb.pack_input_args("acme/widget", tmp_path)


def test_the_default_root_is_the_image_path_unless_overridden(monkeypatch) -> None:
    monkeypatch.delenv(rb.REVIEW_INPUTS_ENV, raising=False)
    assert rb.default_review_inputs() == Path("/app/review-inputs")
    monkeypatch.setenv(rb.REVIEW_INPUTS_ENV, "/elsewhere")
    assert rb.RunnerBridge().review_inputs == Path("/elsewhere")


def test_the_dockerfile_bakes_the_inputs_where_the_worker_reads_them() -> None:
    root = Path(__file__).resolve().parents[2]
    dockerfile = (root / "Dockerfile").read_text()
    runtime = dockerfile.split("# ---- runtime:")[1]
    assert f"RUN neura-fetch-review-inputs {rb.DEFAULT_REVIEW_INPUTS}" in dockerfile
    assert f"NEURA_REVIEW_INPUTS={rb.DEFAULT_REVIEW_INPUTS}" in runtime
    assert f"NEURA_REVIEW_TAXONOMY={rb.DEFAULT_REVIEW_INPUTS / rb.TAXONOMY_REL}" in runtime
    script = (root / "scripts/fetch-review-inputs.sh").read_text()
    assert '"$out/review-corpus/$TAXONOMY"' in script
    assert "TAXONOMY=taxonomy/taxonomy.json" in script


# ------------------------------------------------------- the real packer


def _real_packer() -> None:
    pytest.importorskip("neura_review.packer")
    from neura_review.packer import pack

    if not hasattr(pack, "input_states"):
        pytest.skip("this neura-review has no pack input provenance")


@pytest.mark.asyncio
async def test_the_pack_uses_the_kb_and_taxonomy_and_records_them(
    tmp_path, local_mirror, review_inputs_root
) -> None:
    _real_packer()
    base, head = local_mirror
    bridge = rb.RunnerBridge(
        token_provider=_token, scratch_root=tmp_path / "s", reviewer_override="claude"
    )
    prepared = await _prepare(bridge, "acme/widget", base, head)
    try:
        inputs = prepared.pack_inputs["inputs"]
        kb_commit = _git(review_inputs_root / "codebase-knowledge", "rev-parse", "HEAD")
        assert inputs["kb"] == {
            "state": "used",
            "path": str(review_inputs_root / "codebase-knowledge"),
            "reason": None,
            "commit": kb_commit,
        }
        assert inputs["taxonomy"]["state"] == "used"
        disabled = {"bugs": "--no-corpus", "split": "--no-corpus", "themes": "--no-themes"}
        for name, flag in disabled.items():
            reason = f"disabled by {flag}"
            assert inputs[name] == {"state": "disabled", "path": None, "reason": reason}
        assert prepared.pack_inputs["pins"]["codebase-knowledge"] == kb_commit
        pack = (prepared.job.pack_dir / "context-pack.md").read_text()
        assert "The f function" in pack  # the KB section that references app.py
        manifest = json.loads((prepared.job.pack_dir / rb.PACK_MANIFEST).read_text())
        assert manifest["kb"]["enabled"] is True
    finally:
        prepared.cleanup()


@pytest.mark.asyncio
async def test_a_repo_without_a_kb_folder_is_packed_and_recorded_absent(
    tmp_path, local_mirror, review_inputs_root
) -> None:
    _real_packer()
    base, head = local_mirror
    bridge = rb.RunnerBridge(
        token_provider=_token, scratch_root=tmp_path / "s", reviewer_override="claude"
    )
    prepared = await _prepare(bridge, "acme/uncovered", base, head)
    try:
        kb = prepared.pack_inputs["inputs"]["kb"]
        assert kb["state"] == "absent" and kb["reason"] == "no KB folder for this codebase"
        assert prepared.pack_inputs["inputs"]["taxonomy"]["state"] == "used"
    finally:
        prepared.cleanup()


def _fake_python(tmp_path: Path, stderr: str, code: int = 2) -> str:
    script = tmp_path / "fake-python"
    body = f"import sys\nsys.stderr.write({stderr!r})\nsys.exit({code})\n"
    script.write_text(f"#!{sys.executable}\n{body}")
    script.chmod(0o755)
    return str(script)


@pytest.mark.asyncio
async def test_a_required_input_the_packer_refuses_fails_the_prepare(
    tmp_path, local_mirror
) -> None:
    pytest.importorskip("neura_review.runner.job")
    base, head = local_mirror
    error = "error: required pack input not used: kb is absent at /x/widget (not found)"
    bridge = rb.RunnerBridge(
        token_provider=_token,
        scratch_root=tmp_path / "s",
        python=_fake_python(tmp_path, "note: something\n" + error + "\n"),
    )
    with pytest.raises(rb.PackInputsMissingError) as exc:
        await _prepare(bridge, "acme/widget", base, head)
    assert str(exc.value) == error
    assert list((tmp_path / "s").iterdir()) == []  # the scratch directory is removed


@pytest.mark.asyncio
async def test_other_packer_errors_surface_their_message(tmp_path, local_mirror) -> None:
    pytest.importorskip("neura_review.runner.job")
    base, head = local_mirror
    bridge = rb.RunnerBridge(
        token_provider=_token,
        scratch_root=tmp_path / "s",
        python=_fake_python(tmp_path, "error: taxonomy at /t is not valid JSON\n"),
    )
    with pytest.raises(rb.PackFailedError, match="not valid JSON"):
        await _prepare(bridge, "acme/widget", base, head)


def test_pack_inputs_are_none_without_a_provenance_manifest(tmp_path: Path) -> None:
    (tmp_path / rb.PACK_MANIFEST).write_text(json.dumps({"schema": "x"}))
    assert rb.read_pack_inputs(tmp_path, tmp_path) is None
    assert rb.read_pack_inputs(tmp_path / "missing", tmp_path) is None
    (tmp_path / rb.PACK_MANIFEST).write_text(json.dumps({"inputs": {"kb": {"state": "used"}}}))
    assert rb.read_pack_inputs(tmp_path, tmp_path) == {
        "inputs": {"kb": {"state": "used"}},
        "pins": None,
    }
