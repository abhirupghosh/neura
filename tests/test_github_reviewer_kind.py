"""Unit tests for :mod:`neura.github.reviewer_kind`.

Pure functions, no I/O — one case per branch plus the normalisation
edges (casing, the ``[bot]`` suffix) and a guard that every value the
classifier can emit is inside the CHECK constraint installed by
migration ``073_github_pr_comment_mining``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from neura.github.reviewer_kind import REVIEWER_KINDS, classify_author, normalize_login

_MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "neura"
    / "db"
    / "migrations"
    / "versions"
    / "073_github_pr_comment_mining.py"
)


class TestNormalizeLogin:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("greptile-apps", "greptile-apps"),
            ("Greptile-Apps[bot]", "greptile-apps"),
            ("  GitHub-Actions[bot]  ", "github-actions"),
            ("Alice", "alice"),
            ("", ""),
            (None, ""),
            (123, ""),  # defensive: GitHub should never send this
        ],
    )
    def test_normalisation(self, raw: object, expected: str) -> None:
        assert normalize_login(raw) == expected  # type: ignore[arg-type]


class TestClassifyAuthor:
    def test_plain_human(self) -> None:
        assert classify_author("abhirup", "User") == ("human", False)

    def test_human_without_user_type(self) -> None:
        # Cached payloads sometimes omit `type`; the missing suffix is
        # then the only signal and a plain login stays human.
        assert classify_author("abhirup", None) == ("human", False)

    def test_ai_reviewer_bot(self) -> None:
        assert classify_author("greptile-apps[bot]", "Bot") == ("ai_reviewer", True)

    def test_ai_reviewer_casing_and_suffix_normalised(self) -> None:
        # Same account, three spellings GitHub actually emits.
        assert classify_author("Greptile-Apps[bot]", "Bot") == ("ai_reviewer", True)
        assert classify_author("GREPTILE-APPS", "Bot") == ("ai_reviewer", True)
        assert classify_author("greptile-apps", None) == ("ai_reviewer", False)

    def test_ci_bot(self) -> None:
        assert classify_author("github-actions[bot]", "Bot") == ("ci_bot", True)

    def test_ci_bot_detected_by_suffix_without_user_type(self) -> None:
        assert classify_author("dependabot[bot]", None) == ("ci_bot", True)

    def test_unrecognised_bot_is_unknown_not_ci_bot(self) -> None:
        # Deliberate: an unknown bot may be a new AI reviewer, and
        # mislabelling it 'ci_bot' would silently drop real feedback.
        assert classify_author("brand-new-reviewer[bot]", "Bot") == ("unknown", True)

    def test_empty_login_is_unknown(self) -> None:
        assert classify_author("", "User") == ("unknown", False)
        assert classify_author(None, "User") == ("unknown", False)
        assert classify_author(None, "Bot") == ("unknown", True)

    def test_organization_author_is_human_side(self) -> None:
        # Organization comments are rare but they are not bot traffic.
        assert classify_author("abhirupghosh", "Organization") == ("human", False)


class TestKindsMatchMigrationCheckConstraint:
    def test_every_returned_kind_is_allowed_by_the_check(self) -> None:
        source = _MIGRATION.read_text()
        match = re.search(
            r"reviewer_kind IN \(([^)]*)\)",
            source,
        )
        assert match is not None, "CHECK constraint literal not found in migration 073"
        allowed = set(re.findall(r"'([a-z_]+)'", match.group(1)))
        assert allowed == set(REVIEWER_KINDS)

    @pytest.mark.parametrize(
        ("login", "user_type"),
        [
            ("abhirup", "User"),
            ("greptile-apps[bot]", "Bot"),
            ("github-actions[bot]", "Bot"),
            ("mystery[bot]", "Bot"),
            (None, None),
        ],
    )
    def test_classifier_output_stays_in_vocabulary(
        self, login: str | None, user_type: str | None
    ) -> None:
        kind, is_bot = classify_author(login, user_type)
        assert kind in REVIEWER_KINDS
        assert isinstance(is_bot, bool)


def test_neura_review_bot_is_an_ai_reviewer() -> None:
    assert classify_author("neura[bot]", "Bot") == ("ai_reviewer", True)
    assert classify_author("neura", None) == ("ai_reviewer", False)
