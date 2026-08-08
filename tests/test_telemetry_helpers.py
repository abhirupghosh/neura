"""Pure-Python unit tests for ``neura.db.repositories.telemetry_repo`` helpers.

These run without a Postgres DSN — the integration tests in
``test_telemetry_repo.py`` are skipped when
``TELEMETRY_TEST_DATABASE_URL`` is unset, so any helper that does NOT
need a DB belongs here.
"""

from __future__ import annotations

import json

from neura.db.repositories.telemetry_repo import (
    _payload_for_jsonb,
    _sanitize_for_jsonb,
)


def _decoded(rendered: str) -> dict:
    """Assert asyncpg-ready JSON string and return the decoded dict."""
    assert isinstance(rendered, str), f"expected str for jsonb bind, got {type(rendered)}"
    out = json.loads(rendered)
    assert isinstance(out, dict)
    return out


class TestPayloadForJSONBNULBytes:
    """NEURA-653: Postgres ``jsonb`` rejects U+0000."""

    def test_strips_nul_byte_at_top_level(self) -> None:
        payload = {"stdout": "before\x00after"}
        rendered = _payload_for_jsonb(payload)
        assert "\\u0000" not in rendered
        assert _decoded(rendered) == {"stdout": "beforeafter"}

    def test_strips_nul_byte_nested(self) -> None:
        payload = {"attachment": {"stderr": "noise\x00more", "exitCode": 1}}
        rendered = _payload_for_jsonb(payload)
        assert "\\u0000" not in rendered
        assert _decoded(rendered) == {"attachment": {"stderr": "noisemore", "exitCode": 1}}

    def test_passes_clean_payload_through(self) -> None:
        payload = {"role": "user", "content": "hello"}
        rendered = _payload_for_jsonb(payload)
        assert _decoded(rendered) == payload

    def test_preserves_non_nul_unicode(self) -> None:
        payload = {"text": "café é 中"}
        rendered = _payload_for_jsonb(payload)
        assert _decoded(rendered) == payload

    def test_strips_multiple_nuls_in_same_string(self) -> None:
        payload = {"output": "a\x00b\x00c\x00"}
        rendered = _payload_for_jsonb(payload)
        assert "\\u0000" not in rendered
        assert _decoded(rendered) == {"output": "abc"}

    def test_returns_json_string_not_dict(self) -> None:
        """Regression lock: bare dict breaks asyncpg jsonb_encode on the
        telemetry pool (no set_type_codec), 500ing every events batch."""
        rendered = _payload_for_jsonb({"k": "v"})
        assert isinstance(rendered, str)
        assert rendered == '{"k": "v"}'


class TestPayloadForJSONBLoneSurrogates:
    """NEURA-654: Postgres ``jsonb`` rejects lone UTF-16 surrogates.

    The sanitizer walks the dict at the Unicode code-point level, so we
    feed real Python ``str`` objects containing lone surrogate code
    points. ``chr(0xD800)`` is legal in Python ``str`` even though it
    isn't valid UTF-16 on its own.
    """

    def test_strips_lone_high_surrogate(self) -> None:
        payload = {"text": "before" + chr(0xD800) + "after"}
        rendered = _payload_for_jsonb(payload)
        assert _decoded(rendered) == {"text": "beforeafter"}

    def test_strips_lone_low_surrogate(self) -> None:
        payload = {"text": "before" + chr(0xDC00) + "after"}
        rendered = _payload_for_jsonb(payload)
        assert _decoded(rendered) == {"text": "beforeafter"}

    def test_preserves_valid_surrogate_pair(self) -> None:
        # 😀 = U+1F600 = paired (\uD83D, \uDE00) when round-tripped
        # through UTF-16. As a Python char it's a single code point,
        # which is the format the sanitizer receives.
        payload = {"text": "smile 😀 here"}
        rendered = _payload_for_jsonb(payload)
        assert _decoded(rendered) == payload

    def test_strips_lone_high_then_preserves_pair_in_same_string(self) -> None:
        payload = {"text": "broken " + chr(0xD83D) + " done 😀 done"}
        rendered = _payload_for_jsonb(payload)
        assert _decoded(rendered) == {"text": "broken  done 😀 done"}

    def test_combined_nul_and_lone_surrogate(self) -> None:
        payload = {"a": "x\x00y" + chr(0xD800) + "z"}
        rendered = _payload_for_jsonb(payload)
        assert _decoded(rendered) == {"a": "xyz"}


class TestPayloadForJSONBLiteralEscapeSurvives:
    """NEURA-658 regression — the bug that took us this long to find.

    The pre-fix sanitizer ran AFTER ``json.dumps`` and did a literal
    ``replace("\\u0000", "")`` on the encoded string. That destroyed any
    assistant message whose ACTUAL TEXT (not its Unicode value) contained
    the 6-char sequence ``\\u0000`` — exactly what happens when we
    discuss this bug in chat. The encoded JSON became ``"\\\\"`` (a
    string with a bare backslash), which is an invalid JSON escape, and
    the whole batch 500'd.

    The pre-encode walk doesn't have this problem because it only sees
    real Unicode code points, never their JSON-encoded literal
    representation. Lock the property down.
    """

    def test_assistant_text_containing_nul_escape_literal_survives(self) -> None:
        # 6 chars: backslash, u, 0, 0, 0, 0 — what someone TYPES when
        # they mean the literal escape sequence.
        payload = {"role": "assistant", "text": r"the literal \u0000 escape"}
        rendered = _payload_for_jsonb(payload)
        decoded = _decoded(rendered)
        assert decoded == payload
        # No NUL char snuck in either.
        assert "\x00" not in decoded["text"]

    def test_assistant_text_containing_surrogate_escape_literal_survives(self) -> None:
        payload = {"role": "assistant", "text": r"the literal \uD800 escape"}
        rendered = _payload_for_jsonb(payload)
        assert _decoded(rendered) == payload

    def test_mixed_real_and_literal_nul(self) -> None:
        # One field has a REAL NUL char (must be stripped); another has
        # the 6-char text ``\u0000`` (must survive).
        payload = {
            "stdout": "before\x00after",
            "doc": r"the literal escape \u0000 is six chars",
        }
        rendered = _payload_for_jsonb(payload)
        decoded = _decoded(rendered)
        assert decoded == {
            "stdout": "beforeafter",
            "doc": r"the literal escape \u0000 is six chars",
        }


class TestSanitizeForJSONBDataShape:
    """Cover the recursion + non-string passthrough paths directly."""

    def test_passes_int_float_bool_none_through(self) -> None:
        for value in [42, 3.14, True, False, None]:
            assert _sanitize_for_jsonb(value) == value

    def test_recurses_into_nested_lists(self) -> None:
        payload = ["clean", "dirty\x00here", ["nested\x00", 1]]
        assert _sanitize_for_jsonb(payload) == ["clean", "dirtyhere", ["nested", 1]]

    def test_recurses_into_nested_dicts(self) -> None:
        payload = {"a": {"b": {"c": "x\x00y"}}}
        assert _sanitize_for_jsonb(payload) == {"a": {"b": {"c": "xy"}}}

    def test_idempotent_on_clean_dict(self) -> None:
        payload = {"a": [1, "x", {"b": "y"}]}
        once = _sanitize_for_jsonb(payload)
        twice = _sanitize_for_jsonb(once)
        assert once == payload
        assert twice == payload
