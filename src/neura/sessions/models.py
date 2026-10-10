"""Version-one portable session wire contracts; list records never contain native bytes."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Founder-set transfer caps (Claude p95 is ~382 files / 150 MiB, max file p95 ~19.5 MiB).
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 512 * 1024 * 1024
MAX_ARTIFACTS = 2048
MAX_BASE64_CHARS = 4 * ((MAX_ARTIFACT_BYTES + 2) // 3)
# Version-one inline bodies stay bounded by the 6 MiB HTTP request cap; larger
# snapshots use the version-two object-storage transport (see ``transport``).
INLINE_TRANSPORT_VERSION = 1
OBJECT_TRANSPORT_VERSION = 2

Provider = Literal["claude", "codex", "grok", "devin"]
Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
SessionId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]
ShortText = Annotated[str, Field(min_length=1, max_length=512)]


def employee_user_id(value: object) -> str:
    if isinstance(value, UUID):
        value = str(value)
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,36}", value) is None:
        raise ValueError("Invalid employee identity")
    return value


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class NativeArtifact(WireModel):
    path: str = Field(min_length=1, max_length=512)
    data_base64: str = Field(max_length=MAX_BASE64_CHARS, repr=False)
    sha256: Sha256


class GitBinding(WireModel):
    repo_url: str = Field(min_length=1, max_length=512)
    commit_sha: str = Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    branch: str | None = Field(default=None, max_length=256)
    dirty: bool = Field(strict=True)
    source_cwd: str = Field(min_length=1, max_length=1024)


class SnapshotMetadata(WireModel):
    provider: Provider
    external_session_id: SessionId
    provider_version: ShortText
    captured_at: datetime
    git: GitBinding | None = None
    complete: bool = Field(strict=True)
    gaps: tuple[ShortText, ...] = Field(default=(), max_length=32)
    schema_version: Literal[1] = 1
    source_hostname: str = Field(
        min_length=1, max_length=253, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"
    )
    source_active: bool = Field(strict=True)

    @field_validator("schema_version", mode="before")
    @classmethod
    def _schema_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("unsupported snapshot schema")
        return value

    @field_validator("captured_at")
    @classmethod
    def _utc_capture(cls, value: datetime) -> datetime:
        if value.utcoffset() != timedelta(0):
            raise ValueError("capture timestamp must be aware UTC")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _git_required(self) -> SnapshotMetadata:
        if self.provider != "devin" and self.git is None:
            raise ValueError("native snapshots require Git binding")
        return self


class SessionSnapshot(SnapshotMetadata):
    artifacts: tuple[NativeArtifact, ...] = Field(max_length=MAX_ARTIFACTS, repr=False)

    def metadata(self) -> SnapshotMetadata:
        return SnapshotMetadata.model_validate(self.model_dump(exclude={"artifacts"}))


class ArtifactRef(WireModel):
    """Version-two manifest entry: identity of one native file, never its bytes."""

    path: str = Field(min_length=1, max_length=512)
    sha256: Sha256
    size_bytes: int = Field(strict=True, ge=0, le=MAX_ARTIFACT_BYTES)


class SnapshotManifest(SnapshotMetadata):
    """Version-two snapshot description; bytes travel separately through object storage."""

    artifacts: tuple[ArtifactRef, ...] = Field(max_length=MAX_ARTIFACTS)

    def metadata(self) -> SnapshotMetadata:
        return SnapshotMetadata.model_validate(self.model_dump(exclude={"artifacts"}))


class SessionRecord(WireModel):
    """Server-assigned identity and immutable snapshot provenance for list responses."""

    id: UUID
    owner_user_id: str = Field(min_length=1, max_length=36, pattern=r"^[A-Za-z0-9_-]+$")
    snapshot_id: Sha256
    metadata: SnapshotMetadata
    created_at: datetime

    @field_validator("owner_user_id", mode="before")
    @classmethod
    def _owner_user_id(cls, value: object) -> str:
        return employee_user_id(value)

    @field_validator("created_at")
    @classmethod
    def _utc_created(cls, value: datetime) -> datetime:
        if value.utcoffset() != timedelta(0):
            raise ValueError("creation timestamp must be aware UTC")
        return value.astimezone(UTC)


class LaunchPlan(WireModel):
    argv: tuple[ShortText, ...] = Field(max_length=16)
    cwd: str = Field(max_length=1024)
    env: dict[str, str] = Field(default_factory=dict, max_length=8, repr=False)
    mode: Literal["fork", "same_hosted"]
    warnings: tuple[ShortText, ...] = Field(min_length=1, max_length=32)
    source_session_id: SessionId

    @model_validator(mode="after")
    def _safe_launch(self) -> LaunchPlan:
        permitted_env = {"CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME"}
        if set(self.env) - permitted_env:
            raise ValueError("launch environment may only select isolated native state directories")
        if self.mode == "same_hosted":
            if self.argv or self.cwd or self.env:
                raise ValueError("hosted continuation does not launch a local command")
            return self
        if not self.argv or self.argv[0] not in {"claude", "codex", "grok"}:
            raise ValueError("unsupported launch executable")
        executable = self.argv[0]
        expected = {
            "claude": ("claude", "--resume", self.source_session_id, "--fork-session"),
            "codex": ("codex", "fork", self.source_session_id),
            "grok": ("grok", "--resume", self.source_session_id, "--fork-session"),
        }
        if self.argv != expected[executable]:
            raise ValueError("launch plan must use the provider's explicit continuation form")
        if any("\x00" in value or not value.startswith("/") for value in self.env.values()):
            raise ValueError("native state directories must be absolute local paths")
        if not self.cwd.startswith("/") or "\x00" in self.cwd:
            raise ValueError("launch cwd must be an absolute local path")
        return self
