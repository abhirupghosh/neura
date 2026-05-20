"""Tests for the ``neura docs`` CLI harness."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from neura import docs_cli
from neura.cli import main


def _metadata(
    *,
    md_path: str,
    html_path: str,
    section: str = "projects",
    title: str = "005",
    sync_mode: str = "manual",
) -> dict[str, Any]:
    generated = sync_mode == "generated"
    return {
        "doc_id": (
            f"architecture.schema.{Path(md_path).stem.lower()}"
            if generated
            else md_path.removesuffix(".md").replace("/", ".").lower()
        ),
        "title": title,
        "section": section,
        "type": "reference" if generated else "feature_spec",
        "doc_kind": "schema_reference" if generated else "project_spec",
        "status": "generated" if generated else "current",
        "sync_mode": sync_mode,
        "owners": [{"team": "docs-platform"}],
        "created_at": "2026-05-20",
        "last_updated": "2026-05-20",
        "last_reviewed_at": "2026-05-20",
        "review_due_at": "2026-06-20",
        "review_cadence": "30d" if generated else "90d",
        "human_summary": "Harness.",
        "machine_summary": "Harness.",
        "source_of_truth": (
            "manifest_generated_metadata" if generated else "markdown_frontmatter"
        ),
        "generated_from": "generated schema source" if generated else None,
        "audiences": ["engineer", "agent"],
        "systems": (
            ["architecture", "database", "docs-governance"]
            if generated
            else ["docs-governance"]
        ),
        "related_docs": {
            "implements": [],
            "depends_on": [],
            "governed_by": [],
            "verified_by": [],
            "supersedes": [],
            "superseded_by": [],
            "related_to": [],
        },
        "disclosure_group": "reference" if generated else "overview",
        "source_paths": {"md": md_path, "html": html_path},
        "metadata_quality": {
            "state": "needs_human_review",
            "inferred_from": [".docs-pairs.yaml", "existing frontmatter"]
            + (["generated schema output"] if generated else []),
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
                "change_type": "generated_refresh" if generated else "metadata_backfill",
                "summary": (
                    "Generated metadata from the schema docs manifest for the current "
                    "database schema reference."
                    if generated
                    else "Added required metadata."
                ),
                "content_changed": False,
                "reviewers": [],
                "related_pr": None,
            }
        ],
    }


def _write_doc_pair(
    root: Path,
    *,
    md_path: str,
    html_path: str,
    section: str = "projects",
    title: str = "005",
    sync_mode: str = "manual",
) -> None:
    metadata = _metadata(
        md_path=md_path,
        html_path=html_path,
        section=section,
        title=title,
        sync_mode=sync_mode,
    )
    block = yaml.safe_dump(metadata, sort_keys=False)
    if sync_mode != "generated":
        (root / md_path).write_text(f"---\n{block}---\n\n# Harness\n")
    else:
        (root / md_path).write_text("# public.organization\n")
    (root / html_path).write_text(f"<!---\n{block}--->\n<article>Harness</article>\n")


def _write_manifest(root: Path, *, include_html: bool = True) -> None:
    (root / "docs/projects").mkdir(parents=True, exist_ok=True)
    md_path = "docs/projects/005-agent-runtime-architecture.md"
    html_path = "docs/projects/005-agent-runtime-architecture.html"
    metadata = _metadata(md_path=md_path, html_path=html_path)
    block = yaml.safe_dump(metadata, sort_keys=False)
    (root / md_path).write_text(f"---\n{block}---\n\n# Harness\n")
    if include_html:
        (root / html_path).write_text(f"<!---\n{block}--->\n<article>Harness</article>\n")
    (root / ".docs-pairs.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "sections": [
                    {
                        "id": "projects",
                        "title": "Projects",
                        "order": 10,
                        "md_root": "docs/projects",
                        "html_root": "docs/projects",
                        "summary": "Project specs.",
                    }
                ],
                "pairs": [
                    {
                        "md_path": md_path,
                        "html_path": html_path,
                        "section": "projects",
                        "title": "005",
                        "summary": "Harness.",
                    }
                ],
            },
            sort_keys=False,
        )
    )


def _invoke_docs(args: list[str]) -> tuple[int | str | None, str]:
    with pytest.raises(SystemExit) as exc_info:
        main(["docs", *args])
    return exc_info.value.code, ""


def _run_docs(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int | str | None, str]:
    code, _ = _invoke_docs(args)
    return code, capsys.readouterr().out


def test_docs_check_clean(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_manifest(tmp_path)

    code, stdout = _run_docs(
        ["check", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )

    assert code == 0
    payload = json.loads(stdout)
    assert payload["status"] == "ok"
    assert payload["checked_pairs"] == 1
    assert payload["failures"] == []


def test_docs_check_missing_html_returns_pair_check_failure(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_manifest(tmp_path, include_html=False)

    code, stdout = _run_docs(
        ["check", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )

    assert code == docs_cli.PAIR_CHECK_FAILED
    payload = json.loads(stdout)
    assert payload["status"] == "failed"
    assert payload["failures"][0]["code"] == "missing_html"


def test_docs_check_one_sided_edit_returns_pair_check_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_manifest(tmp_path)
    monkeypatch.setattr(
        docs_cli,
        "_changed_paths",
        lambda _root, _since: ["docs/projects/005-agent-runtime-architecture.md"],
    )

    code, stdout = _run_docs(
        [
            "check",
            "--repo-root",
            str(tmp_path),
            "--since",
            "origin/main",
            "--format",
            "json",
        ],
        capsys,
    )

    assert code == docs_cli.PAIR_CHECK_FAILED
    payload = json.loads(stdout)
    assert payload["failures"][0]["code"] == "one_sided_edit"


def test_docs_check_missing_required_metadata_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_manifest(tmp_path)
    md_path = tmp_path / "docs/projects/005-agent-runtime-architecture.md"
    md_path.write_text("# Harness\n")

    code, stdout = _run_docs(
        ["check", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )

    assert code == docs_cli.PAIR_CHECK_FAILED
    payload = json.loads(stdout)
    assert payload["failures"][0]["code"] == "invalid_md_metadata"


def test_docs_check_duplicate_doc_id_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_manifest(tmp_path)
    _write_doc_pair(
        tmp_path,
        md_path="docs/projects/006-duplicate.md",
        html_path="docs/projects/006-duplicate.html",
        title="006",
    )
    manifest = yaml.safe_load((tmp_path / ".docs-pairs.yaml").read_text())
    manifest["pairs"].append(
        {
            "md_path": "docs/projects/006-duplicate.md",
            "html_path": "docs/projects/006-duplicate.html",
            "section": "projects",
            "title": "006",
            "summary": "Harness.",
        }
    )
    duplicate = yaml.safe_load(
        (tmp_path / "docs/projects/006-duplicate.md").read_text().split("---", 2)[1]
    )
    duplicate["doc_id"] = "docs.projects.005-agent-runtime-architecture"
    block = yaml.safe_dump(duplicate, sort_keys=False)
    (tmp_path / "docs/projects/006-duplicate.md").write_text(
        f"---\n{block}---\n\n# Harness\n"
    )
    (tmp_path / "docs/projects/006-duplicate.html").write_text(
        f"<!---\n{block}--->\n<article>Harness</article>\n"
    )
    (tmp_path / ".docs-pairs.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False))

    code, stdout = _run_docs(
        ["check", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )

    assert code == docs_cli.PAIR_CHECK_FAILED
    payload = json.loads(stdout)
    assert payload["failures"][0]["code"] == "duplicate_doc_id"


def test_docs_check_generated_schema_pair_skips_one_sided_edit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "docs/schema").mkdir(parents=True)
    _write_doc_pair(
        tmp_path,
        md_path="docs/schema/public.organization.md",
        html_path="docs/schema/public.organization.html",
        section="schema",
        title="public.organization",
        sync_mode="generated",
    )
    (tmp_path / ".docs-pairs.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "sections": [
                    {
                            "id": "schema",
                            "title": "Generated Schema",
                            "order": 30,
                            "md_root": "docs/schema",
                            "html_root": "docs/schema",
                            "summary": "Generated schema reference.",
                        }
                ],
                "pairs": [
                    {
                        "md_path": "docs/schema/public.organization.md",
                        "html_path": "docs/schema/public.organization.html",
                        "section": "schema",
                        "sync_mode": "generated",
                        "title": "public.organization",
                        "summary": "Harness.",
                    }
                ],
            },
            sort_keys=False,
        )
    )
    monkeypatch.setattr(
        docs_cli,
        "_changed_paths",
        lambda _root, _since: ["docs/schema/public.organization.html"],
    )

    code, stdout = _run_docs(
        [
            "check",
            "--repo-root",
            str(tmp_path),
            "--since",
            "origin/main",
            "--format",
            "json",
        ],
        capsys,
    )

    assert code == 0
    assert json.loads(stdout)["failures"] == []


def test_docs_new_scaffolds_pair_and_updates_manifest(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_manifest(tmp_path)

    code, _stdout = _run_docs(
        ["new", "projects", "010-new-doc", "--repo-root", str(tmp_path)],
        capsys,
    )

    assert code == 0
    assert (tmp_path / "docs/projects/010-new-doc.md").exists()
    assert (tmp_path / "docs/projects/010-new-doc.html").exists()
    manifest = yaml.safe_load((tmp_path / ".docs-pairs.yaml").read_text())
    assert manifest["pairs"][1]["md_path"] == "docs/projects/010-new-doc.md"
    assert manifest["pairs"][1]["html_path"] == "docs/projects/010-new-doc.html"
    assert "neura-docs-cli" in (tmp_path / "docs/projects/010-new-doc.md").read_text()


class _FakeEmbeddingService:
    def __init__(self, *, model: str, base_url: str = "") -> None:
        self.model = model
        self.base_url = base_url

    def embed(self, texts: list[str], *, install: bool) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            seed = sum(ord(character) for character in text)
            vectors.append(
                [
                    round((seed % 17) / 17, 8),
                    round((len(text) % 13) / 13, 8),
                    round((len(text.split()) % 11) / 11, 8),
                ]
            )
        return vectors


def test_docs_index_build_check_explain_retrieve_read_plan_stale_and_graph(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_manifest(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)

    code, stdout = _run_docs(
        [
            "index",
            "build",
            "--with-embeddings",
            "--repo-root",
            str(tmp_path),
            "--format",
            "json",
        ],
        capsys,
    )
    assert code == 0
    assert json.loads(stdout)["status"] == "ok"
    assert (tmp_path / "docs/_agent/index.v1.json").exists()
    assert (tmp_path / "docs/_agent/embeddings.v1.jsonl").exists()

    code, stdout = _run_docs(
        ["index", "check", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )
    assert code == 0
    assert json.loads(stdout)["status"] == "ok"

    code, stdout = _run_docs(
        [
            "explain",
            "docs/projects/005-agent-runtime-architecture.md",
            "--repo-root",
            str(tmp_path),
            "--format",
            "json",
        ],
        capsys,
    )
    assert code == 0
    assert json.loads(stdout)["document"]["doc_id"] == (
        "docs.projects.005-agent-runtime-architecture"
    )

    code, stdout = _run_docs(
        [
            "retrieve",
            "harness docs governance",
            "--repo-root",
            str(tmp_path),
            "--format",
            "json",
        ],
        capsys,
    )
    assert code == 0
    assert json.loads(stdout)["mode"] == "semantic"

    code, stdout = _run_docs(
        [
            "read",
            "docs.projects.005-agent-runtime-architecture",
            "--repo-root",
            str(tmp_path),
            "--format",
            "json",
            "--content",
        ],
        capsys,
    )
    assert code == 0
    assert "# Harness" in json.loads(stdout)["content"]

    code, stdout = _run_docs(
        [
            "plan",
            "harness docs governance",
            "--repo-root",
            str(tmp_path),
            "--format",
            "json",
        ],
        capsys,
    )
    assert code == 0
    assert json.loads(stdout)["reading_plan"]

    code, stdout = _run_docs(
        ["stale", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )
    assert code == 0
    assert json.loads(stdout)["needs_human_review"]

    code, stdout = _run_docs(
        ["graph", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )
    assert code == 0
    assert json.loads(stdout)["graph"]["nodes"]


def test_docs_index_check_detects_stale_doc_after_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_manifest(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)
    code, _stdout = _run_docs(
        [
            "index",
            "build",
            "--with-embeddings",
            "--repo-root",
            str(tmp_path),
        ],
        capsys,
    )
    assert code == 0

    md_path = tmp_path / "docs/projects/005-agent-runtime-architecture.md"
    md_path.write_text(md_path.read_text() + "\nNew stale content.\n")

    code, stdout = _run_docs(
        ["index", "check", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )

    assert code == docs_cli.PAIR_CHECK_FAILED
    payload = json.loads(stdout)
    assert payload["status"] == "failed"
    assert {failure["code"] for failure in payload["failures"]} & {
        "stale_artifact",
        "embedding_content_hash_mismatch",
    }
