"""Redact raw event payloads before a transcript reader renders them.

Transcripts are team-readable (D2, 2026-10-03): any Neura user can open any
user's session, raw events included. Raw payloads carry live credentials —
a token pasted into a prompt, an ``.env`` file an agent printed, a git remote
with a token in its userinfo — so every payload the read routes return is
passed through :func:`redact_payload` first, for every viewer, the owner
included. Stored raw event rows are never rewritten; this is a
read-time projection.

Every string *value* in the payload goes through
:func:`neura.telemetry.redaction.redact`, except under :data:`STRUCTURAL_KEYS`:
identifiers the reader threads or pairs on (``uuid`` / ``parentUuid``,
``tool_use_id``, ``call_id``), enum-like fields (``type``, ``role``) and
content hashes. Those are not secrets, and the redactor's entropy and
lone-hex rules would otherwise eat exactly the values the conversation view
joins on (a 64-hex ``sha256`` reads as a pasted token). Keys themselves are
never rewritten.
"""

from __future__ import annotations

from typing import Any

from neura.telemetry.redaction import MIN_SECRET_LENGTH, redact

#: Keys whose string values are structure, not content: left untouched.
STRUCTURAL_KEYS = frozenset(
    {
        "id",
        "uuid",
        "parentUuid",
        "parent_uuid",
        "logicalParentUuid",
        "leafUuid",
        "sessionId",
        "session_id",
        "agentId",
        "requestId",
        "request_id",
        "message_id",
        "messageId",
        "tool_use_id",
        "toolUseID",
        "toolUseId",
        "call_id",
        "item_id",
        "turn_id",
        "type",
        "subtype",
        "role",
        "name",
        "status",
        "level",
        "model",
        "timestamp",
        "userType",
        "entrypoint",
        "version",
        "gitBranch",
        "sha",
        "sha256",
        "hash",
        "content_hash",
    }
)

#: Nesting guard. Real payloads are a handful of levels deep; past this the
#: value is replaced rather than walked, so a pathological payload cannot
#: recurse the worker off its stack.
MAX_DEPTH = 32
_TOO_DEEP = "[REDACTED:nesting]"


def redact_payload(payload: Any) -> tuple[Any, int]:
    """Return a redacted copy of ``payload`` and how many secrets it lost.

    Pure: the input is not mutated. Non-string scalars pass through.
    """
    hits = 0

    def walk(value: Any, depth: int) -> Any:
        nonlocal hits
        if isinstance(value, str):
            if len(value) < MIN_SECRET_LENGTH:
                return value
            result = redact(value)
            hits += result.hits
            return result.text
        if depth >= MAX_DEPTH and isinstance(value, dict | list):
            hits += 1
            return _TOO_DEEP
        if isinstance(value, dict):
            return {
                key: (
                    item
                    if key in STRUCTURAL_KEYS and not isinstance(item, dict | list)
                    else walk(item, depth + 1)
                )
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [walk(item, depth + 1) for item in value]
        return value

    return walk(payload, 0), hits


def redact_value(value: Any) -> Any:
    """:func:`redact_payload` when only the redacted value is needed."""
    return redact_payload(value)[0]
