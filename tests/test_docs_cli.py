"""Tests for the ``neura docs`` CLI harness."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from neura import docs_cli
from neura.cli import main

PRIMARY_DOC = "docs/projects/005-agent-runtime-architecture.md"
PRIMARY_DOC_ID = "docs.projects.005-agent-runtime-architecture"


def _metadata(
    *,
    md_path: str,
    section: str = "projects",
    title: str = "005",
) -> dict[str, Any]:
    return {
        "doc_id": md_path.removesuffix(".md").replace("/", ".").lower(),
        "title": title,
        "section": section,
        "type": "feature_spec",
        "doc_kind": "project_spec",
        "status": "current",
        "sync_mode": "manual",
        "owners": [{"team": "docs-platform"}],
        "created_at": "2026-05-20",
        "last_updated": "2026-05-20",
        "last_reviewed_at": "2026-05-20",
        "review_due_at": "2026-06-20",
        "review_cadence": "90d",
        "human_summary": "Harness.",
        "machine_summary": "Harness.",
        "source_of_truth": "markdown_frontmatter",
        "generated_from": None,
        "audiences": ["engineer", "agent"],
        "systems": ["docs-governance"],
        "related_docs": {
            "implements": [],
            "depends_on": [],
            "governed_by": [],
            "verified_by": [],
            "supersedes": [],
            "superseded_by": [],
            "related_to": [],
        },
        "disclosure_group": "overview",
        "source_paths": {"md": md_path},
        "metadata_quality": {
            "state": "needs_human_review",
            "inferred_from": ["existing frontmatter"],
            "review_required_fields": [
                "owners",
                "systems",
                "related_docs",
                "machine_summary",
            ],
        },
        "changelog": [
            {
                "date": "2026-05-20",
                "author": "docs-metadata-backfill",
                "change_type": "metadata_backfill",
                "summary": "Added required metadata.",
                "content_changed": False,
                "reviewers": [],
                "related_pr": None,
            }
        ],
    }


def _write_doc(root: Path, metadata: dict[str, Any], *, md_path: str | None = None) -> None:
    path = root / (md_path or metadata["source_paths"]["md"])
    path.parent.mkdir(parents=True, exist_ok=True)
    block = yaml.safe_dump(metadata, sort_keys=False)
    path.write_text(f"---\n{block}---\n\n# Harness\n")


def _write_docs_tree(root: Path) -> None:
    _write_doc(root, _metadata(md_path=PRIMARY_DOC))


def _invoke_docs(args: list[str]) -> tuple[int | str | None, str]:
    with pytest.raises(SystemExit) as exc_info:
        main(["docs", *args])
    return exc_info.value.code, ""


def _run_docs(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int | str | None, str]:
    code, _ = _invoke_docs(args)
    return code, capsys.readouterr().out


def _check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[Any, dict[str, Any]]:
    code, stdout = _run_docs(["check", "--repo-root", str(tmp_path), "--format", "json"], capsys)
    return code, json.loads(stdout)


def test_docs_check_clean(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_docs_tree(tmp_path)

    code, payload = _check(tmp_path, capsys)

    assert code == 0
    assert payload["status"] == "ok"
    assert payload["checked_docs"] == 1
    assert payload["checked_metadata"] == 1
    assert payload["failures"] == []


def test_docs_check_discovers_unregistered_markdown_without_a_manifest(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The file tree is the enumeration: a new doc is checked because it exists."""
    _write_docs_tree(tmp_path)
    _write_doc(tmp_path, _metadata(md_path="docs/runbooks/new-runbook.md", section="runbooks"))
    # Excluded directories hold markdown this repo does not author.
    for excluded in (
        "docs/_agent/notes.md",
        "docs/reviews/2026-09-24-some-branch-adversarial.md",
        "docs/design-system-unification/from-frontend/DESIGN.md",
    ):
        (tmp_path / excluded).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / excluded).write_text("# not an authored doc\n")

    code, payload = _check(tmp_path, capsys)

    assert code == 0
    assert payload["checked_docs"] == 2
    assert payload["checked_metadata"] == 2


def test_docs_check_fails_on_doc_without_frontmatter(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    (tmp_path / "docs/runbooks").mkdir(parents=True)
    (tmp_path / "docs/runbooks/bare.md").write_text("# Bare\n")

    code, payload = _check(tmp_path, capsys)

    assert code == docs_cli.DOCS_CHECK_FAILED
    assert payload["status"] == "failed"
    assert payload["failures"][0]["code"] == "missing_frontmatter"
    assert payload["failures"][0]["path"] == "docs/runbooks/bare.md"


def test_docs_check_fails_on_invalid_metadata(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    metadata = _metadata(md_path=PRIMARY_DOC)
    del metadata["review_due_at"]
    _write_doc(tmp_path, metadata)

    code, payload = _check(tmp_path, capsys)

    assert code == docs_cli.DOCS_CHECK_FAILED
    assert payload["failures"][0]["code"] == "invalid_md_metadata"
    assert "review_due_at" in payload["failures"][0]["hint"]


def test_docs_check_duplicate_doc_id_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    duplicate = _metadata(md_path="docs/projects/006-duplicate.md", title="006")
    duplicate["doc_id"] = PRIMARY_DOC_ID
    _write_doc(tmp_path, duplicate)

    code, payload = _check(tmp_path, capsys)

    assert code == docs_cli.DOCS_CHECK_FAILED
    assert payload["status"] == "failed"
    assert payload["failures"][0]["code"] == "duplicate_doc_id"


def test_docs_check_source_path_must_name_the_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    moved = "docs/projects/005-moved.md"
    _write_doc(tmp_path, _metadata(md_path=PRIMARY_DOC), md_path=moved)

    code, payload = _check(tmp_path, capsys)

    assert code == docs_cli.DOCS_CHECK_FAILED
    assert payload["failures"][0]["code"] == "md_source_path_mismatch"
    assert payload["failures"][0]["path"] == moved


def test_docs_metadata_source_paths_name_markdown_only(tmp_path: Path) -> None:
    """``source_paths`` names only the markdown; a stray ``html`` key is ignored."""
    metadata = _metadata(md_path=PRIMARY_DOC)
    metadata["source_paths"]["html"] = "docs/projects/005-agent-runtime-architecture.html"

    parsed = docs_cli.DocMetadata.model_validate(metadata)

    assert docs_cli._metadata_dict(parsed)["source_paths"] == {"md": PRIMARY_DOC}


def test_docs_new_scaffolds_markdown_only(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)

    code, _stdout = _run_docs(
        ["new", "projects", "010-new-doc", "--repo-root", str(tmp_path)],
        capsys,
    )

    assert code == 0
    md_text = (tmp_path / "docs/projects/010-new-doc.md").read_text()
    assert "neura-docs-cli" in md_text
    assert not (tmp_path / "docs/projects/010-new-doc.html").exists()
    assert not (tmp_path / ".docs-pairs.yaml").exists()

    code, payload = _check(tmp_path, capsys)
    assert code == 0
    assert payload["checked_metadata"] == 2
