"""Pure-Python unit tests for ``neura.db.repositories.telemetry_repo`` helpers.

These run without a Postgres DSN — the integration tests in
``test_telemetry_repo.py`` are skipped when
``TELEMETRY_TEST_DATABASE_URL`` is unset, so any helper that does NOT
need a DB belongs here.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from neura.db.repositories.telemetry_repo import (
    _TOOL_CLASS_NAMES,
    _TOOL_NAME_SQL,
    MESSAGE_SEARCH_BODY_TIMEOUT_MS,
    TelemetryEventRepository,
    TelemetrySessionRepository,
    _ilike_contains_pattern,
    _is_query_canceled,
    _is_undefined_table,
    _payload_for_jsonb,
    _sanitize_for_jsonb,
    _tool_class_clause,
    message_snippet,
    unpack_message_search,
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


class _MissingRelationError(Exception):
    sqlstate = "42P01"


class _StubPool:
    dialect = "postgresql"

    def __init__(
        self,
        *,
        rows: list[dict] | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.rows = rows or []
        self.error = error
        self.queries: list[tuple[str, tuple]] = []

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.queries.append((query, args))
        if self.error is not None:
            raise self.error
        return self.rows


class TestListFileHotspots:
    def test_undefined_table_sqlstate(self) -> None:
        class UndefinedTableError(Exception):
            pass

        assert _is_undefined_table(_MissingRelationError()) is True
        assert _is_undefined_table(UndefinedTableError()) is True
        assert _is_undefined_table(RuntimeError("timescale timeout")) is False

    async def test_empty_when_migration_009_missing(self) -> None:
        pool = _StubPool(error=_MissingRelationError())
        repo = TelemetrySessionRepository(pool)  # type: ignore[arg-type]

        rows = await repo.list_file_hotspots(session_id="s1", user_id="user-1", limit=12)

        assert rows == []
        assert pool.queries[0][1] == ("s1", "user-1", 12)
        assert "user_id = %s" in pool.queries[0][0]

    async def test_reraises_non_missing_table_failure(self) -> None:
        pool = _StubPool(error=RuntimeError("timescale timeout"))
        repo = TelemetrySessionRepository(pool)  # type: ignore[arg-type]

        with pytest.raises(RuntimeError, match="timescale timeout"):
            await repo.list_file_hotspots(session_id="s1", user_id="user-1")

    async def test_filters_by_session_and_user(self) -> None:
        pool = _StubPool(
            rows=[
                {
                    "path_rel": "src/neura/main.py",
                    "access": "edit",
                    "n": 2,
                    "last_at": None,
                    "lines_added": 1,
                    "lines_removed": 0,
                }
            ]
        )
        repo = TelemetrySessionRepository(pool)  # type: ignore[arg-type]

        rows = await repo.list_file_hotspots(session_id="s1", user_id="user-1", limit=8)

        assert len(rows) == 1
        assert rows[0]["path_rel"] == "src/neura/main.py"
        query, args = pool.queries[0]
        assert "WHERE session_id = %s AND user_id = %s" in query
        assert args == ("s1", "user-1", 8)


class TestToolClassSql:
    def test_reads_grok_tool_calls_and_ui_file_names(self) -> None:
        assert "payload#>>'{tool_calls,0,name}'" in _TOOL_NAME_SQL
        assert "read_file" in _TOOL_CLASS_NAMES["file_read"]
        assert "str_replace" in _TOOL_CLASS_NAMES["file_edit"]

        read_sql, read_args = _tool_class_clause("file_read")
        assert "payload#>>'{tool_calls,0,name}'" in read_sql
        assert "read_file" in read_args

        edit_sql, edit_args = _tool_class_clause("file_edit")
        assert "payload#>>'{tool_calls,0,name}'" in edit_sql
        assert "str_replace" in edit_args


class TestMessageSearchHelpers:
    def test_ilike_pattern_escapes_wildcards(self) -> None:
        assert _ilike_contains_pattern("a%b_c") == r"%a\%b\_c%"
        assert _ilike_contains_pattern(r"path\file") == r"%path\\file%"

    def test_snippet_windows_around_the_first_hit(self) -> None:
        text = "please inspect this payload and then inspect again"
        snippet = message_snippet(text, "INSPECT", radius=8)
        assert "inspect" in snippet.lower()
        assert snippet.startswith("please") or snippet.startswith("…")

    def test_snippet_collapses_whitespace(self) -> None:
        snippet = message_snippet("hello\n\n  world", "world")
        assert "hello world" in snippet or snippet.endswith("world")

    def test_query_canceled_detects_timeout_errors(self) -> None:
        class QueryCanceledError(Exception):
            pass

        assert _is_query_canceled(QueryCanceledError("x"))
        assert _is_query_canceled(RuntimeError("canceling statement due to statement timeout"))
        assert not _is_query_canceled(RuntimeError("connection reset"))
        try:
            raise QueryCanceledError("timeout")
        except QueryCanceledError as inner:
            try:
                raise RuntimeError("wrap") from inner
            except RuntimeError as wrapped:
                assert _is_query_canceled(wrapped)

    def test_unpack_accepts_list_or_dataclass(self) -> None:
        rows = [{"id": "s1"}]
        assert unpack_message_search(rows).body_scan == "complete"
        packed = unpack_message_search(rows)
        assert unpack_message_search(packed) is packed


class TestSearchMessagesForUser:
    def _repo(self) -> TelemetryEventRepository:
        return TelemetryEventRepository.__new__(TelemetryEventRepository)

    async def test_skips_body_scan_without_since(self) -> None:
        repo = self._repo()
        executed: list[str] = []

        async def _execute(query: str, args: tuple = ()) -> list[dict]:
            executed.append(query)
            return [
                {
                    "id": "s1",
                    "seq": 0,
                    "message_text": "hello drogo",
                    "event_id": None,
                    "last_event_at": None,
                    "match_count": 1,
                }
            ]

        async def _timed(*_a: object, **_k: object) -> list[dict]:
            raise AssertionError("body scan must not run without since")

        repo._execute = _execute  # type: ignore[method-assign]
        repo._execute_timed = _timed  # type: ignore[method-assign]
        out = await repo.search_messages_for_user(user_id="u", query="drogo", limit=10)
        assert out.body_scan == "skipped"
        assert out.rows[0]["snippet"].lower().find("drogo") >= 0
        assert all("JOIN telemetry_events" not in q for q in executed)

    async def test_body_scan_starts_from_sessions(self) -> None:
        repo = self._repo()
        timed: list[str] = []

        async def _execute(query: str, args: tuple = ()) -> list[dict]:
            return []

        async def _timed(query: str, args: tuple = (), *, timeout_ms: int) -> list[dict]:
            timed.append(query)
            assert timeout_ms == MESSAGE_SEARCH_BODY_TIMEOUT_MS
            return [
                {
                    "id": "s2",
                    "seq": 4,
                    "message_text": "the drogo clone",
                    "event_id": "e2",
                    "last_event_at": datetime.now(UTC),
                    "match_count": 1,
                }
            ]

        repo._execute = _execute  # type: ignore[method-assign]
        repo._execute_timed = _timed  # type: ignore[method-assign]
        since = datetime.now(UTC) - timedelta(days=90)
        out = await repo.search_messages_for_user(user_id="u", query="drogo", since=since, limit=10)
        assert out.body_scan == "complete"
        assert out.rows[0]["id"] == "s2"
        sql = timed[0]
        sessions_at = sql.index("FROM telemetry_sessions s")
        events_at = sql.index("JOIN telemetry_events e ON e.session_id = s.id")
        assert sessions_at < events_at

    async def test_timeout_keeps_preview_hits(self) -> None:
        repo = self._repo()

        class QueryCanceledError(Exception):
            pass

        async def _execute(query: str, args: tuple = ()) -> list[dict]:
            return [
                {
                    "id": "s-preview",
                    "seq": 0,
                    "message_text": "first drogo",
                    "event_id": None,
                    "last_event_at": datetime.now(UTC),
                    "match_count": 1,
                }
            ]

        async def _timed(*_a: object, **_k: object) -> list[dict]:
            raise QueryCanceledError("canceling statement due to statement timeout")

        repo._execute = _execute  # type: ignore[method-assign]
        repo._execute_timed = _timed  # type: ignore[method-assign]
        out = await repo.search_messages_for_user(
            user_id="u",
            query="drogo",
            since=datetime.now(UTC) - timedelta(days=90),
            limit=10,
        )
        assert out.body_scan == "timed_out"
        assert [r["id"] for r in out.rows] == ["s-preview"]
