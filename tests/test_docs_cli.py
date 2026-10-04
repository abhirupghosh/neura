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


def _write_index_md(root: Path, body: str) -> None:
    metadata = _metadata(md_path="docs/index.md", section="docs", title="Index")
    block = yaml.safe_dump(metadata, sort_keys=False)
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs/index.md").write_text(f"---\n{block}---\n\n{body}")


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
    _write_docs_tree(tmp_path)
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
    _write_docs_tree(tmp_path)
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

    assert code == docs_cli.DOCS_CHECK_FAILED
    payload = json.loads(stdout)
    assert payload["status"] == "failed"
    assert {failure["code"] for failure in payload["failures"]} & {
        "stale_artifact",
        "embedding_content_hash_mismatch",
    }


# ---------------------------------------------------------------------------
# hand-authored questions (questions.v1.json v2 schema)
# ---------------------------------------------------------------------------


def _seed_doc_index_md_with_faq_markers(
    root: Path, *, before_markers: str = "", after_markers: str = ""
) -> None:
    """Create a docs/index.md with valid frontmatter and FAQ markers."""

    markers = "<!-- BEGIN FAQ -->\n<!-- END FAQ -->\n"
    _write_index_md(root, "# Stub\n\n" + before_markers + markers + after_markers)


def _build_index(tmp_path: Path, capsys: pytest.CaptureFixture[str], *args: str) -> dict[str, Any]:
    code, stdout = _run_docs(
        ["index", "build", "--repo-root", str(tmp_path), "--format", "json", *args],
        capsys,
    )
    assert code == 0, stdout
    return json.loads(stdout)


def _read_questions(tmp_path: Path) -> dict[str, Any]:
    return json.loads((tmp_path / "docs/_agent/questions.v1.json").read_text())


def test_index_build_emits_v2_questions_schema(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)

    _build_index(tmp_path, capsys)

    payload = _read_questions(tmp_path)
    assert payload["version"] == docs_cli.QUESTIONS_VERSION
    assert "auto_questions" in payload
    assert "hand_authored_questions" in payload
    assert isinstance(payload["auto_questions"], list)
    assert payload["auto_questions"], "auto_questions should be computed from doc metadata"
    assert payload["hand_authored_questions"] == []


def test_index_build_migrates_v1_to_v2_and_preserves_hand_block(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)

    # Initial build to populate docs/_agent.
    _build_index(tmp_path, capsys)

    # Pretend a previous build wrote the legacy v1 flat schema.
    legacy = {
        "version": 1,
        "questions": [{"id": "legacy01", "question": "Legacy auto question?", "doc_ids": ["x"]}],
    }
    (tmp_path / "docs/_agent/questions.v1.json").write_text(json.dumps(legacy, indent=2))

    # Rebuild — should migrate to v2 schema and treat the legacy flat list as auto-only.
    _build_index(tmp_path, capsys)
    payload = _read_questions(tmp_path)
    assert payload["version"] == docs_cli.QUESTIONS_VERSION
    assert payload["hand_authored_questions"] == []


def test_index_build_preserves_hand_authored_across_rebuilds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)
    _build_index(tmp_path, capsys)

    doc_id = "docs.projects.005-agent-runtime-architecture"
    hand_yaml = tmp_path / "docs/_agent/questions.hand.yaml"
    hand_yaml.write_text(
        yaml.safe_dump(
            [
                {
                    "question": "How does the harness work?",
                    "doc_ids": [doc_id],
                }
            ]
        )
    )
    _build_index(tmp_path, capsys)
    payload = _read_questions(tmp_path)
    assert len(payload["hand_authored_questions"]) == 1
    assert payload["hand_authored_questions"][0]["question"] == "How does the harness work?"
    assert payload["hand_authored_questions"][0]["doc_ids"] == [doc_id]

    # Delete the YAML and rebuild — the on-disk hand block must be preserved.
    hand_yaml.unlink()
    _build_index(tmp_path, capsys)
    payload = _read_questions(tmp_path)
    assert len(payload["hand_authored_questions"]) == 1
    assert payload["hand_authored_questions"][0]["question"] == "How does the harness work?"


def test_index_build_explicit_hand_authored_path_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)
    _build_index(tmp_path, capsys)

    doc_id = "docs.projects.005-agent-runtime-architecture"
    custom = tmp_path / "custom_faq.yaml"
    custom.write_text(
        yaml.safe_dump(
            [
                {
                    "question": "Custom-source question?",
                    "doc_ids": [doc_id],
                }
            ]
        )
    )
    _build_index(tmp_path, capsys, "--hand-authored-questions", str(custom))
    payload = _read_questions(tmp_path)
    assert len(payload["hand_authored_questions"]) == 1
    assert payload["hand_authored_questions"][0]["question"] == "Custom-source question?"


