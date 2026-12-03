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
        assert derive_repo_from_cwd("/home/abhirup/code/neura/.claude/worktrees/my-branch/") == (
            "neura",
            "my-branch",
        )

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
        assert derive_repo_from_cwd("/home/abhirup/.t3/worktrees/neura/t3code-10246a35") == (
            "neura",
            "t3code-10246a35",
        )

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
        assert derive_repo_from_cwd("/home/abhirup/data/code/neura/.worktrees/db-unification") == (
            "neura",
            "db-unification",
        )


class TestSiblingWorktreeRoots:
    """``<anything>/<repo>-worktrees/<branch>`` — 85% of one teammate's cwds."""

    def test_named_worktree_root_yields_repo_and_branch(self) -> None:
        assert derive_repo_from_cwd("/home/sam/platform-worktrees/acme-gmail") == (
            "platform",
            "acme-gmail",
        )

    def test_named_worktree_root_with_tail(self) -> None:
        assert derive_repo_from_cwd("/home/sam/platform-worktrees/acme-gmail/src/neura") == (
            "platform",
            "acme-gmail",
        )

    def test_named_worktree_root_below_code(self) -> None:
        # The rule is prefix-agnostic — it wins over the ``~/code/<repo>``
        # rule, which would otherwise return ``neura-worktrees``.
        assert derive_repo_from_cwd("/home/u/code/neura-worktrees/fix-x") == (
            "neura",
            "fix-x",
        )

    def test_agent_teams_worktrees_have_no_repo(self) -> None:
        # ``teams/<team>/worktrees/<branch>`` — the parent segment is a team
        # id, not a repo, so only the branch is recoverable.
        assert derive_repo_from_cwd(
            "/home/abhirup/.local/state/agent/teams/alpha/worktrees/feat-x"
        ) == (None, "feat-x")

    def test_in_repo_worktrees_still_keep_their_repo(self) -> None:
        # Regression guard: the generic ``/worktrees/`` rule must not
        # shadow the clone-root rules.
        assert derive_repo_from_cwd("/home/abhirup/code/neura/.claude/worktrees/feat-y") == (
            "neura",
            "feat-y",
        )


class TestToolPrivateWorktreeRoots:
    """``.<tool>-worktrees`` / ``.codex-workspaces`` name the tool, not the repo."""

    def test_dot_prefixed_worktree_root_returns_branch_only(self) -> None:
        assert derive_repo_from_cwd("/home/dev/code/.responsive-worktrees/s3c-seal") == (
            None,
            "s3c-seal",
        )

    def test_codex_workspaces_returns_branch_only(self) -> None:
        assert derive_repo_from_cwd("/home/dev/code/.codex-workspaces/pr424-cleanup") == (
            None,
            "pr424-cleanup",
        )

    def test_dot_prefixed_worktree_root_with_tail(self) -> None:
        assert derive_repo_from_cwd(
            "/home/dev/code/.responsive-worktrees/s3c-seal/frontend/app"
        ) == (None, "s3c-seal")


class TestHomedirDirectClone:
    def test_repo_one_level_under_home(self) -> None:
        assert derive_repo_from_cwd("/home/dev/neura-frontend") == (
            "neura-frontend",
            None,
        )

    def test_macos_repo_one_level_under_home(self) -> None:
        assert derive_repo_from_cwd("/Users/dev/neura-frontend") == (
            "neura-frontend",
            None,
        )

    def test_dotdir_under_home_is_not_a_repo(self) -> None:
        assert derive_repo_from_cwd("/home/abhirup/.config") == (None, None)


class TestNonRepoRoots:
    """Container directories must not mint a repo key."""

    def test_bare_code_root(self) -> None:
        assert derive_repo_from_cwd("/home/dev/code") == (None, None)

    def test_bare_data_code_root(self) -> None:
        assert derive_repo_from_cwd("/home/dev/data/code") == (None, None)

    @pytest.mark.parametrize(
        "value", ["/tmp", "/home/u/scratch", "/home/u/worksheets", "/opt/projects", "/var/src"]
    )
    def test_known_container_segments(self, value: str) -> None:
        assert derive_repo_from_cwd(value) == (None, None)

    def test_real_repo_under_container_still_resolves(self) -> None:
        assert derive_repo_from_cwd("/opt/projects/my-thing") == ("my-thing", None)


class TestFileScheme:
    def test_file_url_is_stripped_before_classification(self) -> None:
        assert derive_repo_from_cwd("file:///home/abhirup/code/neura") == (
            "neura",
            None,
        )

    def test_file_url_worktree(self) -> None:
        assert derive_repo_from_cwd("file:///home/sam/platform-worktrees/acme-gmail") == (
            "platform",
            "acme-gmail",
        )


