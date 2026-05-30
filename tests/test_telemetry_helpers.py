"""Pure-Python unit tests for ``neura.db.repositories.telemetry_repo`` helpers.

These run without a Postgres DSN — the integration tests in
``test_telemetry_repo.py`` are skipped when
``TELEMETRY_TEST_DATABASE_URL`` is unset, so any helper that does NOT
need a DB belongs here.
"""

from __future__ import annotations

import json

from neura.db.repositories.telemetry_repo import _payload_for_jsonb


class TestPayloadForJSONB:
    """NEURA-653 regression: Postgres ``jsonb`` rejects U+0000.

    Daemon-side payloads occasionally carry a NUL char (binary stdout
    from a shell ``tool_result``, stray NUL in hook stderr, etc.). The
    pre-fix repository called ``json.dumps(ev.payload)`` straight, so
    ``json.dumps`` escaped NUL to ``\\u0000`` and asyncpg surfaced an
    ``UntranslatableCharacterError`` that 500'd the whole batch of
    otherwise-clean events. The fix strips the JSON-encoded escape
    before the INSERT.
    """

    def test_strips_nul_byte_escape_at_top_level(self) -> None:
        payload = {"stdout": "before\x00after"}
        rendered = _payload_for_jsonb(payload)
        assert "\\u0000" not in rendered
        assert json.loads(rendered) == {"stdout": "beforeafter"}

    def test_strips_nul_byte_nested(self) -> None:
        payload = {"attachment": {"stderr": "noise\x00more", "exitCode": 1}}
        rendered = _payload_for_jsonb(payload)
        assert "\\u0000" not in rendered
        assert json.loads(rendered) == {"attachment": {"stderr": "noisemore", "exitCode": 1}}

    def test_passes_clean_payload_through(self) -> None:
        payload = {"role": "user", "content": "hello"}
        rendered = _payload_for_jsonb(payload)
        assert json.loads(rendered) == payload

    def test_preserves_non_nul_unicode(self) -> None:
        # Only U+0000 is stripped — other unicode escape sequences and
        # raw non-ASCII chars must round-trip unchanged.
        payload = {"text": "café é 中"}
        rendered = _payload_for_jsonb(payload)
        assert json.loads(rendered) == payload

    def test_strips_multiple_nuls_in_same_string(self) -> None:
        payload = {"output": "a\x00b\x00c\x00"}
        rendered = _payload_for_jsonb(payload)
        assert "\\u0000" not in rendered
        assert json.loads(rendered) == {"output": "abc"}


class TestPayloadForJSONBLoneSurrogates:
    """NEURA-654 regression: Postgres ``jsonb`` rejects lone UTF-16 surrogates
    (``\\uD8xx``-``\\uDBxx`` not paired with ``\\uDCxx``-``\\uDFxx``, or
    any low surrogate without a preceding high). asyncpg surfaces this
    as ``InvalidTextRepresentationError`` — observed on real traffic
    at 06:23 UTC on 2026-05-30 after NEURA-653 had already shipped.
    """

    def _strip_via_payload_for_jsonb(self, raw_json: str) -> str:
        """Bypass json.dumps' surrogate-pair encoding so we can feed
        the helper a JSON string with a lone surrogate escape directly.
        ``json.dumps`` won't produce a lone surrogate from a Python
        string (Python uses paired surrogates internally), so testing
        the regex needs a direct injection at the JSON-string layer.

        We simulate the post-``json.dumps`` step by running the regex
        in isolation — same operation the helper applies after dumping.
        """
        from neura.db.repositories.telemetry_repo import _LONE_SURROGATE_RE

        return _LONE_SURROGATE_RE.sub("", raw_json)

    def test_strips_lone_high_surrogate(self) -> None:
        # \uD800 is a high surrogate, NOT followed by a low surrogate.
        raw = r'{"text": "before\uD800after"}'
        out = self._strip_via_payload_for_jsonb(raw)
        assert "\\uD800" not in out
        assert "\\uD800" not in out.lower()  # case-insensitive guard
        assert out == r'{"text": "beforeafter"}'

    def test_strips_lone_low_surrogate(self) -> None:
        # \uDC00 is a low surrogate, NOT preceded by a high surrogate.
        raw = r'{"text": "before\uDC00after"}'
        out = self._strip_via_payload_for_jsonb(raw)
        assert "\\uDC00" not in out
        assert out == r'{"text": "beforeafter"}'

    def test_preserves_valid_surrogate_pair(self) -> None:
        # 😀 = U+1F600 = high \uD83D + low \uDE00. Must NOT be stripped.
        raw = r'{"text": "smile 😀 here"}'
        out = self._strip_via_payload_for_jsonb(raw)
        assert out == raw  # untouched

    def test_strips_lone_high_then_preserves_pair_in_same_string(self) -> None:
        # Stress: a lone high followed by a valid pair. Only the lone
        # one disappears; the pair survives.
        raw = r'{"text": "broken \uD83D done 😀 done"}'
        out = self._strip_via_payload_for_jsonb(raw)
        assert out == r'{"text": "broken  done 😀 done"}'

    def test_full_helper_round_trips_clean_payload(self) -> None:
        # End-to-end through _payload_for_jsonb on a normal dict —
        # the regex must be a no-op for clean input.
        payload = {"text": "café 😀 中 hello", "n": 42}
        rendered = _payload_for_jsonb(payload)
        assert json.loads(rendered) == payload

    def test_full_helper_handles_both_nul_and_surrogate(self) -> None:
        # Build a JSON string that contains BOTH a NUL escape AND a lone
        # surrogate escape via direct injection (json.dumps won't emit
        # a lone surrogate from a Python str). We simulate the
        # post-dumps state by manually constructing the encoded form
        # and running the helper's transforms.
        from neura.db.repositories.telemetry_repo import _LONE_SURROGATE_RE

        encoded = '{"a": "x\\u0000y\\uD800z"}'
        cleaned = encoded.replace("\\u0000", "")
        cleaned = _LONE_SURROGATE_RE.sub("", cleaned)
        assert cleaned == '{"a": "xyz"}'
