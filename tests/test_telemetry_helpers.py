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
