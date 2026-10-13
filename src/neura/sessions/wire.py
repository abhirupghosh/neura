"""Native-session wire negotiation between employee clients and the server.

Wire 1 is what CLIs built before the version-two transport speak (the CLI deployed at
25a76608): their models forbid unknown fields and require a Git binding for every
native snapshot, so a record carrying any wire-2 metadata field fails to parse, and
they have no ``/v2`` routes.

Wire 2 adds ``workspace`` (no repository state), ``permission_mode``,
``tool_grants`` and ``out_of_workspace_file_history`` (Claude),
``source_only_dependencies`` (Codex) and the object transport. A client that speaks
it sends ``Neura-Session-Wire: 2`` on every request (REST and the workbench MCP
bridge). A request without the header is wire 1: the server then never sends those
fields.
Records whose meaning depends on them, and object-stored rows a wire-1 client cannot
pull, are left out of wire-1 listings and answered with an explicit upgrade code when
addressed by ID, never as a silently misleading record.

Every employee-session REST response from a wire-2 server carries the same header, so
a wire-2 client can tell an old server's missing ``/v2`` route (a 404 without the
header) from a session that does not exist.
"""

from __future__ import annotations

import functools
import hashlib
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from neura.sessions.models import SessionRecord, SnapshotMetadata

WIRE_HEADER = "Neura-Session-Wire"
LEGACY_WIRE = 1
CURRENT_WIRE = 2
# THE single list of optional ``SnapshotMetadata`` fields a wire-1 client cannot parse.
# A record carrying any of them is never sent to a wire-1 client, not even stripped (a
# stripped record would hide state the recipient inherits): wire-1 listings exclude it
# in SQL (``repository._LEGACY_WIRE_ROWS``) and by-ID reads answer
# ``client_upgrade_required``. A new optional metadata field is added here and nowhere
# else (tests/test_native_session_wire_compat.py fails until it is).
WIRE2_METADATA_FIELDS: tuple[str, ...] = (
    "workspace",
    "permission_mode",
    "tool_grants",
    "out_of_workspace_file_history",
    "source_only_dependencies",
    "parent_session",
)


# Child sessions (Codex sub-agent threads with ``parent_session``), interrupted Codex
# tool calls (an ``INTERRUPTED TOOL CALLS`` gap) and carried Claude Workflow sidecars
# (``workflows/wf_*``, ``subagents/workflows/wf_*`` artifact paths) are wire 2 by
# field, but a CLI built before them refuses such a snapshot when it pulls it
# (``unsafe_path`` / ``incomplete_snapshot``, after an audited pull released its data
# key) or cannot parse the record (``parent_session``). A client that understands them
# says so with this capability marker; without it the server never offers such rows
# (listings exclude them, by-ID reads answer ``client_upgrade_required``).
FEATURES_HEADER = "Neura-Session-Features"
CHILD_SESSIONS_FEATURE = "child-sessions-1"
_FEATURE = re.compile(r"[a-z0-9-]{1,32}")
# Identity of the server's snapshot admission (every module of this package),
# stamped on every response. A client remembers a server refusal only together with
# the identity that issued it, and honors it only while the server still answers with
# that identity: a deploy, a rollback or an older server never leaves a stale verdict.
ADMISSION_HEADER = "Neura-Session-Admission"
_ADMISSION = re.compile(r"[0-9a-f]{32}")


def child_capable(values: Iterable[str]) -> bool:
    """Whether a client's features header names the child-session capability."""
    features: set[str] = set()
    for value in values:
        for item in value.split(","):
            item = item.strip()
            if _FEATURE.fullmatch(item):
                features.add(item)
    return CHILD_SESSIONS_FEATURE in features


def scope_child_capable(scope: Mapping[str, Any] | None) -> bool:
    """child_capable for an ASGI request scope (the workbench MCP request)."""
    headers = scope.get("headers") if isinstance(scope, Mapping) else None
    if not isinstance(headers, list | tuple):
        return False
    name = FEATURES_HEADER.lower().encode("latin-1")
    return child_capable(
        bytes(item[1]).decode("latin-1")
        for item in headers
        if isinstance(item, list | tuple) and len(item) == 2 and bytes(item[0]).lower() == name
    )


@functools.cache
def admission_identity() -> str:
    """128-bit digest of this build's admission code (server side): every module of
    ``neura.sessions``, by name and content.

    Why the whole package rather than a hand-bumped ADMISSION_VERSION constant or a
    list of modules: a refusal code can be produced by models, security, providers,
    envelope, service, streaming or repository code, and that set moves. A constant
    or a list fails in the dangerous direction (an admission change that forgets the
    bump keeps old verdicts honored); hashing the package can only fail in the safe
    one (a change that does not touch admission, such as a CLI-only edit, retires the
    remembered refusals and costs one upload attempt per refused capture).

    A build whose sources cannot be read (never the case for the deployed server) gets
    a per-process identity instead: its refusals are then honored only until it
    restarts, never across builds.
    """
    return package_identity(Path(__file__).parent)


def package_identity(directory: Path) -> str:
    """admission_identity over the ``*.py`` modules of ``directory``."""
    digest = hashlib.sha256(b"neura-native-admission/v2\x00")
    try:
        for path in sorted(directory.glob("*.py")):
            digest.update(path.name.encode() + b"\x00")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    except OSError:
        digest.update(os.urandom(32))
    return digest.hexdigest()[:32]


def parse_admission(value: object) -> str | None:
    """A server's admission identity from its response header, or None."""
    return value if isinstance(value, str) and _ADMISSION.fullmatch(value) else None


def negotiate(values: Iterable[str]) -> int:
    """Wire spoken with a client, from every value of its request header.

    Absent, repeated, malformed and older values all mean wire 1: guessing up
    could send a field the client cannot parse; guessing down only hides records.
    """
    items = list(values)
    if len(items) != 1:
        return LEGACY_WIRE
    text = items[0].strip()
    if not (text.isascii() and text.isdecimal()) or len(text) > 4:
        return LEGACY_WIRE
    # The client's own version, capped at ours: a later server can then tell a wire-2
    # client from a wire-1 one instead of treating everything older as wire 1.
    return max(LEGACY_WIRE, min(int(text), CURRENT_WIRE))


def scope_wire(scope: Mapping[str, Any] | None) -> int:
    """Negotiated wire of an ASGI request scope (the workbench MCP request)."""
    headers = scope.get("headers") if isinstance(scope, Mapping) else None
    if not isinstance(headers, list | tuple):
        return LEGACY_WIRE
    name = WIRE_HEADER.lower().encode("latin-1")
    values: list[str] = []
    for item in headers:
        if isinstance(item, list | tuple) and len(item) == 2 and bytes(item[0]).lower() == name:
            values.append(bytes(item[1]).decode("latin-1"))
    return negotiate(values)


def legacy_compatible(metadata: SnapshotMetadata) -> bool:
    """A wire-1 client can parse this metadata and it means the same thing to it."""
    return all(getattr(metadata, field, None) is None for field in WIRE2_METADATA_FIELDS)


def legacy_representable(value: Any) -> bool:
    """False when a response payload carries metadata a wire-1 client cannot parse.

    The final guard at every boundary: list filtering and by-ID checks happen in the
    repository first, so this only trips on a path that forgot them.
    """
    if isinstance(value, SnapshotMetadata):
        return legacy_compatible(value)
    if isinstance(value, SessionRecord):
        return legacy_compatible(value.metadata)
    if isinstance(value, Mapping):
        return all(legacy_representable(item) for item in value.values())
    if isinstance(value, list | tuple):
        return all(legacy_representable(item) for item in value)
    return True
