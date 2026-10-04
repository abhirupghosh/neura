"""Read-time redaction of raw event payloads (``neura.telemetry.payload_redaction``)."""

from __future__ import annotations

import json

from neura.telemetry.payload_redaction import MAX_DEPTH, redact_payload, redact_value

GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
SHA256 = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"


def test_redacts_secrets_in_nested_tool_output() -> None:
    payload = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_01ABCdefGHIjklMNOpqrSTU",
                    "content": f"origin https://x-access-token:{GHP}@github.com/o/r (fetch)",
                }
            ],
        },
        "toolUseResult": {"stdout": f"export GITHUB_TOKEN={GHP}"},
    }

    redacted, hits = redact_payload(payload)

    assert GHP not in json.dumps(redacted)
    assert hits >= 2
    block = redacted["message"]["content"][0]
    assert "[REDACTED:" in block["content"]
    assert "[REDACTED:" in redacted["toolUseResult"]["stdout"]


def test_structural_values_survive() -> None:
    payload = {
        "uuid": "9f4c3a52-2f4e-4bb8-a1b9-0c6f5a1b2c3d",
        "parentUuid": "0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0",
        "sessionId": "c0ffee00-1234-4abc-9def-0123456789ab",
        "message": {"content": [{"type": "tool_use", "id": "toolu_01ABCdefGHIjklMNOpqrSTU"}]},
        "sha256": SHA256,
        "call_id": "call_aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5zz",
    }

    redacted, hits = redact_payload(payload)

    assert redacted == payload
    assert hits == 0


def test_does_not_mutate_and_keeps_scalars() -> None:
    payload = {"text": f"token {GHP}", "n": 3, "ok": True, "none": None, "items": [1, "short"]}
    snapshot = json.loads(json.dumps(payload))

    redacted = redact_value(payload)

    assert payload == snapshot
    assert redacted["n"] == 3 and redacted["ok"] is True and redacted["none"] is None
    assert redacted["items"] == [1, "short"]
    assert GHP not in redacted["text"]


def test_structural_key_holding_a_container_is_still_walked() -> None:
    payload = {"name": {"inner": f"password: {GHP}"}}

    redacted, _ = redact_payload(payload)

    assert GHP not in json.dumps(redacted)


def test_pathological_nesting_is_cut_off() -> None:
    deep: dict = {"text": GHP}
    for _ in range(MAX_DEPTH + 5):
        deep = {"next": deep}

    redacted, hits = redact_payload(deep)

    assert GHP not in json.dumps(redacted)
    assert hits >= 1
