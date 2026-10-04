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
  A map under one (``{"api_keys": {"github": "<token>"}}``) inherits the
  name: its children's values are judged the same way, unless their own key
  is secret-named (its own name wins) or structural.
* A name/value pair — ``{"name": "DB_PASSWORD", "value": "…"}``, the shape
  of a container env list or a HAR header — judges ``value`` by the name in
  its sibling ``name`` / ``key``.
* Under a credential-carrying HTTP header name (:data:`HEADER_KEYS`:
  ``Authorization``, ``Cookie``, ``Set-Cookie``…, any case, as a dict key or
  a pair's ``name``) a value is judged as that header line, so the
  ``Authorization:`` / ``Cookie:`` text rules apply to
  ``{"headers": {"Authorization": "Token …"}}`` as they would to the raw
  request.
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
    Redaction,
    is_secret_name,
    redact,
    redact_named_value,
)

#: Keys whose values are identifiers / enums: shaped secrets are still
#: redacted, but the contextual-hex and entropy layers are skipped
#: (``redact(structural=True)``), and a secret-named parent's name is not
#: inherited by them.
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

#: HTTP header names (lower-cased) whose value is a credential the text rules
#: only recognise with the ``Name:`` prefix in front of it. ``X-API-Key`` and
#: friends are secret-named already (:func:`is_secret_name`).
HEADER_KEYS = frozenset({"authorization", "proxy-authorization", "cookie", "set-cookie"})

#: Sibling keys that name the ``value`` of a name/value pair.
PAIR_NAME_KEYS = ("name", "key")

#: Nesting guard. Real payloads are a handful of levels deep; past this the
#: value is replaced rather than walked, so a pathological payload cannot
#: recurse the worker off its stack.
MAX_DEPTH = 32
_TOO_DEEP = "[REDACTED:nesting]"
_HEADER_MARKER = "[REDACTED:auth_header]"


def redact_payload(payload: Any) -> tuple[Any, int]:
    """Return a redacted copy of ``payload`` and how many secrets it lost.

    Pure: the input is not mutated. Non-string scalars pass through.
    """
    hits = 0

    def text(value: str, key: str | None, secret_key: str | None) -> str:
        nonlocal hits
        if len(value) < MIN_SECRET_LENGTH:
            return value
        if isinstance(key, str) and key.lower() in HEADER_KEYS:
            result = _header_value(key, value)
        elif secret_key is not None:
            result = redact_named_value(secret_key, value)
        else:
            result = redact(value, structural=key in STRUCTURAL_KEYS)
        hits += result.hits
        return result.text

    def child_context(
        k: Any, parent_secret: str | None, pair_name: str | None
    ) -> tuple[Any, str | None]:
        """``(key, secret_key)`` a dict child at key ``k`` is judged with."""
        if not isinstance(k, str):
            return k, None
        if k == "value" and pair_name is not None:
            # ``{"name": "Authorization", "value": …}``: judged as that header.
            if pair_name.lower() in HEADER_KEYS:
                return pair_name, None
            return k, pair_name
        if is_secret_name(k):
            return k, k
        if parent_secret is not None and k not in STRUCTURAL_KEYS:
            return k, parent_secret
        return k, None

    def walk(value: Any, depth: int, key: Any = None, secret_key: str | None = None) -> Any:
        """``key`` is the dict key ``value`` sits under; ``secret_key`` is the
        secret name it is judged by — its own key's, a secret-named
        ancestor's, or its pair's ``name`` — carried into lists under it."""
        nonlocal hits
        if isinstance(value, str):
            return text(value, key, secret_key)
        if depth >= MAX_DEPTH and isinstance(value, dict | list):
            hits += 1
            return _TOO_DEEP
        if isinstance(value, dict):
            pair_name = _pair_name(value)
            out: dict[Any, Any] = {}
            for k, item in value.items():
                child_key, child_secret = child_context(k, secret_key, pair_name)
                out[k] = walk(item, depth + 1, child_key, child_secret)
            return out
        if isinstance(value, list):
            return [walk(item, depth + 1, key, secret_key) for item in value]
        return value

    return walk(payload, 0), hits


def _pair_name(value: dict[Any, Any]) -> str | None:
    """The secret or header name a ``{"name": …, "value": "…"}`` pair carries."""
    if not isinstance(value.get("value"), str):
        return None
    for name_key in PAIR_NAME_KEYS:
        name = value.get(name_key)
        if isinstance(name, str) and (name.lower() in HEADER_KEYS or is_secret_name(name)):
            return name
    return None


def _header_value(name: str, value: str) -> Redaction:
    """Redact ``value`` as the line ``<name>: <value>`` and strip the prefix."""
    prefix = f"{name}: "
    result = redact(prefix + value)
    if not result.text.startswith(prefix):  # pragma: no cover - the prefix holds no secret
        return Redaction(_HEADER_MARKER, max(1, result.hits), result.kinds)
    return Redaction(result.text[len(prefix) :], result.hits, result.kinds)


def redact_value(value: Any) -> Any:
    """:func:`redact_payload` when only the redacted value is needed."""
    return redact_payload(value)[0]
