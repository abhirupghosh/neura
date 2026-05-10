"""Typed identity-resolution records for org-brain Person entities."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from neura.db.tenant_context import DEFAULT_TENANT_ID


class IdentitySource(StrEnum):
    """Supported source systems that can emit person identity variants."""

    SLACK = "slack"
    LINEAR = "linear"
    GITHUB = "github"
    OUTLOOK = "outlook"
    OUTLOOK_CALENDAR = "outlook_calendar"
    OUTLOOK_MAILBOX = "outlook_mailbox"
    TEAMS = "teams"
    FIGMA = "figma"
    NOTION = "notion"
    RAILWAY = "railway"


MICROSOFT_UPN_IDENTITY_SOURCES: frozenset[str] = frozenset(
    {
        IdentitySource.OUTLOOK.value,
        IdentitySource.OUTLOOK_CALENDAR.value,
        IdentitySource.OUTLOOK_MAILBOX.value,
        IdentitySource.TEAMS.value,
    }
)


class IdentityPredicate(StrEnum):
    """Deterministic predicates, ordered by resolver priority."""

    ALIAS_MATCH = "alias_match"
    EMAIL_MATCH = "email_match"
    MICROSOFT_UPN_MATCH = "microsoft_upn_match"
    DISPLAY_NAME_WORKSPACE_MATCH = "display_name_workspace_match"
    MANUAL_OVERRIDE = "manual_override"
    SOURCE_IDENTIFIER = "source_identifier"
    CREATED = "created"
    AMBIGUOUS = "ambiguous"


class IdentityResolutionAction(StrEnum):
    """High-level outcome of resolving an incoming identity variant."""

    REUSED = "reused"
    CREATED = "created"
    AMBIGUOUS_CREATED = "ambiguous_created"
    MERGED = "merged"


@dataclass(frozen=True)
class WorkspaceIdentity:
    """Trusted source workspace context for display-name matching."""

    source: str
    workspace_id: str
    display_name: str
    trusted: bool = True

    @property
    def workspace_key(self) -> str:
        return normalize_workspace_key(self.source, self.workspace_id)

    @property
    def display_name_key(self) -> str:
        return normalize_display_name(self.display_name)


@dataclass(frozen=True)
class PersonIdentityRecord:
    """Incoming source-specific identity variant for one Person."""

    source: str | IdentitySource
    source_user_id: str
    display_name: str
    tenant_id: str = DEFAULT_TENANT_ID
    email: str | None = None
    microsoft_upn: str | None = None
    aliases: tuple[str, ...] = ()
    workspace: WorkspaceIdentity | None = None
    source_ref: str | None = None
    actor_user_id: str | None = None
    properties: dict[str, Any] = field(default_factory=dict)

    @property
    def source_name(self) -> str:
        return str(self.source)

    @property
    def normalized_email(self) -> str | None:
        return normalize_email(self.email)

    @property
    def normalized_upn(self) -> str | None:
        explicit_upn = normalize_email(self.microsoft_upn)
        if explicit_upn and not is_shared_mailbox(explicit_upn):
            return explicit_upn
        if is_microsoft_identity_source(self.source_name) and not is_shared_mailbox(self.email):
            return self.normalized_email
        return None

    @property
    def alias_variants(self) -> tuple[str, ...]:
        variants = [*self.aliases]
        normalized: list[str] = []
        seen: set[str] = set()
        for value in variants:
            alias = normalize_alias(value)
            if alias and alias not in seen:
                seen.add(alias)
                normalized.append(alias)
        return tuple(normalized)


@dataclass(frozen=True)
class PersonEntity:
    """Subset of the org-brain entity row needed for identity resolution."""

    id: str
    tenant_id: str
    display_name: str
    aliases: tuple[str, ...] = ()
    properties: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class IdentityResolutionResult:
    """Resolver outcome consumed by ingest/enrichment code."""

    person_id: str
    action: IdentityResolutionAction
    predicate: IdentityPredicate
    confidence: float
    ambiguous_reference_id: int | None = None
    shared_mailbox: str | None = None


@dataclass(frozen=True)
class ManualMergeResult:
    """Result of an admin/manual person merge."""

    target_person_id: str
    merged_person_id: str
    audit_log_id: int | None


_DISPLAY_WS_RE = re.compile(r"\s+")
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_SHARED_MAILBOX_LOCAL_PARTS: frozenset[str] = frozenset(
    {
        "admin",
        "billing",
        "contact",
        "hello",
        "help",
        "info",
        "no-reply",
        "noreply",
        "ops",
        "sales",
        "support",
        "team",
    }
)


def normalize_email(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    return normalized or None


def normalize_alias(value: str | None) -> str:
    if value is None:
        return ""
    return _DISPLAY_WS_RE.sub(" ", value.strip().lower())


def normalize_display_name(value: str | None) -> str:
    return normalize_alias(value)


def normalize_workspace_key(source: str, workspace_id: str) -> str:
    del source
    return workspace_id.strip().lower()


def is_microsoft_identity_source(source: str) -> bool:
    return source in MICROSOFT_UPN_IDENTITY_SOURCES


def slugify_person(display_name: str) -> str:
    slug = _SLUG_RE.sub("-", normalize_alias(display_name)).strip("-")
    return slug or "person"


def is_shared_mailbox(email: str | None) -> bool:
    normalized = normalize_email(email)
    if normalized is None or "@" not in normalized:
        return False
    local_part = normalized.split("@", 1)[0]
    return local_part in _SHARED_MAILBOX_LOCAL_PARTS
