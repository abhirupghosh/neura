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


def test_secret_named_keys_redact_their_values() -> None:
    """``{"password": x}`` is the structured form of ``password=x``."""
    payload = {
        "type": "tool_use",
        "input": {
            "password": "Hunter2pass99",
            "DB_PASSWORD": "s3cretValue77",
            "headers": {"X-API-Key": "Zx9kQ2mW8vB3nR7tLp4s"},
            "env": {"GITHUB_TOKEN": "abc123def456", "PATH": "/usr/bin:/bin"},
            "api_keys": ["Zx9kQ2mW8vB3nR7t", "Qp7rT2vX9zB4nM6k"],
        },
    }

    redacted, hits = redact_payload(payload)

    dumped = json.dumps(redacted)
    for secret in (
        "Hunter2pass99",
        "s3cretValue77",
        "Zx9kQ2mW8vB3nR7tLp4s",
        "abc123def456",
        "Zx9kQ2mW8vB3nR7t",
        "Qp7rT2vX9zB4nM6k",
    ):
        assert secret not in dumped, secret
    assert redacted["input"]["password"] == "[REDACTED:secret_assignment]"
    assert redacted["input"]["env"]["PATH"] == "/usr/bin:/bin"
    assert hits == 6


def test_secret_named_keys_keep_placeholders_counts_and_references() -> None:
    payload = {
        "password": "changeme",
        "token": "${GITHUB_TOKEN}",
        "max_tokens": "128000000",
        "cache_key": "user:123:profile",
        "auth": "required",
    }

    redacted, hits = redact_payload(payload)

    assert redacted == payload
    assert hits == 0


def test_provider_token_under_a_structural_key_is_redacted() -> None:
    payload = {
        "name": "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "id": f"see {GHP}",
        "sha256": SHA256,
    }

    redacted, hits = redact_payload(payload)

    assert "ghp_" not in redacted["name"]
    assert GHP not in redacted["id"]
    # The entropy / lone-hex layers still skip structural values.
    assert redacted["sha256"] == SHA256
    assert hits == 2


def test_a_map_under_a_secret_named_key_inherits_its_name() -> None:
    """``{"api_keys": {"github": …}}`` is ``API_KEYS_GITHUB=…`` in structured form."""
    payload = {
        "api_keys": {"github": "abc123def4567890ghijkLMN", "type": "personal_access"},
        "secrets": {"prod": {"db": "Hunter2pass99xx"}},
    }

    redacted, hits = redact_payload(payload)

    assert redacted["api_keys"]["github"] == "[REDACTED:secret_assignment]"
    assert redacted["secrets"]["prod"]["db"] == "[REDACTED:secret_assignment]"
    # A structural child is not judged by the parent's name.
    assert redacted["api_keys"]["type"] == "personal_access"
    assert hits == 2


def test_header_named_keys_are_judged_as_header_lines() -> None:
    payload = {
        "headers": {
            "Authorization": "Token 9f8e7d6c5b4a39281706aBcD",
            "proxy-authorization": "Basic dXNlcjpodW50ZXIycGFzczk5",
            "Cookie": "sessionid=q8w7e6r5t4y3u2i1o0pA; theme=dark",
            "Accept": "application/json",
        },
        "set-cookie": ["sid=q8w7e6r5t4y3u2i1o0pA; Path=/; HttpOnly", "theme=dark; Path=/"],
    }

    redacted, hits = redact_payload(payload)
    serialized = json.dumps(redacted)

    for secret in ("9f8e7d6c5b4a39281706aBcD", "dXNlcjpodW50ZXIycGFzczk5", "q8w7e6r5t4y3u2i1o0pA"):
        assert secret not in serialized
    # Only the credential goes; the header's shape and its harmless parts stay.
    assert redacted["headers"]["Authorization"].startswith("Token [REDACTED:")
    assert redacted["headers"]["Cookie"].endswith("; theme=dark")
    assert redacted["headers"]["Accept"] == "application/json"
    assert redacted["set-cookie"][1] == "theme=dark; Path=/"
    assert hits == 4


