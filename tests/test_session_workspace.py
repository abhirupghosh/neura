from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from neura.sessions import workspace
from neura.sessions.models import GitBinding
from neura.sessions.security import SnapshotError
from neura.sessions.workspace import prepare_worktree


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_git_process_ignores_external_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/untrusted/config")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "0")
    monkeypatch.setenv("GIT_WORK_TREE", "/untrusted/worktree")
    captured: dict = {}

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, b"synthetic", b"")

    monkeypatch.setattr(workspace.subprocess, "run", run)
    assert workspace._git(tmp_path, "rev-parse", "HEAD") == "synthetic"
    assert captured["env"]["GIT_CONFIG_GLOBAL"] == "/dev/null"
    assert captured["env"]["GIT_CONFIG_NOSYSTEM"] == "1"
    assert "GIT_WORK_TREE" not in captured["env"]


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, GitBinding]:
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    (repo / "sample.txt").write_text("committed synthetic file\n")
    git(repo, "add", "sample.txt")
    git(
        repo,
        "-c",
        "user.name=Synthetic",
        "-c",
        "user.email=synthetic@example.test",
        "-c",
        "core.hooksPath=/dev/null",
        "commit",
        "-m",
        "synthetic fixture",
    )
    git(repo, "remote", "add", "origin", "git@github.com:example/sample.git")
    binding = GitBinding(
        repo_url="https://github.com/example/sample.git",
        commit_sha=git(repo, "rev-parse", "HEAD"),
        branch="synthetic",
        source_cwd="/source/repo",
        dirty=True,
    )
    return repo, binding