def test_index_build_explicit_hand_authored_path_missing_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)

    code, stdout = _run_docs(
        [
            "index",
            "build",
            "--repo-root",
            str(tmp_path),
            "--format",
            "json",
            "--hand-authored-questions",
            "does-not-exist.yaml",
        ],
        capsys,
    )
    assert code == 1
    payload = json.loads(stdout)
    assert payload["status"] == "error"
    assert "hand-authored questions file not found" in payload["message"]


def test_index_build_rejects_unknown_doc_id_in_hand_yaml(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)
    _build_index(tmp_path, capsys)

    (tmp_path / "docs/_agent/questions.hand.yaml").write_text(
        yaml.safe_dump([{"question": "Bad?", "doc_ids": ["does.not.exist"]}])
    )
    code, stdout = _run_docs(
        ["index", "build", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )
    assert code == 1
    payload = json.loads(stdout)
    assert payload["status"] == "error"
    assert "unknown" in payload["message"]


def test_index_check_accepts_arbitrary_hand_authored_questions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)
    _build_index(tmp_path, capsys, "--with-embeddings")

    # Hand-edit the on-disk hand block — index check must not flag it as stale.
    questions_path = tmp_path / "docs/_agent/questions.v1.json"
    payload = json.loads(questions_path.read_text())
    payload["hand_authored_questions"] = [
        {"id": "abc123", "question": "Anything goes here.", "doc_ids": ["whatever"]}
    ]
    questions_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    code, stdout = _run_docs(
        ["index", "check", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )
    assert code == 0, stdout
    assert json.loads(stdout)["status"] == "ok"


def test_index_check_rejects_mismatched_auto_questions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)
    _build_index(tmp_path, capsys, "--with-embeddings")

    questions_path = tmp_path / "docs/_agent/questions.v1.json"
    payload = json.loads(questions_path.read_text())
    payload["auto_questions"] = [{"id": "tampered", "question": "Tampered?", "doc_ids": ["x"]}]
    questions_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    code, stdout = _run_docs(
        ["index", "check", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )
    assert code == docs_cli.DOCS_CHECK_FAILED
    result = json.loads(stdout)
    assert result["status"] == "failed"
    codes = {failure["code"] for failure in result["failures"]}
    assert "stale_auto_questions" in codes


def test_index_check_emits_migration_failure_for_legacy_v1_schema(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)
    _build_index(tmp_path, capsys, "--with-embeddings")

    (tmp_path / "docs/_agent/questions.v1.json").write_text(
        json.dumps({"version": 1, "questions": []}, indent=2)
    )
    code, stdout = _run_docs(
        ["index", "check", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )
    assert code == docs_cli.DOCS_CHECK_FAILED
    codes = {failure["code"] for failure in json.loads(stdout)["failures"]}
    assert "questions_schema_migration_required" in codes


def test_index_check_rejects_non_list_hand_authored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)
    _build_index(tmp_path, capsys, "--with-embeddings")

    questions_path = tmp_path / "docs/_agent/questions.v1.json"
    payload = json.loads(questions_path.read_text())
    payload["hand_authored_questions"] = "not a list"
    questions_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    code, stdout = _run_docs(
        ["index", "check", "--repo-root", str(tmp_path), "--format", "json"],
        capsys,
    )
    assert code == docs_cli.DOCS_CHECK_FAILED
    codes = {failure["code"] for failure in json.loads(stdout)["failures"]}
    assert "invalid_hand_authored_questions" in codes


def test_index_build_rewrites_faq_block_in_docs_index_md(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)

    # Seed docs/index.md with empty markers; the build should fill the block.
    _seed_doc_index_md_with_faq_markers(tmp_path)

    doc_id = "docs.projects.005-agent-runtime-architecture"
    (tmp_path / "docs/_agent").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs/_agent/questions.hand.yaml").write_text(
        yaml.safe_dump([{"question": "How does the harness work?", "doc_ids": [doc_id]}])
    )
    _build_index(tmp_path, capsys)

    md_text = (tmp_path / "docs/index.md").read_text()
    assert "<!-- BEGIN FAQ -->" in md_text
    assert "<!-- END FAQ -->" in md_text
    assert "How does the harness work?" in md_text
    assert f"`{doc_id}`" in md_text


def test_index_build_skips_faq_rewrite_when_markers_absent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)

    _write_index_md(tmp_path, "# Stub\n\nNo markers here.\n")
    original_md = (tmp_path / "docs/index.md").read_text()

    _build_index(tmp_path, capsys)

    assert (tmp_path / "docs/index.md").read_text() == original_md


def test_index_build_no_hand_yaml_keeps_hand_block_empty_and_emits_v2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_docs_tree(tmp_path)
    monkeypatch.setattr(docs_cli, "OllamaEmbeddingService", _FakeEmbeddingService)

    _build_index(tmp_path, capsys)

    payload = _read_questions(tmp_path)
    assert payload["version"] == docs_cli.QUESTIONS_VERSION
    assert payload["hand_authored_questions"] == []
