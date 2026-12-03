"""Unit tests (no database) for :mod:`neura.telemetry.repo_attribution_derivation`."""

from __future__ import annotations

import pytest

import neura.telemetry.repo_attribution as ra
import neura.telemetry.repo_attribution_derivation as rad
from neura.telemetry.git_context import GitContextRoot, RootIndex
from neura.telemetry.jev import JevError
from neura.telemetry.repo_catalog import CatalogRepo
from neura.telemetry.repo_derivation import is_slot


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (JevError("jev request rejected", status=401), "unavailable"),
        (JevError("jev request rejected", status=404, error_type="model_not_found"), "unavailable"),
        (JevError("jev request rejected", status=400, error_type="invalid_api_key"), "unavailable"),
        (JevError("jev served by non-ZDR provider 'x'"), "unavailable"),
        (JevError("jev failed after 4 attempts: x", status=429), "rate_limited"),
        (JevError("jev failed after 4 attempts: x", status=503), "transient"),
        (JevError("jev failed after 4 attempts: jev transport ReadTimeout"), "transient"),
        (JevError("jev request rejected", status=400, error_type="validation_error"), "family"),
        (ValueError("boom"), "family"),
    ],
)
def test_failure_kind(exc: BaseException, kind: str) -> None:
    assert rad.failure_kind(exc) == kind


def _row(path_abs: str, namespace: str, locator: str, action: str, n: int) -> dict:
    return {
        "path_abs": path_abs,
        "namespace": namespace,
        "locator": locator,
        "action": action,
        "n": n,
    }


def test_path_hits_prefer_git_roots_then_clone_prefixes_then_namespaces() -> None:
    roots = RootIndex([GitContextRoot("/home/u/work/app", "Acme", "app", "main")])
    rows = [
        _row("/home/u/work/app/src/a.py", "", "src/a.py", "read", 2),
        _row("/home/u/work/app/src/a.py", "", "src/a.py", "edit", 1),
        _row("/home/u/code/repobox/b.py", "", "b.py", "read", 5),
        _row("", "abhirupghosh/platform", "c.py", "read", 1),
        _row("/home/u/.claude/memory/x.md", "memory:claude", "x.md", "read", 9),
    ]
    hits, root_hits = rad._path_hits(rows, roots)
    by_path = {h.path: h for h in hits}
    # Edits first; actions merged per path, the strongest kept.
    assert hits[0].path == "/home/u/work/app/src/a.py"
    assert (hits[0].action, hits[0].count) == ("edit", 3)
    assert hits[0].repo == ra.RepoRef("Acme", "app")
    assert by_path["/home/u/code/repobox/b.py"].repo == ra.RepoRef("", "repobox")
    assert by_path["abhirupghosh/platform:c.py"].repo == ra.RepoRef("abhirupghosh", "platform")
    assert all("memory" not in h.path for h in hits)
    assert root_hits["/home/u/work/app"][1] == 3


def test_mode_score_metrics() -> None:
    score = rad.ModeScore()
    neura = CatalogRepo("abhirupghosh", "neura")
    ui = CatalogRepo("abhirupghosh", "UI")
    keys = {neura.label: neura.key, ui.label: ui.key}
    right = ra.Decision(
        top_label=neura.label,
        top_probability=0.9,
        primary=neura,
        primary_probability=0.9,
        secondaries=[(ui, 0.8)],
        choice_probabilities={neura.label: 0.9, ra.NONE_LABEL: 0.1},
        touched_probabilities={},
    )
    unsure = ra.Decision(
        top_label=ui.label,
        top_probability=0.5,
        primary=None,
        primary_probability=None,
        secondaries=[],
        choice_probabilities={ui.label: 0.5, neura.label: 0.4},
        touched_probabilities={},
    )
    score.add({"neura"}, "neura", right, keys)
    score.add({"neura", "ui"}, "neura", unsure, keys)
    report = score.report()
    assert report["primary_top1_accuracy"] == 0.5
    assert report["primary_top2_accuracy"] == 1.0
    assert report["primary_decided_rate"] == 0.5 and report["primary_decided_precision"] == 1.0
    # Predicted {neura, ui} vs {neura}; then {} vs {neura, ui}.
    assert report["multi_repo_precision"] == 0.5
    assert report["multi_repo_recall"] == pytest.approx(1 / 3, abs=1e-3)
    assert report["label_in_candidates"] == 1.0