def test_name_value_pairs_judge_value_by_their_name() -> None:
    payload = {
        "env": [
            {"name": "DB_PASSWORD", "value": "Hunter2pass99xx"},
            {"key": "GITHUB_TOKEN", "value": "abc123def4567890ghijkLMN"},
            {"name": "PATH", "value": "/usr/local/bin:/usr/bin"},
        ],
        # A HAR request's headers.
        "har_headers": [{"name": "authorization", "value": "Bearer abcdefghijklmnop1234"}],
    }

    redacted, hits = redact_payload(payload)

    assert redacted["env"][0] == {"name": "DB_PASSWORD", "value": "[REDACTED:secret_assignment]"}
    assert redacted["env"][1]["value"] == "[REDACTED:secret_assignment]"
    assert redacted["env"][2] == {"name": "PATH", "value": "/usr/local/bin:/usr/bin"}
    assert redacted["har_headers"][0]["value"].startswith("Bearer [REDACTED:")
    assert hits == 3


def test_structured_secret_shapes_keep_ordinary_values() -> None:
    """Inheritance and header context do not eat values that are not credentials."""
    payload = {
        "credentials": {"mode": "include"},
        "auth": {"provider": "github", "enabled": True, "scopes": ["repo", "read:org"]},
        "headers": {"Cookie": "theme=dark; lang=en"},
        "env": [{"name": "DB_PASSWORD", "value": "${DB_PASSWORD}"}],
    }

    redacted, hits = redact_payload(payload)

    assert redacted == payload
    assert hits == 0


def test_json_string_arguments_are_redacted_by_key() -> None:
    """Codex / Grok ``function_call`` ``arguments`` arrive as a JSON string."""
    args = json.dumps({"name": "DB_PASSWORD", "value": "Summer2024Prod"})
    payload = {"type": "function_call", "name": "set_env", "arguments": args}
    redacted, hits = redact_payload(payload)
    assert "Summer2024Prod" not in json.dumps(redacted)
    assert hits == 1
    decoded = json.loads(redacted["arguments"])
    assert decoded == {"name": "DB_PASSWORD", "value": "[REDACTED:secret_assignment]"}
    # A secret-named key inside the string is judged as it would be outside it.
    nested = redact_value({"arguments": json.dumps({"env": {"API_TOKEN": "Zx9Yw8Vu7Ts6Rq5P"}})})
    assert "Zx9Yw8Vu7Ts6Rq5P" not in nested["arguments"]


def test_json_string_without_a_structural_secret_keeps_its_text() -> None:
    args = '{"command": ["bash", "-lc", "ls -la"],  "workdir": "/repo"}'
    assert redact_value({"arguments": args}) == {"arguments": args}
    # Not a container, or not JSON at all: judged as text, untouched.
    assert redact_value({"arguments": '"just a string"'}) == {"arguments": '"just a string"'}
    assert redact_value({"arguments": "{not json"}) == {"arguments": "{not json"}


def test_json_preview_is_key_aware_and_bounded() -> None:
    from neura.telemetry.payload_redaction import redact_json_preview

    value = {"name": "DATABASE_PASSWORD", "value": "Summer2024Prod"}
    out = redact_json_preview(value, 500, 8192)
    assert "Summer2024Prod" not in out
    assert json.loads(out) == {"name": "DATABASE_PASSWORD", "value": "[REDACTED:secret_assignment]"}
    # A huge value is walked only as far as the preview needs, and cut.
    big = {"a": "w " * 50_000, "b": [{"password": "Hunter2pass99"}] * 10_000}
    out = redact_json_preview(big, 500, 8192)
    assert len(out) <= 500
    assert out.endswith("…")
    # A token straddling a string's cut is redacted whole, not clipped.
    straddle = {"text": "w " * 240 + GHP + " tail" * 3000}
    out = redact_json_preview(straddle, 500, 8192)
    assert GHP[:6] not in out
    assert "[REDACTED:" in out


def test_json_preview_redacts_embedded_json_arguments() -> None:
    from neura.telemetry.payload_redaction import redact_json_preview

    args = json.dumps({"name": "DB_PASSWORD", "value": "Summer2024Prod"})
    out = redact_json_preview({"arguments": args}, 4096, 8192)
    assert "Summer2024Prod" not in out


