"""Pydantic v2 models for the consolidated agent-workbench surface.

Mirrors the unified Postgres shape created by Alembic migration
``044_workbench_consolidation``. Two tables, two main rows:

* :class:`Learning` -- one row in ``agent_workbench.learning``. Scope is
  whichever combination of ``(linear_issue_id, repo, pr_number)`` the
  writer supplied; the DB CHECK constraint guarantees at least one
  is non-null.
* :class:`Link` -- one row in ``agent_workbench.link``. Either a
  ticket<->repo link (``pr_number=None``) or a PR link (``pr_number`` set).

The remaining models are inputs / outputs for individual MCP tools.
They live here so callers import everything from one place rather than
threading through ``models`` + ``repositories`` + ``server`` modules.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Re-export the literal enums so callers can `from neura.workbench.models import ...`
# without crossing into the legacy modules. Identical values to the legacy
# enums by design -- the wire format is unchanged.
# ---------------------------------------------------------------------------

EvidenceKind = Literal["screenshot", "video", "log", "json", "html", "other"]
EvidenceStatus = Literal["pending", "ready", "failed"]
EvidenceLinkKind = Literal["github_pr", "github_issue", "github_branch"]
LearningKind = Literal[
    "root_cause",
    "pattern",
    "surprise",
    "gotcha",
    "decision",
    "reference",
]
LearningSeverity = Literal["info", "warn", "blocker"]
ReleaseReason = Literal[
    "manual_release",
    "heartbeat_timeout",
    "workflow_terminal",
    "client_disconnect",
]
RankedBy = Literal["ts_rank", "recency"]


# ---------------------------------------------------------------------------
# Validators
# ---------------------------------------------------------------------------

_REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
_TAG_RE = re.compile(r"^[a-zA-Z0-9_:-]{1,64}$")


def _validate_repo(value: str | None) -> str | None:
    if value is None:
        return None
    if not _REPO_RE.match(value):
        raise ValueError("repo must match 'owner/name' (alphanumerics, '.', '_', '-')")
    return value


def _validate_tags(value: list[str] | None) -> list[str]:
    if value is None:
        return []
    for tag in value:
        if not isinstance(tag, str) or not _TAG_RE.match(tag):
            raise ValueError(f"invalid tag {tag!r}: must match ^[a-zA-Z0-9_:-]{{1,64}}$")
    return value


# ---------------------------------------------------------------------------
# Learning (rows)
# ---------------------------------------------------------------------------


class Learning(BaseModel):
    """One row of ``agent_workbench.learning``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    linear_issue_id: str | None = None
    repo: str | None = None
    pr_number: int | None = None
    agent_id: str
    kind: LearningKind
    severity: LearningSeverity = "info"
    title: str | None = None
    body: str
    tags: list[str] = Field(default_factory=list)
    related_evidence_ids: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def ticket_id(self) -> str | None:
        """MCP wire alias for ``linear_issue_id`` (DB column unchanged)."""
        return self.linear_issue_id


class RecordLearningInput(BaseModel):
    """Validated input for ``record_learning``."""

    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=16000)
    kind: LearningKind
    linear_issue_id: str | None = None
    repo: str | None = None
    pr_number: int | None = Field(default=None, ge=1)
    agent_id: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    severity: LearningSeverity = "info"
    tags: list[str] = Field(default_factory=list)
    related_evidence_ids: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("repo")
    @classmethod
    def _check_repo(cls, value: str | None) -> str | None:
        return _validate_repo(value)

    @field_validator("tags")
    @classmethod
    def _check_tags(cls, value: list[str] | None) -> list[str]:
        return _validate_tags(value)

    @model_validator(mode="after")
    def _check_scope(self) -> RecordLearningInput:
        if self.linear_issue_id is None and self.repo is None and self.pr_number is None:
            raise ValueError(
                "record_learning requires at least one scope: linear_issue_id, repo, or pr_number"
            )
        if self.pr_number is not None and self.repo is None:
            raise ValueError("pr_number requires repo to be set as well")
        return self


class SearchLearningsInput(BaseModel):
    """Validated input for ``search_learnings``."""

    model_config = ConfigDict(extra="forbid")

    query: str | None = Field(default=None, max_length=500)
    linear_issue_id: str | None = None
    repo: str | None = None
    pr_number: int | None = Field(default=None, ge=1)
    kind: LearningKind | None = None
    agent_id: str | None = None
    tags_any: list[str] = Field(default_factory=list)
    tags_all: list[str] = Field(default_factory=list)
    since: datetime | None = None
    limit: int = Field(default=25, ge=1, le=200)
    offset: int = Field(default=0, ge=0)

    @field_validator("repo")
    @classmethod
    def _check_repo(cls, value: str | None) -> str | None:
        return _validate_repo(value)

    @field_validator("tags_any", "tags_all")
    @classmethod
    def _check_tags(cls, value: list[str] | None) -> list[str]:
        return _validate_tags(value)


class SearchResult(BaseModel):
    """Generic paginated search response."""

    items: list[dict[str, Any]]
    total: int
    next_offset: int | None = None
    ranked_by: RankedBy | None = None


# ---------------------------------------------------------------------------
# Link
# ---------------------------------------------------------------------------


