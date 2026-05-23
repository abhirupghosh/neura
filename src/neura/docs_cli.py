"""`neura docs` — local documentation harness and agent index helpers."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
import time
from datetime import date, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MANIFEST_NAME = ".docs-pairs.yaml"
PAIR_CHECK_FAILED = 3
AGENT_DIR = Path("docs/_agent")
AGENT_CHUNKS_DIR = AGENT_DIR / "chunks"
AGENT_INDEX = AGENT_DIR / "index.v1.json"
AGENT_GRAPH = AGENT_DIR / "graph.v1.json"
AGENT_STALENESS = AGENT_DIR / "staleness.v1.json"
AGENT_QUESTIONS = AGENT_DIR / "questions.v1.json"
AGENT_HAND_QUESTIONS = AGENT_DIR / "questions.hand.yaml"
AGENT_EMBEDDINGS = AGENT_DIR / "embeddings.v1.jsonl"
AGENT_VERSION = 1
QUESTIONS_VERSION = 2
DOCS_INDEX_MD = Path("docs/index.md")
DOCS_INDEX_HTML = Path("docs/index.html")
FAQ_BEGIN_MARKER = "<!-- BEGIN FAQ -->"
FAQ_END_MARKER = "<!-- END FAQ -->"
FAQ_BEGIN_MARKER_HTML = "<!-- BEGIN FAQ -->"
FAQ_END_MARKER_HTML = "<!-- END FAQ -->"
EMBEDDING_PROVIDER = "ollama"
EMBEDDING_MODEL = "all-minilm"
OLLAMA_BASE_URL = "http://127.0.0.1:11434"
EMBEDDING_BATCH_SIZE = 4
EMBEDDING_MAX_CHARS = 80
EMBEDDING_DIMENSIONS = 384
EMBEDDING_PARAMS = {
    "service": "ollama",
    "endpoint": "/api/embed",
    "max_chars": EMBEDDING_MAX_CHARS,
    "truncate": True,
    "round_digits": 8,
}
ALLOWED_CHANGE_TYPES = {
    "created",
    "updated",
    "reviewed",
    "metadata_backfill",
    "corrected",
    "deprecated",
    "generated_refresh",
}
ALLOWED_RELATIONSHIP_TYPES = {
    "implements",
    "depends_on",
    "governed_by",
    "verified_by",
    "supersedes",
    "superseded_by",
    "related_to",
}


class DocsCliError(RuntimeError):
    """Raised for user-facing docs CLI failures."""


class _Format(StrEnum):
    TABLE = "table"
    JSON = "json"


class Section(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    order: float = 999
    md_root: Path
    html_root: Path
    summary: str

    @field_validator("id", "title", "summary")
    @classmethod
    def _require_non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value.strip()

    @field_validator("md_root", "html_root")
    @classmethod
    def _require_repo_relative_path(cls, value: Path) -> Path:
        return _validate_manifest_path(value)


class Pair(BaseModel):
    model_config = ConfigDict(frozen=True)

    md_path: Path
    html_path: Path
    section: str
    sync_mode: Literal["manual", "generated"] = "manual"
    title: str | None = None
    order: float | None = None
    summary: str | None = None

    @field_validator("md_path", "html_path")
    @classmethod
    def _require_repo_relative_path(cls, value: Path) -> Path:
        return _validate_manifest_path(value)

    @model_validator(mode="after")
    def _generated_pairs_are_schema_only(self) -> Pair:
        if self.sync_mode != "generated":
            return self
        if not (
            self.md_path.parent == Path("docs/schema")
            and self.md_path.suffix == ".md"
            and self.html_path.parent == Path("docs/schema")
            and self.html_path.suffix == ".html"
        ):
            raise ValueError(
                "sync_mode=generated is only supported for generated docs/schema pairs"
            )
        return self


class Owner(BaseModel):
    model_config = ConfigDict(frozen=True)

    team: str | None = None
    person: str | None = None

    @model_validator(mode="after")
    def _require_team_or_person(self) -> Owner:
        if not (self.team or self.person):
            raise ValueError("owner must include team or person")
        return self


class SourcePaths(BaseModel):
    model_config = ConfigDict(frozen=True)

    md: Path
    html: Path

    @field_validator("md", "html")
    @classmethod
    def _require_repo_relative_path(cls, value: Path) -> Path:
        return _validate_manifest_path(value)


class MetadataQuality(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: Literal["needs_human_review", "human_reviewed"]
    inferred_from: list[str] = Field(default_factory=list)
    review_required_fields: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _inferred_metadata_names_review_work(self) -> MetadataQuality:
        if self.state == "needs_human_review" and (
            not self.inferred_from or not self.review_required_fields
        ):
            raise ValueError(
                "needs_human_review metadata must name inferred sources and review-required fields"
            )
        return self


class ChangelogEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    date: date
    author: str
    change_type: str
    summary: str
    content_changed: bool
    reviewers: list[str] = Field(default_factory=list)
    related_pr: str | None = None

    @field_validator("author", "summary")
    @classmethod
    def _require_non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value.strip()

    @field_validator("change_type")
    @classmethod
    def _require_known_change_type(cls, value: str) -> str:
        if value not in ALLOWED_CHANGE_TYPES:
            allowed = ", ".join(sorted(ALLOWED_CHANGE_TYPES))
            raise ValueError(f"must be one of: {allowed}")
        return value


class DocMetadata(BaseModel):
    model_config = ConfigDict(frozen=True)

    doc_id: str
    title: str
    section: str
    type: str
    doc_kind: str
    status: str
    sync_mode: Literal["manual", "generated"]
    owners: list[Owner] = Field(min_length=1)
    created_at: date
    last_updated: date
    last_reviewed_at: date
    review_due_at: date
    review_cadence: str
    human_summary: str
    machine_summary: str
    source_of_truth: Literal[
        "markdown_frontmatter",
        "manifest_generated_metadata",
        "immutable_markdown_html_registry",
    ]
    generated_from: str | None = None
    audiences: list[str] = Field(min_length=1)
    systems: list[str] = Field(min_length=1)
    related_docs: dict[str, list[str]] = Field(default_factory=dict)
    disclosure_group: str
    source_paths: SourcePaths
    metadata_quality: MetadataQuality
    changelog: list[ChangelogEntry] = Field(min_length=1)

    @field_validator(
        "doc_id",
        "title",
        "section",
        "type",
        "doc_kind",
        "status",
        "review_cadence",
        "human_summary",
        "machine_summary",
        "disclosure_group",
    )
    @classmethod
    def _require_non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value.strip()

    @field_validator("doc_id")
    @classmethod
    def _require_stable_doc_id(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", value):
            raise ValueError("must use lowercase letters, numbers, dots, underscores, and dashes")
        return value

    @field_validator("related_docs")
    @classmethod
    def _require_typed_relationships(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        unknown = sorted(set(value) - ALLOWED_RELATIONSHIP_TYPES)
        if unknown:
            allowed = ", ".join(sorted(ALLOWED_RELATIONSHIP_TYPES))
            raise ValueError(
                f"unknown relationship type(s): {', '.join(unknown)}; allowed: {allowed}"
            )
        return value

    @model_validator(mode="after")
    def _generated_metadata_names_source(self) -> DocMetadata:
        if self.sync_mode == "generated":
            if self.source_of_truth != "manifest_generated_metadata":
                raise ValueError(
                    "generated docs must use manifest_generated_metadata source_of_truth"
                )
            if not self.generated_from:
                raise ValueError("generated docs must name generated_from")
        if self.sync_mode == "manual" and self.source_of_truth not in {
            "markdown_frontmatter",
            "immutable_markdown_html_registry",
        }:
            raise ValueError(
                "manual docs must use markdown_frontmatter or "
                "immutable_markdown_html_registry source_of_truth"
            )
        return self


class ManifestConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: Literal[1]
    sections: list[Section] = Field(min_length=1)
    pairs: list[Pair] = Field(min_length=1)


class Manifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: Literal[1]
    sections: dict[str, Section]
    pairs: list[Pair]


class CheckFailure(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    path: str
    paired_path: str | None
    message: str
    hint: str


class CheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    checked_pairs: int
    checked_metadata: int
    failures: list[CheckFailure]
    changed_paths: list[str]


def _load_manifest(repo_root: Path) -> Manifest:
    manifest_path = repo_root / MANIFEST_NAME
    if not manifest_path.exists():
        raise ValueError(f"{MANIFEST_NAME} not found")

    raw = yaml.safe_load(manifest_path.read_text()) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{MANIFEST_NAME} must contain a YAML mapping")

    config = ManifestConfig.model_validate(raw)
    sections: dict[str, Section] = {}
    for section in config.sections:
        if section.id in sections:
            raise ValueError(f"duplicate section id: {section.id}")
        sections[section.id] = section

    seen_paths: set[Path] = set()
    for index, pair in enumerate(config.pairs):
        if pair.section not in sections:
            raise ValueError(f"pairs[{index}] references unknown section: {pair.section}")
        for path in (pair.md_path, pair.html_path):
            if path in seen_paths:
                raise ValueError(f"duplicate docs pair path: {path.as_posix()}")
            seen_paths.add(path)

    return Manifest(version=1, sections=sections, pairs=config.pairs)


def _validate_manifest_path(path: Path) -> Path:
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("must be a relative path inside the repo")
    return path


def _relative(path: Path, repo_root: Path) -> Path:
    try:
        return path.resolve().relative_to(repo_root.resolve())
    except ValueError:
        return path


def _as_posix(path: Path) -> str:
    return path.as_posix()


def _parse_markdown_metadata(raw: str) -> dict[str, Any]:
    match = re.match(r"\A---\s*\n([\s\S]*?)\n---\s*(?:\n|\Z)", raw)
    if not match:
        return {}
    parsed = yaml.safe_load(match.group(1)) or {}
    if not isinstance(parsed, dict):
        raise ValueError("frontmatter must be a YAML mapping")
    return parsed


def _parse_html_metadata(raw: str) -> dict[str, Any]:
    match = re.match(r"\A\s*<!---\s*\n([\s\S]*?)\n---\s*>\s*", raw)
    if not match:
        return {}
    parsed = yaml.safe_load(match.group(1)) or {}
    if not isinstance(parsed, dict):
        raise ValueError("HTML metadata comment must be a YAML mapping")
    return parsed


def _load_metadata_file(repo_root: Path, path: Path) -> dict[str, Any]:
    raw = (repo_root / path).read_text()
    if path.suffix == ".md":
        return _parse_markdown_metadata(raw)
    if path.suffix == ".html":
        return _parse_html_metadata(raw)
    raise ValueError(f"unsupported metadata file type: {path}")


def _generated_metadata(pair: Pair) -> DocMetadata:
    title = pair.title or pair.md_path.stem
    summary = pair.summary or f"Generated schema reference for {title}."
    doc_id = "architecture.schema." + pair.md_path.stem.lower()
    systems = ["architecture", "database", "docs-governance"]
    path_text = pair.md_path.as_posix().lower()
    if "billing" in path_text:
        systems.append("billing")
    if "integration" in path_text:
        systems.append("integrations")
    if "auth" in path_text or "fga" in path_text:
        systems.append("authz")
    return DocMetadata.model_validate(
        {
            "doc_id": doc_id,
            "title": title,
            "section": pair.section,
            "type": "reference",
            "doc_kind": "schema_reference",
            "status": "generated",
            "sync_mode": "generated",
            "owners": [{"team": "docs-platform"}],
            "created_at": "2026-05-20",
            "last_updated": "2026-05-20",
            "last_reviewed_at": "2026-05-20",
            "review_due_at": "2026-06-20",
            "review_cadence": "30d",
            "human_summary": summary,
            "machine_summary": summary,
            "source_of_truth": "manifest_generated_metadata",
            "generated_from": "generated schema source",
            "audiences": ["engineer", "agent"],
            "systems": sorted(systems),
            "related_docs": {
                "implements": [],
                "depends_on": [],
                "governed_by": [],
                "verified_by": [],
                "supersedes": [],
                "superseded_by": [],
                "related_to": [],
            },
            "disclosure_group": "reference",
            "source_paths": {
                "md": _as_posix(pair.md_path),
                "html": _as_posix(pair.html_path),
            },
            "metadata_quality": {
                "state": "needs_human_review",
                "inferred_from": [
                    MANIFEST_NAME,
                    "existing frontmatter",
                    "generated schema output",
                ],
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
                    "change_type": "generated_refresh",
                    "summary": (
                        "Generated metadata from the schema docs manifest for the "
                        "current database schema reference."
                    ),
                    "content_changed": False,
                    "reviewers": [],
                    "related_pr": None,
                }
            ],
        }
    )


def _metadata_dict(metadata: DocMetadata) -> dict[str, Any]:
    return metadata.model_dump(mode="json", exclude_none=True)


def _metadata_without_source_paths(metadata: DocMetadata) -> dict[str, Any]:
    data = _metadata_dict(metadata)
    data.pop("source_paths", None)
    return data


def _add_validation_failure(
    failures: list[CheckFailure],
    *,
    code: str,
    path: str,
    paired_path: str | None,
    message: str,
    hint: str,
) -> None:
    failures.append(
        CheckFailure(
            code=code,
            path=path,
            paired_path=paired_path,
            message=message,
            hint=hint,
        )
    )


def _validate_metadata_pair(
    repo_root: Path,
    pair: Pair,
    failures: list[CheckFailure],
    doc_ids: dict[str, str],
) -> bool:
    md = _as_posix(pair.md_path)
    html = _as_posix(pair.html_path)
    if not (repo_root / pair.md_path).exists() or not (repo_root / pair.html_path).exists():
        return False

    try:
        html_metadata = DocMetadata.model_validate(_load_metadata_file(repo_root, pair.html_path))
    except Exception as exc:
        _add_validation_failure(
            failures,
            code="invalid_html_metadata",
            path=html,
            paired_path=md,
            message=f"Invalid HTML metadata for docs pair: {html}",
            hint=str(exc),
        )
        return False

    try:
        if pair.sync_mode == "generated":
            md_metadata = _generated_metadata(pair)
        elif pair.md_path == Path("CONSTITUTION.md"):
            md_metadata = html_metadata
        else:
            md_metadata = DocMetadata.model_validate(_load_metadata_file(repo_root, pair.md_path))
    except Exception as exc:
        _add_validation_failure(
            failures,
            code="invalid_md_metadata",
            path=md,
            paired_path=html,
            message=f"Invalid markdown metadata for docs pair: {md}",
            hint=str(exc),
        )
        return False

    if md_metadata.doc_id in doc_ids:
        _add_validation_failure(
            failures,
            code="duplicate_doc_id",
            path=md,
            paired_path=doc_ids[md_metadata.doc_id],
            message=f"Duplicate doc_id: {md_metadata.doc_id}",
            hint="Choose a stable unique doc_id for exactly one page pair.",
        )
        return False
    doc_ids[md_metadata.doc_id] = md

    expected_source_paths = {
        "md": md,
        "html": html,
    }
    if _metadata_dict(md_metadata)["source_paths"] != expected_source_paths:
        _add_validation_failure(
            failures,
            code="md_source_path_mismatch",
            path=md,
            paired_path=html,
            message=f"Markdown metadata source_paths do not match manifest pair: {md}",
            hint=f"Set source_paths.md={md} and source_paths.html={html}.",
        )
        return False

    if _metadata_dict(html_metadata)["source_paths"] != expected_source_paths:
        _add_validation_failure(
            failures,
            code="html_source_path_mismatch",
            path=html,
            paired_path=md,
            message=f"HTML metadata source_paths do not match manifest pair: {html}",
            hint=f"Set source_paths.md={md} and source_paths.html={html}.",
        )
        return False

    if _metadata_without_source_paths(md_metadata) != _metadata_without_source_paths(html_metadata):
        _add_validation_failure(
            failures,
            code="metadata_parity",
            path=html,
            paired_path=md,
            message=f"HTML and Markdown logical metadata differ for docs pair: {md}",
            hint="Mirror the canonical logical metadata on both sides of the pair.",
        )
        return False

    return True


def _changed_paths(repo_root: Path, since: str) -> list[str]:
    commands = (
        ["git", "diff", "--name-only", f"{since}...HEAD"],
        ["git", "diff", "--name-only", since],
    )
    last_error = ""
    for command in commands:
        completed = subprocess.run(
            command,
            cwd=repo_root,
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode == 0:
            changed = {line.strip() for line in completed.stdout.splitlines() if line.strip()}
            for worktree_command in (
                ["git", "diff", "--name-only"],
                ["git", "diff", "--name-only", "--cached"],
                ["git", "ls-files", "--others", "--exclude-standard"],
            ):
                worktree_completed = subprocess.run(
                    worktree_command,
                    cwd=repo_root,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if worktree_completed.returncode != 0:
                    continue
                changed.update(
                    line.strip() for line in worktree_completed.stdout.splitlines() if line.strip()
                )
            return sorted(changed)
        last_error = completed.stderr.strip() or completed.stdout.strip()
    raise RuntimeError(last_error or f"git diff failed for --since={since}")


def _check_pairs(repo_root: Path, since: str | None = None) -> CheckResult:
    manifest = _load_manifest(repo_root)
    failures: list[CheckFailure] = []
    doc_ids: dict[str, str] = {}
    checked_metadata = 0

    path_to_pair: dict[str, Pair] = {}
    for pair in manifest.pairs:
        md = _as_posix(pair.md_path)
        html = _as_posix(pair.html_path)
        path_to_pair[md] = pair
        path_to_pair[html] = pair

        if not (repo_root / pair.md_path).exists():
            failures.append(
                CheckFailure(
                    code="missing_md",
                    path=md,
                    paired_path=html,
                    message=f"Missing markdown file for docs pair: {md}",
                    hint=f"Create {md} or remove its pair entry from {MANIFEST_NAME}.",
                )
            )
        if not (repo_root / pair.html_path).exists():
            failures.append(
                CheckFailure(
                    code="missing_html",
                    path=html,
                    paired_path=md,
                    message=f"Missing HTML file for docs pair: {html}",
                    hint=f"Create {html} or remove its pair entry from {MANIFEST_NAME}.",
                )
            )

        if _validate_metadata_pair(repo_root, pair, failures, doc_ids):
            checked_metadata += 1

    changed = _changed_paths(repo_root, since) if since else []
    changed_set = set(changed)
    for changed_path in changed:
        pair = path_to_pair.get(changed_path)
        if pair is None:
            continue
        md = _as_posix(pair.md_path)
        html = _as_posix(pair.html_path)
        paired = html if changed_path == md else md
        if pair.sync_mode == "generated":
            continue
        if pair.md_path == Path("CONSTITUTION.md") and changed_path == html:
            continue
        if paired not in changed_set:
            failures.append(
                CheckFailure(
                    code="one_sided_edit",
                    path=changed_path,
                    paired_path=paired,
                    message=f"Docs pair edited on one side only: {changed_path}",
                    hint=f"Update {paired} in the same diff.",
                )
            )

    return CheckResult(
        ok=not failures,
        checked_pairs=len(manifest.pairs),
        checked_metadata=checked_metadata,
        failures=failures,
        changed_paths=changed,
    )


def _run_bun_script(repo_root: Path, script: str) -> None:
    website_dir = repo_root / "frontend"
    if not website_dir.is_dir():
        raise DocsCliError("frontend/ not found")

    completed = subprocess.run(["bun", "run", script], cwd=website_dir, check=False)
    if completed.returncode != 0:
        raise DocsCliError(f"bun run {script} failed")


def _render_check(result: CheckResult, output: _Format) -> None:
    payload = {
        "status": "ok" if result.ok else "failed",
        "checked_pairs": result.checked_pairs,
        "checked_metadata": result.checked_metadata,
        "changed_paths": result.changed_paths,
        "failures": [
            {
                "code": failure.code,
                "path": failure.path,
                "paired_path": failure.paired_path,
                "message": failure.message,
                "hint": failure.hint,
            }
            for failure in result.failures
        ],
    }
    if output == _Format.JSON:
        print(json.dumps(payload, indent=2))
        return

    if result.ok:
        print(
            "docs pairs clean "
            f"({result.checked_pairs} pairs, {result.checked_metadata} metadata records checked)"
        )
        return

    print("Docs Pair Check Failures")
    print("Code\tPath\tPaired Path\tHint")
    for failure in result.failures:
        print(f"{failure.code}\t{failure.path}\t{failure.paired_path or '-'}\t{failure.hint}")
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::error file={failure.path}::{failure.message} {failure.hint}")


def _slug_path(section: str, slug: str, suffix: str) -> Path:
    clean_section = _clean_path_segment(section, "section")
    clean_slug = _clean_path_segment(slug, "slug")
    return Path("docs") / clean_section / f"{clean_slug}{suffix}"


def _clean_path_segment(value: str, label: str) -> str:
    stripped = value.strip().strip("/")
    if not stripped or stripped.startswith(".") or ".." in Path(stripped).parts:
        raise DocsCliError(f"{label} must be a relative path segment")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]*", stripped):
        raise DocsCliError(f"{label} contains unsupported characters")
    return stripped


def _title_from_slug(slug: str) -> str:
    return Path(slug).name.replace("-", " ").replace("_", " ").title()


def _read_manifest_yaml(repo_root: Path) -> dict[str, Any]:
    manifest_path = repo_root / MANIFEST_NAME
    raw = yaml.safe_load(manifest_path.read_text()) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{MANIFEST_NAME} must contain a YAML mapping")
    return raw


def _write_manifest_yaml(repo_root: Path, data: dict[str, Any]) -> None:
    manifest_path = repo_root / MANIFEST_NAME
    manifest_path.write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=False),
    )


def _ensure_new_pair(repo_root: Path, pair: Pair) -> None:
    data = _read_manifest_yaml(repo_root)
    pairs = data.setdefault("pairs", [])
    if not isinstance(pairs, list):
        raise ValueError(f"{MANIFEST_NAME}.pairs must be a list")

    md = _as_posix(pair.md_path)
    html = _as_posix(pair.html_path)
    for item in pairs:
        if not isinstance(item, dict):
            raise ValueError(f"{MANIFEST_NAME}.pairs entries must be mappings")
        if item.get("md_path") == md or item.get("html_path") == html:
            return

    pairs.append(
        {
            "md_path": md,
            "html_path": html,
            "section": pair.section,
            "title": pair.title,
            "summary": pair.summary,
        }
    )
    _write_manifest_yaml(repo_root, data)


def _new_doc_metadata(
    *,
    md_path: Path,
    html_path: Path,
    section: str,
    title: str,
    summary: str,
) -> dict[str, Any]:
    today = date.today()
    return {
        "doc_id": _as_posix(md_path.with_suffix("")).replace("/", ".").lower(),
        "title": title,
        "section": section,
        "type": "reference",
        "doc_kind": "reference",
        "status": "draft",
        "sync_mode": "manual",
        "owners": [{"team": "docs-platform"}],
        "created_at": today.isoformat(),
        "last_updated": today.isoformat(),
        "last_reviewed_at": today.isoformat(),
        "review_due_at": (today + timedelta(days=30)).isoformat(),
        "review_cadence": "30d",
        "human_summary": summary,
        "machine_summary": summary,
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
        "disclosure_group": "reference",
        "source_paths": {
            "md": _as_posix(md_path),
            "html": _as_posix(html_path),
        },
        "metadata_quality": {
            "state": "needs_human_review",
            "inferred_from": [MANIFEST_NAME, "neura docs new"],
            "review_required_fields": [
                "owners",
                "systems",
                "related_docs",
                "machine_summary",
            ],
        },
        "changelog": [
            {
                "date": today.isoformat(),
                "author": "neura-docs-cli",
                "change_type": "created",
                "summary": "Created paired Markdown and HTML documentation scaffold.",
                "content_changed": True,
                "reviewers": [],
                "related_pr": None,
            }
        ],
        "order": 999,
        "summary": summary,
    }


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _stable_json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def _stable_jsonl(rows: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n" for row in rows)


def _strip_markdown_frontmatter(raw: str) -> str:
    return re.sub(r"\A---\s*\n[\s\S]*?\n---\s*(?:\n|\Z)", "", raw, count=1)


def _markdown_excerpt(raw: str, limit: int = 420) -> str:
    text = _strip_markdown_frontmatter(raw)
    text = re.sub(r"```[\s\S]*?```", " ", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[[^\]]+\]\(([^)]+)\)", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[#>*_|~-]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _tokenize(value: str) -> set[str]:
    stopwords = {"the", "and", "for", "with", "from", "this", "that"}
    tokens: set[str] = set()
    normalized = re.sub(r"[_-]+", " ", value.lower())
    for token in re.findall(r"[a-z0-9]{3,}", normalized):
        if token in stopwords:
            continue
        tokens.add(token)
        if token.endswith("s") and len(token) > 4:
            tokens.add(token[:-1])
    return tokens


def _split_embedding_text(value: str, *, max_chars: int = EMBEDDING_MAX_CHARS) -> list[str]:
    if len(value) <= max_chars:
        return [value]
    parts: list[str] = []
    current = ""
    paragraphs = re.split(r"\n{2,}", value)
    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) > max_chars:
            if current:
                parts.append(current.strip())
                current = ""
            for start in range(0, len(paragraph), max_chars):
                parts.append(paragraph[start : start + max_chars].strip())
            continue
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) > max_chars:
            parts.append(current.strip())
            current = paragraph
        else:
            current = candidate
    if current.strip():
        parts.append(current.strip())
    return parts or [value[:max_chars]]


def _load_doc_metadata(repo_root: Path, pair: Pair) -> DocMetadata:
    if pair.sync_mode == "generated":
        return _generated_metadata(pair)
    if pair.md_path == Path("CONSTITUTION.md"):
        return DocMetadata.model_validate(_load_metadata_file(repo_root, pair.html_path))
    return DocMetadata.model_validate(_load_metadata_file(repo_root, pair.md_path))


def _doc_records(repo_root: Path) -> list[dict[str, Any]]:
    manifest = _load_manifest(repo_root)
    records: list[dict[str, Any]] = []
    for pair in manifest.pairs:
        metadata = _load_doc_metadata(repo_root, pair)
        md_path = repo_root / pair.md_path
        raw = md_path.read_text()
        content_hash = _sha256_text(raw)
        metadata_dict = _metadata_dict(metadata)
        records.append(
            {
                "metadata": metadata,
                "metadata_dict": metadata_dict,
                "md_path": pair.md_path,
                "html_path": pair.html_path,
                "raw_markdown": raw,
                "content_hash": content_hash,
                "text_excerpt": _markdown_excerpt(raw),
            }
        )
    return sorted(records, key=lambda item: item["metadata"].doc_id)


def _split_chunks(record: dict[str, Any]) -> list[dict[str, Any]]:
    metadata: DocMetadata = record["metadata"]
    body = _strip_markdown_frontmatter(record["raw_markdown"]).strip()
    if not body:
        body = metadata.machine_summary
    headings = [
        re.sub(r"\s+#*$", "", match.group(2)).strip()
        for match in re.finditer(r"^(#{1,3})\s+(.+?)\s*$", body, flags=re.MULTILINE)
    ]
    outline = "\n".join(f"- {heading[:80]}" for heading in headings[:3])
    content = str(record["text_excerpt"])[:EMBEDDING_MAX_CHARS]
    truncated = len(str(record["text_excerpt"])) > EMBEDDING_MAX_CHARS
    search_text = "\n".join(
        [
            metadata.title,
            metadata.machine_summary[:160],
            "Systems: " + ", ".join(metadata.systems),
            "Headings:",
            outline,
            "Content:",
            content,
        ]
    ).strip()
    return [
        {
            "version": AGENT_VERSION,
            "doc_id": metadata.doc_id,
            "chunk_id": f"{metadata.doc_id}::0000",
            "chunk_index": 0,
            "source_path": _as_posix(record["md_path"]),
            "heading_path": [metadata.title],
            "content": content,
            "search_text": search_text,
            "content_hash": _sha256_text(search_text),
            "tokens": sorted(_tokenize(search_text)),
            "truncated": truncated,
        }
    ]


def _extract_link_targets(repo_root: Path, record: dict[str, Any]) -> list[str]:
    raw = record["raw_markdown"]
    candidates = re.findall(r"\[[^\]]+\]\(([^)]+)\)", raw)
    candidates.extend(
        re.findall(
            r"`((?:docs|src|frontend|README|SETUP|CLAUDE|AGENTS)[^`]*?\.(?:md|html))`",
            raw,
        )
    )
    targets: set[str] = set()
    for candidate in candidates:
        target = candidate.split("#", 1)[0].strip()
        if not target or re.match(r"^[a-z]+://", target):
            continue
        target_path = Path(target)
        if target_path.is_absolute():
            continue
        if not (
            target_path.suffix in {".md", ".html"}
            or target_path.name in {"README.md", "SETUP.md", "CLAUDE.md"}
        ):
            continue
        if target.startswith("."):
            target_path = (repo_root / record["md_path"].parent / target_path).resolve()
            try:
                target_path = target_path.relative_to(repo_root.resolve())
            except ValueError:
                continue
        targets.add(target_path.as_posix())
    return sorted(targets)


def _embedding_params() -> dict[str, Any]:
    return dict(EMBEDDING_PARAMS)


def _embedding_hash(vector: list[float]) -> str:
    return _sha256_text(json.dumps(vector, separators=(",", ":")))


def _normalize_vector(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        return vector
    return [value / norm for value in vector]


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    left_norm = _normalize_vector(left)
    right_norm = _normalize_vector(right)
    return sum(a * b for a, b in zip(left_norm, right_norm, strict=True))


class OllamaEmbeddingService:
    def __init__(self, *, model: str, base_url: str = OLLAMA_BASE_URL) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")

    def ensure(self, *, install: bool) -> None:
        binary = self._binary()
        if binary is None and install:
            self._install()
            binary = self._binary()
        if binary is None:
            raise RuntimeError(
                "ollama is not installed. Re-run with --install-service or install "
                "Ollama from https://ollama.com/download."
            )
        if not self._api_ready():
            self._start(binary)
        if not self._api_ready(wait_seconds=20):
            raise RuntimeError("ollama service did not become ready on 127.0.0.1:11434")
        if not self._model_available():
            completed = subprocess.run(
                [binary, "pull", self.model],
                check=False,
                text=True,
            )
            if completed.returncode != 0:
                raise RuntimeError(f"ollama pull {self.model} failed")

    def embed(self, texts: list[str], *, install: bool) -> list[list[float]]:
        self.ensure(install=install)
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBEDDING_BATCH_SIZE):
            batch = texts[start : start + EMBEDDING_BATCH_SIZE]
            response = httpx.post(
                f"{self.base_url}/api/embed",
                json={
                    "model": self.model,
                    "input": batch,
                    "truncate": True,
                },
                timeout=300,
            )
            if response.status_code >= 400:
                raise RuntimeError(
                    "ollama /api/embed failed with "
                    f"HTTP {response.status_code}: {response.text[:500]}"
                )
            response.raise_for_status()
            payload = response.json()
            embeddings = payload.get("embeddings")
            if not isinstance(embeddings, list) or len(embeddings) != len(batch):
                raise RuntimeError("ollama /api/embed returned an unexpected response")
            for embedding in embeddings:
                if not isinstance(embedding, list):
                    raise RuntimeError("ollama /api/embed returned a non-list vector")
                vectors.append([round(float(value), 8) for value in embedding])
        return vectors

    def _binary(self) -> str | None:
        found = shutil.which("ollama")
        if found:
            return found
        for candidate in ("/usr/local/bin/ollama", "/usr/bin/ollama"):
            if Path(candidate).exists():
                return candidate
        return None

    def _api_ready(self, *, wait_seconds: int = 0) -> bool:
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                response = httpx.get(f"{self.base_url}/api/tags", timeout=2)
                if response.status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.5)

    def _model_available(self) -> bool:
        response = httpx.get(f"{self.base_url}/api/tags", timeout=10)
        response.raise_for_status()
        models = response.json().get("models", [])
        names = {
            item.get("name")
            for item in models
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        }
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        return self.model in names or wanted in names

    def _start(self, binary: str) -> None:
        if platform.system() == "Linux" and shutil.which("systemctl"):
            subprocess.run(
                ["sudo", "-n", "systemctl", "start", "ollama"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if self._api_ready(wait_seconds=5):
                return
        if platform.system() == "Darwin" and shutil.which("brew"):
            subprocess.run(
                ["brew", "services", "start", "ollama"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if self._api_ready(wait_seconds=5):
                return
        subprocess.Popen(  # noqa: S603
            [binary, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    def _install(self) -> None:
        system = platform.system()
        if system == "Darwin" and shutil.which("brew"):
            completed = subprocess.run(["brew", "install", "ollama"], check=False)
            if completed.returncode == 0:
                return
        if system in {"Linux", "Darwin"}:
            completed = subprocess.run(
                ["sh", "-c", "curl -fsSL https://ollama.com/install.sh | sh"],
                check=False,
            )
            if completed.returncode == 0:
                return
        raise RuntimeError(
            f"automatic Ollama install is not supported for {system}; install Ollama manually"
        )


def _load_embedding_rows(repo_root: Path) -> list[dict[str, Any]]:
    path = repo_root / AGENT_EMBEDDINGS
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError(f"{AGENT_EMBEDDINGS}:{line_number} must contain objects")
        rows.append(row)
    return rows


def _embedding_rows_by_chunk(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(row.get("chunk_id")): row for row in rows if isinstance(row.get("chunk_id"), str)}


def _embedding_failures(
    chunks: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    *,
    model: str,
) -> list[dict[str, str]]:
    failures: list[dict[str, str]] = []
    expected_ids = {chunk["chunk_id"] for chunk in chunks}
    rows_by_chunk = _embedding_rows_by_chunk(rows)
    params = _embedding_params()
    for chunk in chunks:
        row = rows_by_chunk.get(chunk["chunk_id"])
        if row is None:
            failures.append(
                {
                    "code": "missing_embedding",
                    "chunk_id": chunk["chunk_id"],
                    "message": "No stored embedding row exists for this chunk.",
                }
            )
            continue
        vector = row.get("embedding")
        if not isinstance(vector, list):
            failures.append(
                {
                    "code": "invalid_embedding_vector",
                    "chunk_id": chunk["chunk_id"],
                    "message": "Stored embedding vector is not a list.",
                }
            )
            continue
        expected = {
            "provider": EMBEDDING_PROVIDER,
            "model": model,
            "params": params,
            "content_hash": chunk["content_hash"],
            "embedding_hash": _embedding_hash([round(float(value), 8) for value in vector]),
            "dimensions": len(vector),
        }
        for key, value in expected.items():
            if row.get(key) != value:
                failures.append(
                    {
                        "code": f"embedding_{key}_mismatch",
                        "chunk_id": chunk["chunk_id"],
                        "message": f"Stored embedding {key} does not match the current chunk.",
                    }
                )
                break
    for chunk_id in sorted(set(rows_by_chunk) - expected_ids):
        failures.append(
            {
                "code": "extra_embedding",
                "chunk_id": chunk_id,
                "message": "Stored embedding row no longer maps to a current chunk.",
            }
        )
    return failures


def _build_embedding_rows(
    chunks: list[dict[str, Any]],
    *,
    model: str,
    install_service: bool,
) -> list[dict[str, Any]]:
    service = OllamaEmbeddingService(model=model)
    vectors = service.embed([chunk["search_text"] for chunk in chunks], install=install_service)
    params = _embedding_params()
    rows: list[dict[str, Any]] = []
    for chunk, vector in zip(chunks, vectors, strict=True):
        rows.append(
            {
                "version": AGENT_VERSION,
                "provider": EMBEDDING_PROVIDER,
                "model": model,
                "dimensions": len(vector),
                "params": params,
                "doc_id": chunk["doc_id"],
                "chunk_id": chunk["chunk_id"],
                "content_hash": chunk["content_hash"],
                "embedding_hash": _embedding_hash(vector),
                "embedding": vector,
            }
        )
    return rows


def _load_hand_authored_questions(
    repo_root: Path,
    *,
    source_path: Path | None,
    known_doc_ids: set[str],
) -> list[dict[str, Any]]:
    """Load hand-authored FAQ entries from a YAML file.

    Resolution order:
    1. Explicit ``source_path`` (``--hand-authored-questions PATH``) — fail loudly if missing.
    2. Default ``docs/_agent/questions.hand.yaml`` — missing is fine, returns [].

    Entries are validated and normalized to ``{"id", "question", "doc_ids"}``.
    All ``doc_ids`` must exist in ``known_doc_ids`` to keep the FAQ honest.
    """

    path: Path | None
    explicit = source_path is not None
    if explicit:
        candidate = source_path if source_path.is_absolute() else repo_root / source_path
        if not candidate.exists():
            raise RuntimeError(f"hand-authored questions file not found: {source_path}")
        path = candidate
    else:
        candidate = repo_root / AGENT_HAND_QUESTIONS
        path = candidate if candidate.exists() else None

    if path is None:
        return []

    raw = yaml.safe_load(path.read_text()) or []
    if isinstance(raw, dict) and "questions" in raw:
        raw = raw.get("questions") or []
    if not isinstance(raw, list):
        raise RuntimeError(
            f"hand-authored questions file must be a YAML list (got {type(raw).__name__})"
        )

    entries: list[dict[str, Any]] = []
    seen_questions: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise RuntimeError(f"hand-authored questions[{index}] must be a mapping")
        question = item.get("question")
        doc_ids = item.get("doc_ids")
        if not isinstance(question, str) or not question.strip():
            raise RuntimeError(
                f"hand-authored questions[{index}] must include a non-empty 'question'"
            )
        question = question.strip()
        if question in seen_questions:
            raise RuntimeError(f"duplicate hand-authored question: {question!r}")
        seen_questions.add(question)
        if not isinstance(doc_ids, list) or not doc_ids:
            raise RuntimeError(
                f"hand-authored questions[{index}] ({question!r}) must include a non-empty "
                "'doc_ids' list"
            )
        normalized_ids: list[str] = []
        for doc_id in doc_ids:
            if not isinstance(doc_id, str) or not doc_id.strip():
                raise RuntimeError(
                    f"hand-authored questions[{index}] ({question!r}) has a non-string doc_id"
                )
            doc_id = doc_id.strip()
            if doc_id not in known_doc_ids:
                raise RuntimeError(
                    f"hand-authored questions[{index}] ({question!r}) references unknown "
                    f"doc_id: {doc_id}"
                )
            normalized_ids.append(doc_id)
        entries.append(
            {
                "id": _sha256_text(f"hand:{question}")[:16],
                "question": question,
                "doc_ids": normalized_ids,
            }
        )
    return entries


def _read_existing_hand_authored_questions(repo_root: Path) -> list[dict[str, Any]]:
    """Read ``hand_authored_questions`` from the on-disk questions.v1.json, if any.

    Returns an empty list when the file is missing or uses the v1 flat schema.
    """

    path = repo_root / AGENT_QUESTIONS
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text())
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, dict):
        return []
    entries = payload.get("hand_authored_questions")
    if not isinstance(entries, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        question = entry.get("question")
        doc_ids = entry.get("doc_ids")
        if isinstance(question, str) and isinstance(doc_ids, list):
            cleaned.append(
                {
                    "id": entry.get("id") or _sha256_text(f"hand:{question}")[:16],
                    "question": question,
                    "doc_ids": [str(d) for d in doc_ids],
                }
            )
    return cleaned


def _render_faq_markdown_rows(hand_authored_questions: list[dict[str, Any]]) -> str:
    """Render the FAQ block body for docs/index.md from hand-authored entries."""

    if not hand_authored_questions:
        return (
            "<!-- This block is rewritten by `neura docs index build` from "
            "`docs/_agent/questions.hand.yaml`. -->\n\n"
            "_No hand-authored FAQ entries are configured yet._\n"
        )
    lines = [
        "<!-- This block is rewritten by `neura docs index build` from "
        "`docs/_agent/questions.hand.yaml`. Edit the YAML, not this table. -->",
        "",
        "| Question | Read in order |",
        "|---|---|",
    ]
    for entry in hand_authored_questions:
        chain = " &rarr; ".join(f"`{doc_id}`" for doc_id in entry["doc_ids"])
        question = entry["question"].replace("|", "\\|")
        lines.append(f"| {question} | {chain} |")
    return "\n".join(lines) + "\n"


def _render_faq_html_rows(hand_authored_questions: list[dict[str, Any]]) -> str:
    """Render the FAQ block body for docs/index.html from hand-authored entries."""

    if not hand_authored_questions:
        return (
            "<!-- Rewritten by `neura docs index build` from "
            "`docs/_agent/questions.hand.yaml`. -->\n"
            "<p><em>No hand-authored FAQ entries are configured yet.</em></p>\n"
        )

    def _escape(text: str) -> str:
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    rows: list[str] = [
        "<!-- Rewritten by `neura docs index build` from "
        "`docs/_agent/questions.hand.yaml`. Edit the YAML, not this table. -->",
        '<table class="faq">',
        "  <thead><tr><th>Question</th><th>Read in order</th></tr></thead>",
        "  <tbody>",
    ]
    for entry in hand_authored_questions:
        chain = " &rarr; ".join(f"<code>{_escape(doc_id)}</code>" for doc_id in entry["doc_ids"])
        rows.append(f"    <tr><td>{_escape(entry['question'])}</td><td>{chain}</td></tr>")
    rows.append("  </tbody>")
    rows.append("</table>")
    return "\n".join(rows) + "\n"


def _rewrite_faq_block(text: str, *, begin: str, end: str, body: str) -> str | None:
    """Replace the contents between ``begin`` and ``end`` markers.

    Returns ``None`` when the markers are absent, the new text otherwise.
    Returns the original text unchanged when the block already matches.
    """

    pattern = re.compile(
        r"(" + re.escape(begin) + r")([\s\S]*?)(" + re.escape(end) + r")",
        re.MULTILINE,
    )
    match = pattern.search(text)
    if match is None:
        return None
    new_block = f"{begin}\n{body}{end}"
    return text[: match.start()] + new_block + text[match.end() :]


def _agent_artifacts(
    repo_root: Path,
    *,
    embedding_rows: list[dict[str, Any]] | None,
    model: str,
    hand_authored_questions: list[dict[str, Any]] | None = None,
) -> tuple[dict[Path, str], list[dict[str, Any]], list[dict[str, str]]]:
    records = _doc_records(repo_root)
    chunks_by_doc: dict[str, list[dict[str, Any]]] = {}
    all_chunks: list[dict[str, Any]] = []
    for record in records:
        chunks = _split_chunks(record)
        chunks_by_doc[record["metadata"].doc_id] = chunks
        all_chunks.extend(chunks)

    rows = embedding_rows if embedding_rows is not None else _load_embedding_rows(repo_root)
    embedding_failures = _embedding_failures(all_chunks, rows, model=model) if rows else []
    rows_by_chunk = _embedding_rows_by_chunk(rows)

    documents: list[dict[str, Any]] = []
    for record in records:
        metadata: DocMetadata = record["metadata"]
        chunks = chunks_by_doc[metadata.doc_id]
        documents.append(
            {
                "doc_id": metadata.doc_id,
                "title": metadata.title,
                "section": metadata.section,
                "type": metadata.type,
                "doc_kind": metadata.doc_kind,
                "status": metadata.status,
                "owners": _metadata_dict(metadata)["owners"],
                "source_paths": _metadata_dict(metadata)["source_paths"],
                "systems": metadata.systems,
                "audiences": metadata.audiences,
                "disclosure_group": metadata.disclosure_group,
                "machine_summary": metadata.machine_summary,
                "related_docs": metadata.related_docs,
                "last_updated": metadata.last_updated.isoformat(),
                "last_reviewed_at": metadata.last_reviewed_at.isoformat(),
                "review_due_at": metadata.review_due_at.isoformat(),
                "metadata_quality": _metadata_dict(metadata)["metadata_quality"],
                "content_hash": record["content_hash"],
                "chunk_count": len(chunks),
                "chunk_file": f"chunks/{metadata.doc_id}.jsonl",
                "chunk_hashes": [chunk["content_hash"] for chunk in chunks],
                "embedding_coverage": {
                    "stored_chunks": sum(
                        1 for chunk in chunks if chunk["chunk_id"] in rows_by_chunk
                    ),
                    "expected_chunks": len(chunks),
                },
                "excerpt": record["text_excerpt"],
            }
        )

    doc_ids = {document["doc_id"] for document in documents}
    path_to_doc_id: dict[str, str] = {}
    for document in documents:
        for path in document["source_paths"].values():
            path_to_doc_id[path] = document["doc_id"]
    edges: list[dict[str, str]] = []
    edge_keys: set[tuple[str, str, str]] = set()

    def add_edge(source: str, target: str, relation: str, target_state: str) -> None:
        key = (source, target, relation)
        if key in edge_keys or source == target:
            return
        edge_keys.add(key)
        edges.append(
            {
                "from": source,
                "to": target,
                "type": relation,
                "target_state": target_state,
            }
        )

    for document in documents:
        for relation, targets in sorted(document["related_docs"].items()):
            for target in sorted(targets):
                add_edge(
                    document["doc_id"],
                    target,
                    relation,
                    "known" if target in doc_ids else "external_or_missing",
                )
    for record in records:
        source_doc_id = record["metadata"].doc_id
        for target_path in _extract_link_targets(repo_root, record):
            target_doc_id = path_to_doc_id.get(target_path)
            if target_doc_id is None:
                continue
            add_edge(source_doc_id, target_doc_id, "related_to", "known")
    edges = sorted(edges, key=lambda edge: (edge["from"], edge["type"], edge["to"]))

    system_index: dict[str, list[str]] = {}
    for document in documents:
        for system_name in document["systems"]:
            system_index.setdefault(system_name, []).append(document["doc_id"])
    auto_questions = [
        {
            "id": _sha256_text(f"system:{system_name}")[:16],
            "question": f"What should I read before changing {system_name}?",
            "doc_ids": sorted(doc_ids_for_system),
        }
        for system_name, doc_ids_for_system in sorted(system_index.items())
    ]
    auto_questions.extend(
        {
            "id": _sha256_text(f"doc:{document['doc_id']}")[:16],
            "question": f"Explain {document['title']}.",
            "doc_ids": [document["doc_id"]],
        }
        for document in documents
    )

    staleness_docs = [
        {
            "doc_id": document["doc_id"],
            "review_due_at": document["review_due_at"],
            "last_reviewed_at": document["last_reviewed_at"],
            "metadata_quality": document["metadata_quality"],
            "content_hash": document["content_hash"],
            "embedding_coverage": document["embedding_coverage"],
        }
        for document in documents
    ]

    index = {
        "version": AGENT_VERSION,
        "schema": "neura.docs.agent-index.v1",
        "embedding": {
            "provider": EMBEDDING_PROVIDER,
            "model": model,
            "dimensions": max(
                (int(row.get("dimensions", 0)) for row in rows),
                default=EMBEDDING_DIMENSIONS,
            ),
            "params": _embedding_params(),
            "path": _as_posix(AGENT_EMBEDDINGS),
            "stored_rows": len(rows),
            "status": "ready" if rows and not embedding_failures else "missing_or_stale",
        },
        "documents": documents,
    }
    graph = {
        "version": AGENT_VERSION,
        "nodes": [
            {
                "doc_id": document["doc_id"],
                "title": document["title"],
                "section": document["section"],
                "source_paths": document["source_paths"],
            }
            for document in documents
        ],
        "edges": edges,
    }
    staleness = {
        "version": AGENT_VERSION,
        "review_inputs": staleness_docs,
        "embedding_failures": embedding_failures,
    }
    hand_entries = hand_authored_questions if hand_authored_questions is not None else []
    questions_payload = {
        "version": QUESTIONS_VERSION,
        "auto_questions": auto_questions,
        "hand_authored_questions": hand_entries,
    }

    artifacts: dict[Path, str] = {
        AGENT_INDEX: _stable_json(index),
        AGENT_GRAPH: _stable_json(graph),
        AGENT_STALENESS: _stable_json(staleness),
        AGENT_QUESTIONS: _stable_json(questions_payload),
    }

    rewritten_md = _faq_rewritten_index_md(repo_root, hand_entries)
    if rewritten_md is not None:
        artifacts[DOCS_INDEX_MD] = rewritten_md
    rewritten_html = _faq_rewritten_index_html(repo_root, hand_entries)
    if rewritten_html is not None:
        artifacts[DOCS_INDEX_HTML] = rewritten_html

    for record in records:
        doc_id = record["metadata"].doc_id
        artifacts[AGENT_CHUNKS_DIR / f"{doc_id}.jsonl"] = _stable_jsonl(chunks_by_doc[doc_id])
    if rows:
        artifacts[AGENT_EMBEDDINGS] = _stable_jsonl(rows)
    return artifacts, all_chunks, embedding_failures


def _faq_rewritten_index_md(
    repo_root: Path,
    hand_authored_questions: list[dict[str, Any]],
) -> str | None:
    """Return the rewritten docs/index.md text, or ``None`` if no rewrite is needed.

    Skips rewriting when the file is missing or lacks the BEGIN/END markers — that
    keeps the docs CLI usable in test harnesses that do not maintain ``docs/index.md``.
    """

    path = repo_root / DOCS_INDEX_MD
    if not path.exists():
        return None
    current = path.read_text()
    body = _render_faq_markdown_rows(hand_authored_questions)
    rewritten = _rewrite_faq_block(current, begin=FAQ_BEGIN_MARKER, end=FAQ_END_MARKER, body=body)
    if rewritten is None or rewritten == current:
        return None
    return rewritten


def _faq_rewritten_index_html(
    repo_root: Path,
    hand_authored_questions: list[dict[str, Any]],
) -> str | None:
    path = repo_root / DOCS_INDEX_HTML
    if not path.exists():
        return None
    current = path.read_text()
    body = _render_faq_html_rows(hand_authored_questions)
    rewritten = _rewrite_faq_block(
        current, begin=FAQ_BEGIN_MARKER_HTML, end=FAQ_END_MARKER_HTML, body=body
    )
    if rewritten is None or rewritten == current:
        return None
    return rewritten


def _write_agent_artifacts(repo_root: Path, artifacts: dict[Path, str]) -> None:
    (repo_root / AGENT_CHUNKS_DIR).mkdir(parents=True, exist_ok=True)
    for existing in (repo_root / AGENT_CHUNKS_DIR).glob("*.jsonl"):
        expected = AGENT_CHUNKS_DIR / existing.name
        if expected not in artifacts:
            existing.unlink()
    for relative_path, content in artifacts.items():
        path = repo_root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def _read_json_artifact(repo_root: Path, relative_path: Path) -> dict[str, Any]:
    return json.loads((repo_root / relative_path).read_text())


def _find_index_document(index: dict[str, Any], path_or_doc_id: str) -> dict[str, Any]:
    wanted = path_or_doc_id.strip()
    document = next(
        (
            item
            for item in index["documents"]
            if item["doc_id"] == wanted
            or wanted in set(item["source_paths"].values())
            or Path(wanted) == Path(item["source_paths"]["md"])
        ),
        None,
    )
    if document is None:
        raise RuntimeError(f"no indexed doc matches {path_or_doc_id}")
    return document


def _command_template(subcommand: str, *args: str) -> str:
    suffix = " ".join(args)
    return f"uv run neura docs {subcommand} {suffix}".strip()


def _validate_questions_payload(
    expected: dict[str, Any],
    actual: dict[str, Any],
) -> dict[str, str] | None:
    """Compare the computed questions payload against the on-disk one.

    Schema rules:
    - ``version`` must match the current :data:`QUESTIONS_VERSION` (v1 files trigger a
      migration prompt).
    - ``auto_questions`` must match exactly.
    - ``hand_authored_questions`` must be a list — contents are not validated.
    """

    artifact_path = _as_posix(AGENT_QUESTIONS)
    if not isinstance(actual, dict):
        return {
            "code": "stale_questions_payload",
            "path": artifact_path,
            "message": "questions.v1.json is not a JSON object; rebuild the agent index.",
        }
    if actual.get("version") != QUESTIONS_VERSION:
        if actual.get("version") == 1 and "questions" in actual:
            return {
                "code": "questions_schema_migration_required",
                "path": artifact_path,
                "message": (
                    "questions.v1.json uses the legacy v1 flat schema; rebuild the agent "
                    "index to migrate to v2 (auto_questions + hand_authored_questions)."
                ),
            }
        return {
            "code": "stale_questions_payload",
            "path": artifact_path,
            "message": (
                f"questions.v1.json version is {actual.get('version')!r}, "
                f"expected {QUESTIONS_VERSION}."
            ),
        }
    actual_auto = actual.get("auto_questions")
    expected_auto = expected.get("auto_questions")
    if actual_auto != expected_auto:
        return {
            "code": "stale_auto_questions",
            "path": artifact_path,
            "message": (
                "questions.v1.json auto_questions differ from current docs metadata; "
                "rebuild the agent index."
            ),
        }
    if not isinstance(actual.get("hand_authored_questions"), list):
        return {
            "code": "invalid_hand_authored_questions",
            "path": artifact_path,
            "message": (
                "questions.v1.json hand_authored_questions must be a list (was "
                f"{type(actual.get('hand_authored_questions')).__name__})."
            ),
        }
    return None


def _index_check_failures(repo_root: Path, *, model: str) -> list[dict[str, str]]:
    # Preserve hand-authored entries from disk so the freshness check does not
    # require them to round-trip through questions.hand.yaml. The hand block is
    # validated by structure only, not exact content.
    existing_hand = _read_existing_hand_authored_questions(repo_root)
    artifacts, _chunks, embedding_failures = _agent_artifacts(
        repo_root,
        embedding_rows=None,
        model=model,
        hand_authored_questions=existing_hand,
    )
    failures: list[dict[str, str]] = []
    for relative_path, expected in sorted(artifacts.items(), key=lambda item: item[0].as_posix()):
        path = repo_root / relative_path
        if not path.exists():
            failures.append(
                {
                    "code": "missing_artifact",
                    "path": _as_posix(relative_path),
                    "message": "Agent docs artifact has not been generated.",
                }
            )
            continue
        if relative_path == AGENT_QUESTIONS:
            actual_payload: dict[str, Any]
            try:
                actual_payload = json.loads(path.read_text())
            except json.JSONDecodeError:
                actual_payload = {}
            expected_payload = json.loads(expected)
            failure = _validate_questions_payload(expected_payload, actual_payload)
            if failure is not None:
                failures.append(failure)
            continue
        if path.read_text() != expected:
            failures.append(
                {
                    "code": "stale_artifact",
                    "path": _as_posix(relative_path),
                    "message": "Agent docs artifact differs from current docs metadata or chunks.",
                }
            )
    if not (repo_root / AGENT_EMBEDDINGS).exists():
        failures.append(
            {
                "code": "missing_embeddings",
                "path": _as_posix(AGENT_EMBEDDINGS),
                "message": "Stored derived embeddings are missing.",
            }
        )
    failures.extend(
        {
            "code": failure["code"],
            "path": _as_posix(AGENT_EMBEDDINGS),
            "message": f"{failure['chunk_id']}: {failure['message']}",
        }
        for failure in embedding_failures
    )
    return failures


def _load_chunks(repo_root: Path) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for path in sorted((repo_root / AGENT_CHUNKS_DIR).glob("*.jsonl")):
        for line in path.read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                if isinstance(row, dict):
                    chunks.append(row)
    return chunks


def _lexical_scores(query: str, chunks: list[dict[str, Any]]) -> dict[str, float]:
    query_tokens = _tokenize(query)
    scores: dict[str, float] = {}
    if not query_tokens:
        return scores
    for chunk in chunks:
        chunk_tokens = set(chunk.get("tokens", []))
        overlap = query_tokens & chunk_tokens
        if overlap:
            scores[chunk["chunk_id"]] = len(overlap) / len(query_tokens)
    return scores


def _document_match_boost(
    query: str,
    chunks: list[dict[str, Any]],
    documents: dict[str, dict[str, Any]],
) -> dict[str, float]:
    query_tokens = _tokenize(query)
    boosts: dict[str, float] = {}
    if not query_tokens:
        return boosts
    for chunk in chunks:
        document = documents.get(chunk["doc_id"])
        if document is None:
            continue
        fields = " ".join(
            [
                document["doc_id"],
                document["title"],
                document["source_paths"]["md"],
                document["doc_kind"],
                document["type"],
            ]
        )
        field_tokens = _tokenize(fields)
        exact = query_tokens & field_tokens
        if exact:
            boosts[chunk["chunk_id"]] = min(0.25, 0.08 * len(exact))
    return boosts


def _semantic_scores(
    query: str,
    rows: list[dict[str, Any]],
    *,
    model: str,
) -> dict[str, float]:
    service = OllamaEmbeddingService(model=model)
    query_vector = service.embed([query], install=False)[0]
    scores: dict[str, float] = {}
    for row in rows:
        vector = row.get("embedding")
        chunk_id = row.get("chunk_id")
        if isinstance(vector, list) and isinstance(chunk_id, str):
            scores[chunk_id] = _cosine(query_vector, [float(value) for value in vector])
    return scores


def _render_json_or_table(payload: dict[str, Any], output: _Format) -> None:
    if output == _Format.JSON:
        print(json.dumps(payload, indent=2))
        return
    print(json.dumps(payload, indent=2))


def _retrieve_payload(
    repo_root: Path,
    *,
    query: str,
    top: int,
    model: str,
) -> dict[str, Any]:
    index = _read_json_artifact(repo_root, AGENT_INDEX)
    documents = {item["doc_id"]: item for item in index["documents"]}
    chunks = _load_chunks(repo_root)
    rows = _load_embedding_rows(repo_root)
    mode = "lexical"
    try:
        scores = _semantic_scores(query, rows, model=model) if rows else {}
        boosts = _document_match_boost(query, chunks, documents)
        if scores:
            lexical = _lexical_scores(query, chunks)
            scores = {
                chunk_id: score + (0.05 * lexical.get(chunk_id, 0.0)) + boosts.get(chunk_id, 0.0)
                for chunk_id, score in scores.items()
            }
            mode = "semantic"
        else:
            scores = _lexical_scores(query, chunks)
            scores = {
                chunk_id: score + boosts.get(chunk_id, 0.0) for chunk_id, score in scores.items()
            }
    except Exception:
        scores = _lexical_scores(query, chunks)

    ranked = sorted(
        chunks,
        key=lambda chunk: (scores.get(chunk["chunk_id"], 0.0), chunk["chunk_id"]),
        reverse=True,
    )
    hits = [
        {
            "score": round(scores[chunk["chunk_id"]], 6),
            "chunk_id": chunk["chunk_id"],
            "doc_id": chunk["doc_id"],
            "title": documents[chunk["doc_id"]]["title"],
            "source_path": chunk["source_path"],
            "heading_path": chunk["heading_path"],
            "preview": chunk["content"][:480],
        }
        for chunk in ranked
        if scores.get(chunk["chunk_id"], 0.0) > 0
    ][:top]
    return {
        "status": "ok",
        "query": query,
        "mode": mode,
        "embedding_model": model if mode == "semantic" else None,
        "hits": hits,
    }


def _is_docs_index_troubleshooting_task(query_tokens: set[str]) -> bool:
    docs_tokens = {"docs", "documentation", "doc", "documents"}
    index_tokens = {
        "index",
        "stale",
        "embedding",
        "embeddings",
        "failure",
        "failed",
        "failures",
    }
    return bool((docs_tokens & query_tokens) and (index_tokens & query_tokens))


def _docs_index_troubleshooting_plan(repo_root: Path, task: str) -> dict[str, Any]:
    reading_plan: list[dict[str, Any]] = []
    try:
        index = _read_json_artifact(repo_root, AGENT_INDEX)
        document = _find_index_document(index, "docs.claude")
        reading_plan.append(
            {
                "rank": 1,
                "doc_id": document["doc_id"],
                "title": document["title"],
                "source_path": document["source_paths"]["md"],
                "score": None,
                "reason": "Documentation instructions and pair/index maintenance workflow.",
                "commands": [
                    _command_template("explain", document["doc_id"], "--format json"),
                    _command_template("read", document["doc_id"], "--format json"),
                ],
            }
        )
    except Exception:
        reading_plan = []

    return {
        "status": "ok",
        "task": task,
        "mode": "procedural",
        "embedding_model": None,
        "reading_plan": reading_plan,
        "workflow": [
            "Run the read-only index check first.",
            (
                "Run stale and pair checks to separate index freshness from docs "
                "metadata or pair-coupling failures."
            ),
            (
                "Only rebuild the index after confirming the failure is stale "
                "generated agent metadata."
            ),
        ],
        "commands": [
            {
                "purpose": "check generated agent index freshness",
                "command": _command_template("index", "check", "--format json"),
                "mutates_files": False,
            },
            {
                "purpose": "inspect review staleness and embedding failures",
                "command": _command_template("stale", "--format json"),
                "mutates_files": False,
            },
            {
                "purpose": "validate markdown/html pairs and metadata parity",
                "command": _command_template("check", "--format json"),
                "mutates_files": False,
            },
            {
                "purpose": "regenerate docs/_agent artifacts and local embeddings",
                "command": _command_template(
                    "index",
                    "build",
                    "--with-embeddings",
                    "--format json",
                ),
                "mutates_files": True,
            },
        ],
    }


_FACET_STOPWORDS = {
    "about",
    "after",
    "before",
    "change",
    "changed",
    "cross",
    "cutting",
    "debug",
    "docs",
    "documentation",
    "feature",
    "implement",
    "implementing",
    "need",
    "onboard",
    "repository",
    "touching",
}


def _document_facet_tokens(document: dict[str, Any]) -> set[str]:
    fields = [
        document["doc_id"],
        document["title"],
        document["source_paths"]["md"],
        *document.get("systems", []),
    ]
    return _tokenize(" ".join(fields))


def _query_facets(
    query_tokens: set[str],
    documents_by_id: dict[str, dict[str, Any]],
) -> list[str]:
    indexed_tokens = {
        token for document in documents_by_id.values() for token in _document_facet_tokens(document)
    }
    facets = [
        token
        for token in sorted(query_tokens & indexed_tokens)
        if len(token) >= 4 and token not in _FACET_STOPWORDS
    ]
    return facets[:8]


def _plan_entry_from_document(
    document: dict[str, Any],
    *,
    rank: int,
    score: float | None,
    reason: str,
) -> dict[str, Any]:
    return {
        "rank": rank,
        "doc_id": document["doc_id"],
        "title": document["title"],
        "source_path": document["source_paths"]["md"],
        "score": None if score is None else round(score, 6),
        "reason": reason,
        "commands": [
            _command_template("explain", document["doc_id"], "--format json"),
            _command_template("read", document["doc_id"], "--format json"),
        ],
    }


def _document_facet_score(document: dict[str, Any], facet: str) -> float:
    tokens = _document_facet_tokens(document)
    if facet not in tokens:
        return 0.0

    title_tokens = _tokenize(document["title"])
    path_tokens = _tokenize(document["source_paths"]["md"])
    doc_id_tokens = _tokenize(document["doc_id"])
    systems = set(document.get("systems", []))
    score = 1.0
    if facet in systems:
        score += 4.0
    if facet in title_tokens:
        score += 3.0
    if facet in doc_id_tokens:
        score += 3.0
    if facet in path_tokens:
        score += 2.0
    if document["source_paths"]["md"].endswith("CLAUDE.md"):
        score += 1.0
    if document.get("doc_kind") == "agent_instruction":
        score += 1.0
    if document.get("doc_kind") == "encyclopedia_article":
        score += 0.5
    if document.get("doc_kind") == "schema_reference":
        score -= 3.0
    if document["source_paths"]["md"].startswith("docs/reviews/"):
        score -= 2.0
    return score


def _best_document_for_facet(
    documents_by_id: dict[str, dict[str, Any]],
    facet: str,
) -> dict[str, Any] | None:
    candidates = [
        (document, _document_facet_score(document, facet)) for document in documents_by_id.values()
    ]
    candidates = [(document, score) for document, score in candidates if score > 0]
    if not candidates:
        return None
    candidates.sort(
        key=lambda item: (
            item[1],
            0 if item[0].get("doc_kind") == "agent_instruction" else -1,
            item[0]["doc_id"],
        ),
        reverse=True,
    )
    return candidates[0][0]


def _facet_coverage(
    facets: list[str],
    documents: list[dict[str, Any]],
    documents_by_id: dict[str, dict[str, Any]],
) -> dict[str, bool]:
    coverage: dict[str, bool] = {}
    for facet in facets:
        coverage[facet] = any(
            facet in _document_facet_tokens(documents_by_id[item["doc_id"]])
            for item in documents
            if item["doc_id"] in documents_by_id
        )
    return coverage


def _ensure_facet_coverage(
    selected: list[dict[str, Any]],
    *,
    top: int,
    facets: list[str],
    documents_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    seen = {item["doc_id"] for item in selected}
    added_doc_ids: set[str] = set()
    for facet, covered in _facet_coverage(facets, selected, documents_by_id).items():
        if covered:
            continue
        document = _best_document_for_facet(documents_by_id, facet)
        if document is None or document["doc_id"] in seen:
            continue
        selected.append(
            _plan_entry_from_document(
                document,
                rank=len(selected) + 1,
                score=None,
                reason=f"Added to cover named task facet: {facet}.",
            )
        )
        seen.add(document["doc_id"])
        added_doc_ids.add(document["doc_id"])

    if len(selected) > top:
        trimmed = selected[:]
        index = len(trimmed) - 1
        while len(trimmed) > top and index >= 0:
            if trimmed[index]["doc_id"] not in added_doc_ids:
                trimmed.pop(index)
            index -= 1
        selected = trimmed[:top]

    for rank, item in enumerate(selected, start=1):
        item["rank"] = rank
    return selected


def cmd_check(*, since: str | None, output: _Format, repo_root: Path) -> int:
    try:
        result = _check_pairs(repo_root, since=since)
    except Exception as exc:
        if output == _Format.JSON:
            print(
                json.dumps(
                    {
                        "status": "error",
                        "error_code": "docs_check_error",
                        "message": str(exc),
                        "hint": f"Fix {MANIFEST_NAME} or rerun with a valid --since ref.",
                    },
                    indent=2,
                )
            )
        else:
            print(str(exc))
        return 1

    _render_check(result, output)
    return 0 if result.ok else PAIR_CHECK_FAILED


def cmd_new(*, section: str, slug: str, repo_root: Path) -> int:
    manifest = _load_manifest(repo_root)
    if section not in manifest.sections:
        raise DocsCliError(f"unknown section: {section}")

    md_path = _slug_path(section, slug, ".md")
    html_path = _slug_path(section, slug, ".html")
    title = _title_from_slug(slug)
    summary = f"{title}."

    absolute_md = repo_root / md_path
    absolute_html = repo_root / html_path
    for path in (absolute_md, absolute_html):
        if path.exists():
            print(f"{_relative(path, repo_root).as_posix()} already exists.")
            return 1

    absolute_md.parent.mkdir(parents=True, exist_ok=True)
    absolute_html.parent.mkdir(parents=True, exist_ok=True)
    metadata = _new_doc_metadata(
        md_path=md_path,
        html_path=html_path,
        section=section,
        title=title,
        summary=summary,
    )
    metadata_block = yaml.safe_dump(
        metadata,
        sort_keys=False,
        allow_unicode=False,
    )
    absolute_md.write_text(
        "---\n"
        f"{metadata_block}"
        "---\n\n"
        f"# {title}\n\n"
        "## Changelog\n\n"
        "| Date | Author | Kind | Summary | Content changed | Reviewers |\n"
        "|---|---|---|---|---|---|\n"
        f"| {metadata['changelog'][0]['date']} | neura-docs-cli | created | "
        "Created paired Markdown and HTML documentation scaffold. | true |  |\n",
    )
    absolute_html.write_text(
        "<!---\n"
        f"{metadata_block}"
        "--->\n"
        f"<article>\n  <h1>{title}</h1>\n"
        '  <section aria-labelledby="page-changelog">\n'
        '    <h2 id="page-changelog">Changelog</h2>\n'
        "    <table>\n"
        "      <thead><tr><th>Date</th><th>Author</th><th>Kind</th><th>Summary</th>"
        "<th>Content changed</th><th>Reviewers</th></tr></thead>\n"
        "      <tbody><tr>"
        f"<td>{metadata['changelog'][0]['date']}</td>"
        "<td>neura-docs-cli</td><td>created</td>"
        "<td>Created paired Markdown and HTML documentation scaffold.</td>"
        "<td>true</td><td></td></tr></tbody>\n"
        "    </table>\n"
        "  </section>\n"
        "</article>\n",
    )
    _ensure_new_pair(
        repo_root,
        Pair(
            md_path=md_path,
            html_path=html_path,
            section=section,
            title=title,
            summary=summary,
        ),
    )
    print(f"created {md_path.as_posix()} and {html_path.as_posix()}")
    return 0


def cmd_index_build(
    *,
    with_embeddings: bool,
    install_service: bool,
    model: str,
    output: _Format,
    repo_root: Path,
    hand_authored_questions_path: Path | None,
) -> int:
    try:
        pair_result = _check_pairs(repo_root)
        if not pair_result.ok:
            raise RuntimeError("docs pair check failed; run `neura docs check --format json`")

        # Compute the canonical doc_id set first so we can validate hand-authored entries.
        _seed_artifacts, _seed_chunks, _seed_failures = _agent_artifacts(
            repo_root,
            embedding_rows=[],
            model=model,
        )
        seed_index = json.loads(_seed_artifacts[AGENT_INDEX])
        known_doc_ids = {document["doc_id"] for document in seed_index["documents"]}

        # Hand-authored entries: prefer the YAML source; fall back to whatever the on-disk
        # questions.v1.json carries so we never silently clobber existing entries.
        hand_from_yaml: list[dict[str, Any]] | None = None
        if hand_authored_questions_path is not None or (repo_root / AGENT_HAND_QUESTIONS).exists():
            hand_from_yaml = _load_hand_authored_questions(
                repo_root,
                source_path=hand_authored_questions_path,
                known_doc_ids=known_doc_ids,
            )
        hand_authored = (
            hand_from_yaml
            if hand_from_yaml is not None
            else _read_existing_hand_authored_questions(repo_root)
        )

        embedding_rows: list[dict[str, Any]] | None = None
        if with_embeddings:
            _artifacts, chunks, _failures = _agent_artifacts(
                repo_root,
                embedding_rows=[],
                model=model,
                hand_authored_questions=hand_authored,
            )
            embedding_rows = _build_embedding_rows(
                chunks,
                model=model,
                install_service=install_service,
            )

        artifacts, chunks, embedding_failures = _agent_artifacts(
            repo_root,
            embedding_rows=embedding_rows,
            model=model,
            hand_authored_questions=hand_authored,
        )
        _write_agent_artifacts(repo_root, artifacts)
    except Exception as exc:
        payload = {
            "status": "error",
            "error_code": "docs_agent_index_build_error",
            "message": str(exc),
        }
        _render_json_or_table(payload, output)
        return 1

    payload = {
        "status": "ok",
        "artifact_dir": _as_posix(AGENT_DIR),
        "documents": len(_read_json_artifact(repo_root, AGENT_INDEX)["documents"]),
        "chunks": len(chunks),
        "embeddings": len(embedding_rows or _load_embedding_rows(repo_root)),
        "embedding_model": model,
        "embedding_failures": embedding_failures,
        "hand_authored_questions": len(hand_authored),
        "files": sorted(_as_posix(path) for path in artifacts),
    }
    _render_json_or_table(payload, output)
    return 0


def cmd_index_check(*, output: _Format, model: str, repo_root: Path) -> int:
    try:
        failures = _index_check_failures(repo_root, model=model)
    except Exception as exc:
        payload = {
            "status": "error",
            "error_code": "docs_agent_index_check_error",
            "message": str(exc),
        }
        _render_json_or_table(payload, output)
        return 1

    payload = {
        "status": "ok" if not failures else "failed",
        "artifact_dir": _as_posix(AGENT_DIR),
        "failures": failures,
    }
    _render_json_or_table(payload, output)
    return 0 if not failures else PAIR_CHECK_FAILED


def cmd_explain(*, path_or_doc_id: str, output: _Format, repo_root: Path) -> int:
    try:
        index = _read_json_artifact(repo_root, AGENT_INDEX)
        graph = _read_json_artifact(repo_root, AGENT_GRAPH)
        documents = index["documents"]
        document = _find_index_document(index, path_or_doc_id)
        chunks = [
            chunk for chunk in _load_chunks(repo_root) if chunk.get("doc_id") == document["doc_id"]
        ]
        outbound = [edge for edge in graph["edges"] if edge["from"] == document["doc_id"]]
        inbound = [edge for edge in graph["edges"] if edge["to"] == document["doc_id"]]
        documents_by_id = {item["doc_id"]: item for item in documents}
        payload = {
            "status": "ok",
            "document": document,
            "relationships": {
                "outbound": outbound,
                "inbound": inbound,
            },
            "recommended_next_docs": [
                {
                    "relationship": edge["type"],
                    "doc_id": edge["to"],
                    "title": documents_by_id[edge["to"]]["title"],
                    "source_path": documents_by_id[edge["to"]]["source_paths"]["md"],
                }
                for edge in outbound[:10]
                if edge["to"] in documents_by_id
            ],
            "next_commands": [
                _command_template("read", document["doc_id"], "--format json"),
                *[
                    _command_template("explain", edge["to"], "--format json")
                    for edge in outbound[:5]
                    if edge["to"] in documents_by_id
                ],
            ],
            "chunks": [
                {
                    "chunk_id": chunk["chunk_id"],
                    "heading_path": chunk["heading_path"],
                    "content_hash": chunk["content_hash"],
                    "preview": chunk["content"][:280],
                }
                for chunk in chunks[:8]
            ],
            "progressive_disclosure": {
                "start_here": document["source_paths"]["md"],
                "follow_relationship_types": sorted(document["related_docs"].keys()),
                "avoid_loading_whole_tree": True,
            },
        }
    except Exception as exc:
        payload = {
            "status": "error",
            "error_code": "docs_explain_error",
            "message": str(exc),
        }
        _render_json_or_table(payload, output)
        return 1
    _render_json_or_table(payload, output)
    return 0


def cmd_retrieve(*, query: str, output: _Format, top: int, model: str, repo_root: Path) -> int:
    try:
        payload = _retrieve_payload(repo_root, query=query, top=top, model=model)
    except Exception as exc:
        payload = {
            "status": "error",
            "error_code": "docs_retrieve_error",
            "message": str(exc),
        }
        _render_json_or_table(payload, output)
        return 1
    _render_json_or_table(payload, output)
    return 0


def cmd_read_doc(
    *,
    path_or_doc_id: str,
    output: _Format,
    start_line: int | None,
    end_line: int | None,
    include_content: bool,
    repo_root: Path,
) -> int:
    try:
        index = _read_json_artifact(repo_root, AGENT_INDEX)
        document = _find_index_document(index, path_or_doc_id)
        path = repo_root / document["source_paths"]["md"]
        raw_lines = path.read_text().splitlines()
        start = start_line or 1
        end = end_line or len(raw_lines)
        if end < start:
            raise RuntimeError("--end-line must be greater than or equal to --start-line")
        selected = raw_lines[start - 1 : end]
        payload = {
            "status": "ok",
            "document": {
                "doc_id": document["doc_id"],
                "title": document["title"],
                "source_path": document["source_paths"]["md"],
            },
            "line_range": {"start": start, "end": min(end, len(raw_lines))},
            "line_count": len(raw_lines),
            "lines": [
                {"number": number, "text": text}
                for number, text in enumerate(selected, start=start)
            ],
        }
        if include_content:
            payload["content"] = "\n".join(selected)
    except Exception as exc:
        payload = {
            "status": "error",
            "error_code": "docs_read_error",
            "message": str(exc),
        }
        _render_json_or_table(payload, output)
        return 1
    _render_json_or_table(payload, output)
    return 0


def cmd_reading_plan(*, task: str, output: _Format, top: int, model: str, repo_root: Path) -> int:
    try:
        query_tokens = _tokenize(task)
        if _is_docs_index_troubleshooting_task(query_tokens):
            payload = _docs_index_troubleshooting_plan(repo_root, task)
            _render_json_or_table(payload, output)
            return 0

        index = _read_json_artifact(repo_root, AGENT_INDEX)
        documents_by_id = {item["doc_id"]: item for item in index["documents"]}
        query_facets = _query_facets(query_tokens, documents_by_id)
        candidate_top = min(25, max(top * 3, top))
        retrieval = _retrieve_payload(repo_root, query=task, top=candidate_top, model=model)
        seen: set[str] = set()
        documents: list[dict[str, Any]] = []
        for hit in retrieval["hits"]:
            if hit["doc_id"] in seen:
                continue
            seen.add(hit["doc_id"])
            score = hit["score"]
            if ".schema." in hit["doc_id"] and not ({"database", "table", "column"} & query_tokens):
                score -= 0.2
            document = documents_by_id[hit["doc_id"]]
            documents.append(
                _plan_entry_from_document(
                    document,
                    rank=len(documents) + 1,
                    score=score,
                    reason=hit["preview"],
                )
            )
        if {"how", "update"} & query_tokens:
            documents.sort(
                key=lambda item: (
                    0
                    if item["doc_id"].endswith(".claude")
                    or item["source_path"].endswith("CLAUDE.md")
                    else 1,
                    -item["score"],
                )
            )
            for rank, item in enumerate(documents, start=1):
                item["rank"] = rank
        else:
            documents.sort(key=lambda item: item["score"], reverse=True)
            for rank, item in enumerate(documents, start=1):
                item["rank"] = rank
        documents = _ensure_facet_coverage(
            documents[:top],
            top=top,
            facets=query_facets,
            documents_by_id=documents_by_id,
        )
        coverage_by_term = _facet_coverage(query_facets, documents, documents_by_id)
        payload = {
            "status": "ok",
            "task": task,
            "mode": retrieval["mode"],
            "embedding_model": retrieval["embedding_model"],
            "reading_plan": documents,
            "coverage_by_term": coverage_by_term,
            "uncovered_terms": [term for term, covered in coverage_by_term.items() if not covered],
            "workflow": [
                "Start with the first explain command.",
                (
                    "Read only the returned source document and recommended next "
                    "docs needed for the task."
                ),
                "Run docs index check after documentation or metadata changes.",
            ],
        }
    except Exception as exc:
        payload = {
            "status": "error",
            "error_code": "docs_plan_error",
            "message": str(exc),
        }
        _render_json_or_table(payload, output)
        return 1
    _render_json_or_table(payload, output)
    return 0


def cmd_stale(*, output: _Format, repo_root: Path) -> int:
    try:
        staleness = _read_json_artifact(repo_root, AGENT_STALENESS)
        today = date.today()
        overdue = [
            item
            for item in staleness["review_inputs"]
            if date.fromisoformat(item["review_due_at"]) < today
        ]
        needs_review = [
            item
            for item in staleness["review_inputs"]
            if item["metadata_quality"]["state"] == "needs_human_review"
        ]
        payload = {
            "status": "ok",
            "as_of": today.isoformat(),
            "overdue_reviews": overdue,
            "needs_human_review": needs_review,
            "embedding_failures": staleness["embedding_failures"],
        }
    except Exception as exc:
        payload = {
            "status": "error",
            "error_code": "docs_stale_error",
            "message": str(exc),
        }
        _render_json_or_table(payload, output)
        return 1
    _render_json_or_table(payload, output)
    return 0


def cmd_graph(*, output: _Format, repo_root: Path) -> int:
    try:
        payload = {
            "status": "ok",
            "graph": _read_json_artifact(repo_root, AGENT_GRAPH),
        }
    except Exception as exc:
        payload = {
            "status": "error",
            "error_code": "docs_graph_error",
            "message": str(exc),
        }
        _render_json_or_table(payload, output)
        return 1
    _render_json_or_table(payload, output)
    return 0


def register_docs_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    docs = subparsers.add_parser("docs", help="Local documentation harness commands")
    docs_subparsers = docs.add_subparsers(dest="docs_command", required=True)

    def add_common(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--repo-root", type=Path, default=Path("."), help=argparse.SUPPRESS)

    def add_format(parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--format",
            choices=[item.value for item in _Format],
            default=_Format.TABLE.value,
        )

    check_parser = docs_subparsers.add_parser("check", help="Validate configured docs pairs")
    check_parser.add_argument("--since", default=None, help="Git ref for same-diff pair validation")
    add_format(check_parser)
    add_common(check_parser)
    check_parser.set_defaults(docs_handler=_run_check_args)

    new_parser = docs_subparsers.add_parser("new", help="Scaffold a markdown/HTML docs pair")
    new_parser.add_argument("section")
    new_parser.add_argument("slug")
    add_common(new_parser)
    new_parser.set_defaults(docs_handler=_run_new_args)

    index_parser = docs_subparsers.add_parser("index", help="Build and verify agent docs indexes")
    index_subparsers = index_parser.add_subparsers(dest="index_command", required=True)

    index_build_parser = index_subparsers.add_parser("build", help="Build docs/_agent artifacts")
    embeddings_group = index_build_parser.add_mutually_exclusive_group()
    embeddings_group.add_argument(
        "--with-embeddings",
        dest="with_embeddings",
        action="store_true",
        help="Generate stored derived embeddings through the local Ollama service.",
    )
    embeddings_group.add_argument(
        "--without-embeddings",
        dest="with_embeddings",
        action="store_false",
        help="Skip stored derived embeddings.",
    )
    index_build_parser.set_defaults(with_embeddings=False)
    index_build_parser.add_argument(
        "--install-service",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Install Ollama automatically on macOS/Linux when it is missing",
    )
    index_build_parser.add_argument("--embedding-model", default=EMBEDDING_MODEL)
    index_build_parser.add_argument(
        "--hand-authored-questions",
        dest="hand_authored_questions",
        type=Path,
        default=None,
        help=(
            "Path to a YAML file with hand-authored FAQ entries. "
            f"Defaults to {AGENT_HAND_QUESTIONS.as_posix()} when present."
        ),
    )
    add_format(index_build_parser)
    add_common(index_build_parser)
    index_build_parser.set_defaults(docs_handler=_run_index_build_args)

    index_check_parser = index_subparsers.add_parser("check", help="Check docs/_agent freshness")
    index_check_parser.add_argument("--embedding-model", default=EMBEDDING_MODEL)
    add_format(index_check_parser)
    add_common(index_check_parser)
    index_check_parser.set_defaults(docs_handler=_run_index_check_args)

    explain_parser = docs_subparsers.add_parser("explain", help="Explain one indexed doc")
    explain_parser.add_argument("path_or_doc_id")
    add_format(explain_parser)
    add_common(explain_parser)
    explain_parser.set_defaults(docs_handler=_run_explain_args)

    retrieve_parser = docs_subparsers.add_parser("retrieve", help="Retrieve relevant docs chunks")
    retrieve_parser.add_argument("query")
    retrieve_parser.add_argument("--top", type=int, default=8)
    retrieve_parser.add_argument("--embedding-model", default=EMBEDDING_MODEL)
    add_format(retrieve_parser)
    add_common(retrieve_parser)
    retrieve_parser.set_defaults(docs_handler=_run_retrieve_args)

    read_parser = docs_subparsers.add_parser("read", help="Read one indexed Markdown document")
    read_parser.add_argument("path_or_doc_id")
    read_parser.add_argument("--start-line", type=int, default=None)
    read_parser.add_argument("--end-line", type=int, default=None)
    read_parser.add_argument("--content", dest="include_content", action="store_true")
    read_parser.add_argument("--no-content", dest="include_content", action="store_false")
    read_parser.set_defaults(include_content=False)
    add_format(read_parser)
    add_common(read_parser)
    read_parser.set_defaults(docs_handler=_run_read_args)

    plan_parser = docs_subparsers.add_parser("plan", help="Return an ordered docs reading plan")
    plan_parser.add_argument("task")
    plan_parser.add_argument("--top", type=int, default=8)
    plan_parser.add_argument("--embedding-model", default=EMBEDDING_MODEL)
    add_format(plan_parser)
    add_common(plan_parser)
    plan_parser.set_defaults(docs_handler=_run_plan_args)

    stale_parser = docs_subparsers.add_parser("stale", help="Report review and embedding staleness")
    add_format(stale_parser)
    add_common(stale_parser)
    stale_parser.set_defaults(docs_handler=_run_stale_args)

    graph_parser = docs_subparsers.add_parser("graph", help="Print the typed docs graph")
    add_format(graph_parser)
    add_common(graph_parser)
    graph_parser.set_defaults(docs_handler=_run_graph_args)


def run_docs_command(args: argparse.Namespace) -> int:
    try:
        return int(args.docs_handler(args))
    except DocsCliError as exc:
        print(str(exc))
        return 1


def _format_arg(args: argparse.Namespace) -> _Format:
    return _Format(args.format)


def _run_check_args(args: argparse.Namespace) -> int:
    return cmd_check(since=args.since, output=_format_arg(args), repo_root=args.repo_root)


def _run_new_args(args: argparse.Namespace) -> int:
    return cmd_new(section=args.section, slug=args.slug, repo_root=args.repo_root)


def _run_index_build_args(args: argparse.Namespace) -> int:
    return cmd_index_build(
        with_embeddings=args.with_embeddings,
        install_service=args.install_service,
        model=args.embedding_model,
        output=_format_arg(args),
        repo_root=args.repo_root,
        hand_authored_questions_path=getattr(args, "hand_authored_questions", None),
    )


def _run_index_check_args(args: argparse.Namespace) -> int:
    return cmd_index_check(
        output=_format_arg(args),
        model=args.embedding_model,
        repo_root=args.repo_root,
    )


def _run_explain_args(args: argparse.Namespace) -> int:
    return cmd_explain(
        path_or_doc_id=args.path_or_doc_id,
        output=_format_arg(args),
        repo_root=args.repo_root,
    )


def _run_retrieve_args(args: argparse.Namespace) -> int:
    if not 1 <= args.top <= 25:
        raise DocsCliError("--top must be between 1 and 25")
    return cmd_retrieve(
        query=args.query,
        output=_format_arg(args),
        top=args.top,
        model=args.embedding_model,
        repo_root=args.repo_root,
    )


def _run_read_args(args: argparse.Namespace) -> int:
    if args.start_line is not None and args.start_line < 1:
        raise DocsCliError("--start-line must be at least 1")
    if args.end_line is not None and args.end_line < 1:
        raise DocsCliError("--end-line must be at least 1")
    return cmd_read_doc(
        path_or_doc_id=args.path_or_doc_id,
        output=_format_arg(args),
        start_line=args.start_line,
        end_line=args.end_line,
        include_content=args.include_content,
        repo_root=args.repo_root,
    )


def _run_plan_args(args: argparse.Namespace) -> int:
    if not 1 <= args.top <= 20:
        raise DocsCliError("--top must be between 1 and 20")
    return cmd_reading_plan(
        task=args.task,
        output=_format_arg(args),
        top=args.top,
        model=args.embedding_model,
        repo_root=args.repo_root,
    )


def _run_stale_args(args: argparse.Namespace) -> int:
    return cmd_stale(output=_format_arg(args), repo_root=args.repo_root)


def _run_graph_args(args: argparse.Namespace) -> int:
    return cmd_graph(output=_format_arg(args), repo_root=args.repo_root)
