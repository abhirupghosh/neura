"""Pure tests for :mod:`neura.telemetry.git_context` (git-context contract v1).

No database, no network: prefix matching, attribution precedence, and
remote parsing / userinfo stripping.
"""

from __future__ import annotations

import pytest

from neura.telemetry.git_context import (
    GitContextRoot,
    RootIndex,
    attribute_from_contexts,
    match_root,
    normalize_root_path,
    parse_remote,
    path_under_root,
    strip_userinfo,
)
from neura.telemetry.repo_derivation import (
    REPO_SOURCE_GIT_CONTEXT,
    REPO_SOURCE_GIT_REMOTE,
    REPO_SOURCE_RANKS,
    modal_repo,
    repo_source_rank,
    weighted_modal_repo,
)

FRONTEND = GitContextRoot(
    "/home/dev/code/neura-frontend", "abhirupghosh", "neura-frontend", "main"
)
NEURA = GitContextRoot("/home/dev/code/neura", "abhirupghosh", "neura", "dev")
# A worktree nested inside the main checkout: longer, so it must win.
NEURA_WT = GitContextRoot(
    "/home/dev/code/neura/.claude/worktrees/fix-x",
    "abhirupghosh",
    "neura-fork",
    "fix-x",
)
GITLAB = GitContextRoot("/home/dev/code/internal-tool", None, None, "main")


class TestRank:
    def test_git_context_ranks_with_git_remote(self) -> None:
        # Top of the ladder (``jev`` added a rung below ``file_paths``).
        assert repo_source_rank(REPO_SOURCE_GIT_CONTEXT) == max(REPO_SOURCE_RANKS.values())
        assert (
            REPO_SOURCE_RANKS[REPO_SOURCE_GIT_CONTEXT] == REPO_SOURCE_RANKS[REPO_SOURCE_GIT_REMOTE]
        )


class TestNormalizeRootPath:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("/home/dev/code/app", "/home/dev/code/app"),
            ("/home/dev/code/app/", "/home/dev/code/app"),
            ("  /home/dev/code/app//  ", "/home/dev/code/app"),
            ("file:///home/dev/code/app", "/home/dev/code/app"),
            ("relative/path", None),
            ("", None),
            ("/", None),
            ("///", None),
            (None, None),
            (42, None),
        ],
    )
    def test_shapes(self, raw: object, expected: str | None) -> None:
        assert normalize_root_path(raw) == expected  # type: ignore[arg-type]


class TestPrefixMatching:
    def test_equal_path_matches(self) -> None:
        assert path_under_root("/home/dev/code/app", "/home/dev/code/app")

    def test_child_path_matches(self) -> None:
        assert path_under_root("/home/dev/code/app/src/x.py", "/home/dev/code/app")

    def test_trailing_slash_on_path_matches(self) -> None:
        assert path_under_root("/home/dev/code/app/", "/home/dev/code/app")

    def test_sibling_with_shared_prefix_does_not_match(self) -> None:
        assert not path_under_root("/home/dev/code/app2", "/home/dev/code/app")
        assert not path_under_root("/home/dev/code/app-worktrees/x", "/home/dev/code/app")

    def test_parent_does_not_match(self) -> None:
        assert not path_under_root("/home/dev/code", "/home/dev/code/app")

    def test_empty_inputs(self) -> None:
        assert not path_under_root(None, "/a")
        assert not path_under_root("", "/a")
        assert not path_under_root("/a", "")

    def test_longest_root_wins(self) -> None:
        roots = [NEURA, NEURA_WT, FRONTEND]
        hit = match_root("/home/dev/code/neura/.claude/worktrees/fix-x/src", roots)
        assert hit == NEURA_WT
        # Order of the roots list must not matter.
        assert match_root(
            "/home/dev/code/neura/.claude/worktrees/fix-x", list(reversed(roots))
        ) == (NEURA_WT)

    def test_parent_root_when_outside_nested(self) -> None:
        assert match_root("/home/dev/code/neura/src", [NEURA_WT, NEURA]) == NEURA

    def test_no_match(self) -> None:
        assert match_root("/tmp/elsewhere", [NEURA, FRONTEND]) is None
        assert match_root(None, [NEURA]) is None