class Link(BaseModel):
    """One row of ``agent_workbench.link``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    linear_issue_id: str
    repo: str
    pr_number: int | None = None
    title: str | None = None
    branch: str | None = None
    base_branch: str | None = "main"
    pr_url: str | None = None
    pr_state: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def ticket_id(self) -> str:
        """MCP wire alias for ``linear_issue_id`` (DB column unchanged)."""
        return self.linear_issue_id


class LinkInput(BaseModel):
    """Validated input for ``link``."""

    model_config = ConfigDict(extra="forbid")

    linear_issue_id: str = Field(min_length=1, max_length=200)
    repo: str
    pr_number: int | None = Field(default=None, ge=1)
    title: str | None = Field(default=None, max_length=200)
    branch: str | None = None
    base_branch: str = "main"
    pr_url: str | None = None
    pr_state: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("repo")
    @classmethod
    def _check_repo(cls, value: str) -> str:
        out = _validate_repo(value)
        assert out is not None  # noqa: S101 -- required field
        return out


# ---------------------------------------------------------------------------
# Claim lifecycle (re-export the orchestrator shapes for the new server).
# ---------------------------------------------------------------------------


class ClaimResult(BaseModel):
    """Return shape for ``claim_ticket``."""

    claim_token: str
    claimed_at: datetime
    expires_in_seconds: int
    linear_issue_id: str


class HeartbeatResult(BaseModel):
    """Return shape for ``heartbeat``."""

    claim_token: str
    last_heartbeat_at: datetime


class ReleaseResult(BaseModel):
    """Return shape for ``release_ticket``."""

    claim_token: str
    released_at: datetime | None = None
    released_reason: str | None = None


class ProgressResult(BaseModel):
    """Return shape for ``record_progress``."""

    progress_id: str
    created_at: datetime


# ---------------------------------------------------------------------------
# Evidence (generic blob — no GitHub columns)
# ---------------------------------------------------------------------------


class Evidence(BaseModel):
    """One row of ``agent_workbench.evidence``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    agent_id: str
    kind: EvidenceKind
    status: EvidenceStatus = "ready"
    title: str | None = None
    description: str | None = None
    filename: str
    content_type: str
    size_bytes: int
    checksum_sha256: str
    r2_key: str
    public_url: str | None = None
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime


class EvidenceInput(BaseModel):
    """Validated input for inserting a generic evidence blob.

    GitHub targeting is not part of the blob: attach a link afterwards
    via :meth:`EvidenceRepo.attach_link`. ``id`` is optional so callers
    can pre-allocate a UUID, upload to ``evidence/{id}/{filename}``, then
    insert with that same id.
    """

    model_config = ConfigDict(extra="forbid")

    id: str | None = None
    agent_id: str = Field(min_length=1, max_length=200)
    kind: EvidenceKind
    status: EvidenceStatus = "ready"
    title: str | None = Field(default=None, max_length=200)
    description: str | None = None
    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(min_length=1, max_length=200)
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("tags")
    @classmethod
    def _check_tags(cls, value: list[str] | None) -> list[str]:
        return _validate_tags(value)


class EvidenceLink(BaseModel):
    """One row of ``agent_workbench.evidence_link``."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    evidence_id: str
    kind: EvidenceLinkKind
    repo: str
    pr_number: int | None = None
    issue_number: int | None = None
    branch: str | None = None
    created_at: datetime

    @field_validator("repo")
    @classmethod
    def _check_repo(cls, value: str) -> str:
        out = _validate_repo(value)
        assert out is not None  # noqa: S101 -- required field
        return out


# ---------------------------------------------------------------------------
# Context (returned by ``get_context``)
# ---------------------------------------------------------------------------


class Context(BaseModel):
    """One-shot context bundle for a ticket or PR.

    Returned by ``get_context``. The shape merges what
    ``get_ticket_context`` and ``get_pr_context`` used to return:

    - ``linear_issue_id`` + ``repo`` + ``pr_number`` -- the requested
      scope (or whatever was resolved from a PR -> ticket lookup).
    - ``claim``: the active claim (if any).
    - ``links``: every link row in scope.
    - ``recent_progress``: most recent progress events.
    - ``recent_learnings``: most recent learnings (ticket + PR scope union).
    - ``recent_evidence``: most recent evidence rows for the PR.
    - ``open_questions_count``: number of open ``ticket_question`` rows.
    """

    linear_issue_id: str | None = None
    repo: str | None = None
    pr_number: int | None = None
    claim: dict[str, Any] | None = None
    links: list[dict[str, Any]] = Field(default_factory=list)
    recent_progress: list[dict[str, Any]] = Field(default_factory=list)
    recent_learnings: list[dict[str, Any]] = Field(default_factory=list)
    recent_evidence: list[dict[str, Any]] = Field(default_factory=list)
    open_questions_count: int = 0


__all__ = [
    "ClaimResult",
    "Context",
    "Evidence",
    "EvidenceInput",
    "EvidenceKind",
    "EvidenceLink",
    "EvidenceLinkKind",
    "EvidenceStatus",
    "HeartbeatResult",
    "LearningKind",
    "LearningSeverity",
    "Learning",
    "Link",
    "LinkInput",
    "ProgressResult",
    "RankedBy",
    "ReleaseReason",
    "ReleaseResult",
    "RecordLearningInput",
    "SearchLearningsInput",
    "SearchResult",
]