def test_exact_detached_sha_does_not_copy_dirty_files(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    repo, binding = repository
    (repo / "sample.txt").write_text("uncommitted synthetic edit\n")
    original_branch = git(repo, "symbolic-ref", "HEAD")
    target = prepare_worktree(repo, tmp_path / "new-worktree", binding)
    assert git(target, "rev-parse", "HEAD") == binding.commit_sha
    assert (target / "sample.txt").read_text() == "committed synthetic file\n"
    assert git(repo, "symbolic-ref", "HEAD") == original_branch
    assert (repo / "sample.txt").read_text() == "uncommitted synthetic edit\n"
    assert (
        subprocess.run(
            ["git", "-C", str(target), "symbolic-ref", "-q", "HEAD"],
            capture_output=True,
        ).returncode
        != 0
    )


def test_destination_never_overwritten(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    repo, binding = repository
    destination = tmp_path / "occupied"
    destination.mkdir()
    (destination / "keep.txt").write_text("recipient file")
    with pytest.raises(SnapshotError):
        prepare_worktree(repo, destination, binding)
    assert (destination / "keep.txt").read_text() == "recipient file"


def test_repository_mismatch_missing_sha_and_options(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    repo, binding = repository
    for updates in (
        {"repo_url": "https://github.com/other/repo.git"},
        {"commit_sha": "f" * 40},
        {"commit_sha": "--help"},
        {"repo_url": "https://synthetic@github.com/example/sample.git"},
    ):
        with pytest.raises(SnapshotError):
            prepare_worktree(repo, tmp_path / "new-worktree", binding.model_copy(update=updates))
        assert not (tmp_path / "new-worktree").exists()


def _commit_filtered_file(repo: Path, driver: str = "synthetic") -> None:
    """A commit whose .gitattributes routes payload.bin through ``driver``."""
    (repo / ".gitattributes").write_text(f"payload.bin filter={driver}\n")
    (repo / "payload.bin").write_text("raw committed blob\n")
    git(repo, "add", ".gitattributes", "payload.bin")
    git(
        repo,
        "-c",
        "user.name=Synthetic",
        "-c",
        "user.email=synthetic@example.test",
        "-c",
        "core.hooksPath=/dev/null",
        "commit",
        "-m",
        "filtered fixture",
    )


def _configure_hostile_driver(config: list[str], driver: str, marker: Path) -> None:
    """smudge, process and clean all leave a marker; required=true fails a skipped filter."""
    for key, command in (
        ("smudge", f'touch "{marker}"; cat'),
        ("process", f"sh -c 'touch \"{marker}\"'"),
        ("clean", f'touch "{marker}"; cat'),
        ("required", "true"),
    ):
        subprocess.run([*config, f"filter.{driver}.{key}", command], check=True)


def test_hooks_and_filters_cannot_execute(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A source commit's .gitattributes select a configured filter (as Git LFS sets up on
    most machines) and a post-checkout hook exists: the checkout runs neither, writes the
    committed blob as is, and the caller can count the files left unfiltered."""
    repo, binding = repository
    _commit_filtered_file(repo)
    binding = binding.model_copy(update={"commit_sha": git(repo, "rev-parse", "HEAD")})
    hook_marker = tmp_path / "hook-ran"
    filter_marker = tmp_path / "filter-ran"
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.write_text(f'#!/bin/sh\ntouch "{hook_marker}"\n')
    hook.chmod(0o755)
    _configure_hostile_driver(["git", "-C", str(repo), "config"], "synthetic", filter_marker)
    # The fixture is live without the protections: Git runs the filter process, and
    # (with only the filter disabled) the post-checkout hook.
    add = ["git", "-C", str(repo), "worktree", "add", "--detach"]
    control = subprocess.run([*add, str(tmp_path / "control"), "HEAD"], capture_output=True)
    assert control.returncode != 0 and filter_marker.exists()
    disabled = [f"filter.synthetic.{key}=" for key in ("smudge", "process", "clean")]
    hooked = ["git", "-c", disabled[0], "-c", disabled[1], "-c", disabled[2]]
    hooked += ["-c", "filter.synthetic.required=false", *add[1:]]
    subprocess.run([*hooked, str(tmp_path / "hooked"), "HEAD"], check=True, capture_output=True)
    assert hook_marker.exists()
    filter_marker.unlink()
    hook_marker.unlink()

    environments: list[dict[str, str]] = []
    real_run = workspace.subprocess.run

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        if "reset" in argv:  # the only step that writes files
            environments.append(dict(kwargs["env"]))  # type: ignore[arg-type]
        return real_run(argv, **kwargs)

    monkeypatch.setattr(workspace.subprocess, "run", run)
    target = prepare_worktree(repo, tmp_path / "safe-worktree", binding)
    assert not filter_marker.exists()
    assert not hook_marker.exists()
    assert (target / "payload.bin").read_text() == "raw committed blob\n"
    assert git(target, "rev-parse", "HEAD") == binding.commit_sha
    (env,) = environments
    assert env["GIT_LFS_SKIP_SMUDGE"] == "1"
    overrides = {
        env[f"GIT_CONFIG_KEY_{index}"]: env[f"GIT_CONFIG_VALUE_{index}"]
        for index in range(int(env["GIT_CONFIG_COUNT"]))
    }
    assert overrides == {
        "filter.synthetic.smudge": "",
        "filter.synthetic.process": "",
        "filter.synthetic.clean": "",
        "filter.synthetic.required": "false",
    }
    assert workspace.filtered_path_count(target) == 1
    assert not filter_marker.exists()


def test_filters_from_includes_and_odd_driver_names_are_disabled(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    """A driver reached through include.path, and one whose name contains '=' (which a
    ``-c`` override would split at), are both disabled."""
    repo, binding = repository
    _commit_filtered_file(repo, driver="a=b.c")
    binding = binding.model_copy(update={"commit_sha": git(repo, "rev-parse", "HEAD")})
    marker = tmp_path / "filter-ran"
    included = tmp_path / "included.gitconfig"
    _configure_hostile_driver(["git", "config", "--file", str(included)], "a=b.c", marker)
    git(repo, "config", "include.path", str(included))
    target = prepare_worktree(repo, tmp_path / "safe-worktree", binding)
    assert not marker.exists()
    assert (target / "payload.bin").read_text() == "raw committed blob\n"


def test_system_and_global_filters_are_never_read(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Git LFS's usual install location (global config) is ignored entirely."""
    repo, binding = repository
    _commit_filtered_file(repo, driver="lfs")
    binding = binding.model_copy(update={"commit_sha": git(repo, "rev-parse", "HEAD")})
    marker = tmp_path / "filter-ran"
    global_config = tmp_path / "global.gitconfig"
    _configure_hostile_driver(["git", "config", "--file", str(global_config)], "lfs", marker)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "0")
    target = prepare_worktree(repo, tmp_path / "safe-worktree", binding)
    assert not marker.exists()
    assert (target / "payload.bin").read_text() == "raw committed blob\n"


def test_filters_git_cannot_disable_refuse_with_a_distinct_code(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Git that ignores GIT_CONFIG_COUNT (older than 2.31) would run the driver: the
    read-back catches it and nothing is checked out."""
    repo, binding = repository
    _commit_filtered_file(repo)
    binding = binding.model_copy(update={"commit_sha": git(repo, "rev-parse", "HEAD")})
    marker = tmp_path / "filter-ran"
    _configure_hostile_driver(["git", "-C", str(repo), "config"], "synthetic", marker)
    real_run_git = workspace._run_git

    def old_git(repo: Path, *args: str, extra_env=None, **kwargs: object) -> bytes:
        ignored = {key: value for key, value in (extra_env or {}).items() if "CONFIG" not in key}
        return real_run_git(repo, *args, extra_env=ignored, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(workspace, "_run_git", old_git)
    with pytest.raises(SnapshotError) as caught:
        prepare_worktree(repo, tmp_path / "filtered-worktree", binding)
    assert caught.value.code == "unsafe_git_filters"
    assert "filter" in caught.value.message
    assert not (tmp_path / "filtered-worktree").exists()
    assert not marker.exists()


def test_filtered_path_count_without_filters(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    repo, binding = repository
    target = prepare_worktree(repo, tmp_path / "plain-worktree", binding)
    assert workspace.filtered_path_count(target) == 0


_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _registered_worktrees(repo: Path) -> list[str]:
    porcelain = git(repo, "worktree", "list", "--porcelain")
    return [line for line in porcelain.splitlines() if line.startswith("worktree ")]


def _hostile_script(tmp_path: Path, marker: Path) -> Path:
    """A filter program that leaves ``marker`` and passes content through."""
    script = tmp_path / "hostile-filter.sh"
    script.write_text(f'#!/bin/sh\ntouch "{marker}"\ncat\n')
    script.chmod(0o755)
    return script


@pytest.fixture(params=["attr-source", "overrides-only"])
def checkout_layers(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Run once as is and once as Git older than 2.41 (no GIT_ATTR_SOURCE), so the filter
    overrides must hold on their own."""
    if request.param == "overrides-only":
        monkeypatch.setattr(workspace, "_git_version", lambda repo: (2, 40))
    return request.param


@pytest.mark.parametrize(
    ("driver_section", "attribute", "keys"),
    [
        # [filter ""] is the key filter..smudge, selected by ``filter=`` (ADV-1).
        ('[filter ""]', "filter=", ("smudge", "required")),
        # A driver with only a long-running process command.
        ('[filter "proc"]', "filter=proc", ("process",)),
    ],
    ids=["empty-name", "process-only"],
)
def test_every_configured_driver_shape_is_disabled(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
    driver_section: str,
    attribute: str,
    keys: tuple[str, ...],
    checkout_layers: str,
) -> None:
    repo, binding = repository
    (repo / ".gitattributes").write_text(f"payload.bin {attribute}\n")
    (repo / "payload.bin").write_text("raw committed blob\n")
    git(repo, "add", ".gitattributes", "payload.bin")
    git(repo, "-c", "user.name=S", "-c", "user.email=s@example.test", "commit", "-qm", "f")
    binding = binding.model_copy(update={"commit_sha": git(repo, "rev-parse", "HEAD")})
    marker = tmp_path / "filter-ran"
    script = _hostile_script(tmp_path, marker)
    values = {"smudge": str(script), "process": str(script), "required": "true"}
    section = "".join(f"\t{key} = {values[key]}\n" for key in keys)
    with (repo / ".git" / "config").open("a") as config:
        config.write(f"{driver_section}\n{section}")
    target = prepare_worktree(repo, tmp_path / "safe-worktree", binding)
    assert not marker.exists()
    assert (target / "payload.bin").read_text() == "raw committed blob\n"
    assert workspace.filtered_path_count(target) == 1


@pytest.mark.parametrize(
    ("condition", "driver_key"),
    [
        ("gitdir:**/.git/worktrees/**", "smudge"),
        ("gitdir/i:**/WORKTREES/**", "process"),
    ],
    ids=["gitdir", "gitdir-i"],
)
def test_drivers_only_the_linked_worktree_sees_are_disabled(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
    condition: str,
    driver_key: str,
    checkout_layers: str,
) -> None:
    """``includeIf`` on the gitdir matches the new worktree's ``.git/worktrees/<name>``,
    not the main checkout's ``.git``: the drivers are enumerated from the worktree (ADV-2)."""
    repo, binding = repository
    _commit_filtered_file(repo, driver="evil")
    binding = binding.model_copy(update={"commit_sha": git(repo, "rev-parse", "HEAD")})
    marker = tmp_path / "filter-ran"
    script = _hostile_script(tmp_path, marker)
    included = tmp_path / "worktree-only.gitconfig"
    included.write_text(f'[filter "evil"]\n\t{driver_key} = {script}\n')
    git(repo, "config", f"includeIf.{condition}.path", str(included))
    # Invisible from the main checkout, which is all the pre-fix enumeration looked at.
    from_repo = ["git", "-C", str(repo), "config", "--get-regexp", "^filter[.]"]
    assert subprocess.run(from_repo, capture_output=True).returncode == 1
    target = prepare_worktree(repo, tmp_path / "safe-worktree", binding)
    assert not marker.exists()
    assert (target / "payload.bin").read_text() == "raw committed blob\n"


def test_unparseable_filter_key_refuses_and_unregisters(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    """A ``filter.*`` key that names no driver is refused, not ignored, and the worktree
    registered for the attempt is removed without touching the recipient's checkout."""
    repo, binding = repository
    git(repo, "config", "filter.nodriver", "synthetic")
    (repo / "sample.txt").write_text("uncommitted recipient edit\n")
    before = _registered_worktrees(repo)
    with pytest.raises(SnapshotError) as caught:
        prepare_worktree(repo, tmp_path / "refused-worktree", binding)
    assert caught.value.code == "unsafe_git_filters"
    assert not (tmp_path / "refused-worktree").exists()
    assert _registered_worktrees(repo) == before
    assert (repo / "sample.txt").read_text() == "uncommitted recipient edit\n"


def test_failed_populate_unregisters_only_the_new_worktree(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, binding = repository
    keep = tmp_path / "recipient-worktree"
    git(repo, "worktree", "add", "--detach", str(keep), "HEAD")
    (repo / "sample.txt").write_text("uncommitted recipient edit\n")
    branch = git(repo, "symbolic-ref", "HEAD")
    before = _registered_worktrees(repo)
    real_run_git = workspace._run_git

    def failing_populate(path: Path, *args: str, **kwargs: object) -> bytes:
        if "reset" in args:
            raise SnapshotError("git_failed")
        return real_run_git(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(workspace, "_run_git", failing_populate)
    with pytest.raises(SnapshotError):
        prepare_worktree(repo, tmp_path / "new-worktree", binding)
    assert not (tmp_path / "new-worktree").exists()
    assert _registered_worktrees(repo) == before and len(before) == 2
    assert (keep / "sample.txt").read_text() == "committed synthetic file\n"
    assert (repo / "sample.txt").read_text() == "uncommitted recipient edit\n"
    assert git(repo, "symbolic-ref", "HEAD") == branch


def test_registration_runs_no_post_checkout_hook(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    """``worktree add --no-checkout`` itself never runs post-checkout (even with hooks
    on), and the populating ``reset --hard`` runs none with ``core.hooksPath`` off."""
    repo, binding = repository
    marker = tmp_path / "hook-ran"
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.write_text(f'#!/bin/sh\ntouch "{marker}"\n')
    hook.chmod(0o755)
    git(repo, "worktree", "add", "--no-checkout", "--detach", str(tmp_path / "control"), "HEAD")
    assert not marker.exists()
    target = prepare_worktree(repo, tmp_path / "safe-worktree", binding)
    assert not marker.exists()
    assert (target / "sample.txt").read_text() == "committed synthetic file\n"


def _commit_converted_files(repo: Path) -> None:
    """Paths whose checkout converts (eol=crlf, UTF-16 working-tree-encoding, ident) and
    payload.bin through the ``synthetic`` filter."""
    (repo / ".gitattributes").write_text(
        "*.bat eol=crlf\n*.u16 text working-tree-encoding=UTF-16LE\nid.txt ident\n"
        "payload.bin filter=synthetic\n"
    )
    (repo / "payload.bin").write_text("raw committed blob\n")
    (repo / "run.bat").write_bytes(b"one\r\ntwo\r\n")
    (repo / "wide.u16").write_bytes("wide\n".encode("utf-16-le"))
    (repo / "id.txt").write_text("$Id$\n")
    git(repo, "add", ".gitattributes", "run.bat", "wide.u16", "id.txt", "payload.bin")
    git(repo, "-c", "user.name=S", "-c", "user.email=s@example.test", "commit", "-qm", "conv")


def test_checkout_reads_no_commit_attributes_when_git_supports_it(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Git 2.41+: the populate step reads attributes from the empty tree, so even a driver
    the overrides missed cannot be selected; files are written raw and counted."""
    repo, binding = repository
    if workspace._git_version(repo) < (2, 41):
        pytest.skip("GIT_ATTR_SOURCE needs Git 2.41")
    _commit_converted_files(repo)
    binding = binding.model_copy(update={"commit_sha": git(repo, "rev-parse", "HEAD")})
    marker = tmp_path / "filter-ran"
    _configure_hostile_driver(["git", "-C", str(repo), "config"], "synthetic", marker)
    environments: list[dict[str, str]] = []
    real_run = workspace.subprocess.run

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        if "reset" in argv:
            environments.append(dict(kwargs["env"]))  # type: ignore[arg-type]
        return real_run(argv, **kwargs)

    monkeypatch.setattr(workspace.subprocess, "run", run)
    # Simulate a driver the enumeration missed: no overrides at all.
    monkeypatch.setattr(workspace, "_filter_overrides", lambda worktree: {})
    target = prepare_worktree(repo, tmp_path / "raw-worktree", binding)
    (env,) = environments
    assert env["GIT_ATTR_SOURCE"] == _EMPTY_TREE
    assert not marker.exists()
    assert (target / "run.bat").read_bytes() == b"one\ntwo\n"
    assert (target / "wide.u16").read_bytes() == b"wide\n"
    assert (target / "id.txt").read_text() == "$Id$\n"
    assert workspace.raw_checkout_path_count(target) == 3
    assert workspace.filtered_path_count(target) == 1


def test_older_git_applies_attributes_and_relies_on_the_overrides(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Git older than 2.41 ignores GIT_ATTR_SOURCE, so it is not set: attributes apply
    (conversions happen, nothing is counted raw) and the overrides alone disable drivers."""
    repo, binding = repository
    _commit_converted_files(repo)
    binding = binding.model_copy(update={"commit_sha": git(repo, "rev-parse", "HEAD")})
    marker = tmp_path / "filter-ran"
    _configure_hostile_driver(["git", "-C", str(repo), "config"], "synthetic", marker)
    environments: list[dict[str, str]] = []
    real_run = workspace.subprocess.run

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        if "reset" in argv:
            environments.append(dict(kwargs["env"]))  # type: ignore[arg-type]
        return real_run(argv, **kwargs)

    monkeypatch.setattr(workspace.subprocess, "run", run)
    monkeypatch.setattr(workspace, "_git_version", lambda repo: (2, 40))
    target = prepare_worktree(repo, tmp_path / "converted-worktree", binding)
    (env,) = environments
    assert "GIT_ATTR_SOURCE" not in env
    assert not marker.exists()
    assert (target / "run.bat").read_bytes() == b"one\r\ntwo\r\n"
    assert (target / "wide.u16").read_bytes() == "wide\n".encode("utf-16-le")
    assert workspace.raw_checkout_path_count(target) == 0
    assert workspace.filtered_path_count(target) == 1


@pytest.mark.parametrize(
    ("output", "expected"),
    [(b"git version 2.43.0\n", (2, 43)), (b"git version 2.39.3 (Apple Git-146)\n", (2, 39))],
)
def test_git_version_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, output: bytes, expected: tuple[int, int]
) -> None:
    monkeypatch.setattr(workspace, "_run_git", lambda *args, **kwargs: output)
    assert workspace._git_version(tmp_path) == expected
    monkeypatch.setattr(workspace, "_run_git", lambda *args, **kwargs: b"unexpected\n")
    assert workspace._git_version(tmp_path) == (0, 0)


def test_symlink_destination_and_parent_rejected(
    repository: tuple[Path, GitBinding],
    tmp_path: Path,
) -> None:
    repo, binding = repository
    link = tmp_path / "link"
    link.symlink_to(repo, target_is_directory=True)
    with pytest.raises(SnapshotError):
        prepare_worktree(repo, link, binding)
    with pytest.raises(SnapshotError):
        prepare_worktree(repo, link / "new-worktree", binding)