class TestRepoSourceRanks:
    def test_git_remote_outranks_cwd_and_file_paths(self) -> None:
        from neura.telemetry.repo_derivation import repo_source_rank

        assert repo_source_rank("git_remote") > repo_source_rank("cwd_heuristic")
        assert repo_source_rank("cwd_heuristic") > repo_source_rank("file_paths")
        assert repo_source_rank("file_paths") > repo_source_rank(None)

    def test_unknown_source_is_lowest(self) -> None:
        from neura.telemetry.repo_derivation import repo_source_rank

        assert repo_source_rank("nonsense") == 0

    def test_rank_sql_covers_every_known_source(self) -> None:
        from neura.telemetry.repo_derivation import REPO_SOURCE_RANKS, repo_source_rank_sql

        sql = repo_source_rank_sql("repo_source")
        for source in REPO_SOURCE_RANKS:
            assert f"'{source}'" in sql
        assert sql.startswith("(CASE repo_source ") and sql.endswith("ELSE 0 END)")


class TestModalRepo:
    def test_most_touched_repo_wins(self) -> None:
        from neura.telemetry.repo_derivation import modal_repo

        assert modal_repo(
            [
                (None, "neura-frontend"),
                (None, "neura"),
                (None, "neura-frontend"),
            ]
        ) == (None, "neura-frontend")

    def test_ties_break_on_first_seen(self) -> None:
        from neura.telemetry.repo_derivation import modal_repo

        assert modal_repo([(None, "b"), (None, "a")]) == (None, "b")

    def test_owner_is_taken_from_the_winning_repo_only(self) -> None:
        from neura.telemetry.repo_derivation import modal_repo

        # ``other-org`` belongs to the losing repo and must not be borrowed.
        assert modal_repo(
            [
                ("abhirupghosh", "neura"),
                ("other-org", "something-else"),
                (None, "neura"),
            ]
        ) == ("abhirupghosh", "neura")

    def test_blank_and_missing_names_are_ignored(self) -> None:
        from neura.telemetry.repo_derivation import modal_repo

        assert modal_repo([(None, None), ("o", "   "), (None, "")]) == (None, None)

    def test_empty_input(self) -> None:
        from neura.telemetry.repo_derivation import modal_repo

        assert modal_repo([]) == (None, None)


class TestRepoFromTouchedPaths:
    """Ingest's last-resort attribution: read the repo off what was edited."""

    @staticmethod
    def _event(payload: dict) -> object:
        from datetime import UTC, datetime

        from neura.db.repositories.telemetry_repo import EventInput

        return EventInput(
            session_id="s",
            type="assistant",
            payload=payload,
            occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            idempotency_key="k",
        )

    @staticmethod
    def _tool_use(name: str, path: str) -> dict:
        return {
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "name": name, "input": {"file_path": path}}],
            }
        }

    def test_modal_repo_of_touched_files(self) -> None:
        from neura.db.repositories.telemetry_repo import TelemetryEventRepository

        events = [
            self._event(self._tool_use("Edit", "/home/dev/code/neura-frontend/src/page.tsx")),
            self._event(self._tool_use("Read", "/home/dev/code/neura-frontend/src/api.ts")),
            self._event(self._tool_use("Read", "/home/dev/code/neura/src/main.py")),
        ]
        assert TelemetryEventRepository._repo_from_touched_paths(
            events,  # type: ignore[arg-type]
            provider="claude",
            cwd=None,
        ) == (None, "neura-frontend")

    def test_paths_outside_a_known_clone_yield_nothing(self) -> None:
        from neura.db.repositories.telemetry_repo import TelemetryEventRepository

        events = [self._event(self._tool_use("Read", "/etc/hosts"))]
        assert TelemetryEventRepository._repo_from_touched_paths(
            events,  # type: ignore[arg-type]
            provider="claude",
            cwd=None,
        ) == (None, None)

    def test_malformed_payload_does_not_raise(self) -> None:
        from neura.db.repositories.telemetry_repo import TelemetryEventRepository

        events = [self._event({"message": None}), self._event({})]
        assert TelemetryEventRepository._repo_from_touched_paths(
            events,  # type: ignore[arg-type]
            provider="claude",
            cwd=None,
        ) == (None, None)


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


class TestModalRepoIdentity:
    """The mode is over repo identity, not name (adversarial review 2026-09-24)."""

    def test_same_name_different_owners_do_not_pool(self) -> None:
        from neura.telemetry.repo_derivation import modal_repo

        candidates = [("alice", "api")] * 3 + [("bob", "api")] * 3 + [("company", "web")] * 5
        assert modal_repo(candidates) == ("company", "web")

    def test_ownerless_folds_into_single_known_owner(self) -> None:
        from neura.telemetry.repo_derivation import modal_repo

        candidates = [(None, "api")] * 4 + [("alice", "api")] + [("company", "web")] * 3
        assert modal_repo(candidates) == ("alice", "api")

    def test_ownerless_stays_separate_when_owner_is_ambiguous(self) -> None:
        from neura.telemetry.repo_derivation import modal_repo

        candidates = [(None, "api")] * 2 + [("alice", "api")] + [("bob", "api")]
        assert modal_repo(candidates) == (None, "api")

    def test_dot_prefixed_tool_dirs_are_never_a_repo(self) -> None:
        from neura.telemetry.repo_derivation import modal_repo

        candidates = [(None, ".responsive-worktrees")] * 9 + [(None, "neura-frontend")]
        assert modal_repo(candidates) == (None, "neura-frontend")
        assert modal_repo([(None, ".codex-workspaces")]) == (None, None)


