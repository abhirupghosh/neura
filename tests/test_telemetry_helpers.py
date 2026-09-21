"""Pure-Python unit tests for ``neura.db.repositories.telemetry_repo`` helpers.

These run without a Postgres DSN — the integration tests in
``test_telemetry_repo.py`` are skipped when
``TELEMETRY_TEST_DATABASE_URL`` is unset, so any helper that does NOT
need a DB belongs here.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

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


# ---------------------------------------------------------------------------
# Tool-class taxonomy parity
# ---------------------------------------------------------------------------
#
# ``tests/fixtures/tool_class_taxonomy.json`` is the single source of truth
# for the tool-name -> tool_class mapping. The frontend classifier
# (``frontend/src/app/(dashboard)/transcripts/[id]/tool-class.ts``) asserts
# against the same file, so editing it without updating a classifier turns
# one of the two suites red.

TAXONOMY_PATH = Path(__file__).parent / "fixtures" / "tool_class_taxonomy.json"


def _load_taxonomy() -> dict:
    return json.loads(TAXONOMY_PATH.read_text(encoding="utf-8"))


def _like_matches(value: str, pattern: str) -> bool:
    r"""Evaluate a SQL ``LIKE`` pattern in Python.

    Models all three of LIKE's constructs: ``%`` (any run), ``_`` (any one
    character) and the default backslash escape, which makes the next
    character literal. The escape is what stops ``'%mcp\_%'`` from
    matching ``neura-mcp-ping`` — the divergence from the frontend's
    literal ``includes("mcp_")`` that this helper exists to catch.
    """
    parts: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "\\" and index + 1 < len(pattern):
            parts.append(re.escape(pattern[index + 1]))
            index += 2
            continue
        parts.append(".*" if char == "%" else "." if char == "_" else re.escape(char))
        index += 1
    return re.fullmatch("".join(parts), value) is not None


class _ClausePredicate:
    """A tiny recursive-descent evaluator for ``_tool_class_clause`` output.

    The point of the test is to prove the *partition* property, which means
    actually running the SQL predicate against a tool name rather than
    grepping the generated string. The grammar produced by
    ``_tool_class_clause`` is small: ``NAME IN (...)``, ``NAME [NOT] LIKE
    <pattern>``, ``NAME = <name>``, ``type = '<literal>'``, combined with
    ``AND`` / ``OR`` / ``NOT`` and parentheses.
    """

    _TOKEN_RE = re.compile(r"%s|'[^']*'|[A-Za-z_][A-Za-z0-9_]*|[(),=]")

    def __init__(self, sql: str, args: list) -> None:
        # ``_TOOL_NAME_SQL`` is itself a parenthesised expression; collapse it
        # to a single token before tokenising so the parens match up.
        self._tokens = self._TOKEN_RE.findall(sql.replace(_TOOL_NAME_SQL, " NAME "))
        self._args = list(args)
        self._pos = 0
        self._arg_pos = 0

    def matches(self, *, name: str | None, event_type: str) -> bool:
        self._pos = 0
        self._arg_pos = 0
        result = self._expr(name=name, event_type=event_type)
        assert self._pos == len(self._tokens), f"unparsed tokens: {self._tokens[self._pos :]}"
        assert self._arg_pos == len(self._args), "unconsumed placeholder args"
        return result

    # -- parsing helpers ---------------------------------------------------

    def _peek(self) -> str | None:
        return self._tokens[self._pos] if self._pos < len(self._tokens) else None

    def _next(self) -> str:
        token = self._tokens[self._pos]
        self._pos += 1
        return token

    def _expect(self, token: str) -> None:
        got = self._next()
        assert got == token, f"expected {token!r}, got {got!r}"

    def _literal(self) -> str:
        """Consume either a ``%s`` placeholder or an inline ``'quoted'`` value."""
        token = self._next()
        if token == "%s":
            value = self._args[self._arg_pos]
            self._arg_pos += 1
            return value
        assert token.startswith("'"), f"expected a literal, got {token!r}"
        return token[1:-1]

    # -- grammar -----------------------------------------------------------

    def _expr(self, *, name: str | None, event_type: str) -> bool:
        value = self._term(name=name, event_type=event_type)
        while self._peek() == "OR":
            self._next()
            # No short-circuit: every branch must consume its args.
            value = self._term(name=name, event_type=event_type) or value
        return value

    def _term(self, *, name: str | None, event_type: str) -> bool:
        value = self._factor(name=name, event_type=event_type)
        while self._peek() == "AND":
            self._next()
            value = self._factor(name=name, event_type=event_type) and value
        return value

    def _factor(self, *, name: str | None, event_type: str) -> bool:
        token = self._peek()
        if token == "NOT":
            self._next()
            return not self._factor(name=name, event_type=event_type)
        if token == "(":
            self._next()
            value = self._expr(name=name, event_type=event_type)
            self._expect(")")
            return value
        return self._predicate(name=name, event_type=event_type)

    def _predicate(self, *, name: str | None, event_type: str) -> bool:
        subject = self._next()
        if subject == "type":
            self._expect("=")
            return event_type == self._literal()
        assert subject == "NAME", f"unexpected subject {subject!r}"
        operator = self._next()
        if operator == "IN":
            self._expect("(")
            values = [self._literal()]
            while self._peek() == ",":
                self._next()
                values.append(self._literal())
            self._expect(")")
            return name in values
        negate = False
        if operator == "NOT":
            negate = True
            operator = self._next()
        if operator == "LIKE":
            # Consume the placeholder *before* testing ``name``: the
            # evaluator has to keep its arg cursor in step even on a
            # branch whose answer is already known, or a later predicate
            # reads the wrong argument. (A NULL name is how a
            # ``subagent_spawn`` event looks — its payload has no tool
            # name at all.)
            pattern = self._literal()
            if name is None:
                # SQL three-valued logic: ``NULL LIKE x`` and
                # ``NULL NOT LIKE x`` are both NULL, i.e. not true.
                return False
            hit = _like_matches(name, pattern)
            return not hit if negate else hit
        assert operator == "=", f"unexpected operator {operator!r}"
        return name == self._literal()


def _class_of(tool_class: str, name: str | None, event_type: str = "tool_call") -> bool:
    """Does the server-side filter for ``tool_class`` return this event?

    ``_TOOL_NAME_SQL`` ``LOWER()``s the name, so the caller's casing is
    normalised here. ``name=None`` models an event whose payload carries
    no tool name at all — the shape of ``subagent_spawn`` / ``plan_update``
    / ``mcp_call``, which the filter classifies on ``type`` instead.
    """
    sql, args = _tool_class_clause(tool_class)
    lowered = name.lower() if name is not None else None
    return _ClausePredicate(sql, args).matches(name=lowered, event_type=event_type)


class TestToolClassTaxonomyParity:
    def test_every_fixture_class_is_supported(self) -> None:
        taxonomy = _load_taxonomy()
        for tool_class in taxonomy["classes"]:
            sql, args = _tool_class_clause(tool_class)
            assert sql, f"{tool_class} produced an empty clause"
            assert sql.count("%s") == len(args), f"{tool_class} arg/placeholder mismatch"

    def test_exact_names_match_the_runtime_constant(self) -> None:
        taxonomy = _load_taxonomy()
        assert {key: sorted(values) for key, values in taxonomy["exact"].items()} == {
            key: sorted(values) for key, values in _TOOL_CLASS_NAMES.items()
        }

    def test_event_type_rules_match_the_runtime_clause(self) -> None:
        """Every ``type``-classified event in the fixture is one the SQL knows."""
        taxonomy = _load_taxonomy()
        for event_type, expected in taxonomy["event_types"].items():
            assert _class_of(expected, None, event_type), (
                f"type={event_type!r} should match tool_class={expected!r}"
            )

    def test_fixture_cases_partition_the_classes(self) -> None:
        taxonomy = _load_taxonomy()
        classes = taxonomy["classes"]
        for case in taxonomy["cases"]:
            name, expected = case["name"], case["class"]
            event_type = case.get("type", "tool_call")
            label = f"{name!r}/type={event_type!r}"
            assert _class_of(expected, name, event_type), (
                f"{label} should match tool_class={expected!r}"
            )
            for other in classes:
                if other == expected:
                    continue
                assert not _class_of(other, name, event_type), (
                    f"{label} is {expected!r} but also matched tool_class={other!r}"
                )

    def test_mcp_outranks_browser_and_the_agent_substring(self) -> None:
        # The divergences this fixture exists to pin down.
        assert _class_of("mcp", "mcp__exa__agent_run")
        assert not _class_of("subagent", "mcp__exa__agent_run")
        assert _class_of("subagent", "agent_run")
        assert not _class_of("other", "agent_run")
        # A Playwright tool exposed over MCP is an MCP call on both sides.
        # The browser filter used to return it as well, so the "browser 0"
        # chip count and the filtered list could not reconcile.
        assert _class_of("mcp", "mcp__playwright__browser_click")
        assert not _class_of("browser", "mcp__playwright__browser_click")
        assert _class_of("browser", "playwright_navigate")

    def test_subagent_spawn_is_not_other(self) -> None:
        """The chip-count divergence the ``type`` dimension pins down."""
        assert _class_of("subagent", None, "subagent_spawn")
        assert not _class_of("other", None, "subagent_spawn")
        assert _class_of("plan", None, "plan_update")
        assert not _class_of("other", None, "plan_update")

    def test_underscore_in_a_pattern_is_literal_not_a_wildcard(self) -> None:
        r"""``LIKE '%mcp_%'`` matched hyphenated MCP server names.

        A bare ``_`` is LIKE's single-character wildcard, so the
        unescaped pattern claimed ``neura-mcp-ping`` for ``mcp``
        server-side while the frontend's literal ``includes("mcp_")``
        called it ``other`` — the "Other" chip counted a row the
        ``other`` filter then refused to return, and vice versa.
        Hyphenated names are the norm here (``mcp-registry``,
        ``claude-in-chrome``, ``neura-agent-memory``).
        """
        for name in ("neura-mcp-ping", "mcp-registry", "mcpx_tool"):
            assert not _class_of("mcp", name), f"{name!r} must not be mcp"
            assert _class_of("other", name), f"{name!r} must be other"
        # Literal underscores still match — the escape must not over-fire.
        assert _class_of("mcp", "neura_mcp_ping")
        assert _class_of("mcp", "mcp__linear__list_issues")

        # Same wildcard bug on the browser prefix: ``browser_%`` matched
        # ``browserXagent_step``, which the frontend calls ``subagent``.
        assert not _class_of("browser", "browserXagent_step")
        assert _class_of("subagent", "browserXagent_step")
        assert _class_of("browser", "browser_click")

    def test_event_type_outranks_a_conflicting_tool_name(self) -> None:
        """A type-classified event must not also match a name predicate.

        The frontend resolves ``type`` first and stops, so an
        ``mcp_call`` carrying the tool name ``read`` counts under "MCP".
        Before the ``_NOT_TYPE_CLASSIFIED`` guard the SQL matched it for
        ``mcp`` *and* ``file_read``: one event, two chips, and the class
        counts no longer summed to the total.
        """
        assert _class_of("mcp", "read", "mcp_call")
        assert not _class_of("file_read", "read", "mcp_call")
        assert not _class_of("browser", "browser_click", "mcp_call")
        assert _class_of("subagent", "bash", "subagent_spawn")
        assert not _class_of("shell", "bash", "subagent_spawn")
        assert _class_of("plan", "mcp__linear__list_issues", "plan_update")
        assert not _class_of("mcp", "mcp__linear__list_issues", "plan_update")
        # An ordinary event type still classifies on its name.
        assert _class_of("shell", "bash", "tool_call")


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
