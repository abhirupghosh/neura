"""`neura docs` — paired MD/HTML documentation validation and scaffolding."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from datetime import date, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MANIFEST_NAME = ".docs-pairs.yaml"
PAIR_CHECK_FAILED = 3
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
