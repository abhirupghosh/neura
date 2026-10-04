"""Redact raw event payloads before a transcript reader renders them.

Transcripts are team-readable (D2, 2026-10-03): any Neura user can open any
user's session, raw events included. Raw payloads carry live credentials —
a token pasted into a prompt, an ``.env`` file an agent printed, a git remote
with a token in its userinfo — so every payload the read routes return is
passed through :func:`redact_payload` first, for every viewer, the owner
included. Stored raw event rows are never rewritten; this is a
read-time projection.

Every string *value* in the payload goes through
:func:`neura.telemetry.redaction.redact`, judged with the key it sits under:

* A secret-named key (``password``, ``DB_PASSWORD``, ``apiKey``, an env map's
  ``GITHUB_TOKEN``) is the structured form of ``NAME=value``, so its string
  value — or each string in a list under it — is judged as a literal
  assigned to that name (:func:`neura.telemetry.redaction.redact_named_value`).
* Under :data:`STRUCTURAL_KEYS` — identifiers the reader threads or pairs on
  (``uuid`` / ``parentUuid``, ``tool_use_id``, ``call_id``), enum-like
  fields (``type``, ``role``) and content hashes — values still lose shaped
  secrets (a provider token under ``name`` is a token), but skip the
  contextual-hex and entropy layers, which would otherwise eat exactly the
  values the conversation view joins on (a 64-hex ``sha256`` reads as a
  pasted token).

Keys themselves are never rewritten.
"""

from __future__ import annotations

from typing import Any

from neura.telemetry.redaction import (
    MIN_SECRET_LENGTH,
    is_secret_name,
    redact,
    redact_named_value,
)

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

    def text(value: str, key: str | None, secret_key: str | None) -> str:
        nonlocal hits
        if len(value) < MIN_SECRET_LENGTH:
            return value
        if secret_key is not None:
            result = redact_named_value(secret_key, value)
        else:
            result = redact(value, structural=key in STRUCTURAL_KEYS)
        hits += result.hits
        return result.text

    def walk(value: Any, depth: int, key: str | None = None, secret_key: str | None = None) -> Any:
        """``key`` is the dict key ``value`` sits under; ``secret_key`` is the
        nearest secret-named key, carried into a list of values under it."""
        nonlocal hits
        if isinstance(value, str):
            return text(value, key, secret_key)
        if depth >= MAX_DEPTH and isinstance(value, dict | list):
            hits += 1
            return _TOO_DEEP
        if isinstance(value, dict):
            return {
                k: walk(item, depth + 1, k, k if isinstance(k, str) and is_secret_name(k) else None)
                for k, item in value.items()
            }
        if isinstance(value, list):
            return [walk(item, depth + 1, key, secret_key) for item in value]
        return value

    return walk(payload, 0), hits


def redact_value(value: Any) -> Any:
    """:func:`redact_payload` when only the redacted value is needed."""
    return redact_payload(value)[0]
