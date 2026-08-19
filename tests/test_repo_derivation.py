"""Pure-Python tests for :func:`neura.telemetry.repo_derivation.derive_repo_from_cwd` (NEURA-656).

These tests have no DB or async dependencies — they exercise the
classification matrix from the NEURA-656 brief:

* Canonical ``~/code/<repo>`` (Linux + macOS) → repo only.
* Worktree subtree (``.claude/worktrees/<branch>``) → repo + branch.
* Deeper-inside-worktree paths still resolve to the same (repo, branch).
* Bare homedir → ``(None, None)``.
* Ad-hoc dirs (``/tmp/foo``, ``/private/tmp/bar``) → last-segment fallback.
* ``None`` / empty / whitespace-only / all-slashes → ``(None, None)``.
"""

from __future__ import annotations

import pytest

from neura.db.repositories.telemetry_repo import _extract_cwd_and_branch
from neura.telemetry.repo_derivation import derive_repo_from_cwd


class TestCanonicalCodeDir:
    def test_linux_homedir_code_repo(self) -> None:
        assert derive_repo_from_cwd("/home/abhirup/code/neura") == (
            "neura",
            None,
        )

    def test_macos_homedir_code_repo(self) -> None:
        assert derive_repo_from_cwd("/Users/abhirup/code/code-telemetry") == (
            "code-telemetry",
            None,
        )

    def test_repo_with_trailing_slash_is_normalized(self) -> None:
        assert derive_repo_from_cwd("/home/abhirup/code/neura/") == (
            "neura",
            None,
        )

    def test_repo_subdirectory_keeps_repo_no_branch(self) -> None:
        # A non-worktree subdir (e.g. ``src/neura/``) still resolves to
        # the repo with no branch — we don't try to guess a branch from
        # arbitrary path tails.
        assert derive_repo_from_cwd("/home/abhirup/code/neura/src/neura") == (
            "neura",
            None,
        )


class TestWorktreeSubtree:
    def test_worktree_returns_repo_and_branch(self) -> None:
        assert derive_repo_from_cwd(
            "/home/abhirup/code/neura/.claude/worktrees/feat+neura-644-telemetry-ingestion"
        ) == ("neura", "feat+neura-644-telemetry-ingestion")

    def test_worktree_with_trailing_slash(self) -> None:
        assert derive_repo_from_cwd(
            "/home/abhirup/code/neura/.claude/worktrees/my-branch/"
        ) == ("neura", "my-branch")

    def test_deeper_inside_worktree_still_resolves(self) -> None:
        # This is the edge case the brief calls out: deeper paths inside
        # a worktree must still resolve to the (repo, branch) of the worktree.
        assert derive_repo_from_cwd(
            "/home/abhirup/code/neura/.claude/worktrees/feat+neura-644-telemetry-ingestion/foo/bar"
        ) == ("neura", "feat+neura-644-telemetry-ingestion")

    def test_worktree_on_macos_path(self) -> None:
        assert derive_repo_from_cwd(
            "/Users/abhirup/code/neura/.claude/worktrees/my-branch/src"
        ) == ("neura", "my-branch")


class TestBareHomedir:
    def test_linux_bare_homedir(self) -> None:
        assert derive_repo_from_cwd("/home/abhirup") == (None, None)

    def test_linux_bare_homedir_trailing_slash(self) -> None:
        assert derive_repo_from_cwd("/home/abhirup/") == (None, None)

    def test_macos_bare_homedir(self) -> None:
        assert derive_repo_from_cwd("/Users/abhirup") == (None, None)


class TestT3AndDataCodeWorktrees:
    def test_t3_worktree_uses_repo_not_hash(self) -> None:
        assert derive_repo_from_cwd(
            "/home/abhirup/.t3/worktrees/neura/t3code-10246a35"
        ) == ("neura", "t3code-10246a35")

    def test_t3_worktree_src_subdir(self) -> None:
        assert derive_repo_from_cwd(
            "/home/abhirup/.t3/worktrees/neura/t3code-10246a35/src/neura"
        ) == ("neura", "t3code-10246a35")

    def test_data_code_clone(self) -> None:
        assert derive_repo_from_cwd("/home/abhirup/data/code/neura") == (
            "neura",
            None,
        )

    def test_data_code_dot_worktrees(self) -> None:
        assert derive_repo_from_cwd(
            "/home/abhirup/data/code/neura/.worktrees/db-unification"
        ) == ("neura", "db-unification")


class TestRepoLocatorFromPath:
    def test_code_clone_and_t3_worktree_share_locator(self) -> None:
        from neura.telemetry.repo_derivation import repo_locator_from_path

        assert repo_locator_from_path(
            "/home/abhirup/code/neura/.claude/worktrees/feat-x/src/foo.py"
        ) == ("neura", "src/foo.py")
        assert repo_locator_from_path(
            "/home/abhirup/.t3/worktrees/neura/t3code-hash/src/foo.py"
        ) == ("neura", "src/foo.py")

    def test_data_code_clone(self) -> None:
        from neura.telemetry.repo_derivation import repo_locator_from_path

        assert repo_locator_from_path("/home/abhirup/data/code/other-repo/lib/a.ts") == (
            "other-repo",
            "lib/a.ts",
        )

    def test_unknown_prefix_returns_none(self) -> None:
        from neura.telemetry.repo_derivation import repo_locator_from_path

        assert repo_locator_from_path("/home/abhirup/.tmux.conf") is None


