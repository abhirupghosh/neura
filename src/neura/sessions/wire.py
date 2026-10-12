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

from collections.abc import Iterable, Mapping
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
)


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