class TestAttribution:
    def test_no_roots_is_no_attribution(self) -> None:
        got = attribute_from_contexts("/home/dev/code/neura", [], [])
        assert got.repo_name is None
        assert not got.cwd_matched

    def test_cwd_match(self) -> None:
        got = attribute_from_contexts("/home/dev/code/neura/src", [], [NEURA, FRONTEND])
        assert (got.repo_owner, got.repo_name, got.via, got.branch) == (
            "abhirupghosh",
            "neura",
            "cwd",
            "dev",
        )
        assert got.cwd_matched

    def test_cwd_beats_touched_paths(self) -> None:
        touched = [("/home/dev/code/neura-frontend/app/page.tsx", 50)]
        got = attribute_from_contexts("/home/dev/code/neura", touched, [NEURA, FRONTEND])
        assert got.repo_name == "neura"

    def test_touched_paths_when_cwd_matches_nothing(self) -> None:
        touched = [
            ("/home/dev/code/neura-frontend/app/page.tsx", 3),
            ("/home/dev/code/neura/x.py", 1),
            ("/etc/hosts", 10),
            (None, 5),
        ]
        got = attribute_from_contexts("/home/dev/code", touched, [NEURA, FRONTEND])
        assert (got.repo_owner, got.repo_name, got.via) == (
            "abhirupghosh",
            "neura-frontend",
            "touched_path",
        )
        assert not got.cwd_matched

    def test_touched_paths_use_longest_root(self) -> None:
        touched = [("/home/dev/code/neura/.claude/worktrees/fix-x/a.py", 2)]
        got = attribute_from_contexts(None, touched, [NEURA, NEURA_WT])
        assert got.repo_name == "neura-fork"

    def test_nameless_cwd_root_stops_touched_fallback(self) -> None:
        """A cwd inside a non-GitHub repo is still a match; touches are ignored."""
        touched = [("/home/dev/code/neura-frontend/app/page.tsx", 9)]
        got = attribute_from_contexts(
            "/home/dev/code/internal-tool/sub", touched, [GITLAB, FRONTEND]
        )
        assert got.cwd_matched
        assert got.repo_name is None

    def test_nameless_touched_roots_are_skipped(self) -> None:
        touched = [
            ("/home/dev/code/internal-tool/a", 9),
            ("/home/dev/code/neura-frontend/b", 1),
        ]
        got = attribute_from_contexts(None, touched, [GITLAB, FRONTEND])
        assert got.repo_name == "neura-frontend"

    def test_nothing_under_any_root(self) -> None:
        got = attribute_from_contexts("/tmp/x", [("/tmp/x/y", 1)], [NEURA])
        assert got.repo_name is None

    def test_huge_counts_are_weighted_not_expanded(self) -> None:
        """Review finding: counts were expanded into ``count`` Python tuples.

        A session with a billion touches must be one weighted candidate,
        not a billion-element list (this would exhaust memory before).
        """
        touched = [
            ("/home/dev/code/neura-frontend/a", 1_000_000_000),
            ("/home/dev/code/neura/b", 999_999_999),
        ]
        got = attribute_from_contexts(None, touched, [FRONTEND, NEURA])
        assert got.repo_name == "neura-frontend"


class TestRootIndex:
    """The O(depth) lookup must agree with the linear longest-prefix rule."""

    ROOTS = (FRONTEND, NEURA, NEURA_WT, GITLAB, GitContextRoot("/srv//odd", "o", "odd"))

    @pytest.mark.parametrize(
        "path",
        [
            "/home/dev/code/neura",
            "/home/dev/code/neura/",
            "/home/dev/code/neura/src/x.py",
            "/home/dev/code/neura/.claude/worktrees/fix-x/a/b",
            "/home/dev/code/neura/.claude/worktrees/fix-xy",
            "/home/dev/code/neuraX/src",
            "/home/dev/code",
            "/srv//odd/file",
            "/srv/odd/file",
            "relative/path",
            "",
            None,
        ],
    )
    def test_matches_linear_scan(self, path: str | None) -> None:
        linear = None
        for root in self.ROOTS:
            if path_under_root(path, root.root_path) and (
                linear is None or len(root.root_path) > len(linear.root_path)
            ):
                linear = root
        assert RootIndex(self.ROOTS).match(path) == linear
        assert match_root(path, self.ROOTS) == linear

    def test_prebuilt_index_is_accepted(self) -> None:
        index = RootIndex([NEURA, NEURA_WT])
        got = attribute_from_contexts(f"{NEURA_WT.root_path}/src", (), index)
        assert got.repo_name == "neura-fork"