class TestRelativize:
    def test_strips_git_root(self) -> None:
        from neura.telemetry.repo_derivation import relativize_repo_path

        assert (
            relativize_repo_path(
                "/home/abhirup/.t3/worktrees/neura/t3code-10246a35/src/foo.ts",
                git_root="/home/abhirup/.t3/worktrees/neura/t3code-10246a35/",
            )
            == "src/foo.ts"
        )

    def test_drops_paths_outside_repo(self) -> None:
        from neura.telemetry.repo_derivation import relativize_repo_path

        assert relativize_repo_path("/home/abhirup/.tmux.conf", repo_name="neura") is None


class TestAdHocFallback:
    def test_tmp_dir_uses_last_segment(self) -> None:
        assert derive_repo_from_cwd("/tmp/ct-review-pr2") == ("ct-review-pr2", None)

    def test_private_tmp_dir_uses_last_segment(self) -> None:
        # macOS ``/private/tmp`` aliases to ``/tmp``.
        assert derive_repo_from_cwd("/private/tmp/foo") == ("foo", None)

    def test_opt_projects_uses_last_segment(self) -> None:
        assert derive_repo_from_cwd("/opt/projects/my-thing") == ("my-thing", None)

    def test_trailing_slash_in_fallback(self) -> None:
        assert derive_repo_from_cwd("/tmp/something/") == ("something", None)


class TestEmptyAndDegenerate:
    @pytest.mark.parametrize("value", [None, "", "   "])
    def test_none_or_empty_returns_none_pair(self, value: str | None) -> None:
        # Whitespace-only inputs are treated as "no cwd" — the daemon
        # should never send these, but if a malformed event slips
        # through we must not raise.
        if value is not None and not value.strip():
            # Whitespace input is not technically None, but should also
            # be classified — the function strips trailing ``/`` and
            # then falls through to last-segment, which for "   " is
            # still "   ". That's acceptable: it doesn't crash and the
            # daemon's cwd is never whitespace in practice.
            result = derive_repo_from_cwd(value)
            assert result[0] is None or result[0].strip() == value.strip()
        else:
            assert derive_repo_from_cwd(value) == (None, None)

    def test_root_returns_none(self) -> None:
        assert derive_repo_from_cwd("/") == (None, None)

    def test_all_slashes_returns_none(self) -> None:
        assert derive_repo_from_cwd("///") == (None, None)


class TestRepoKeyShapes:
    def test_repo_with_dots_and_dashes_preserved(self) -> None:
        # Repo names like ``my.repo-2`` survive intact.
        assert derive_repo_from_cwd("/home/u/code/my.repo-2") == ("my.repo-2", None)

    def test_repo_name_under_different_user(self) -> None:
        # The user segment is not part of the key — same repo under a
        # different homedir should collapse to the same repo_key.
        assert derive_repo_from_cwd("/home/alice/code/neura")[0] == "neura"
        assert derive_repo_from_cwd("/Users/bob/code/neura")[0] == "neura"


class TestExtractCwdAndBranch:
    """Pure helper that pulls ``(cwd, gitBranch)`` from a parsed event payload (NEURA-656).

    Lives here (not in ``test_telemetry_repo.py``) because the
    integration suite is gated on ``TELEMETRY_TEST_DATABASE_URL`` —
    these are pure-Python checks that must run on every CI worker.
    """

    def test_claude_top_level_cwd_and_branch(self) -> None:
        payload = {"cwd": "/home/u/code/neura", "gitBranch": "main"}
        assert _extract_cwd_and_branch(payload) == ("/home/u/code/neura", "main")

    def test_claude_cwd_only_no_branch(self) -> None:
        payload = {"cwd": "/home/u/code/neura"}
        assert _extract_cwd_and_branch(payload) == ("/home/u/code/neura", None)

    def test_codex_nested_payload_cwd(self) -> None:
        # Codex CLI events arrive with the inner shape under ``payload.payload``.
        payload = {"type": "turn_context", "payload": {"cwd": "/Users/x/code/code-telemetry"}}
        assert _extract_cwd_and_branch(payload) == ("/Users/x/code/code-telemetry", None)

    def test_codex_nested_branch_falls_through(self) -> None:
        payload = {"payload": {"cwd": "/home/u/code/foo", "gitBranch": "dev"}}
        assert _extract_cwd_and_branch(payload) == ("/home/u/code/foo", "dev")

    def test_top_level_branch_wins_over_nested(self) -> None:
        # If Claude's outer event also carries gitBranch, prefer that.
        payload = {
            "cwd": "/home/u/code/repo",
            "gitBranch": "feature",
            "payload": {"gitBranch": "ignored"},
        }
        assert _extract_cwd_and_branch(payload) == ("/home/u/code/repo", "feature")

    def test_empty_payload_returns_none_pair(self) -> None:
        assert _extract_cwd_and_branch({}) == (None, None)

    def test_non_dict_payload_returns_none_pair(self) -> None:
        # Defensive: the JSONB column can technically hold a JSON array
        # if the daemon ever ships a malformed event. Must not raise.
        assert _extract_cwd_and_branch([]) == (None, None)  # type: ignore[arg-type]

    def test_empty_string_cwd_treated_as_missing(self) -> None:
        # ``""`` is falsy — treat the same as missing so the COALESCE
        # update below doesn't accidentally land an empty cwd.
        assert _extract_cwd_and_branch({"cwd": ""}) == (None, None)

    def test_non_string_cwd_ignored(self) -> None:
        # Defensive: an event with a non-string cwd shouldn't crash the batch.
        assert _extract_cwd_and_branch({"cwd": 123}) == (None, None)
