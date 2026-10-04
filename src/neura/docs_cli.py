"""`neura docs` — local documentation validation and scaffolding."""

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

DOCS_CHECK_FAILED = 3
DOCS_ROOT = Path("docs")
AGENT_DIR = Path("docs/_agent")
# Markdown under docs/ that is not an authored doc, so `neura docs` never
# discovers it. Every entry says why. Add to this list only for files this repo
# does not author, never to dodge the frontmatter gate.
EXCLUDED_DOC_DIRS = (
    # `_agent` held the retired generated retrieval index (now gitignored); a
    # stale local copy is not an authored doc.
    AGENT_DIR,
    # Verdict records written by the review-adversarial skill in its own fixed
    # format (docs/reviews/<date>-<branch>-adversarial.md): point-in-time PR
    # artifacts owned by that tool, not reference docs.
    Path("docs/reviews"),
    # Verbatim copies vendored from neura-frontend and neura-website for
    # the design unification (docs/design-system-unification/INVENTORY.md).
    # Their source repos own them; the README and INVENTORY beside them are
    # authored here and stay in scope.
    Path("docs/design-system-unification/assets"),
    Path("docs/design-system-unification/from-frontend"),
    Path("docs/design-system-unification/from-website"),
)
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

    @field_validator("md")
    @classmethod
    def _require_repo_relative_path(cls, value: Path) -> Path:
        return _require_repo_relative(value)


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
    source_of_truth: Literal["markdown_frontmatter", "generated_metadata"]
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
            if self.source_of_truth != "generated_metadata":
                raise ValueError("generated docs must use generated_metadata source_of_truth")
            if not self.generated_from:
                raise ValueError("generated docs must name generated_from")
        if self.sync_mode == "manual" and self.source_of_truth != "markdown_frontmatter":
            raise ValueError("manual docs must use markdown_frontmatter source_of_truth")
        return self