class TestWeightedModal:
    def test_weights_equal_repeated_observations(self) -> None:
        flat = [("o", "a")] * 3 + [("o", "b")] * 5 + [(None, "a")] * 3
        weighted = [("o", "a", 3), ("o", "b", 5), (None, "a", 3)]
        assert modal_repo(flat) == weighted_modal_repo(weighted) == ("o", "a")

    def test_non_positive_weight_counts_once(self) -> None:
        assert weighted_modal_repo([("o", "a", 0), ("o", "b", -4), ("o", "b", 1)]) == ("o", "b")


class TestRemoteParsing:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (
                "https://ghp_secret@github.com/abhirupghosh/neura-frontend.git",
                "https://github.com/abhirupghosh/neura-frontend.git",
            ),
            (
                "https://user:pa55@github.com/abhirupghosh/x",
                "https://github.com/abhirupghosh/x",
            ),
            ("ssh://git@github.com/o/r.git", "ssh://github.com/o/r.git"),
            ("git@github.com:o/r.git", "git@github.com:o/r.git"),
            ("tok@github.com:o/r.git", "github.com:o/r.git"),
            ("https://github.com/o/r", "https://github.com/o/r"),
            ("/home/dev/code/repo", "/home/dev/code/repo"),
            ("/home/dev/@scope/repo", "/home/dev/@scope/repo"),
            ("", None),
            (None, None),
            # Review finding: urlsplit ends the netloc at an unencoded ``#``,
            # ``?`` or ``/`` in the password, leaving the secret in place.
            ("https://u:p#ss@github.com/o/r", "https://github.com/o/r"),
            ("https://u:p?ss@github.com/o/r", "https://github.com/o/r"),
            ("https://u:p/ss@github.com/o/r", "https://github.com/o/r"),
            # Review finding: an scp user part containing ``:`` was kept.
            ("x-access-token:ghp_abc@github.com:o/r.git", "github.com:o/r.git"),
            # Review finding: tokens in the query string were kept.
            ("https://github.com/o/r?access_token=ghp_x", "https://github.com/o/r"),
            ("https://github.com/o/r.git#frag", "https://github.com/o/r.git"),
        ],
    )
    def test_strip_userinfo(self, raw: str | None, expected: str | None) -> None:
        assert strip_userinfo(raw) == expected

    def test_github_remote_parses_owner_and_name(self) -> None:
        assert parse_remote("https://x-access-token:abc@github.com/abhirupghosh/neura.git") == (
            "https://github.com/abhirupghosh/neura.git",
            "abhirupghosh",
            "neura",
        )

    def test_scp_remote(self) -> None:
        assert parse_remote("git@github.com:abhirupghosh/neura.git") == (
            "git@github.com:abhirupghosh/neura.git",
            "abhirupghosh",
            "neura",
        )

    @pytest.mark.parametrize(
        "raw",
        [
            "https://gitlab.com/o/r.git",
            "/home/dev/code/neura-frontend",
            "../neura-frontend",
            "not a url",
        ],
    )
    def test_non_github_keeps_url_without_identity(self, raw: str) -> None:
        stripped, owner, name = parse_remote(raw)
        assert stripped == raw
        assert (owner, name) == (None, None)

    def test_non_github_userinfo_still_stripped(self) -> None:
        assert parse_remote("https://tok@gitlab.com/o/r.git") == (
            "https://gitlab.com/o/r.git",
            None,
            None,
        )