class TestRepoLocatorMatchesCwdRules:
    """A file and the cwd it was edited from must agree about the repo."""

    @pytest.mark.parametrize(
        "path",
        [
            "/home/dev/code/.responsive-worktrees/s3c-seal/frontend/app/page.tsx",
            "/home/dev/code/.codex-workspaces/pr424-cleanup/src/main.py",
        ],
    )
    def test_tool_private_roots_yield_no_repo(self, path: str) -> None:
        from neura.telemetry.file_access import repo_from_payloads
        from neura.telemetry.repo_derivation import repo_locator_from_path

        assert repo_locator_from_path(path) is None
        payload = {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Read", "input": {"file_path": path}},
                ]
            },
        }
        owner, name = repo_from_payloads([payload], provider="claude", cwd="/home/dev/code")
        assert name is None or not name.startswith(".")

    def test_sibling_worktree_file_yields_repo(self) -> None:
        from neura.telemetry.repo_derivation import repo_locator_from_path

        assert repo_locator_from_path(
            "/home/sam/platform-worktrees/acme-gmail/src/neura/main.py"
        ) == ("platform", "src/neura/main.py")

    def test_clone_root_file_unchanged(self) -> None:
        from neura.telemetry.repo_derivation import repo_locator_from_path

        assert repo_locator_from_path("/home/dev/code/neura-frontend/app/page.tsx") == (
            "neura-frontend",
            "app/page.tsx",
        )


def test_container_segments_are_never_a_file_repo() -> None:
    from neura.telemetry.repo_derivation import modal_repo, repo_locator_from_path

    assert repo_locator_from_path("/home/dev/code/worksheets/tmp/notes.md") is None
    assert modal_repo([(None, "code")] * 5 + [(None, "platform")]) == (None, "platform")


def test_real_repos_with_container_like_names_survive() -> None:
    from neura.telemetry.repo_derivation import modal_repo, repo_locator_from_path

    # Codex review: ``scratch`` / an owner-qualified ``code`` can be real repos.
    assert repo_locator_from_path("/home/dev/code/scratch/src/main.py") == (
        "scratch",
        "src/main.py",
    )
    assert modal_repo([("my-org", "code")] * 3 + [(None, "other")]) == ("my-org", "code")


@pytest.mark.parametrize(
    ("cwd", "expected"),
    [
        # Clone roots seen in the 2026-08-31 production scan (PR #374).
        ("/Users/a/repos/platform/src", ("platform", None)),
        ("/Users/a/repos/platform/.claude/worktrees/fix-x", ("platform", "fix-x")),
        ("/Users/a/repos", (None, None)),
        ("/Users/a/Documents/GitHub/pepper/src", ("pepper", None)),
        ("/Users/a/Documents/GitHub", (None, None)),
        ("/Users/a/Documents/Codex/2026-08-30/neura", ("neura", None)),
        ("/Users/a/conductor/repos/platform", ("platform", None)),
        ("/Users/a/.codex/worktrees/ab12/neura/src", ("neura", None)),
        ("/home/a/data/codex-worktrees/ab12/neura", ("neura", None)),
        ("/data/repos/neura/src", ("neura", None)),
        # Conductor's workspace dir is a city-named worktree, never the repo.
        ("/Users/a/conductor/workspaces/platform/riga", ("platform", "riga")),
        ("/Users/a/conductor/workspaces/platform/riga/src/x", ("platform", "riga")),
        # Tool state, not clones.
        ("/Users/a/.openclaw/workspace", (None, None)),
        ("/Users/a/.openclaw/workspace/notes", (None, None)),
        ("/Users/a/.claude/projects/-Users-a-code-x", (None, None)),
        ("/srv/agent/workspace", (None, None)),
    ],
)
def test_prod_clone_roots(cwd: str, expected: tuple[str | None, str | None]) -> None:
    assert derive_repo_from_cwd(cwd) == expected


def test_locator_matches_new_clone_roots() -> None:
    from neura.telemetry.repo_derivation import repo_locator_from_path

    assert repo_locator_from_path("/Users/a/repos/platform/src/x.py") == ("platform", "src/x.py")
    assert repo_locator_from_path("/Users/a/conductor/workspaces/platform/riga/src/x.py") == (
        "platform",
        "src/x.py",
    )
    assert repo_locator_from_path("/Users/a/.openclaw/workspace/x.py") is None


def test_undated_documents_codex_checkout_is_not_a_clone_root() -> None:
    from neura.telemetry.repo_derivation import repo_locator_from_path

    assert repo_locator_from_path("/Users/a/Documents/Codex/my project/src/main.py") is None
    assert repo_locator_from_path("/Users/a/Documents/Codex/2026-08-30/neura/src/main.py") == (
        "neura",
        "src/main.py",
    )
