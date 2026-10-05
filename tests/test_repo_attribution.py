"""Unit tests for the jev repository attribution (pure parts, jev mocked out entirely).

Covers the catalog (:mod:`neura.telemetry.repo_catalog`), candidate selection,
state building (full and blind), the question set, the decision rule and the
version pin of :mod:`neura.telemetry.repo_attribution`.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from neura.telemetry import repo_attribution as ra
from neura.telemetry import repo_catalog
from neura.telemetry.repo_catalog import (
    CATALOG as REPOS,
)
from neura.telemetry.repo_catalog import (
    NEURA_OWNER,
    CatalogRepo,
    build_catalog,
    canonical_name,
    canonicalize,
    describe,
    strip_worktree_suffix,
)
from neura.telemetry.session_digest import DigestUnit

T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"


def unit(text: str, speaker: str = "human", *, sid: str = "root", seq: int = 0) -> DigestUnit:
    return DigestUnit(
        session_id=sid, seq=seq, speaker=speaker, occurred_at=T0, text=text, is_root=sid == "root"
    )


CATALOG = build_catalog(
    [
        ("abhirupghosh", "platform", 400),
        ("", "pepper", 50),
        ("abhirupghosh", "neura-frontend", 300),
        ("abhirupghosh", "neura", 20),
        ("abhirupghosh", "neura", 200),
        ("", "UI", 10),
        ("", "scratchpad", 3),
        ("", ".responsive-worktrees", 9),
    ]
)


def evidence(**kw: object) -> ra.FamilyEvidence:
    base: dict[str, object] = {
        "root_id": "root",
        "user_id": "u1",
        "tool": "claude",
        "units": [unit("Fix the jev client"), unit("Done.", "assistant", seq=1)],
    }
    base.update(kw)
    return ra.FamilyEvidence(**base)  # type: ignore[arg-type]


# ---------------------------------------------------------------- catalog

#: Names the 2026-10-05 production evaluation found in telemetry that are not
#: repositories (generic words, plain directories, tool-private worktrees).
NOT_REPOS = [
    "can",
    "any",
    "here",
    "backend",
    "references",
    "help",
    "repo",
    "github",
    "memory",
    "tests",
    "head",
    "base",
    "sessions",
    "renders",
    "workspace",
    ".responsive-worktrees",
    "ui-govern-remaining-2026-09-24",
    ".ui-govern-remaining",
    "worksheets",
    "i-n",
    "Neura Context",
    "harness-research",
    "harness-e03-review-20260919",
    "",
    None,
]


class TestCatalog:
    @pytest.mark.parametrize(
        ("owner", "name", "expected"),
        [
            ("abhirupghosh", "platform", "abhirupghosh/platform"),
            (None, "pepper", "abhirupghosh/platform"),
            (None, "Pepper", "abhirupghosh/platform"),
            (None, "neura-worktrees", "abhirupghosh/platform"),
            (None, "neura-wt-ci-cost-a", "abhirupghosh/platform"),
            (None, "di", "abhirupghosh/document-intelligence"),
            (None, "di-worktrees", "abhirupghosh/document-intelligence"),
            (None, "document-intelligence-staging", "abhirupghosh/document-intelligence"),
            (None, "neura-frontend-worktrees", "abhirupghosh/neura-frontend"),
            (None, "neura-worktrees", "abhirupghosh/neura"),
            (None, "neura-worktrees", "abhirupghosh/neura"),
            (None, "neura-wt-remove-docs-index", "abhirupghosh/neura"),
            (None, "tenant-config-wt", "abhirupghosh/tenant-config"),
            ("abhirupghosh", "data-loader", "abhirupghosh/neura-legacy"),
            (None, "ui", "abhirupghosh/UI"),
            (None, "abhirupghosh/repobox", "abhirupghosh/repobox"),
            (None, "https://github.com/abhirupghosh/leo.git", "abhirupghosh/leo"),
            ("xai-org", "grok-build", "xai-org/grok-build"),
            # Resolution is by name: a fork names the same code.
            ("someone-else", "neura-frontend", "abhirupghosh/neura-frontend"),
        ],
    )
    def test_canonicalize(self, owner: str | None, name: str, expected: str) -> None:
        ref = canonicalize(owner, name)
        assert ref is not None and ref.full_name == expected

    @pytest.mark.parametrize("name", NOT_REPOS)
    def test_non_repositories_are_not_canonical(self, name: str | None) -> None:
        assert canonicalize(None, name) is None

    def test_spellings_are_unique_lower_case_and_safe(self) -> None:
        seen: dict[str, str] = {}
        for ref in REPOS:
            for spelling in ref.spellings():
                assert spelling == spelling.lower()
                assert spelling not in seen, (spelling, seen.get(spelling))
                seen[spelling] = ref.key
        assert len(seen) == len(repo_catalog.BY_SPELLING)

    def test_a_spelling_and_its_stripped_form_never_disagree(self) -> None:
        """The SQL twin looks up either form; they must name the same repository."""
        for spelling, ref in repo_catalog.BY_SPELLING.items():
            stripped = canonicalize(None, strip_worktree_suffix(spelling))
            assert stripped is None or stripped.key == ref.key, spelling
        # And no canonical name is itself a worktree-suffixed name.
        assert all(strip_worktree_suffix(ref.name) == ref.key for ref in REPOS)

    def test_every_entry_is_described(self) -> None:
        for ref in REPOS:
            assert ref.owner and ref.name and ref.description.strip()
            assert len(ref.description) <= 200

    def test_build_catalog_counts_aliases_and_drops_non_repos(self) -> None:
        assert set(CATALOG) == {ref.key for ref in REPOS}
        # ``pepper`` is GitHub's redirect to ``platform``: one repository.
        assert CATALOG["platform"].sessions == 450
        assert CATALOG["platform"].label == "abhirupghosh/platform"
        assert CATALOG["neura"].sessions == 220
        assert CATALOG["ui"].owner == NEURA_OWNER and CATALOG["ui"].name == "UI"
        assert "scratchpad" not in CATALOG and ".responsive-worktrees" not in CATALOG

    def test_descriptions(self) -> None:
        assert "Next.js" in (describe("abhirupghosh", "neura-frontend") or "")
        assert describe(None, "pepper") == describe("abhirupghosh", "platform")
        assert describe(None, "scratchpad") is None
        assert canonical_name("Pepper") == "platform"
        assert canonical_name("repobox") == "repobox"
        assert canonical_name("workspace") == "workspace"


# ---------------------------------------------------------------- refs + mentions


class TestRepoRef:
    @pytest.mark.parametrize(
        ("value", "owner", "expected"),
        [
            ("abhirupghosh/platform", None, ("abhirupghosh", "platform")),
            ("https://github.com/abhirupghosh/repobox.git", None, ("abhirupghosh", "repobox")),
            ("neura", "abhirupghosh", ("abhirupghosh", "neura")),
            ("neura", None, ("", "neura")),
        ],
    )
    def test_parse(self, value: str, owner: str | None, expected: tuple[str, str]) -> None:
        ref = ra.RepoRef.parse(value, owner)
        assert ref is not None and (ref.owner, ref.name) == expected

    @pytest.mark.parametrize("value", [None, "", "code", ".claude", "/"])
    def test_rejects_non_repos(self, value: str | None) -> None:
        assert ra.RepoRef.parse(value) is None

    def test_key_folds_aliases(self) -> None:
        assert ra.RepoRef("", "pepper").key == "platform"


class TestMentions:
    def test_counts_names_paths_and_owner_names(self) -> None:
        text = (
            "Open ~/code/neura/src/x.py and abhirupghosh/neura-frontend; "
            "the abhirupghosh/platform backend too, and ~/data/code/neura-worktrees/x."
        )
        hits = ra.text_mentions(text, CATALOG)
        # The bare name, and the worktree container (an alias).
        assert hits["neura"] == 2
        assert hits["neura-frontend"] == 2  # bare name inside owner/name, and owner/name
        assert hits["platform"] == 1

    def test_never_counts_generic_words_or_non_repositories(self) -> None:
        text = (
            "Here you can help with any repo: run the tests in the backend workspace, "
            "check memory, the platform product, the UI, grab a quota, ask leo; di."
        )
        assert ra.text_mentions(text, CATALOG) == {}

    def test_generic_names_need_the_owner(self) -> None:
        assert "ui" not in ra.text_mentions("fix the UI please", CATALOG)
        assert ra.text_mentions("vendor abhirupghosh/UI here", CATALOG)["ui"] == 1

    def test_aliases_count_for_the_current_repo(self) -> None:
        assert ra.text_mentions("in the pepper checkout", CATALOG)["platform"] == 1


# ---------------------------------------------------------------- candidates


class TestCandidates:
    def test_evidence_first_then_owner_history(self) -> None:
        ev = evidence(
            cwd_repos=[ra.RepoRef("", "neura-frontend")],
            prs=[(ra.RepoRef("abhirupghosh", "neura"), 412)],
            paths=[ra.PathHit("/home/u/code/repobox/a.py", ra.RepoRef("", "repobox"), "edit", 3)],
        )
        got = ra.select_candidates(ev, CATALOG, ["platform", "neura"])
        labels = [c.label for c in got]
        assert labels[:2] == ["abhirupghosh/neura-frontend", "abhirupghosh/neura"]
        # A touched catalog repo nobody is attributed to yet is still a candidate.
        assert "abhirupghosh/repobox" in labels
        # The owner's usual repo fills the list, after the evidence.
        assert labels[-1] == "abhirupghosh/platform"
        assert got[1].reasons == ["pull request #412"]
        assert all(c.label != ra.NONE_LABEL for c in got)

    def test_caps_the_list(self) -> None:
        paths = [
            ra.PathHit(f"/x/{i}.py", ra.RepoRef(ref.owner, ref.name), "edit", 1)
            for i, ref in enumerate(REPOS[:30])
        ]
        got = ra.select_candidates(evidence(paths=paths), CATALOG, ["platform"])
        assert len(got) == ra.MAX_CANDIDATES

    def test_non_catalog_evidence_is_dropped_but_aliases_fold(self) -> None:
        ev = evidence(
            cwd_repos=[ra.RepoRef("", "workspace"), ra.RepoRef("", "neura-worktrees")],
            attributed=[(ra.RepoRef("", "worksheets"), "cwd_heuristic")],
            paths=[ra.PathHit("/tmp/i-n/a.py", ra.RepoRef("", "i-n"), "edit", 9)],
            branches=[("main", ra.RepoRef("", "harness-research"))],
        )
        got = ra.select_candidates(ev, CATALOG, [])
        assert [c.label for c in got] == ["abhirupghosh/platform"]
        assert got[0].reasons == ["launch directory"]
        # The raw evidence still reaches the state.
        assert "worksheets (cwd_heuristic)" in ra.build_state(ev).text

    def test_owner_history_outside_the_catalog_is_ignored(self) -> None:
        got = ra.select_candidates(evidence(), CATALOG, ["workspace", "repobox"])
        assert [c.key for c in got] == ["repobox"]

    def test_blind_ignores_evidence_but_keeps_mentions_and_history(self) -> None:
        ev = evidence(cwd_repos=[ra.RepoRef("", "neura-frontend")])
        got = ra.select_candidates(
            ev, CATALOG, ["platform"], text="change neura", blind=True
        )
        assert [c.key for c in got] == ["neura", "platform"]

    def test_no_evidence_no_history_no_candidates(self) -> None:
        assert ra.select_candidates(evidence(), CATALOG, []) == []


class TestNamesARepo:
    @pytest.mark.parametrize(
        "text",
        [
            "Fix auth in neura",
            "Polish the UI tokens",  # generic names count here
            "Port pepper's queue",
            "Work in di",
            "abhirupghosh/tenant-config specs",
        ],
    )
    def test_names_a_repo(self, text: str) -> None:
        assert ra.names_a_repo(text)

    @pytest.mark.parametrize("text", [None, "", "Make login work.", "Investigate the outage"])
    def test_names_no_repo(self, text: str | None) -> None:
        assert not ra.names_a_repo(text)


# ---------------------------------------------------------------- state


class TestState:
    def full(self) -> ra.FamilyEvidence:
        return evidence(
            session_count=3,
            cwds=["/home/dev/code", "/tmp/x"],
            git_roots=[
                ra.GitRootHit(
                    "/home/dev/code/platform",
                    ra.RepoRef("abhirupghosh", "platform"),
                    "fix-auth",
                    False,
                    7,
                )
            ],
            attributed=[(ra.RepoRef("abhirupghosh", "neura"), "git_remote")],
            prs=[(ra.RepoRef("abhirupghosh", "platform"), 9)],
            commits=[(ra.RepoRef("abhirupghosh", "platform"), "abc1234def", "fix-auth")],
            branches=[("fix-auth", ra.RepoRef("abhirupghosh", "platform"))],
            paths=[
                ra.PathHit(f"/home/dev/code/platform/{GHP}.py", None, "edit", 2),
            ],
            digest_title="Fix auth in the backend",
            digest_goal="Make login work.",
        )

    def test_full_state_orders_evidence_by_strength(self) -> None:
        text = ra.build_state(self.full()).text
        order = [
            "Launch directories: ~/code; /tmp/x",
            "Git checkouts: ~/code/platform → abhirupghosh/platform (branch fix-auth), matched "
            "by 7 touched file(s)",
            "Already attributed by telemetry (this family): abhirupghosh/neura",
            "Pull requests: abhirupghosh/platform#9",
            "Commits: abc1234def in abhirupghosh/platform",
            "Branches: fix-auth (abhirupghosh/platform)",
            "Files touched (most first): edit ~/code/platform/",
            "- Title: Fix auth in the backend",
            "Human: Fix the jev client",
        ]
        positions = [text.index(line) for line in order]
        assert positions == sorted(positions)
        assert "3 session(s) (2 subagent/spawned)" in text
        # Home directories are shortened and shaped secrets redacted.
        assert "/home/dev" not in text and GHP not in text

    def test_blind_state_is_the_transcript_only(self) -> None:
        state = ra.build_state(self.full(), blind=True)
        for absent in ("Launch", "Git checkouts", "Pull requests", "~/code", "Title", "Commits"):
            assert absent not in state.text
        assert "Human: Fix the jev client" in state.text

    def test_state_is_bounded_and_keeps_the_ends(self) -> None:
        units = [unit("first ask " + "x" * 2_900)] + [
            unit("middle " + "y" * 1_900, "assistant", seq=i) for i in range(1, 40)
        ]
        units.append(unit("final answer", "assistant", seq=99))
        state = ra.build_state(evidence(units=units, unloaded=5))
        assert len(state.text) <= ra.STATE_BUDGET_CHARS
        assert "first ask" in state.text and "final answer" in state.text
        assert "omitted" in state.text and state.units_omitted > 5


# ---------------------------------------------------------------- questions + decision


def candidates() -> list[ra.Candidate]:
    return [
        ra.Candidate(CATALOG["neura"]),
        ra.Candidate(CATALOG["neura-frontend"]),
        ra.Candidate(CatalogRepo("", "scratchpad")),
    ]


def test_thresholds() -> None:
    assert (ra.PRIMARY_MIN_P, ra.SECONDARY_MIN_P) == (0.95, 0.95)
    assert ra.SWEEP_THRESHOLDS == (0.6, 0.7, 0.8, 0.9, 0.95)


class TestQuestions:
    def test_shape(self) -> None:
        qs = ra.question_set(candidates())
        assert qs.key == ra.QUESTION_SET_KEY == f"repo_attribution.v{ra.QUESTION_SET_VERSION}"
        choice = qs.questions[ra.PRIMARY_QUESTION]
        assert choice["type"] == "choice"
        assert list(choice["criteria"]) == [
            "abhirupghosh/neura",
            "abhirupghosh/neura-frontend",
            "scratchpad",
            "none",
        ]
        touched = qs.questions["touched::abhirupghosh/neura-frontend"]
        assert touched["type"] == "boolean"
        assert (
            "abhirupghosh/neura-frontend (Neura v2 product web app"
            in (touched["instructions"])
        )
        assert len(qs.questions) == 4

    def test_estimate_counts_state_and_questions(self) -> None:
        qs = ra.question_set(candidates())
        assert ra.estimate_tokens("x" * 3_500, qs) > 1_000


def answers(probs: dict[str, float], touched: dict[str, float], choice: str | None = None) -> dict:
    out: dict = {
        ra.PRIMARY_QUESTION: {
            "type": "choice",
            "choice": choice or max(probs, key=lambda k: probs[k]),
            "probabilities": probs,
        }
    }
    for label, p in touched.items():
        out[f"touched::{label}"] = {"type": "boolean", "probability": p}
    return out


def _decide(*args: object) -> ra.Decision:
    """The decision rule at fixed thresholds, so these cases do not move with the tuned defaults."""
    return ra.decide(*args, primary_min_p=0.7, secondary_min_p=0.85)  # type: ignore[arg-type]


class TestDecide:
    def test_primary_above_threshold_and_secondaries_exclude_it(self) -> None:
        d = _decide(
            answers(
                {"abhirupghosh/neura": 0.82, "none": 0.1},
                {
                    "abhirupghosh/neura": 0.95,
                    "abhirupghosh/neura-frontend": 0.9,
                    "scratchpad": 0.84,
                },
            ),
            candidates(),
        )
        assert d.primary is not None and d.primary.key == "neura"
        assert d.primary_probability == pytest.approx(0.82)
        assert [(r.key, p) for r, p in d.secondaries] == [("neura-frontend", 0.9)]
        assert d.as_record()["primary_min_p"] == 0.7
        assert [r.key for r in d.repos()] == ["neura", "neura-frontend"]

    def test_thresholds_can_be_overridden(self) -> None:
        got = answers(
            {"abhirupghosh/neura": 0.82, "none": 0.1},
            {"abhirupghosh/neura-frontend": 0.8},
        )
        strict = ra.decide(got, candidates(), primary_min_p=0.9, secondary_min_p=0.95)
        assert strict.primary is None and strict.secondaries == []
        loose = ra.decide(got, candidates(), primary_min_p=0.6, secondary_min_p=0.75)
        assert loose.primary is not None and [r.key for r, _ in loose.secondaries] == [
            "neura-frontend"
        ]
        assert loose.as_record()["secondary_min_p"] == 0.75

    def test_below_threshold_or_none_means_no_primary(self) -> None:
        low = _decide(
            answers({"abhirupghosh/neura": 0.65, "none": 0.35}, {}), candidates()
        )
        assert low.primary is None and low.top_label == "abhirupghosh/neura"
        assert low.top_probability == pytest.approx(0.65)
        none = _decide(answers({"none": 0.9, "scratchpad": 0.1}, {"scratchpad": 0.9}), candidates())
        assert none.primary is None and none.top_label == "none"
        # Secondaries still count without a primary.
        assert [r.key for r, _ in none.secondaries] == ["scratchpad"]

    def test_threshold_is_inclusive(self) -> None:
        d = ra.decide(answers({"scratchpad": ra.PRIMARY_MIN_P}, {}), candidates())
        assert d.primary is not None and d.primary.key == "scratchpad"

    def test_ignores_unasked_labels_and_bad_probabilities(self) -> None:
        d = _decide(
            answers(
                {"abhirupghosh/other": 0.99, "scratchpad": 0.7, "none": True},  # type: ignore[dict-item]
                {"scratchpad": 1.7, "abhirupghosh/neura-frontend": "high"},  # type: ignore[dict-item]
            ),
            candidates(),
        )
        assert d.primary is not None and d.primary.key == "scratchpad"
        assert d.choice_probabilities == {"scratchpad": 0.7}
        assert d.touched_probabilities == {} and d.secondaries == []

    def test_tie_goes_to_jevs_choice(self) -> None:
        d = ra.decide(
            answers(
                {"abhirupghosh/neura": 0.45, "scratchpad": 0.45, "none": 0.1},
                {},
                choice="scratchpad",
            ),
            candidates(),
        )
        assert d.top_label == "scratchpad"
        assert d.ranked_labels()[:2] == ["scratchpad", "abhirupghosh/neura"]

    def test_empty_answers(self) -> None:
        d = ra.decide({}, candidates())
        assert (d.primary, d.top_label, d.secondaries) == (None, None, [])


def test_question_fingerprint_is_pinned_to_the_version() -> None:
    """Any change to what jev is asked must bump ``QUESTION_SET_VERSION``.

    Re-pin both together: a new version re-infers every family once.
    """
    assert (ra.QUESTION_SET_VERSION, ra.question_fingerprint()) == (3, "1ba84f145c6cede5")