@pytest.mark.parametrize(
    ("name", "source", "slot"),
    [
        (None, None, True),
        ("neura", "jev", True),
        ("workspace", "cwd_heuristic", True),
        ("worksheets", None, True),
        ("i-n", "file_paths", True),
        ("widgets", "git_remote", False),  # git-verified: the catalog is stale, not the evidence
        ("widgets", "git_context", False),
        ("neura", "cwd_heuristic", False),
        ("platform-worktrees", "cwd_heuristic", False),  # an alias is a catalog repository
        ("pepper", "file_paths", False),
    ],
)
def test_is_slot(name: str | None, source: str | None, slot: bool) -> None:
    assert is_slot(name, source) is slot


def test_a_touched_path_a_host_root_names_is_not_a_slot() -> None:
    assert is_slot("widgets", "file_paths", root_named=True) is False
    assert is_slot(None, None, root_named=True) is True


def test_family_labels_keep_catalog_repositories_only() -> None:
    attributed = [
        (ra.RepoRef("", "workspace"), "cwd_heuristic"),
        (ra.RepoRef("", "neura-frontend-worktrees"), "path_prefix"),
        (ra.RepoRef("abhirupghosh", "repobox"), "file_paths"),
    ]
    assert rad.family_labels(ra.RepoRef("", "pepper"), attributed) == (
        "platform",
        {"platform", "neura-frontend", "repobox"},
    )
    assert rad.family_labels(ra.RepoRef("acme", "widgets"), attributed) is None
    assert rad.family_labels(None, attributed) is None


def test_evaluation_evidence_withholds_the_label() -> None:
    ev = ra.FamilyEvidence(
        root_id="r",
        user_id="u",
        tool="claude",
        attributed=[(ra.RepoRef("abhirupghosh", "neura"), "git_remote")],
        digest_title="Request ids in neura",
        digest_goal="Make every request traceable.",
    )
    asked = rad.evaluation_evidence(ev)
    assert asked.attributed == [] and asked.digest_title is None
    assert asked.digest_goal == "Make every request traceable."
    # The production evidence is untouched.
    assert ev.digest_title == "Request ids in neura"


def test_sweep_moves_one_threshold_at_a_time() -> None:
    label = "abhirupghosh/neura"
    other = "abhirupghosh/neura-frontend"
    row = {
        "label": "neura",
        "labels": ["neura", "neura-frontend"],
        "full": {
            "candidates": [
                {"label": label, "owner": "abhirupghosh", "name": "neura"},
                {"label": other, "owner": "abhirupghosh", "name": "neura-frontend"},
            ],
            "answers": {
                ra.PRIMARY_QUESTION: {
                    "choice": label,
                    "probabilities": {label: 0.75, "none": 0.25},
                },
                f"touched::{other}": {"probability": 0.92},
            },
        },
    }
    got = {r["p"]: r for r in rad.sweep([row])["full"]}
    assert [got[p]["primary_decided_rate"] for p in ra.SWEEP_THRESHOLDS] == [1, 1, 0, 0, 0]
    # With the primary held at its default (0.95: the 0.75 primary is undecided),
    # only the secondary moves.
    assert [got[p]["multi_repo_recall"] for p in ra.SWEEP_THRESHOLDS] == [0.5, 0.5, 0.5, 0.5, 0.0]
    assert rad.sweep([row])["blind"][0]["primary_decided_rate"] is None
