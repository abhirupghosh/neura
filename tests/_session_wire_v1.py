"""FROZEN copy of the version-one wire models of the CLI deployed at 25a76608.

Three employee machines run this CLI. It is the oracle for wire-1 compatibility tests
(tests/test_native_session_wire_compat.py): whatever the server sends a client without
``Neura-Session-Wire: 2`` must parse under these exact models. Never edit the classes;
they are copied verbatim (WireModel through SessionRecord) from
``git show 25a76608:src/neura/sessions/models.py``.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_ARTIFACT_BYTES = 1024 * 1024
MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
MAX_ARTIFACTS = 32
MAX_BASE64_CHARS = 4 * ((MAX_ARTIFACT_BYTES + 2) // 3)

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
