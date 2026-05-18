"""Pydantic v2 models mirroring the ``agent_workbench`` Postgres schema.

These are the contract every MCP tool, HTTP handler, and downstream
consumer builds against. Field names match the Postgres columns exactly.
UUIDs are surfaced as ``str`` (not :class:`uuid.UUID`) so JSON
serialisation is one less step and MCP tool inputs / outputs round-trip
without custom encoders.

The ``search_tsv`` column on ``agent_learning`` is intentionally absent
from :class:`AgentLearning` — it's an internal index, never part of the
API response.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------------------
# Enums (Literal aliases — mirror the CHECK constraints in 001_init.sql)
# ---------------------------------------------------------------------------

EvidenceKind = Literal["screenshot", "video", "log", "json", "html", "other"]
"""Allowed ``pr_evidence.kind`` values."""

LearningKind = Literal[
    "root_cause",
    "pattern",
    "surprise",
    "gotcha",
    "decision",
    "reference",
]
"""Allowed ``agent_learning.kind`` values."""

LearningSeverity = Literal["info", "warn", "blocker"]
"""Allowed ``agent_learning.severity`` values."""

RankedBy = Literal["ts_rank", "recency"]
"""Discriminator returned by :meth:`AgentLearningRepo.search`."""


# ---------------------------------------------------------------------------
# Shared validators
# ---------------------------------------------------------------------------

_REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
_TAG_RE = re.compile(r"^[a-zA-Z0-9_:-]{1,64}$")
_FILENAME_SAFE = 200
_TITLE_MAX = 200
_CONTENT_MIN = 1
_CONTENT_MAX = 16000


def _validate_repo(value: str) -> str:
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
# pr_link
# ---------------------------------------------------------------------------


class PRLink(BaseModel):
    """A (repo, pr_number) → Linear-ticket linkage row.

    ``metadata`` is an open-ended JSONB blob the MCP tools use for
    free-form per-PR state (e.g. ``{"qa_status": "passed"}``).
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    repo: str
    pr_number: int
    linear_ticket_id: str | None = None
    title: str | None = None
    branch: str | None = None
    base_branch: str | None = "main"
    pr_url: str | None = None
    pr_state: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime


class PRLinkInput(BaseModel):
    """Validated input for ``link_pr_ticket``."""

    model_config = ConfigDict(extra="forbid")

    repo: str
    pr_number: int = Field(ge=1)
    linear_ticket_id: str | None = None
    title: str | None = Field(default=None, max_length=_TITLE_MAX)
    branch: str | None = None
    base_branch: str = "main"
    pr_url: str | None = None
    pr_state: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("repo")
    @classmethod
    def _check_repo(cls, value: str) -> str:
        return _validate_repo(value)


# ---------------------------------------------------------------------------
# pr_evidence
# ---------------------------------------------------------------------------


class PREvidence(BaseModel):
    """A single uploaded artifact (screenshot / video / log / …)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    repo: str
    pr_number: int
    agent_id: str
    kind: EvidenceKind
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


class PREvidenceInput(BaseModel):
    """Validated input for ``upload_evidence``.

    The R2 object metadata (``r2_key``, ``public_url``, ``size_bytes``,
    ``checksum_sha256``) is computed by the MCP layer after the upload
    completes, not supplied by the caller, so it lives on
    :meth:`PREvidenceRepo.insert` as positional parameters rather than
    on this input shape.
    """

    model_config = ConfigDict(extra="forbid")

    repo: str
    pr_number: int = Field(ge=1)
    agent_id: str = Field(min_length=1, max_length=200)
    kind: EvidenceKind
    title: str | None = Field(default=None, max_length=_TITLE_MAX)
    description: str | None = None
    filename: str = Field(min_length=1, max_length=_FILENAME_SAFE)
    content_type: str = Field(min_length=1, max_length=200)
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("repo")
    @classmethod
    def _check_repo(cls, value: str) -> str:
        return _validate_repo(value)

    @field_validator("tags")
    @classmethod
    def _check_tags(cls, value: list[str] | None) -> list[str]:
        return _validate_tags(value)


# ---------------------------------------------------------------------------
# agent_learning
# ---------------------------------------------------------------------------


class AgentLearning(BaseModel):
    """A persisted learning, gotcha, or decision attached to a PR/repo."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    repo: str
    pr_number: int | None = None
    agent_id: str
    kind: LearningKind
    title: str
    content: str
    tags: list[str] = Field(default_factory=list)
    severity: LearningSeverity | None = "info"
    related_evidence_ids: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime


class AgentLearningInput(BaseModel):
    """Validated input for ``record_learning``."""

    model_config = ConfigDict(extra="forbid")

    repo: str
    pr_number: int | None = Field(default=None, ge=1)
    agent_id: str = Field(min_length=1, max_length=200)
    kind: LearningKind
    title: str = Field(min_length=1, max_length=_TITLE_MAX)
    content: str = Field(min_length=_CONTENT_MIN, max_length=_CONTENT_MAX)
    tags: list[str] = Field(default_factory=list)
    severity: LearningSeverity = "info"
    related_evidence_ids: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("repo")
    @classmethod
    def _check_repo(cls, value: str) -> str:
        return _validate_repo(value)

    @field_validator("tags")
    @classmethod
    def _check_tags(cls, value: list[str] | None) -> list[str]:
        return _validate_tags(value)


class LearningSearchQuery(BaseModel):
    """Validated input for ``search_learnings``.

    ``query`` is the optional full-text search term. When set, results
    are ranked by ``ts_rank_cd``; otherwise the repo orders by recency.
    """

    model_config = ConfigDict(extra="forbid")

    query: str | None = Field(default=None, max_length=500)
    repo: str | None = None
    pr_number: int | None = Field(default=None, ge=1)
    tags_any: list[str] = Field(default_factory=list)
    tags_all: list[str] = Field(default_factory=list)
    agent_id: str | None = None
    kind: LearningKind | None = None
    since: datetime | None = None
    limit: int = Field(default=25, ge=1, le=200)
    offset: int = Field(default=0, ge=0)

    @field_validator("repo")
    @classmethod
    def _check_repo(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_repo(value)

    @field_validator("tags_any", "tags_all")
    @classmethod
    def _check_tag_lists(cls, value: list[str] | None) -> list[str]:
        return _validate_tags(value)
