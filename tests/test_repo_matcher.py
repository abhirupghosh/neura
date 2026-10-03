"""Tests for the cwd-derived ``repo_key`` → canonical ``owner/repo`` matcher.

Covers the pure :func:`match` matrix (exact / case-insensitive,
ambiguous multi-owner, no-match, sentinel + None passthrough) and the
async :func:`build_registry_index` wrapper (index shape, empty registry,
malformed-entry tolerance, fetch-failure resilience) with the enumerator
stubbed via ``monkeypatch``.

The matcher itself is IO-free apart from the one enumerator call inside
``build_registry_index``; we stub that call rather than touching Redis or
GitHub.
"""

from __future__ import annotations

import pytest

from neura.github.repos_enumerator import AppAccessibleRepo
from neura.telemetry import repo_matcher
from neura.telemetry.repo_derivation import REPO_KEY_NONE_SENTINEL
from neura.telemetry.repo_matcher import (
    RepoMatch,
    build_registry_index,
    match,
)


def _repo(full_name: str, *, installation_id: int = 1) -> AppAccessibleRepo:
    return AppAccessibleRepo(
        repo_full_name=full_name,
        html_url=f"https://github.com/{full_name}",
        description=None,
        installation_id=installation_id,
    )


def _index(*full_names: str) -> dict[str, list[AppAccessibleRepo]]:
    """Build a registry index from ``owner/repo`` strings, name-keyed."""
    out: dict[str, list[AppAccessibleRepo]] = {}
    for fn in full_names:
        name = fn.rpartition("/")[2]
        out.setdefault(name.lower(), []).append(_repo(fn))
    return out


# ---------------------------------------------------------------------------
# match() — pure matrix
# ---------------------------------------------------------------------------


class TestMatchExact:
    def test_single_owner_exact_match(self) -> None:
        idx = _index("abhirupghosh/neura")
        m = match("neura", idx)
        assert m == RepoMatch(
            repo_key="neura",
            repo_full_name="abhirupghosh/neura",
            repo_owner="abhirupghosh",
            repo_name="neura",
            matched=True,
            ambiguous=False,
        )

    def test_match_is_case_insensitive(self) -> None:
        idx = _index("abhirupghosh/neura")
        m = match("neura", idx)
        assert m.matched is True
        assert m.repo_owner == "abhirupghosh"
        # The full_name is preserved verbatim from the registry (canonical
        # casing), not lowercased to the derived key.
        assert m.repo_full_name == "abhirupghosh/neura"

    def test_derived_key_casing_does_not_matter(self) -> None:
        idx = _index("abhirupghosh/neura")
        m = match("Neura", idx)
        assert m.matched is True
        assert m.repo_owner == "abhirupghosh"

    def test_same_repo_under_multiple_installations_is_not_ambiguous(self) -> None:
        # Same (owner, repo) appearing twice (user + org install) is a
        # single distinct owner → a clean match, never ambiguous.
        idx: dict[str, list[AppAccessibleRepo]] = {
            "neura": [
                _repo("abhirupghosh/neura", installation_id=1),
                _repo("abhirupghosh/neura", installation_id=2),
            ]
        }
        m = match("neura", idx)
        assert m.matched is True
        assert m.ambiguous is False
        assert m.repo_owner == "abhirupghosh"


class TestMatchAmbiguous:
    def test_multi_owner_same_name_is_ambiguous(self) -> None:
        idx = _index("OrgA/widgets", "OrgB/widgets")
        m = match("widgets", idx)
        assert m.ambiguous is True
        assert m.matched is False
        # Never guess an owner on ambiguity.
        assert m.repo_owner is None
        assert m.repo_full_name is None
        assert m.repo_key == "widgets"


class TestMatchNoHit:
    def test_zero_hits_is_unmatched(self) -> None:
        idx = _index("abhirupghosh/neura")
        m = match("some-other-repo", idx)
        assert m.matched is False
        assert m.ambiguous is False
        assert m.repo_owner is None
        assert m.repo_full_name is None
        assert m.repo_key == "some-other-repo"

    def test_empty_index_is_unmatched(self) -> None:
        m = match("neura", {})
        assert m.matched is False
        assert m.ambiguous is False
        assert m.repo_key == "neura"