class CheckFailure(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    path: str
    message: str
    hint: str


class CheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    checked_docs: int
    checked_metadata: int
    failures: list[CheckFailure]


def _discover_docs(repo_root: Path) -> list[Path]:
    """Every authored markdown file under ``docs/``, discovered from the filesystem.

    The file tree is the enumeration: there is no registry to fall out of sync
    with it. Directories in ``EXCLUDED_DOC_DIRS`` are skipped; each entry there
    states why it is not an authored doc. Returns sorted repo-relative paths so
    every downstream artifact is deterministic.
    """
    docs_dir = repo_root / DOCS_ROOT
    if not docs_dir.is_dir():
        return []
    discovered: list[Path] = []
    for path in docs_dir.rglob("*.md"):
        relative = path.relative_to(repo_root)
        if any(relative.is_relative_to(excluded) for excluded in EXCLUDED_DOC_DIRS):
            continue
        discovered.append(relative)
    return sorted(discovered, key=_as_posix)


def _require_repo_relative(path: Path) -> Path:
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


def _metadata_dict(metadata: DocMetadata) -> dict[str, Any]:
    return metadata.model_dump(mode="json", exclude_none=True)


def _load_doc_metadata(repo_root: Path, md_path: Path) -> DocMetadata | None:
    """Parse and validate one doc's frontmatter.

    Returns ``None`` when the file carries no frontmatter at all; raises when
    frontmatter is present but malformed or fails the ``DocMetadata`` contract.
    """
    raw_metadata = _parse_markdown_metadata((repo_root / md_path).read_text())
    if not raw_metadata:
        return None
    return DocMetadata.model_validate(raw_metadata)


def _scan_docs(repo_root: Path) -> tuple[list[tuple[Path, DocMetadata]], list[CheckFailure]]:
    """Validate every discovered doc.

    Returns ``(indexed, failures)``. Every discovered doc must carry
    frontmatter that satisfies the ``DocMetadata`` contract, name itself in
    ``source_paths.md``, and use a unique ``doc_id``. Anything else is a
    failure, so ``neura docs check`` (and CI) fails on a broken doc.
    """
    indexed: list[tuple[Path, DocMetadata]] = []
    failures: list[CheckFailure] = []
    doc_ids: dict[str, str] = {}

    for md_path in _discover_docs(repo_root):
        md = _as_posix(md_path)
        try:
            metadata = _load_doc_metadata(repo_root, md_path)
        except Exception as exc:
            failures.append(
                CheckFailure(
                    code="invalid_md_metadata",
                    path=md,
                    message=f"Markdown frontmatter does not satisfy the docs contract: {md}",
                    hint=str(exc),
                )
            )
            continue
        if metadata is None:
            failures.append(
                CheckFailure(
                    code="missing_frontmatter",
                    path=md,
                    message=f"Markdown doc has no frontmatter: {md}",
                    hint=(
                        "Add the DocMetadata frontmatter block (`uv run neura docs new` "
                        "scaffolds one). If the file is not an authored doc, add its "
                        "directory to EXCLUDED_DOC_DIRS with the reason."
                    ),
                )
            )
            continue

        if _as_posix(metadata.source_paths.md) != md:
            failures.append(
                CheckFailure(
                    code="md_source_path_mismatch",
                    path=md,
                    message=f"Markdown metadata source_paths.md does not name this file: {md}",
                    hint=f"Set source_paths.md={md}.",
                )
            )
            continue

        if metadata.doc_id in doc_ids:
            failures.append(
                CheckFailure(
                    code="duplicate_doc_id",
                    path=md,
                    message=(
                        f"Duplicate doc_id {metadata.doc_id} (also used by "
                        f"{doc_ids[metadata.doc_id]})"
                    ),
                    hint="Choose a stable unique doc_id for exactly one doc.",
                )
            )
            continue
        doc_ids[metadata.doc_id] = md
        indexed.append((md_path, metadata))

    return indexed, failures


def _check_docs(repo_root: Path) -> CheckResult:
    indexed, failures = _scan_docs(repo_root)
    return CheckResult(
        ok=not failures,
        checked_docs=len(indexed) + len(failures),
        checked_metadata=len(indexed),
        failures=failures,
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
        "checked_docs": result.checked_docs,
        "checked_metadata": result.checked_metadata,
        "failures": [
            {
                "code": failure.code,
                "path": failure.path,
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
        print(f"docs clean ({result.checked_docs} docs, {result.checked_metadata} indexed)")
        return

    print("Docs Check Failures")
    print("Code\tPath\tHint")
    for failure in result.failures:
        print(f"{failure.code}\t{failure.path}\t{failure.hint}")
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::error file={failure.path}::{failure.message} {failure.hint}")


def _slug_path(section: str, slug: str, suffix: str) -> Path:
    clean_section = _clean_path_segment(section, "section")
    clean_slug = _clean_path_segment(slug, "slug")
    return DOCS_ROOT / clean_section / f"{clean_slug}{suffix}"


def _clean_path_segment(value: str, label: str) -> str:
    stripped = value.strip().strip("/")
    if not stripped or stripped.startswith(".") or ".." in Path(stripped).parts:
        raise DocsCliError(f"{label} must be a relative path segment")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]*", stripped):
        raise DocsCliError(f"{label} contains unsupported characters")
    return stripped


def _title_from_slug(slug: str) -> str:
    return Path(slug).name.replace("-", " ").replace("_", " ").title()


def _new_doc_metadata(
    *,
    md_path: Path,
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
        "source_paths": {"md": _as_posix(md_path)},
        "metadata_quality": {
            "state": "needs_human_review",
            "inferred_from": ["neura docs new"],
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
                "summary": "Created Markdown documentation scaffold.",
                "content_changed": True,
                "reviewers": [],
                "related_pr": None,
            }
        ],
    }


def cmd_check(*, output: _Format, repo_root: Path) -> int:
    try:
        result = _check_docs(repo_root)
    except Exception as exc:
        if output == _Format.JSON:
            print(
                json.dumps(
                    {
                        "status": "error",
                        "error_code": "docs_check_error",
                        "message": str(exc),
                        "hint": "Fix the docs tree and rerun.",
                    },
                    indent=2,
                )
            )
        else:
            print(str(exc))
        return 1

    _render_check(result, output)
    return 0 if result.ok else DOCS_CHECK_FAILED


def cmd_new(*, section: str, slug: str, repo_root: Path) -> int:
    md_path = _slug_path(section, slug, ".md")
    title = _title_from_slug(slug)
    summary = f"{title}."

    absolute_md = repo_root / md_path
    if absolute_md.exists():
        print(f"{_relative(absolute_md, repo_root).as_posix()} already exists.")
        return 1

    absolute_md.parent.mkdir(parents=True, exist_ok=True)
    metadata = _new_doc_metadata(
        md_path=md_path,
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
        "Created Markdown documentation scaffold. | true |  |\n",
    )
    print(f"created {md_path.as_posix()}")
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

    check_parser = docs_subparsers.add_parser(
        "check", help="Validate markdown doc frontmatter under docs/"
    )
    add_format(check_parser)
    add_common(check_parser)
    check_parser.set_defaults(docs_handler=_run_check_args)

    new_parser = docs_subparsers.add_parser("new", help="Scaffold a markdown doc")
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
    return cmd_check(output=_format_arg(args), repo_root=args.repo_root)


def _run_new_args(args: argparse.Namespace) -> int:
    return cmd_new(section=args.section, slug=args.slug, repo_root=args.repo_root)
