"""Redaction of the telemetry payload text a database view returns (D2).

Database views are team-readable like the transcripts API: a project viewer
who is not the session's owner reads its rows. Every telemetry payload a view
returns therefore goes through the same redaction the transcripts API applies
to every viewer, the owner included (``neura.server.api_telemetry._row_to_event``):

* an event's ``payload_summary`` row value is cut from the payload *after* a
  bounded, key-aware redaction (:func:`payload_summary`) of a JSON value, never
  of a raw text head: an oversized payload arrives as a bounded structural
  projection (top-level keys, placeholders for nested values and long
  strings), so a secret is still recognised by its key or sibling. It is
  computed for the returned page only, in Python, so no filter, sort or facet
  ever sees raw payload text (the field is neither filterable nor faceted);
* evidence payloads are redacted whole (:func:`redacted_event_row`), at most
  :data:`EVIDENCE_EVENT_LIMIT` per session, the transcripts API's full-payload
  cap.
"""

from __future__ import annotations

import json
import re
from typing import Any

from neura.telemetry.payload_redaction import (
    PAIR_NAME_KEYS,
    redact_json_preview,
    redact_value,
)
from neura.telemetry.redacted_cut import drop_partial_token, redaction_memo

#: Characters of an event's payload shown as its ``payload_summary``.
PAYLOAD_SUMMARY_CHARS = 240
#: How far past the cut the redactor reads (the transcripts API's
#: ``SUMMARY_REDACT_LOOKAHEAD_CHARS``): a secret straddling the cut is
#: redacted at full length before it is cut.
SUMMARY_LOOKAHEAD_CHARS = 2560
#: Payloads larger than this are summarised from a structural projection
#: built in SQL instead of being fetched whole for a page of summaries.
SUMMARY_FULL_PAYLOAD_MAX_BYTES = 65_536
#: Top-level keys of an oversized payload the projection keeps.
PROJECTION_MAX_KEYS = 50
#: Longest string the projection keeps whole; longer ones become a placeholder
#: (never a cut string a secret could straddle).
PROJECTION_MAX_STRING_CHARS = PAYLOAD_SUMMARY_CHARS
#: Longest pair-name-shaped string (under a ``...name`` / ``...key`` key) the
#: projection keeps whole, so the redactor can judge its pair.
PROJECTION_MAX_NAME_CHARS = 2048
#: Key the projection adds when it dropped top-level keys.
PROJECTION_MORE_KEYS = "…"
_PLACEHOLDER_RE = re.compile(r"<\d+ characters>")
_SECRET_ASSIGNMENT = "[REDACTED:secret_assignment]"
_VALUE_SUFFIX = "value"
#: Events (each with its whole payload) a session's evidence carries; the
#: transcripts API's ``MAX_FULL_EVENTS_LIMIT`` for ``payload_mode=full``.
EVIDENCE_EVENT_LIMIT = 20
#: Preview length of an oversized event's ingest marker (the transcripts API's
#: ``_TRUNCATION_PREVIEW_CHARS``).
_TRUNCATION_PREVIEW_CHARS = 4096


def _decode(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _trim_truncation_preview(payload: Any) -> Any:
    """An oversized event's marker with its preview's cut-off token dropped.

    Markers stored before ingest redacted the preview were cut raw; a secret
    straddling that cut is too short for its pattern, so its prefix goes.
    """
    if not isinstance(payload, dict) or payload.get("_neura_truncated") is not True:
        return payload
    preview = payload.get("_neura_truncated_preview")
    if not isinstance(preview, str) or len(preview) < _TRUNCATION_PREVIEW_CHARS:
        return payload
    return {**payload, "_neura_truncated_preview": drop_partial_token(preview)}


def redacted_payload(payload: Any) -> Any:
    """A whole payload with credentials redacted."""
    return redact_value(_trim_truncation_preview(_decode(payload)))


def redacted_event_row(row: Any) -> Any:
    """A ``to_jsonb`` event row with its ``payload`` redacted."""
    event = _decode(row)
    if not isinstance(event, dict):
        return event
    if "payload" in event:
        event = {**event, "payload": redacted_payload(event.get("payload"))}
    return event


def _normal_key(key: str) -> str:
    # The redactor's own key normalization (``payload_redaction._normal_key``).
    return key.lower().replace("_", "").replace("-", "")


def _close_hidden_pairs(projection: Any) -> Any:
    """Redact every pair value whose name the projection could not show.

    The redactor judges ``{"Name": "/prod/db/password", "Value": ...}`` by the
    name; a projection replaces a long name with ``<N characters>`` (or drops
    it past its key limit), and an unjudged value would then show. Fail
    closed: a ``...Value`` key whose candidate name sibling is a placeholder,
    or is missing from a projection that dropped keys, is redacted outright.
    """
    if not isinstance(projection, dict):
        return projection
    dropped_keys = PROJECTION_MORE_KEYS in projection
    names = {
        _normal_key(key): item
        for key, item in projection.items()
        if isinstance(key, str) and not _normal_key(key).endswith(_VALUE_SUFFIX)
    }
    out = dict(projection)
    for key, item in projection.items():
        if not isinstance(key, str) or not isinstance(item, str):
            continue
        normal = _normal_key(key)
        if not normal.endswith(_VALUE_SUFFIX):
            continue
        prefix = normal[: -len(_VALUE_SUFFIX)]
        candidates = [prefix + suffix for suffix in PAIR_NAME_KEYS]
        if prefix:
            candidates += list(PAIR_NAME_KEYS)
        hidden = any(
            isinstance(names.get(candidate), str)
            and _PLACEHOLDER_RE.fullmatch(names[candidate]) is not None
            for candidate in candidates
        )
        missing = dropped_keys and not any(candidate in names for candidate in candidates)
        if hidden or missing:
            out[key] = _SECRET_ASSIGNMENT
    return out


def payload_summary(payload: Any, *, projected: bool = False) -> str | None:
    """The redacted one-line summary of an event payload (a JSON value).

    ``payload`` is the whole payload, or (``projected``) the bounded
    structural projection of an oversized one, whose hidden pair names fail
    closed (:func:`_close_hidden_pairs`). Redacted key-aware before the cut, so
    a secret straddling :data:`PAYLOAD_SUMMARY_CHARS` is never shown in part.
    """
    if payload is None:
        return None
    with redaction_memo():
        value = _trim_truncation_preview(_decode(payload))
        if projected:
            value = _close_hidden_pairs(value)
        return redact_json_preview(value, PAYLOAD_SUMMARY_CHARS, SUMMARY_LOOKAHEAD_CHARS)