#: Pair shapes the lower-case ``name`` / ``value`` match missed, each with the
#: secret value it carries.
_PASCAL_PAIRS = [
    # ``aws ssm get-parameter`` output, as a tool_result JSON string.
    (
        {
            "type": "tool_result",
            "content": json.dumps(
                {"Parameter": {"Name": "/prod/db/password", "Value": "hunter2hunter2"}}
            ),
        },
        "hunter2hunter2",
    ),
    # A HAR entry's headers.
    ({"headers": [{"Name": "Authorization", "Value": "Token abcdef123456"}]}, "abcdef123456"),
    # CloudFormation parameters.
    (
        {"Parameters": [{"ParameterKey": "DbPassword", "ParameterValue": "hunter2hunter2"}]},
        "hunter2hunter2",
    ),
    # A secret list whose name is not itself a secret word.
    ({"items": [{"secretKey": "github", "secretValue": "hunter2hunter2"}]}, "hunter2hunter2"),
]


def test_pascal_case_and_prefixed_pairs_judge_value_by_their_name() -> None:
    from neura.telemetry.payload_redaction import redact_json_preview

    for payload, secret in _PASCAL_PAIRS:
        assert secret not in json.dumps(redact_value(payload)), payload
        assert secret not in redact_json_preview(payload, 500, 2560), payload


def test_ssm_parameter_name_is_judged_by_its_last_segment() -> None:
    ssm = {"Parameter": {"Name": "/prod/db/password", "Value": "hunter2hunter2", "Version": 3}}
    redacted = redact_value(ssm)
    assert redacted["Parameter"]["Value"] == "[REDACTED:secret_assignment]"
    # The name and the rest of the record are kept.
    assert redacted["Parameter"]["Name"] == "/prod/db/password"
    assert redacted["Parameter"]["Version"] == 3
    # A path whose last segment is not a secret word keeps its value.
    plain = {"Parameter": {"Name": "/prod/app/region", "Value": "eu-central-1"}}
    assert redact_value(plain) == plain


def test_pascal_pairs_keep_ordinary_values() -> None:
    payload = {
        "headers": [{"Name": "Accept", "Value": "application/json"}],
        "Parameters": [{"ParameterKey": "InstanceType", "ParameterValue": "t3.micro"}],
        "tags": [{"Key": "team", "Value": "platform"}],
    }
    assert redact_value(payload) == payload


def test_deeply_nested_embedded_json_is_judged_as_text() -> None:
    """``'[' * 20000`` exhausts the JSON decoder's recursion: never an exception
    out of a read (every page holding the event) or an ingest (the batch)."""
    from neura.telemetry.payload_redaction import redact_json_preview

    deep = "[" * 20_000
    assert redact_value({"content": deep}) == {"content": deep}
    out = redact_json_preview({"content": deep}, 500, 2560)
    assert out.startswith('{"content":"[[[') and out.endswith("…")


def test_json_preview_does_not_flag_a_value_redacted_whole() -> None:
    """A short prefix plus one long JWT is redacted whole: nothing was cut."""
    from neura.telemetry.payload_redaction import redact_json_preview

    jwt = "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxMjM0In0" * 200 + ".c2lnbmF0dXJl"
    out = redact_json_preview({"text": "see this token " + jwt}, 500, 2560)
    assert json.loads(out) == {"text": "see this token [REDACTED:jwt]"}


def test_a_structured_authorization_value_loses_a_short_credential() -> None:
    """The text rule wants 16+ characters (it has to tell a header from prose);
    under a structured ``Authorization`` key the value is a credential by
    where it sits."""
    redacted = redact_value({"headers": {"Authorization": "Token abcdef123456"}})
    assert redacted == {"headers": {"Authorization": "Token [REDACTED:auth_header]"}}
    # No digit: the same prose guard as the text rule.
    assert redact_value({"headers": {"Authorization": "Negotiate"}}) == {
        "headers": {"Authorization": "Negotiate"}
    }