class TestMatchPassthrough:
    def test_none_key_passes_through(self) -> None:
        m = match(None, _index("abhirupghosh/neura"))
        assert m == RepoMatch(repo_key=None)

    def test_empty_string_key_passes_through(self) -> None:
        m = match("", _index("abhirupghosh/neura"))
        assert m.matched is False
        assert m.repo_key == ""

    def test_none_sentinel_passes_through(self) -> None:
        m = match(REPO_KEY_NONE_SENTINEL, _index("abhirupghosh/neura"))
        assert m.matched is False
        assert m.ambiguous is False
        assert m.repo_key == REPO_KEY_NONE_SENTINEL
        assert m.repo_owner is None


# ---------------------------------------------------------------------------
# build_registry_index() — async wrapper
# ---------------------------------------------------------------------------


class TestBuildRegistryIndex:
    @pytest.mark.asyncio
    async def test_indexes_by_lowercased_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _fake_enumerate(**_kwargs: object) -> list[AppAccessibleRepo]:
            return [
                _repo("abhirupghosh/neura"),
                _repo("abhirupghosh/code-telemetry"),
            ]

        monkeypatch.setattr(repo_matcher, "enumerate_app_accessible_repos", _fake_enumerate)
        idx = await build_registry_index()
        assert set(idx.keys()) == {"neura", "code-telemetry"}
        # The matcher resolves against it end-to-end.
        assert match("neura", idx).repo_owner == "abhirupghosh"

    @pytest.mark.asyncio
    async def test_collisions_keyed_under_one_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _fake_enumerate(**_kwargs: object) -> list[AppAccessibleRepo]:
            return [_repo("OrgA/widgets"), _repo("OrgB/widgets")]

        monkeypatch.setattr(repo_matcher, "enumerate_app_accessible_repos", _fake_enumerate)
        idx = await build_registry_index()
        assert len(idx["widgets"]) == 2
        assert match("widgets", idx).ambiguous is True

    @pytest.mark.asyncio
    async def test_empty_registry_yields_empty_index(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _fake_enumerate(**_kwargs: object) -> list[AppAccessibleRepo]:
            return []

        monkeypatch.setattr(repo_matcher, "enumerate_app_accessible_repos", _fake_enumerate)
        idx = await build_registry_index()
        assert idx == {}
        # Every key is then unmatched.
        assert match("neura", idx).matched is False

    @pytest.mark.asyncio
    async def test_fetch_failure_degrades_to_empty_index(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _boom(**_kwargs: object) -> list[AppAccessibleRepo]:
            raise RuntimeError("github unreachable")

        monkeypatch.setattr(repo_matcher, "enumerate_app_accessible_repos", _boom)
        # Must NOT raise into the request path — collapses to empty index.
        idx = await build_registry_index()
        assert idx == {}
        assert match("neura", idx).matched is False

    @pytest.mark.asyncio
    async def test_tolerates_malformed_registry_entries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _fake_enumerate(**_kwargs: object) -> list[AppAccessibleRepo]:
            return [
                _repo(""),  # empty full_name → skipped
                _repo("bare-name-no-owner"),  # no slash → indexed under bare name
                _repo("abhirupghosh/neura"),
            ]

        monkeypatch.setattr(repo_matcher, "enumerate_app_accessible_repos", _fake_enumerate)
        idx = await build_registry_index()
        # Empty entry dropped; the two well-formed-enough names present.
        assert set(idx.keys()) == {"bare-name-no-owner", "neura"}
        # A bare-name entry matches but has no owner.
        m = match("bare-name-no-owner", idx)
        assert m.matched is True
        assert m.repo_owner is None
        assert m.repo_name == "bare-name-no-owner"


class TestOwnerHint:
    """A stored git owner picks between same-named repos; it never invents one."""

    def test_owner_hint_resolves_two_owner_ambiguity(self) -> None:
        index = _index("alice/api", "bob/api")
        m = match("api", index, repo_owner="Bob")
        assert m.matched is True
        assert m.repo_full_name == "bob/api"
        assert m.ambiguous is False

    def test_unknown_owner_hint_stays_ambiguous(self) -> None:
        index = _index("alice/api", "bob/api")
        m = match("api", index, repo_owner="carol")
        assert m.matched is False
        assert m.ambiguous is True

    def test_owner_hint_does_not_invent_unregistered_repo(self) -> None:
        m = match("pepper", _index("alice/api"), repo_owner="abhirupghosh")
        assert m.matched is False
        assert m.repo_full_name is None

    def test_no_hint_keeps_single_owner_match(self) -> None:
        m = match("api", _index("alice/api"))
        assert m.matched is True
        assert m.repo_full_name == "alice/api"
