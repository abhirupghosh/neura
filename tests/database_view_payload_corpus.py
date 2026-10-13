"""Payload shapes whose secrets the key-aware redactor finds by key or sibling.

Shared by the unit parity test (``tests/test_database_view_payload_redaction.py``)
and the real-database test (``tests/test_database_views_cross_db_integration.py``):
every secret ``redact_value`` removes from a whole payload must also be absent
from the database-view summary of its oversized projection.

:func:`project_like_sql` is the Python twin of the SQL projection
(``database_views_telemetry._PAYLOAD_PROJECTION_SQL``); the integration test
checks the two agree on this corpus.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from neura.database_views.telemetry_redaction import (
    PROJECTION_MAX_KEYS,
    PROJECTION_MAX_NAME_CHARS,
    PROJECTION_MAX_STRING_CHARS,
    PROJECTION_MORE_KEYS,
)

LONG_SSM_NAME = "/" + "/".join(f"segment{i:03d}" for i in range(25)) + "/db/password"
LONG_DOTTED_KEY = "app.config." + "nested." * 35 + "password"
VERY_LONG_NAME = "/" + "x" * 2100 + "/password"


def _blob() -> str:
    """Incompressible padding: pushes a payload past the 64 KiB summary limit."""
    return os.urandom(60_000).hex()


def corpus() -> dict[str, dict[str, Any]]:
    """Case name -> payload (padded); every case hides one or more secrets."""
    cases: dict[str, dict[str, Any]] = {
        # The security re-review's two repros.
        "ssm_long_name": {
            "Name": LONG_SSM_NAME,
            "Type": "SecureString",
            "Value": "Tr0ub4dor&3horse",
        },
        "dotted_long_key": {"key": LONG_DOTTED_KEY, "value": "hunter2-dotted-value"},
        # Pair names of every length class and prefix shape.
        "name_value_short": {"Name": "DB_PASSWORD", "Value": "pw-short-0001"},
        "name_value_path": {"Name": "/prod/db/password", "Value": "pw-path-0002"},
        "name_value_very_long": {"Name": VERY_LONG_NAME, "Value": "pw-very-long-0003"},
        "parameter_pair": {"ParameterKey": "DbPassword", "ParameterValue": "Tr0ub4dor&3-prod"},
        "parameter_pair_long": {
            "ParameterKey": LONG_DOTTED_KEY,
            "ParameterValue": "pw-param-long-0004",
        },
        "secret_pair": {"secretKey": "github", "secretValue": "abcd1234efgh"},
        "snake_pair": {"parameter_name": LONG_SSM_NAME, "parameter_value": "pw-snake-0005"},
        # Secret-named keys and headers at the top level.
        "password_key": {"password": "pw-key-0006"},
        "api_key": {"api_key": "ak-0007-xyz"},
        "authorization": {"Authorization": "Bearer tok-0008-abcdef"},
        "proxy_authorization": {"Proxy-Authorization": "Digest dg-0009-abcdef"},
        "escaped_name_value": {
            "output": json.dumps({"name": "DB_PASSWORD", "value": "zzz-0010-yyy"})
        },
        # Nested shapes collapse to placeholders.
        "nested_headers": {"headers": {"Authorization": "nested-tok-0011"}},
        "nested_parameters": {
            "Parameters": [{"ParameterKey": "DbPassword", "ParameterValue": "nested-pw-0012"}]
        },
    }
    for payload in cases.values():
        payload["blob"] = _blob()
    # A pair whose name key sorts after its value key (raw length) and falls
    # past the projection's key limit, while the value key is kept.
    dropped = {"abcdevalue": "pw-dropped-name-0013", "a_b_c_d_e_name": "/x/db/password"}
    for i in range(PROJECTION_MAX_KEYS - 1):
        dropped[f"filler{i:05d}"] = "x"
    dropped["blob"] = _blob()
    cases["name_past_key_limit"] = dropped
    return cases


def _normal_key(key: str) -> str:
    return key.lower().replace("_", "").replace("-", "")


def project_like_sql(payload: Any) -> Any:
    """Python twin of ``_PAYLOAD_PROJECTION_SQL`` for an object payload."""
    if not isinstance(payload, dict):
        raise TypeError("the corpus holds object payloads only")
    keys = sorted(payload, key=lambda key: (len(key.encode()), key.encode()))
    out: dict[str, Any] = {}
    for key in keys[:PROJECTION_MAX_KEYS]:
        value = payload[key]
        if isinstance(value, dict):
            out[key] = "{…}"
        elif isinstance(value, list):
            out[key] = "[…]"
        elif isinstance(value, str):
            if len(value) <= PROJECTION_MAX_STRING_CHARS or (
                re.search("(name|key)$", _normal_key(key))
                and len(value) <= PROJECTION_MAX_NAME_CHARS
            ):
                out[key] = value
            else:
                out[key] = f"<{len(value)} characters>"
        else:
            out[key] = value
    if len(keys) > PROJECTION_MAX_KEYS:
        out[PROJECTION_MORE_KEYS] = f"<{len(keys) - PROJECTION_MAX_KEYS} more keys>"
    return out


def string_leaves(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [leaf for item in value.values() for leaf in string_leaves(item)]
    if isinstance(value, list):
        return [leaf for item in value for leaf in string_leaves(item)]
    return []


def secrets_removed_by_full_redaction(payload: Any) -> list[str]:
    """String leaves (short enough to show) the whole-payload redactor removes."""
    from neura.telemetry.payload_redaction import redact_value

    redacted = json.dumps(redact_value(payload), ensure_ascii=False)
    found: list[str] = []
    for leaf in string_leaves(payload):
        if len(leaf) > 200:
            continue
        if json.dumps(leaf, ensure_ascii=False)[1:-1] not in redacted:
            found.append(leaf)
        # A leaf that is itself JSON (escaped name/value): its own secrets too.
        try:
            inner = json.loads(leaf)
        except ValueError:
            continue
        if isinstance(inner, dict | list):
            found.extend(secrets_removed_by_full_redaction(inner))
    return found
