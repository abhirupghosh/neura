"""Search over the L1 session text (``telemetry_session_text_repo``).

Unit tests (no database) pin the snippet helpers — highlight spans and
literal windows in UTF-16 code units, the unit JavaScript slices by — and the
in-session search's split between projected L1 rows and the unprojected raw
tail. The integration tests need ``TELEMETRY_TEST_DATABASE_URL`` pointing at a
TimescaleDB with the telemetry Alembic tree at head; they seed sessions, raw
events and L1 rows directly and run the real SQL.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
import weakref
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio

from neura.db.repositories import telemetry_session_text_repo as text_repo_module
from neura.db.repositories.telemetry_session_text_repo import (
    HL_START,
    HL_STOP,
    MAX_TAIL_BATCHES,
    TAIL_BATCH_SIZE,
    FamilySearchFilters,
    TelemetrySessionTextRepository,
    link_query,
    parse_headline,
    window_snippet,
)
from neura.telemetry.payload_redaction import redact_payload
from neura.telemetry.redaction import REDACTION_VERSION, redact_text
from neura.telemetry.session_text import RULE_VERSION

GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
#: Long prose with no credential or hash word: a 64-hex token glued onto its
#: last line survives the context-dependent hex rule; alone on its own line
#: (as L1 and the reader see it) it is redacted.
PROSE = (
    "We walked through the deploy plan in detail and agreed on the order of the "
    "steps for the rollout tomorrow morning with the whole team present, so read "
    "this before you start"
)


@pytest.fixture(autouse=True)
def _fresh_coverage(monkeypatch: pytest.MonkeyPatch) -> None:
    """Coverage counts are cached process-wide; every test starts cold."""
    monkeypatch.setattr(text_repo_module, "_coverage_cache", {})


def _js_slice(text: str, offset: int, length: int) -> str:
    """What ``text.slice(offset, offset + length)`` returns in JavaScript."""
    units = text.encode("utf-16-le")
    return units[offset * 2 : (offset + length) * 2].decode("utf-16-le")


# ---------------------------------------------------------------- helpers


class TestParseHeadline:
    def test_strips_markers_and_reports_spans(self) -> None:
        raw = f"we hit the {HL_START}alembic{HL_STOP} {HL_START}lock{HL_STOP} again"
        snippet, spans = parse_headline(raw)
        assert snippet == "we hit the alembic lock again"
        assert [_js_slice(snippet, o, n) for o, n in spans] == ["alembic", "lock"]

    def test_collapses_whitespace_without_shifting_spans(self) -> None:
        raw = f"line one\n\n   then {HL_START}deploy{HL_STOP}\tfailed"
        snippet, spans = parse_headline(raw)
        assert snippet == "line one then deploy failed"
        assert _js_slice(snippet, *spans[0]) == "deploy"

    def test_offsets_are_utf16_code_units(self) -> None:
        raw = f"🎉🎉🎉 shipped the {HL_START}migration{HL_STOP}"
        snippet, spans = parse_headline(raw)
        assert _js_slice(snippet, *spans[0]) == "migration"
        # A code-point offset would land three units short.
        assert spans[0][0] != snippet.index("migration")

    def test_unclosed_marker_is_dropped(self) -> None:
        snippet, spans = parse_headline(f"a {HL_START}dangling")
        assert snippet == "a dangling"
        assert spans == []


class TestWindowSnippet:
    def test_none_when_absent(self) -> None:
        assert window_snippet("nothing here", "bash") is None

    def test_case_insensitive_and_collapsed(self) -> None:
        snippet, offset, length = window_snippet("run\n\n  BASH -lc ls", "bash") or ("", 0, 0)
        assert snippet == "run BASH -lc ls"
        assert _js_slice(snippet, offset, length) == "BASH"

    def test_clipped_window_carries_ellipses(self) -> None:
        text = "x" * 400 + " ECONNRESET " + "y" * 400
        snippet, offset, length = window_snippet(text, "econnreset") or ("", 0, 0)
        assert snippet.startswith("…") and snippet.endswith("…")
        assert _js_slice(snippet, offset, length) == "ECONNRESET"

    def test_multi_space_needle_matches_collapsed_text(self) -> None:
        snippet, offset, length = window_snippet("foo bar baz", "foo   bar") or ("", 0, 0)
        assert _js_slice(snippet, offset, length) == "foo bar"

    def test_astral_prefix(self) -> None:
        snippet, offset, length = window_snippet("🎉🎉 result: foobar", "foobar") or ("", 0, 0)
        assert _js_slice(snippet, offset, length) == "foobar"


class TestLinkQuery:
    def test_carries_the_highlighted_words_once(self) -> None:
        snippet = "🎉 Redis then redis and valkey"
        spans = [(3, 5), (14, 5), (24, 6)]
        assert link_query(snippet, spans, "redis or valkey -wip") == "Redis valkey"

    def test_falls_back_to_the_query_without_usable_spans(self) -> None:
        assert link_query("short", [], "redis -wip") == "redis -wip"
        assert link_query("short", [(3, 9), (-1, 2), (0, 0)], "redis") == "redis"


# ------------------------------------------------- in-session split (no DB)


class _StubRepo(TelemetrySessionTextRepository):
    """Stubs the two DB seams: the watermark read and timed SELECTs."""

    def __init__(
        self,
        *,
        watermark: int,
        l1: list[dict] | None = None,
        tail: list[dict] | None = None,
        raises: BaseException | None = None,
        raise_after: int = 0,
        on_call: Any = None,
    ) -> None:
        self.watermark = watermark
        self.l1 = l1 or []
        self.tail = tail or []
        self.raises = raises
        #: Calls that succeed before ``raises`` is raised.
        self.raise_after = raise_after
        self.on_call = on_call
        self.calls: list[tuple[str, tuple]] = []
        self.timeouts: list[int] = []
        self.session_row = {
            "tool": "claude",
            "kind": "human_root",
            "parent_external_id": None,
            "originator": None,
        }

    async def projected_seq(self, session_id: str) -> int:
        return self.watermark

    async def _timed(self, statements, *, timeout_ms):  # type: ignore[override]
        (query, args) = statements[0]
        self.calls.append((query, args))
        self.timeouts.append(timeout_ms)
        if self.on_call is not None:
            self.on_call()
        if self.raises is not None and len(self.calls) > self.raise_after:
            raise self.raises
        if "FROM telemetry_sessions" in query:
            return [[self.session_row]]
        if "FROM telemetry_events e" not in query.split("\n")[0]:
            return [self.l1]
        # The tail SQL: ``seq > cursor`` ... ``LIMIT n`` — honour both so the
        # batching loop sees what Postgres would hand it.
        cursor, batch = args[1], args[-1]
        return [[r for r in self.tail if r["seq"] > cursor][:batch]]


def _l1_row(seq: int, text: str, headline: str = "") -> dict:
    return {
        "seq": seq,
        "occurred_at": None,
        "speaker": "assistant",
        "text": text,
        "headline": headline,
        "event_id": f"evt-{seq}",
        "event_type": "assistant_message",
    }


def _tail_row(
    seq: int,
    text: str | list[str],
    *,
    type: str = "user_message",
    payload: dict | None = None,
) -> dict:
    row = {
        "id": f"evt-{seq}",
        "seq": seq,
        "type": type,
        "occurred_at": None,
        "message_blocks": [text] if isinstance(text, str) else text,
    }
    if payload is not None:
        row["payload"] = payload
    return row


def _claude_user(text: str, **extra: object) -> dict:
    return {
        "userType": "external",
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
        **extra,
    }


def _claude_assistant(text: str) -> dict:
    return {"message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


class QueryCanceledError(Exception):  # noqa: N818 — asyncpg's name, matched by name
    """Stands in for asyncpg's ``QueryCanceledError``."""


class TestInSessionSplit:
    async def test_short_query_does_no_work(self) -> None:
        repo = _StubRepo(watermark=10)
        found = await repo.search_in_session(session_id="s1", query=" a ")
        assert found.scan == "skipped"
        assert repo.calls == []

    async def test_projected_rows_then_tail(self) -> None:
        repo = _StubRepo(
            watermark=10,
            l1=[_l1_row(3, "the alembic lock again")],
            tail=[_tail_row(12, "alembic once more")],
        )
        found = await repo.search_in_session(session_id="s1", query="alembic", limit=5)
        assert found.scan == "complete"
        assert [r["seq"] for r in found.rows] == [3, 12]
        l1_args, tail_args = repo.calls[0][1], repo.calls[1][1]
        # L1 covers (after_seq, watermark]; the tail starts after the watermark.
        assert l1_args[2:5] == (-1, 10, "%alembic%")
        assert tail_args[:2] == ("s1", 10)
        row = found.rows[0]
        assert _js_slice(row["snippet"], row["snippet_offset"], row["match_length"]) == "alembic"

    async def test_unprojected_session_reads_only_the_tail(self) -> None:
        repo = _StubRepo(watermark=-1, tail=[_tail_row(2, "deploy failed")])
        found = await repo.search_in_session(session_id="s1", query="deploy")
        assert [r["seq"] for r in found.rows] == [2]
        assert len(repo.calls) == 1
        assert repo.calls[0][1][:2] == ("s1", -1)

    async def test_full_l1_page_skips_the_tail(self) -> None:
        repo = _StubRepo(watermark=10, l1=[_l1_row(i, "deploy") for i in (1, 2)])
        found = await repo.search_in_session(session_id="s1", query="deploy", limit=2)
        assert len(found.rows) == 2
        assert len(repo.calls) == 1

    async def test_cursor_past_watermark_skips_l1(self) -> None:
        repo = _StubRepo(watermark=10, tail=[_tail_row(15, "deploy")])
        await repo.search_in_session(session_id="s1", query="deploy", after_seq=12)
        assert len(repo.calls) == 1
        assert repo.calls[0][1][:2] == ("s1", 12)

    async def test_stemmed_match_uses_the_headline_span(self) -> None:
        repo = _StubRepo(
            watermark=10,
            l1=[_l1_row(4, "it deployed fine", f"it {HL_START}deployed{HL_STOP} fine")],
        )
        found = await repo.search_in_session(session_id="s1", query="deploying")
        row = found.rows[0]
        assert row["snippet"] == "it deployed fine"
        assert _js_slice(row["snippet"], row["snippet_offset"], row["match_length"]) == "deployed"

    async def test_tail_text_is_redacted_before_windowing(self) -> None:
        repo = _StubRepo(watermark=-1, tail=[_tail_row(2, f"token {GHP} for the deploy")])
        found = await repo.search_in_session(session_id="s1", query="deploy")
        assert GHP not in found.rows[0]["snippet"]
        assert "[REDACTED:" in found.rows[0]["snippet"]

    async def test_tail_hit_inside_a_secret_is_not_a_hit(self) -> None:
        repo = _StubRepo(watermark=-1, tail=[_tail_row(2, f"use {GHP}")])
        found = await repo.search_in_session(session_id="s1", query=GHP[4:14])
        assert found.rows == []
        assert found.resume_after_seq is None

    async def test_secret_prefix_guesses_learn_nothing(self) -> None:
        """Growing a guessed prefix one character at a time never gets a hit."""
        repo = _StubRepo(watermark=-1, tail=[_tail_row(2, f"export GH={GHP} and deploy")])
        for n in range(6, len(GHP) + 1, 3):
            found = await repo.search_in_session(session_id="s1", query=GHP[:n])
            assert found.rows == [], GHP[:n]
        # Text outside the secret still finds the event.
        found = await repo.search_in_session(session_id="s1", query="deploy")
        assert [r["seq"] for r in found.rows] == [2]

    async def test_tail_skips_harness_context_and_event_msg_copies(self) -> None:
        """The tail keeps what L1 keeps: no injected context, no Codex copies."""
        repo = _StubRepo(
            watermark=-1,
            tail=[
                _tail_row(1, "# AGENTS.md instructions for /repo\n\nAlways deploy carefully."),
                _tail_row(2, "<environment_context>deploy env</environment_context>"),
                _tail_row(3, "deploy failed"),
            ],
        )
        found = await repo.search_in_session(session_id="s1", query="deploy")
        assert [r["seq"] for r in found.rows] == [3]
        (query, _args) = repo.calls[0]
        assert "<> 'event_msg'" in query

    async def test_tail_is_paged_by_seq_without_a_text_predicate(self) -> None:
        """The raw text is never filtered on: only redacted text is matched."""
        repo = _StubRepo(watermark=-1, tail=[_tail_row(2, "deploy failed")])
        await repo.search_in_session(session_id="s1", query="deploy")
        (query, args) = repo.calls[0]
        assert "ILIKE" not in query
        assert not any("deploy" in str(arg) for arg in args)
        assert args[-1] == TAIL_BATCH_SIZE

    async def test_dropped_tail_rows_do_not_end_the_page_early(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Raw matches inside secrets are skipped; later real hits still fill the page."""
        monkeypatch.setattr(text_repo_module, "TAIL_BATCH_SIZE", 2)
        tail = [_tail_row(seq, f"token {GHP}") for seq in range(1, 6)]
        tail += [_tail_row(seq, f"real ghp_ mention {seq}") for seq in (6, 7, 8)]
        repo = _StubRepo(watermark=-1, tail=tail)
        found = await repo.search_in_session(session_id="s1", query="ghp_", limit=2)
        assert [r["seq"] for r in found.rows] == [6, 7]
        # Fixed-size batches, each resuming after the last seq read.
        assert [args[1] for _, args in repo.calls] == [-1, 2, 4, 6]
        assert found.resume_after_seq is None

    async def test_batch_bound_returns_a_resume_cursor(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(text_repo_module, "TAIL_BATCH_SIZE", 3)
        tail = [_tail_row(seq, f"token {GHP}") for seq in range(1, 200)]
        repo = _StubRepo(watermark=-1, tail=tail)
        found = await repo.search_in_session(session_id="s1", query="nothing here", limit=3)
        assert found.rows == []
        # Events are left unread: "nothing so far", never "nothing in the session".
        assert found.scan == "partial"
        assert len(repo.calls) == MAX_TAIL_BATCHES
        assert found.resume_after_seq == 3 * MAX_TAIL_BATCHES

    async def test_resume_cursor_is_the_same_for_a_right_and_a_wrong_guess(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A guessed secret prefix must not move the cursor differently from a wrong one."""
        monkeypatch.setattr(text_repo_module, "TAIL_BATCH_SIZE", 3)
        tail = [_tail_row(seq, f"token {GHP}") for seq in range(1, 200)]
        outcomes = []
        for guess in (GHP[:8], "ghp_ZZZZ"):
            repo = _StubRepo(watermark=-1, tail=tail)
            found = await repo.search_in_session(session_id="s1", query=guess, limit=3)
            outcomes.append(
                (found.rows, found.scan, found.resume_after_seq, [a[1] for _, a in repo.calls])
            )
        assert outcomes[0] == outcomes[1]
        assert outcomes[0][0] == []

    async def test_one_time_budget_spans_every_tail_batch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Each batch gets what is left of the request's budget, not a fresh one."""
        monkeypatch.setattr(text_repo_module, "TAIL_BATCH_SIZE", 3)
        clock = [1000.0]
        monkeypatch.setattr(text_repo_module.time, "monotonic", lambda: clock[0])

        def tick() -> None:
            clock[0] += 1.0  # every statement takes a second

        tail = [_tail_row(seq, "nothing to see") for seq in range(1, 200)]
        repo = _StubRepo(watermark=-1, tail=tail, on_call=tick)
        found = await repo.search_in_session(
            session_id="s1", query="deploy", limit=3, timeout_ms=2_500
        )
        assert repo.timeouts == [2_500, 1_500, 500]
        # Out of budget: the page comes back with a cursor past what was scanned.
        assert found.rows == []
        assert found.scan == "partial"
        # The third statement ends past the deadline: one row of its batch is
        # redacted (progress), the rest are left for the resume cursor.
        assert found.resume_after_seq == 7

    async def test_budget_spent_before_the_tail_moves_is_a_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No progress to resume from: a timeout, never the caller's own cursor back."""
        monkeypatch.setattr(text_repo_module, "MIN_BATCH_BUDGET_MS", 10_000)
        repo = _StubRepo(watermark=-1, tail=[_tail_row(3, "deploy")])
        found = await repo.search_in_session(session_id="s1", query="deploy", timeout_ms=5_000)
        assert repo.calls == []
        assert found.scan == "timed_out"
        assert found.resume_after_seq is None

    async def test_rows_found_before_a_timeout_are_served(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(text_repo_module, "TAIL_BATCH_SIZE", 2)
        tail = [_tail_row(1, "deploy one"), _tail_row(2, "unrelated")]
        tail += [_tail_row(seq, "deploy again") for seq in range(3, 9)]
        repo = _StubRepo(
            watermark=-1,
            tail=tail,
            raises=QueryCanceledError("canceling statement"),
            raise_after=1,
        )
        found = await repo.search_in_session(session_id="s1", query="deploy", limit=10)
        assert found.scan == "timed_out"
        assert [r["seq"] for r in found.rows] == [1]
        # Resumes past the batch that completed, not from the start.
        assert found.resume_after_seq == 2

    async def test_timeout_inside_l1_does_not_skip_past_the_watermark(self) -> None:
        repo = _StubRepo(
            watermark=10,
            tail=[_tail_row(12, "deploy")],
            raises=QueryCanceledError("canceling statement"),
        )
        found = await repo.search_in_session(session_id="s1", query="deploy")
        assert found.scan == "timed_out"
        assert found.resume_after_seq is None

    async def test_timeout_is_reported_not_raised(self) -> None:
        repo = _StubRepo(watermark=10, raises=QueryCanceledError("canceling statement"))
        found = await repo.search_in_session(session_id="s1", query="deploy")
        assert found.scan == "timed_out"
        assert found.rows == []

    async def test_other_errors_propagate(self) -> None:
        repo = _StubRepo(watermark=10, raises=RuntimeError("boom"))
        with pytest.raises(RuntimeError, match="boom"):
            await repo.search_in_session(session_id="s1", query="deploy")

    async def test_tail_blocks_are_redacted_one_at_a_time(self) -> None:
        """A token alone in its block stays redacted when the blocks are joined.

        Joined with a space before redaction, a lone 64-hex token landed
        mid-line after the previous block's words and survived the
        context-dependent hex rule.
        """
        hex64 = "4f" * 32
        assert redact_text(hex64) == "[REDACTED:hex_token]"
        # The precondition: glued on with a space, the token survives.
        assert hex64 in redact_text(f"{PROSE} {hex64}")
        repo = _StubRepo(watermark=-1, tail=[_tail_row(2, [PROSE, hex64])])
        found = await repo.search_in_session(session_id="s1", query="before you start")
        assert [r["seq"] for r in found.rows] == [2]
        assert hex64 not in found.rows[0]["snippet"]

    async def test_tail_snippet_never_holds_what_the_reader_redacts(self) -> None:
        """Whatever ``redact_payload`` removes from an event, the tail snippet lacks."""
        hex64 = "a1" * 32
        content = [{"type": "text", "text": PROSE}, {"type": "text", "text": hex64}]
        payload = {"message": {"role": "user", "content": content}}
        reader, _ = redact_payload(payload)
        assert hex64 not in json.dumps(reader)
        blocks = [b["text"] for b in content]
        repo = _StubRepo(watermark=-1, tail=[_tail_row(2, blocks)])
        found = await repo.search_in_session(session_id="s1", query="before you start")
        assert found.rows and hex64 not in found.rows[0]["snippet"]

    async def test_a_partial_page_carries_partial_not_complete(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(text_repo_module, "TAIL_BATCH_SIZE", 2)
        tail = [_tail_row(seq, "nothing to see") for seq in range(1, 100)]
        repo = _StubRepo(watermark=-1, tail=tail)
        found = await repo.search_in_session(session_id="s1", query="deploy", limit=5)
        assert (found.rows, found.scan) == ([], "partial")
        assert found.resume_after_seq == 2 * MAX_TAIL_BATCHES
        # The tail ran out: complete, and no cursor.
        repo = _StubRepo(watermark=-1, tail=tail[:3])
        found = await repo.search_in_session(session_id="s1", query="deploy", limit=5)
        assert (found.scan, found.resume_after_seq) == ("complete", None)

    async def test_deadline_is_checked_between_rows_of_a_batch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Redaction of one batch stops at the deadline; the cursor covers only what ran."""
        clock = [1000.0]
        monkeypatch.setattr(text_repo_module.time, "monotonic", lambda: clock[0])
        real = text_repo_module.message_text

        def slow(blocks: object) -> str:
            clock[0] += 1.0  # every row takes a second to redact
            return real(blocks)

        monkeypatch.setattr(text_repo_module, "message_text", slow)
        tail = [_tail_row(seq, "nothing to see") for seq in range(1, 50)]
        repo = _StubRepo(watermark=-1, tail=tail)
        found = await repo.search_in_session(
            session_id="s1", query="deploy", limit=5, timeout_ms=3_500
        )
        assert len(repo.calls) == 1
        assert found.scan == "partial"
        assert found.resume_after_seq == 4

    def test_message_text_caps_each_message(self) -> None:
        from neura.db.repositories.telemetry_session_text_repo import (
            TAIL_TEXT_CAP,
            message_text,
        )

        assert message_text(["one", "  ", "two"]) == "one\n\ntwo"
        assert message_text(None) == ""
        # A secret cut by the cap loses its clipped prefix, not just its tail.
        text = "w " * ((TAIL_TEXT_CAP - 10) // 2) + GHP
        out = message_text([text])
        assert GHP[:6] not in out
        assert len(out) <= TAIL_TEXT_CAP
        # Blocks past the cap are not read at all.
        assert message_text(["x" * TAIL_TEXT_CAP, "needle"]).count("needle") == 0

    def test_message_text_judges_the_cut_before_stripping(self) -> None:
        """SQL hands a block over one character past the cap. With a leading
        newline it strips to exactly the cap, so a strip-then-measure check
        took it for a block that fit and kept a clipped token's prefix."""
        from neura.db.repositories.telemetry_session_text_repo import (
            TAIL_TEXT_CAP,
            message_text,
        )

        filler = "w " * ((TAIL_TEXT_CAP - 12) // 2)
        block = "\n" + filler + " " + GHP
        sql_block = block[: TAIL_TEXT_CAP + 1]  # what the LATERAL hands over
        # The precondition: stripped, the cut block fits the cap exactly, and
        # it ends in a clipped prefix of the token.
        assert len(sql_block.strip()) == TAIL_TEXT_CAP
        clipped = sql_block.rsplit(" ", 1)[-1]
        assert len(clipped) >= 8 and GHP.startswith(clipped) and clipped != GHP
        out = message_text([sql_block])
        assert clipped not in out
        assert "ghp_" not in out
        # A teammate's guessed prefix matches nothing.
        assert window_snippet(out, clipped) is None


class TestInSessionSpeakerFilter:
    """A speaker set applies to projected units and to the raw tail."""

    async def test_omitted_speaker_does_not_change_the_statements(self) -> None:
        repo = _StubRepo(
            watermark=10,
            l1=[_l1_row(3, "deploy the api")],
            tail=[_tail_row(12, "deploy the worker")],
        )
        found = await repo.search_in_session(session_id="s1", query="deploy")
        assert [r["seq"] for r in found.rows] == [3, 12]
        l1_query, tail_query = repo.calls[0][0], repo.calls[1][0]
        assert "t.speaker = ANY" not in l1_query
        # The lateral already reads e.payload. The selected column is the extra.
        assert "message_blocks, e.payload" not in tail_query
        assert all("telemetry_sessions" not in query for query, _ in repo.calls)

    async def test_human_keeps_human_only_on_l1_and_tail(self) -> None:
        human = _tail_row(12, "deploy the worker", payload=_claude_user("deploy the worker"))
        assistant = _tail_row(
            13,
            "deploy finished",
            type="assistant_message",
            payload=_claude_assistant("deploy finished"),
        )
        brief = _tail_row(
            14,
            "[Workflow harness — build] deploy the job",
            payload=_claude_user("[Workflow harness — build] deploy the job"),
        )
        summary = _tail_row(
            15,
            "deploy summary kept",
            payload=_claude_user("deploy summary kept", isCompactSummary=True),
        )
        repo = _StubRepo(watermark=-1, tail=[assistant, brief, summary, human])
        found = await repo.search_in_session(session_id="s1", query="deploy", speakers=["human"])
        assert [r["seq"] for r in found.rows] == [12]
        assert found.rows[0]["speaker"] is None
        # The filter is not a text predicate, and the tail still pages by seq.
        tail_calls = [(q, a) for q, a in repo.calls if "FROM telemetry_events e" in q]
        assert len(tail_calls) == 1
        assert "ILIKE" not in tail_calls[0][0]
        assert ", e.payload " in tail_calls[0][0]
        assert tail_calls[0][1][:2] == ("s1", -1)
        assert tail_calls[0][1][-1] == TAIL_BATCH_SIZE
        l1_calls = [c for c in repo.calls if "plainto_tsquery" in c[0]]
        assert l1_calls == []
        assert any("FROM telemetry_sessions" in query for query, _ in repo.calls)

    async def test_speaker_filter_is_applied_to_the_l1_statement(self) -> None:
        repo = _StubRepo(watermark=10, l1=[_l1_row(3, "deploy the api")])
        await repo.search_in_session(
            session_id="s1", query="deploy", speakers=("assistant", "human", "human")
        )
        query, args = repo.calls[0]
        assert "t.speaker = ANY(%s::text[])" in query
        assert ["assistant", "human"] in args
        # The unfiltered arg positions the existing tests pin stay put.
        assert args[2:5] == (-1, 10, "%deploy%")

    async def test_child_prompt_is_parent_agent_not_human(self) -> None:
        repo = _StubRepo(
            watermark=-1,
            tail=[_tail_row(4, "deploy the worker", payload=_claude_user("deploy the worker"))],
        )
        repo.session_row = {
            "tool": "claude",
            "kind": "spawned_subagent",
            "parent_external_id": "ext-parent",
            "originator": None,
        }
        human = await repo.search_in_session(session_id="s1", query="deploy", speakers=["human"])
        assert human.rows == []
        # No filter: the same tail event is still a hit.
        open_search = _StubRepo(
            watermark=-1,
            tail=[_tail_row(4, "deploy the worker", payload=_claude_user("deploy the worker"))],
        )
        open_search.session_row = repo.session_row
        found = await open_search.search_in_session(session_id="s1", query="deploy")
        assert [r["seq"] for r in found.rows] == [4]


class _TurnRepo(TelemetrySessionTextRepository):
    """Stubs ``_execute`` for the turn rail (no database)."""

    def __init__(self, rows: list[dict] | None = None, error: BaseException | None = None) -> None:
        self.rows = rows or []
        self.error = error
        self.calls: list[tuple[str, tuple]] = []

    async def _execute(self, query, args=()):  # type: ignore[override]
        self.calls.append((query, args))
        if self.error is not None:
            raise self.error
        return self.rows


class TestListTurns:
    async def test_one_line_cap_and_human_speaker(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom(_text: str) -> str:
            raise AssertionError("turns must not re-redact")

        monkeypatch.setattr(text_repo_module, "redact_text", boom)
        assistant = "on\nit  " + ("y" * 200)
        repo = _TurnRepo(
            rows=[
                {
                    "seq": 4,
                    "occurred_at": None,
                    "text": "  fix\n\n the   lock  ",
                    "assistant_text": assistant,
                },
                {"seq": 9, "occurred_at": None, "text": "thanks", "assistant_text": "  \n "},
            ]
        )
        rows = await repo.list_turns(session_id="s1", after_seq=1, limit=2)
        assert rows[0]["speaker"] == "human"
        assert rows[0]["text"] == "fix the lock"
        collapsed = " ".join(assistant.split())
        assert rows[0]["assistant_text"] == collapsed[:180]
        assert len(rows[0]["assistant_text"]) == 180
        assert rows[1]["assistant_text"] is None
        query, args = repo.calls[0]
        assert "t.speaker = 'human'" in query
        assert "DISTINCT ON (t.seq)" in query
        assert "t.unit_index" in query
        assert "lead(seq)" in query
        assert "a.speaker = 'assistant'" in query
        assert "st.rule_version = %s" in query
        assert args[2] == RULE_VERSION
        # One extra human row bounds the last turn's assistant preview.
        assert args[3] == 3
        assert args[5] == 2

    async def test_missing_table_is_an_empty_rail(self) -> None:
        repo = _TurnRepo(error=UndefinedTableError("relation does not exist"))
        assert await repo.list_turns(session_id="s1") == []

    async def test_other_errors_propagate(self) -> None:
        repo = _TurnRepo(error=RuntimeError("boom"))
        with pytest.raises(RuntimeError, match="boom"):
            await repo.list_turns(session_id="s1")


class TestRuleVersionGuards:
    """The stale-rule guards, without a database."""

    class _StateRepo(TelemetrySessionTextRepository):
        def __init__(self, rows: list[dict]) -> None:
            self.rows = rows

        async def _execute(self, query, args=()):  # type: ignore[override]
            return self.rows

    async def test_projected_seq_ignores_rows_from_older_rules(self) -> None:
        stale = self._StateRepo([{"projected_seq": 10, "rule_version": "e1+r3"}])
        assert await stale.projected_seq("s1") == -1
        current = self._StateRepo([{"projected_seq": 10, "rule_version": RULE_VERSION}])
        assert await current.projected_seq("s1") == 10

    async def test_l1_hits_bind_the_current_rule_version(self) -> None:
        repo = _StubRepo(watermark=10)
        await repo._l1_hits(
            session_id="s1",
            needle="deploy",
            pattern="%deploy%",
            after_seq=-1,
            watermark=10,
            limit=5,
            timeout_ms=1000,
        )
        (query, args) = repo.calls[0]
        assert "st.rule_version = %s" in query
        assert RULE_VERSION in args
        # The deep link from a cross-session hit re-runs the query here: an
        # AND of the words (no operators, no adjacency) finds it again.
        assert "plainto_tsquery('english', %s)" in query
        assert "websearch_to_tsquery" not in query
        assert "phraseto_tsquery" not in query

    async def test_family_search_binds_the_current_rule_version(self) -> None:
        repo = _ProbeRepo(nodes=2, indexable=True)
        await repo.search_families(query="alembic lock")
        ranking = repo.statements[-1]
        assert "st.rule_version = %s" in ranking[0]
        assert RULE_VERSION in ranking[1]


class _ProbeRepo(TelemetrySessionTextRepository):
    """Answers the probe (and the coverage count) and records every statement."""

    def __init__(
        self,
        *,
        nodes: int,
        indexable: bool,
        stale: int = 0,
        pending: int = 0,
        indexed_through: datetime | None = None,
        ranking: list[dict] | None = None,
        stale_digests: int = 0,
    ) -> None:
        self.nodes = nodes
        self.indexable = indexable
        self.stale = stale
        self.pending = pending
        self.indexed_through = indexed_through
        self.ranking = ranking or []
        self.stale_digests = stale_digests
        self.statements: list[tuple[str, tuple]] = []

    async def _timed(self, statements, *, timeout_ms):  # type: ignore[override]
        out: list[list[dict]] = []
        for query, args in statements:
            self.statements.append((query, args))
            if "numnode" in query:
                out.append([{"nodes": self.nodes, "indexable": self.indexable}])
            elif "AS pending" in query:
                out.append(
                    [
                        {
                            "stale": self.stale,
                            "pending": self.pending,
                            "indexed_through": self.indexed_through,
                        }
                    ]
                )
            elif "ts_rank_cd" in query:
                out.append(self.ranking)
            elif "d.redaction_version <> %s" in query:
                out.append([{"stale": self.stale_digests}])
            else:
                out.append([])
        return out


def _ranked_row(**overrides: Any) -> dict:
    row = {
        "family_id": "f1",
        "best_rank": 0.5,
        "match_count": 1,
        "session_count": 1,
        "last_match_at": T0,
        "total": 1,
        "candidates": 1,
        "session_id": "f1",
        "seq": 3,
        "unit_index": 0,
        "rank": 0.5,
        "speaker": "human",
        "occurred_at": T0,
        "headline": "alembic lock",
        "event_id": "e1",
        "event_type": "user_message",
    }
    return {**row, **overrides}


class TestFamilySearchProbe:
    @pytest.mark.parametrize(("nodes", "indexable"), [(2, False), (0, False), (0, True)])
    async def test_rejected_queries_never_reach_the_ranking(
        self, nodes: int, indexable: bool
    ) -> None:
        """``-wip`` has nodes but no indexable term: it would rank the whole corpus."""
        repo = _ProbeRepo(nodes=nodes, indexable=indexable)
        found = await repo.search_families(query="-wip")
        assert found.scan == "skipped"
        assert not any("ts_rank_cd" in q for q, _ in repo.statements)

    async def test_probe_runs_before_and_apart_from_the_ranking(self) -> None:
        repo = _ProbeRepo(nodes=2, indexable=True)
        found = await repo.search_families(query="alembic lock")
        assert found.scan == "complete"
        assert "querytree" in repo.statements[0][0]
        assert "ts_rank_cd" in repo.statements[-1][0]

    async def test_stale_sessions_make_the_scan_partial(self) -> None:
        repo = _ProbeRepo(nodes=2, indexable=True, stale=42)
        found = await repo.search_families(query="alembic lock")
        assert (found.scan, found.stale_sessions) == ("partial", 42)

    async def test_coverage_is_cached_per_filter_set(self) -> None:
        repo = _ProbeRepo(nodes=2, indexable=True, stale=3)
        await repo.search_families(query="alembic lock")
        await repo.search_families(query="alembic lock")
        assert sum("AS pending" in q for q, _ in repo.statements) == 1
        # Another scope is another count: one user's search never reports the
        # corpus-wide figure (or another scope's cached one).
        await repo.search_families(
            query="alembic lock", filters=FamilySearchFilters(user_id="user-a")
        )
        coverage = [(q, a) for q, a in repo.statements if "AS pending" in q]
        assert len(coverage) == 2
        assert "s.user_id = %s" in coverage[1][0] and "user-a" in coverage[1][1]

    async def test_coverage_window_is_minute_rounded_for_the_cache(self) -> None:
        """``days=N`` mints a fresh ``since`` per call; the cache still hits."""
        repo = _ProbeRepo(nodes=2, indexable=True)
        for second in (5, 40):
            await repo.search_families(
                query="alembic lock",
                filters=FamilySearchFilters(since=T0.replace(second=second)),
            )
        coverage = [(q, a) for q, a in repo.statements if "AS pending" in q]
        assert len(coverage) == 1
        assert T0 in coverage[0][1]

    async def test_unindexed_sessions_make_the_scan_partial(self) -> None:
        """Activity past the projection, never-projected and failed sessions
        are not searched: a miss there is not proof of absence."""
        through = T0 + timedelta(hours=2)
        repo = _ProbeRepo(nodes=2, indexable=True, pending=4, indexed_through=through)
        found = await repo.search_families(query="alembic lock")
        assert (found.scan, found.pending_sessions, found.stale_sessions) == ("partial", 4, 0)
        assert found.indexed_through == through

    async def test_complete_reports_the_index_watermark(self) -> None:
        through = T0 + timedelta(hours=2)
        repo = _ProbeRepo(nodes=2, indexable=True, indexed_through=through)
        found = await repo.search_families(query="alembic lock")
        assert (found.scan, found.indexed_through) == ("complete", through)

    async def test_ranking_is_capped_and_says_so(self) -> None:
        cap = text_repo_module.MAX_RANKED_CANDIDATES
        repo = _ProbeRepo(nodes=2, indexable=True, ranking=[_ranked_row(candidates=cap + 1)])
        found = await repo.search_families(query="alembic lock")
        assert (found.scan, found.capped) == ("partial", True)
        assert [h.family_root_session_id for h in found.hits] == ["f1"]
        ranking_sql, ranking_args = repo.statements[-1]
        assert "LIMIT %s" in ranking_sql
        assert cap + 1 in ranking_args
        # Under the cap: complete.
        repo = _ProbeRepo(nodes=2, indexable=True, ranking=[_ranked_row(candidates=cap)])
        found = await repo.search_families(query="alembic lock")
        assert (found.scan, found.capped) == ("complete", False)


class TestFamilySearchDigests:
    """Digests (telemetry migration 025) in the cross-session ranking."""

    async def test_digest_side_past_its_cap_is_partial(self) -> None:
        cap = text_repo_module.MAX_RANKED_CANDIDATES
        row = _ranked_row(digest_candidates=cap + 1)
        repo = _ProbeRepo(nodes=2, indexable=True, ranking=[row])
        found = await repo.search_families(query="alembic lock")
        assert (found.scan, found.capped) == ("partial", True)
        ranking_sql, ranking_args = repo.statements[-1]
        # Both sides fetch one row past the cap and count it.
        assert ranking_args.count(cap + 1) == 2
        assert "(SELECT count(*) FROM digest_hits)::int AS digest_candidates" in ranking_sql
        repo = _ProbeRepo(nodes=2, indexable=True, ranking=[_ranked_row(digest_candidates=cap)])
        assert (await repo.search_families(query="alembic lock")).capped is False

    async def test_digest_only_family_has_no_unit_matches(self) -> None:
        row = _ranked_row(
            session_id=None,
            seq=None,
            headline=None,
            match_count=0,
            session_count=0,
            digest_title="Rebuild the flywheel cache",
            digest_outcome="partial",
            digest_redaction_version=REDACTION_VERSION,
            digest_headline=f"# Rebuild the {HL_START}flywheel{HL_STOP} cache **Outcome:** x",
        )
        repo = _ProbeRepo(nodes=1, indexable=True, ranking=[row])
        found = await repo.search_families(query="flywheel")
        (hit,) = found.hits
        assert hit.matches == []
        assert hit.digest is not None and hit.digest.matched
        # Markdown marks are stripped before the spans are computed.
        assert hit.digest.snippet == "Rebuild the flywheel cache Outcome: x"
        assert hit.digest.highlights == [(12, 8)]

    async def test_unmatched_digest_titles_the_hit_and_stale_titles_are_redacted(self) -> None:
        row = _ranked_row(
            digest_title=f"Rotate {GHP}",
            digest_outcome="shipped",
            digest_redaction_version="0",
            digest_headline=None,
        )
        repo = _ProbeRepo(nodes=2, indexable=True, ranking=[row])
        (hit,) = (await repo.search_families(query="alembic lock")).hits
        assert hit.digest is not None and not hit.digest.matched
        assert GHP not in hit.digest.title and hit.matches

    async def test_ranking_reads_current_digests_and_a_speaker_facet_excludes_them(
        self,
    ) -> None:
        repo = _ProbeRepo(nodes=2, indexable=True)
        await repo.search_families(query="alembic lock")
        sql, args = repo.statements[-1]
        assert "telemetry_session_digests" in sql and "d.redaction_version = %s" in sql
        assert REDACTION_VERSION in args
        assert sql.count("%s") == len(args)
        repo = _ProbeRepo(nodes=2, indexable=True)
        await repo.search_families(
            query="alembic lock",
            filters=FamilySearchFilters(
                speakers=("human",),
                user_id="u",
                repo_name="r",
                branch="b",
                tool="claude",
                since=T0,
                until=T0 + timedelta(days=1),
                has_pr=True,
            ),
        )
        sql, args = repo.statements[-1]
        assert "FALSE" in sql
        assert sql.count("%s") == len(args)

    async def test_the_digest_headline_runs_once_per_family_over_the_page(self) -> None:
        repo = _ProbeRepo(nodes=2, indexable=True)
        await repo.search_families(query="alembic lock")
        sql, args = repo.statements[-1]
        # In a materialized per-family CTE, not the final per-match SELECT,
        # and over the stored page alone (it opens with the title and goal).
        cte = sql[sql.index("digest_page AS MATERIALIZED") :]
        cte = cte[: cte.index("\n)")]
        assert "ts_headline('english', d.summary_md, p.tsq, %s)" in cte
        assert "concat_ws" not in sql
        final = sql[sql.rindex("SELECT pg.family_id::text") :]
        assert "ts_headline('english', t.text" in final and "d.summary_md" not in final
        # Each headline's %s binds the headline options, in order.
        marks = [i for i in range(len(sql)) if sql.startswith("%s", i)]
        assert len(marks) == len(args)
        for needle in ("d.summary_md, p.tsq, %s", "t.text, p.tsq, %s"):
            at = sql.index(needle) + len(needle) - 2
            assert args[marks.index(at)] == text_repo_module.HEADLINE_OPTIONS

    async def test_stale_digests_in_scope_make_the_scan_partial(self) -> None:
        """A digest the ranking skips (older redactor) may be a family's only
        match: until the re-scrub reaches it, a miss is not proof of absence."""
        repo = _ProbeRepo(nodes=2, indexable=True, stale_digests=3)
        found = await repo.search_families(
            query="alembic lock", filters=FamilySearchFilters(user_id="u", tool="claude")
        )
        assert (found.scan, found.stale_digests, found.stale_sessions) == ("partial", 3, 0)
        (stale_sql, stale_args) = next(
            (q, a) for q, a in repo.statements if "d.redaction_version <> %s" in q
        )
        # Counted over the same facets as the digest ranking, and never over
        # the query: whether a not-yet-re-redacted digest matches a term is
        # what must not be answered.
        assert "d.user_id = %s" in stale_sql and "d.tool = %s" in stale_sql
        assert "tsq" not in stale_sql and "alembic lock" not in stale_args
        assert stale_args[0] == REDACTION_VERSION
        assert stale_sql.count("%s") == len(stale_args)
        # The ranking stays the last statement; no stale digests: complete.
        assert "ts_rank_cd" in repo.statements[-1][0]
        repo = _ProbeRepo(nodes=2, indexable=True)
        assert (await repo.search_families(query="alembic lock")).scan == "complete"

    async def test_without_the_digest_table_units_still_rank(self) -> None:
        class _NoDigests(_ProbeRepo):
            async def _timed(self, statements, *, timeout_ms):  # type: ignore[override]
                for query, _ in statements:
                    if "telemetry_session_digests" in query:
                        self.statements.append(statements[0])
                        raise UndefinedTableError("relation does not exist")
                return await super()._timed(statements, timeout_ms=timeout_ms)

        repo = _NoDigests(nodes=2, indexable=True, ranking=[_ranked_row()])
        found = await repo.search_families(query="alembic lock")
        assert found.scan == "complete"
        assert [h.family_root_session_id for h in found.hits] == ["f1"]
        assert "telemetry_session_digests" not in repo.statements[-1][0]


class TestSearchSlots:
    """At most SEARCH_CONCURRENCY searches hold telemetry-pool connections."""

    async def test_busy_family_search_answers_timed_out(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(text_repo_module, "SEARCH_CONCURRENCY", 1)
        monkeypatch.setattr(text_repo_module, "_search_slots", weakref.WeakKeyDictionary())
        release = asyncio.Event()
        entered = asyncio.Event()

        class _Held(_ProbeRepo):
            async def _timed(self, statements, *, timeout_ms):  # type: ignore[override]
                entered.set()
                await release.wait()
                return await super()._timed(statements, timeout_ms=timeout_ms)

        held = _Held(nodes=2, indexable=True)
        first = asyncio.create_task(held.search_families(query="alembic lock"))
        await entered.wait()
        other = _ProbeRepo(nodes=2, indexable=True)
        found = await other.search_families(query="alembic lock", timeout_ms=50)
        assert found.scan == "timed_out"
        # The busy search never reached the database.
        assert other.statements == []
        release.set()
        assert (await first).scan == "complete"
        # The slot is released: the next search runs.
        assert (await other.search_families(query="alembic lock")).scan == "complete"

    async def test_busy_in_session_search_answers_timed_out(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(text_repo_module, "SEARCH_CONCURRENCY", 1)
        monkeypatch.setattr(text_repo_module, "_search_slots", weakref.WeakKeyDictionary())
        async with text_repo_module._search_slot(time.monotonic() + 60):
            pass  # a free slot is acquired and released
        slots = text_repo_module._slots()
        await slots.acquire()
        try:
            repo = _StubRepo(watermark=-1, tail=[_tail_row(1, "deploy failed")])
            found = await repo.search_in_session(session_id="s1", query="deploy", timeout_ms=50)
            assert (found.scan, found.rows, found.resume_after_seq) == ("timed_out", [], None)
            assert repo.calls == []
        finally:
            slots.release()


class UndefinedTableError(Exception):
    """Stands in for asyncpg's ``UndefinedTableError`` (matched by name)."""


class TestFamilySearchNoDb:
    async def test_short_query_is_skipped(self) -> None:
        repo = _StubRepo(watermark=-1)
        found = await repo.search_families(query="x")
        assert found.scan == "skipped"
        assert repo.calls == []

    async def test_statement_timeout_is_timed_out(self) -> None:
        repo = _StubRepo(watermark=-1, raises=QueryCanceledError("canceling statement"))
        found = await repo.search_families(query="alembic lock")
        assert found.scan == "timed_out"
        assert found.hits == []
        assert found.total == 0

    async def test_unmigrated_table_is_unavailable(self) -> None:
        repo = _StubRepo(watermark=-1, raises=UndefinedTableError("relation does not exist"))
        found = await repo.search_families(query="alembic lock")
        assert found.scan == "unavailable"
        assert found.hits == []

    async def test_other_errors_propagate(self) -> None:
        repo = _StubRepo(watermark=-1, raises=RuntimeError("boom"))
        with pytest.raises(RuntimeError, match="boom"):
            await repo.search_families(query="alembic lock")


class _UnmigratedRepo(TelemetrySessionTextRepository):
    """Every L1 read fails as on a database without migration 024."""

    def __init__(self, tail: list[dict]) -> None:
        self.tail = tail

    async def _execute(self, query, args=()):  # type: ignore[override]
        raise UndefinedTableError("relation telemetry_session_text_state does not exist")

    async def _timed(self, statements, *, timeout_ms):  # type: ignore[override]
        (query, args) = statements[0]
        if "FROM telemetry_events e" not in query.split("\n")[0]:
            raise UndefinedTableError("relation telemetry_session_text does not exist")
        return [[r for r in self.tail if r["seq"] > args[1]][: args[-1]]]


class TestInSessionUnmigrated:
    async def test_missing_state_table_reads_as_unprojected(self) -> None:
        repo = _UnmigratedRepo(tail=[])
        assert await repo.projected_seq("s1") == -1

    async def test_falls_back_to_the_tail(self) -> None:
        repo = _UnmigratedRepo(tail=[_tail_row(4, "deploy failed")])
        found = await repo.search_in_session(session_id="s1", query="deploy")
        assert found.scan == "complete"
        assert [r["seq"] for r in found.rows] == [4]


# ------------------------------------------------------------- integration

_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)

T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)


class _PoolAdapter:
    """Minimal ``DatabasePool`` facade over a raw asyncpg pool."""

    dialect = "postgres"

    def __init__(self, raw: Any) -> None:
        self._raw = raw

    @property
    def pool(self) -> Any:
        return self._raw

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        from neura.db.connection import translate_placeholders

        async with self._raw.acquire() as conn:
            rows = await conn.fetch(translate_placeholders(query, len(args)), *args)
            return [dict(r) for r in rows]


@pytest_asyncio.fixture
async def db() -> AsyncIterator[Any]:
    import asyncpg

    assert _DSN is not None
    raw = await asyncpg.create_pool(
        dsn=_DSN.replace("postgresql+asyncpg://", "postgresql://", 1), min_size=1, max_size=4
    )
    truncate = "TRUNCATE telemetry_sessions, telemetry_devices, telemetry_session_edges CASCADE"
    try:
        async with raw.acquire() as conn:
            await conn.execute(truncate)
        yield _PoolAdapter(raw)
    finally:
        async with raw.acquire() as conn:
            await conn.execute(truncate)
        await raw.close()


class _Seed:
    def __init__(self, pool: Any) -> None:
        self.pool = pool

    async def session(
        self,
        *,
        user: str = "user-a",
        ext: str | None = None,
        parent: str | None = None,
        repo: str | None = "neura",
        tool: str = "claude",
    ) -> str:
        rows = await self.pool.execute(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at, "
            "last_event_at, kind, parent_external_id, repo_owner, repo_name, branch) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, 'abhirupghosh', %s, 'main') RETURNING id::text",
            (
                user,
                tool,
                ext or str(uuid.uuid4()),
                T0,
                T0 + timedelta(hours=1),
                "spawned_subagent" if parent else "human_root",
                parent,
                repo,
            ),
        )
        return rows[0]["id"]

    async def event(self, sid: str, seq: int, typ: str, payload: dict) -> None:
        await self.pool.execute(
            "INSERT INTO telemetry_events (session_id, seq, idempotency_key, type, payload, "
            "occurred_at) VALUES (%s::uuid, %s, %s, %s, %s::jsonb, %s)",
            (sid, seq, uuid.uuid4().hex, typ, json.dumps(payload), T0 + timedelta(minutes=seq)),
        )

    async def unit(
        self,
        sid: str,
        seq: int,
        text: str,
        *,
        family: str,
        speaker: str = "assistant",
        user: str = "user-a",
        repo: str | None = "neura",
        tool: str = "claude",
        at: datetime | None = None,
        with_event: bool = True,
        unit_index: int = 0,
    ) -> None:
        if with_event:
            event_type = "user_message" if speaker == "human" else "assistant_message"
            await self.event(sid, seq, event_type, {"text": text})
        await self.pool.execute(
            "INSERT INTO telemetry_session_text (session_id, seq, unit_index, "
            "family_root_session_id, speaker, occurred_at, user_id, tool, repo_owner, "
            "repo_name, branch, text) VALUES (%s::uuid, %s, %s, %s::uuid, %s, %s, %s, %s, "
            "'abhirupghosh', %s, 'main', %s)",
            (
                sid,
                seq,
                unit_index,
                family,
                speaker,
                at or T0 + timedelta(minutes=seq),
                user,
                tool,
                repo,
                text,
            ),
        )
        # Projected under the current rules, up to this unit at least.
        await self.pool.execute(
            "INSERT INTO telemetry_session_text_state (session_id, family_root_session_id, "
            "root_complete, projected_seq, rule_version) VALUES (%s::uuid, %s::uuid, TRUE, %s, "
            "%s) ON CONFLICT (session_id) DO UPDATE SET projected_seq = "
            "GREATEST(telemetry_session_text_state.projected_seq, EXCLUDED.projected_seq)",
            (sid, family, seq, RULE_VERSION),
        )

    async def watermark(
        self, sid: str, family: str, projected_seq: int, *, rule_version: str = RULE_VERSION
    ) -> None:
        await self.pool.execute(
            "INSERT INTO telemetry_session_text_state (session_id, family_root_session_id, "
            "root_complete, projected_seq, rule_version) VALUES (%s::uuid, %s::uuid, TRUE, %s, "
            "%s) ON CONFLICT (session_id) DO UPDATE SET projected_seq = EXCLUDED.projected_seq, "
            "family_root_session_id = EXCLUDED.family_root_session_id, "
            "rule_version = EXCLUDED.rule_version",
            (sid, family, projected_seq, rule_version),
        )


@needs_db
class TestFamilySearchAgainstPostgres:
    async def test_rolls_up_to_families_and_ranks(self, db: Any) -> None:
        seed = _Seed(db)
        root = await seed.session(ext="ext-root")
        child = await seed.session(ext="ext-child", parent="ext-root")
        other = await seed.session(user="user-b")
        await seed.unit(
            root, 1, "Why does the alembic lock time out?", family=root, speaker="human"
        )
        await seed.unit(
            child,
            1,
            "Investigate the alembic lock timeout in the telemetry migration.",
            family=root,
            speaker="parent_agent",
        )
        await seed.unit(child, 2, "Unrelated chatter about lunch.", family=root)
        await seed.unit(other, 1, "The alembic lock was a long transaction.", family=other)

        repo = TelemetrySessionTextRepository(db)
        found = await repo.search_families(query="alembic lock")

        assert found.scan == "complete"
        assert found.total == 2
        families = {h.family_root_session_id: h for h in found.hits}
        assert set(families) == {root, other}
        family = families[root]
        assert family.match_count == 2
        assert family.session_count == 2
        assert {m.session_id for m in family.matches} == {root, child}
        best = family.matches[0]
        assert best.event_id is not None
        assert best.event_type in {"user_message", "assistant_message"}
        assert any("alembic" in best.snippet[o : o + n].lower() for o, n in best.highlights)

    async def test_stemming_and_web_syntax(self, db: Any) -> None:
        seed = _Seed(db)
        a = await seed.session()
        b = await seed.session()
        await seed.unit(a, 1, "We deployed the worker after fixing Redis.", family=a)
        await seed.unit(b, 1, "Deploying the worker failed on Redis eviction.", family=b)

        repo = TelemetrySessionTextRepository(db)
        both = await repo.search_families(query="deploy worker")
        assert {h.family_root_session_id for h in both.hits} == {a, b}
        phrase = await repo.search_families(query='"redis eviction"')
        assert [h.family_root_session_id for h in phrase.hits] == [b]
        excluded = await repo.search_families(query="worker -eviction")
        assert [h.family_root_session_id for h in excluded.hits] == [a]

    async def test_filters(self, db: Any) -> None:
        seed = _Seed(db)
        mine = await seed.session(user="user-a")
        theirs = await seed.session(user="user-b", repo=None, tool="codex")
        await seed.unit(mine, 1, "flaky playwright spec", family=mine, speaker="human")
        await seed.unit(
            theirs,
            1,
            "flaky playwright spec again",
            family=theirs,
            user="user-b",
            repo=None,
            tool="codex",
            at=T0 + timedelta(days=5),
        )
        repo = TelemetrySessionTextRepository(db)

        async def roots(**filters: Any) -> set[str]:
            found = await repo.search_families(
                query="playwright", filters=FamilySearchFilters(**filters)
            )
            return {h.family_root_session_id for h in found.hits}

        assert await roots() == {mine, theirs}
        assert await roots(user_id="user-a") == {mine}
        assert await roots(repo_name="NEURA") == {mine}
        assert await roots(repo_name_is_null=True) == {theirs}
        assert await roots(tool="codex") == {theirs}
        assert await roots(speakers=("human",)) == {mine}
        assert await roots(branch="main") == {mine, theirs}
        assert await roots(branch="other") == set()
        assert await roots(since=T0 + timedelta(days=1)) == {theirs}
        assert await roots(until=T0 + timedelta(days=1)) == {mine}

    async def test_branch_finds_every_branch_the_session_was_on(self, db: Any) -> None:
        """A session that started on one branch and checked out another is found by both.

        ``telemetry_sessions.branch`` is first-write-wins, so the PR pattern
        (open the session on ``staging``, then ``git checkout -b fix/x``)
        records ``staging`` for good. The facet must still find the family
        by ``fix/x``: through the unit's own copy before the hourly
        session-PR job has run, and through ``telemetry_session_branches``
        for every unit once it has. The coverage count is scoped the same way.
        """
        seed = _Seed(db)
        root = await seed.session(ext="ext-root")
        child = await seed.session(ext="ext-child", parent="ext-root")
        other = await seed.session()
        await seed.unit(root, 1, "Ship Mode extraction plan", family=root, speaker="human")
        await seed.unit(root, 2, "Ship Mode extraction fix", family=root)
        await seed.unit(child, 1, "Ship Mode quoted gmail fallback", family=root)
        await seed.unit(other, 1, "Ship Mode on another branch", family=other)
        await db.execute(
            "UPDATE telemetry_sessions SET branch = 'staging' WHERE id = ANY(%s::uuid[])",
            ([root, child],),
        )
        # The units' own copies: the first prompt on staging, the fix on fix/x.
        await db.execute(
            "UPDATE telemetry_session_text SET branch = 'staging' "
            "WHERE session_id = ANY(%s::uuid[])",
            ([root, child],),
        )
        await db.execute(
            "UPDATE telemetry_session_text SET branch = 'fix/x' "
            "WHERE session_id = %s::uuid AND seq = 2",
            (root,),
        )
        repo = TelemetrySessionTextRepository(db)

        async def found(**filters: Any) -> dict[str, set[tuple[str, int]]]:
            result = await repo.search_families(
                query="ship mode", filters=FamilySearchFilters(**filters)
            )
            return {
                h.family_root_session_id: {(m.session_id, m.seq) for m in h.matches}
                for h in result.hits
            }

        everything = {root: {(root, 1), (root, 2), (child, 1)}}
        assert set(await found()) == {root, other}
        assert await found(branch="staging") == everything
        # Before the session-PR job: the unit that named fix/x.
        assert await found(branch="fix/x") == {root: {(root, 2)}}
        assert await found(branch="main") == {other: {(other, 1)}}
        assert await found(branch="never") == {}

        # The job ran: the root was on both branches, so every unit of its
        # family is on both (a subagent is judged by its root too).
        await db.execute(
            "INSERT INTO telemetry_session_branches (session_id, branch, repo_full_name, "
            "first_seen_at, first_seq) VALUES (%s::uuid, 'staging', 'abhirupghosh/neura', "
            "%s, 1), (%s::uuid, 'fix/x', 'abhirupghosh/neura', %s, 2)",
            (root, T0, root, T0 + timedelta(minutes=2)),
        )
        assert await found(branch="fix/x") == everything
        assert await found(branch="staging") == everything
        assert await found(branch="main") == {other: {(other, 1)}}

        # A subagent that switched on its own is found by that branch, under its root.
        await db.execute(
            "INSERT INTO telemetry_session_branches (session_id, branch, first_seen_at, "
            "first_seq) VALUES (%s::uuid, 'feature/y', %s, 1)",
            (child, T0),
        )
        assert await found(branch="feature/y") == {root: {(child, 1)}}

        # The coverage count is judged by the same facet: the root, pending
        # past its watermark, counts under fix/x (seen only in the branch
        # table) and not under a branch it was never on.
        await seed.event(root, 3, "user_message", {"text": "and the ship mode docs"})
        await db.execute(
            "UPDATE telemetry_sessions SET last_event_at = now() + interval '1 minute' "
            "WHERE id = %s::uuid",
            (root,),
        )
        text_repo_module._coverage_cache.clear()
        fix_x = await repo.search_families(
            query="ship mode", filters=FamilySearchFilters(branch="fix/x")
        )
        assert fix_x.pending_sessions == 1
        never = await repo.search_families(
            query="ship mode", filters=FamilySearchFilters(branch="never")
        )
        assert never.pending_sessions == 0

    async def test_coverage_with_repo_and_branch_is_branch_scoped(self, db: Any) -> None:
        """Regression: with both facets the coverage WHERE held the repo
        predicate twice and no branch predicate, so it counted every session
        of the repo whatever its branch."""
        seed = _Seed(db)
        neura_fix = await seed.session()
        await seed.session()  # neura on main
        brain_fix = await seed.session(repo="company-brain")
        await db.execute(
            "UPDATE telemetry_sessions SET branch = 'fix/x' WHERE id = ANY(%s::uuid[])",
            ([neura_fix, brain_fix],),
        )
        repo = TelemetrySessionTextRepository(db)

        async def pending(**filters: Any) -> int:
            text_repo_module._coverage_cache.clear()
            found = await repo.search_families(
                query="ship mode", filters=FamilySearchFilters(**filters)
            )
            return found.pending_sessions

        # None is projected yet, so every session in scope is pending.
        assert await pending() == 3
        assert await pending(repo_name="neura") == 2
        assert await pending(branch="fix/x") == 2
        assert await pending(repo_name="neura", branch="fix/x") == 1
        assert await pending(repo_name="neura", branch="main") == 1
        assert await pending(repo_name="company-brain", branch="main") == 0

    async def test_coverage_counts_a_pending_session_by_its_units_branch(self, db: Any) -> None:
        """The ranking's own-copy arm, in the count: a projected session whose
        units name the branch before the hourly job records it."""
        seed = _Seed(db)
        moved = await seed.session()  # record branch main
        await seed.unit(moved, 1, "Ship Mode extraction fix", family=moved, speaker="human")
        await db.execute(
            "UPDATE telemetry_session_text SET branch = 'fix/x' WHERE session_id = %s::uuid",
            (moved,),
        )
        repo = TelemetrySessionTextRepository(db)

        async def coverage(branch: str) -> tuple[int, int, int]:
            text_repo_module._coverage_cache.clear()
            found = await repo.search_families(
                query="ship mode", filters=FamilySearchFilters(branch=branch)
            )
            return len(found.hits), found.pending_sessions, found.stale_sessions

        # Projected and caught up: found by its unit, nothing pending.
        assert await coverage("fix/x") == (1, 0, 0)
        # Text past its projection: pending under the branch its units name.
        await seed.event(moved, 2, "user_message", {"text": "and the ship mode docs"})
        await db.execute(
            "UPDATE telemetry_sessions SET last_event_at = now() + interval '1 minute' "
            "WHERE id = %s::uuid",
            (moved,),
        )
        assert await coverage("fix/x") == (1, 1, 0)
        assert await coverage("main") == (1, 1, 0)  # its record branch
        assert await coverage("never") == (0, 0, 0)
        # Stale: judged by its record and branch rows only (no unit is served).
        await seed.watermark(moved, moved, 1, rule_version="older-rules")
        assert await coverage("fix/x") == (0, 0, 0)
        assert await coverage("main") == (0, 0, 1)

    async def test_branch_finds_units_whose_own_copy_is_stale(self, db: Any) -> None:
        """A unit projected before its session had a branch (``NULL`` copy, never
        refreshed) is found by the session record's branch."""
        seed = _Seed(db)
        root = await seed.session(ext="ext-root")
        child = await seed.session(ext="ext-child", parent="ext-root")
        await seed.unit(root, 1, "Ship Mode extraction fix", family=root, speaker="human")
        await seed.unit(child, 1, "Ship Mode quoted gmail fallback", family=root)
        branch = "abhirupghosh/issue-861"
        await db.execute(
            "UPDATE telemetry_sessions SET branch = %s WHERE id = %s::uuid", (branch, root)
        )
        await db.execute(
            "UPDATE telemetry_session_text SET branch = NULL WHERE session_id = ANY(%s::uuid[])",
            ([root, child],),
        )
        result = await TelemetrySessionTextRepository(db).search_families(
            query="ship mode", filters=FamilySearchFilters(branch=branch)
        )
        assert {
            h.family_root_session_id: {m.session_id for m in h.matches} for h in result.hits
        } == {root: {root, child}}

    async def test_repo_filter_matches_extra_repos(self, db: Any) -> None:
        """Same repo predicate as the session list: primary OR an extra repo."""
        seed = _Seed(db)
        primary = await seed.session(repo="neura")
        extra = await seed.session(repo="company-brain")
        await seed.unit(primary, 1, "cross repo refactor", family=primary)
        await seed.unit(extra, 1, "cross repo refactor", family=extra, repo="company-brain")
        await db.execute(
            "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role) "
            "VALUES (%s::uuid, 'abhirupghosh', 'neura', 'extra')",
            (extra,),
        )
        repo = TelemetrySessionTextRepository(db)
        found = await repo.search_families(
            query="refactor", filters=FamilySearchFilters(repo_name="Neura")
        )
        assert {h.family_root_session_id for h in found.hits} == {primary, extra}
        only = await repo.search_families(
            query="refactor", filters=FamilySearchFilters(repo_name="company-brain")
        )
        assert {h.family_root_session_id for h in only.hits} == {extra}

    async def test_repo_filter_groups_by_catalog_repository(self, db: Any) -> None:
        """Every spelling of a catalog repository is that repository; a non-repo is none."""
        seed = _Seed(db)
        canon = await seed.session(repo="platform")
        worktree = await seed.session(repo="platform-worktrees")
        junk = await seed.session(repo="workspace")
        for sid, repo_name in ((canon, "platform"), (worktree, "platform-worktrees")):
            await seed.unit(sid, 1, "queue fixture rebuild", family=sid, repo=repo_name)
        await seed.unit(junk, 1, "queue fixture rebuild", family=junk, repo="workspace")
        repo = TelemetrySessionTextRepository(db)

        async def roots(**filters: Any) -> set[str]:
            found = await repo.search_families(
                query="fixture rebuild", filters=FamilySearchFilters(**filters)
            )
            return {h.family_root_session_id for h in found.hits}

        assert await roots(repo_name="platform") == {canon, worktree}
        assert await roots(repo_name="pepper") == {canon, worktree}
        assert await roots(repo_name_is_null=True) == {junk}
        # A key outside the catalog still matches its own spelling.
        assert await roots(repo_name="Workspace") == {junk}

    async def test_rows_from_older_rules_are_not_served(self, db: Any) -> None:
        seed = _Seed(db)
        fresh = await seed.session()
        stale = await seed.session()
        await seed.unit(fresh, 1, "rotate the infisical token", family=fresh)
        await seed.unit(stale, 1, "rotate the infisical token", family=stale)
        await seed.watermark(stale, stale, 1, rule_version="e1+r3")
        repo = TelemetrySessionTextRepository(db)
        found = await repo.search_families(query="infisical token")
        assert [h.family_root_session_id for h in found.hits] == [fresh]
        assert found.total == 1
        # Left out until re-projected: the search says it is not the whole corpus.
        assert (found.scan, found.stale_sessions) == ("partial", 1)

    async def test_has_pr_is_family_level(self, db: Any) -> None:
        seed = _Seed(db)
        root = await seed.session(ext="ext-root")
        child = await seed.session(ext="ext-child", parent="ext-root")
        lonely = await seed.session()
        await seed.unit(root, 1, "ship the search api", family=root)
        await seed.unit(lonely, 1, "ship the search ui", family=lonely)
        await seed.watermark(root, root, 1)
        await seed.watermark(child, root, 0)
        await seed.watermark(lonely, lonely, 1)
        # The PR is linked to the CHILD; the match is in the root.
        await db.execute(
            "INSERT INTO telemetry_session_prs (session_id, repo_owner, repo_name, pr_number, "
            "source, confidence, first_seen_at) VALUES (%s::uuid, 'abhirupghosh', "
            "'neura', 380, 'url', 'high', %s)",
            (child, T0),
        )
        repo = TelemetrySessionTextRepository(db)
        found = await repo.search_families(query="ship", filters=FamilySearchFilters(has_pr=True))
        assert [h.family_root_session_id for h in found.hits] == [root]

    async def test_pagination_is_stable_and_total_is_global(self, db: Any) -> None:
        seed = _Seed(db)
        roots = []
        for i in range(5):
            sid = await seed.session()
            roots.append(sid)
            await seed.unit(sid, 1, f"retry budget exhausted case {i}", family=sid)
        repo = TelemetrySessionTextRepository(db)
        first = await repo.search_families(query="retry budget", offset=0, limit=2)
        second = await repo.search_families(query="retry budget", offset=2, limit=2)
        third = await repo.search_families(query="retry budget", offset=4, limit=2)
        seen = [h.family_root_session_id for page in (first, second, third) for h in page.hits]
        assert sorted(seen) == sorted(roots)
        assert len(set(seen)) == 5
        assert first.total == 5

    async def test_stop_words_only_is_skipped(self, db: Any) -> None:
        repo = TelemetrySessionTextRepository(db)
        found = await repo.search_families(query="the and of")
        assert found.scan == "skipped"
        assert found.hits == []

    @pytest.mark.parametrize("query", ["-wip", "-wip -draft", "alembic or -wip"])
    async def test_negation_only_query_is_skipped(self, db: Any, query: str) -> None:
        """No term the index can answer: skipped, not a corpus-wide rank."""
        seed = _Seed(db)
        sid = await seed.session()
        await seed.unit(sid, 1, "alembic lock again", family=sid)
        repo = TelemetrySessionTextRepository(db)
        found = await repo.search_families(query=query)
        assert found.scan == "skipped"
        # A negation next to a real term still searches.
        assert (await repo.search_families(query="alembic -wip")).scan == "complete"

    async def test_matches_per_family_is_bounded(self, db: Any) -> None:
        seed = _Seed(db)
        sid = await seed.session()
        for seq in range(1, 7):
            await seed.unit(sid, seq, f"vitest mock {seq}", family=sid)
        repo = TelemetrySessionTextRepository(db)
        found = await repo.search_families(query="vitest", matches_per_family=3)
        assert found.hits[0].match_count == 6
        assert len(found.hits[0].matches) == 3


@needs_db
class TestFamilySearchCoverageAgainstPostgres:
    """``complete`` must mean every session in scope was searched through its
    latest activity: anything the ranking cannot see is counted, in the
    search's own scope."""

    async def _search(self, db: Any, **filters: Any) -> Any:
        return await TelemetrySessionTextRepository(db).search_families(
            query="infisical token", filters=FamilySearchFilters(**filters)
        )

    async def test_fully_projected_corpus_is_complete(self, db: Any) -> None:
        seed = _Seed(db)
        sid = await seed.session()
        await seed.unit(sid, 1, "rotate the infisical token", family=sid)
        found = await self._search(db)
        assert (found.scan, found.stale_sessions, found.pending_sessions) == ("complete", 0, 0)

    async def test_never_projected_session_is_pending(self, db: Any) -> None:
        """Backlog, the job disabled, or before the first backfill: no state row."""
        seed = _Seed(db)
        sid = await seed.session()
        await seed.unit(sid, 1, "rotate the infisical token", family=sid)
        unprojected = await seed.session()
        await seed.event(unprojected, 1, "user_message", {"text": "rotate the infisical token"})
        found = await self._search(db)
        assert [h.family_root_session_id for h in found.hits] == [sid]
        assert (found.scan, found.pending_sessions) == ("partial", 1)

    async def test_failed_purged_and_mid_rebuild_sessions_are_pending(self, db: Any) -> None:
        seed = _Seed(db)
        purged = await seed.session()
        rebuilding = await seed.session()
        # ``purge_stale_rows`` + ``record_failure``: current rules, no rows.
        await seed.watermark(purged, purged, -1)
        await seed.watermark(rebuilding, rebuilding, 3)
        await db.execute(
            "UPDATE telemetry_session_text_state SET last_error = %s WHERE session_id = %s::uuid",
            ("RuntimeError: boom", purged),
        )
        await db.execute(
            "UPDATE telemetry_session_text_state SET last_error = %s WHERE session_id = %s::uuid",
            ("projection incomplete", rebuilding),
        )
        found = await self._search(db)
        assert (found.scan, found.pending_sessions, found.stale_sessions) == ("partial", 2, 0)

    async def test_activity_past_the_watermark_is_pending(self, db: Any) -> None:
        """A live session's newest text waits up to an hour for the projection."""
        seed = _Seed(db)
        live = await seed.session()
        await seed.unit(live, 1, "rotate the infisical token", family=live)
        await seed.event(live, 2, "user_message", {"text": "and the infisical token again"})
        await db.execute(
            "UPDATE telemetry_sessions SET last_event_at = now() + interval '1 minute' "
            "WHERE id = %s::uuid",
            (live,),
        )
        found = await self._search(db)
        assert (found.scan, found.pending_sessions) == ("partial", 1)
        # Projected through the new event: nothing pending, even though the
        # session's clock still reads ahead of the projection (skew).
        await seed.watermark(live, live, 2)
        text_repo_module._coverage_cache.clear()
        found = await self._search(db)
        assert (found.scan, found.pending_sessions) == ("complete", 0)

    async def test_late_upload_after_the_index_watermark_is_pending(self, db: Any) -> None:
        """Old events uploaded late leave ``last_event_at`` behind; the
        projection's own ingest watermark still finds them."""
        seed = _Seed(db)
        sid = await seed.session()
        await seed.unit(sid, 1, "rotate the infisical token", family=sid)
        await seed.event(sid, 2, "assistant_message", {"text": "late"})
        through = datetime.now(UTC) - timedelta(minutes=5)
        await db.execute(
            "INSERT INTO telemetry_productivity_state (key, value_at, details) "
            "VALUES (%s, %s, '{}'::jsonb) ON CONFLICT (key) DO UPDATE SET value_at = "
            "EXCLUDED.value_at",
            (text_repo_module.STATE_COMPUTED_THROUGH, through),
        )
        try:
            found = await self._search(db)
            assert (found.scan, found.pending_sessions) == ("partial", 1)
            assert found.indexed_through == through
        finally:
            await db.execute(
                "DELETE FROM telemetry_productivity_state WHERE key = %s",
                (text_repo_module.STATE_COMPUTED_THROUGH,),
            )

    async def test_ranking_past_the_candidate_cap_is_partial(
        self, db: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seed = _Seed(db)
        for _ in range(3):
            sid = await seed.session()
            await seed.unit(sid, 1, "rotate the infisical token", family=sid)
        monkeypatch.setattr(text_repo_module, "MAX_RANKED_CANDIDATES", 2)
        found = await self._search(db)
        assert (found.scan, found.capped) == ("partial", True)
        assert 1 <= len(found.hits) <= 3
        monkeypatch.setattr(text_repo_module, "MAX_RANKED_CANDIDATES", 3)
        found = await self._search(db)
        assert (found.scan, found.capped, len(found.hits)) == ("complete", False, 3)

    async def test_branch_facet_keeps_the_candidate_cap_exact(
        self, db: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The branch facet unions three capped scans; a cut arm still says so."""
        seed = _Seed(db)
        for _ in range(3):
            sid = await seed.session()
            await seed.unit(sid, 1, "rotate the infisical token", family=sid)
        # Matched by the record branch only (the units' own copies say main too).
        await db.execute("UPDATE telemetry_sessions SET branch = 'fix/x'")
        await db.execute("UPDATE telemetry_session_text SET branch = NULL")
        monkeypatch.setattr(text_repo_module, "MAX_RANKED_CANDIDATES", 2)
        found = await self._search(db, branch="fix/x")
        assert (found.scan, found.capped) == ("partial", True)
        monkeypatch.setattr(text_repo_module, "MAX_RANKED_CANDIDATES", 3)
        found = await self._search(db, branch="fix/x")
        assert (found.scan, found.capped, len(found.hits)) == ("complete", False, 3)

    async def test_counts_only_the_searched_scope(self, db: Any) -> None:
        """Another user's stale or unprojected sessions say nothing about
        ``scope=mine``; nor does another repo's or tool's."""
        seed = _Seed(db)
        mine = await seed.session(user="user-a")
        await seed.unit(mine, 1, "rotate the infisical token", family=mine)
        theirs_stale = await seed.session(user="user-b", repo="company-brain", tool="codex")
        await seed.watermark(theirs_stale, theirs_stale, 1, rule_version="e1+r3")
        await seed.session(user="user-b", repo="company-brain", tool="codex")  # unprojected
        everyone = await self._search(db)
        assert (everyone.scan, everyone.stale_sessions, everyone.pending_sessions) == (
            "partial",
            1,
            1,
        )
        for filters in (
            {"user_id": "user-a"},
            {"repo_name": "neura"},
            {"tool": "claude"},
        ):
            found = await self._search(db, **filters)
            assert (found.scan, found.stale_sessions, found.pending_sessions) == (
                "complete",
                0,
                0,
            ), filters
        theirs = await self._search(db, user_id="user-b")
        assert (theirs.scan, theirs.stale_sessions, theirs.pending_sessions) == ("partial", 1, 1)


@needs_db
class TestInSessionSearchAgainstPostgres:
    async def test_l1_matches_ignore_json_keys_and_tail_is_searched(self, db: Any) -> None:
        seed = _Seed(db)
        sid = await seed.session()
        # A tool call whose payload JSON says "type" everywhere: never a hit.
        await seed.event(sid, 1, "tool_call", {"type": "tool_use", "name": "Bash"})
        await seed.unit(sid, 2, "Look at ECONNRESET in the alembic run.", family=sid)
        await seed.unit(sid, 3, "The pooler reset connections.", family=sid)
        await seed.watermark(sid, sid, 3)
        # Past the watermark: raw only, not projected yet.
        await seed.event(sid, 4, "user_message", {"text": f"retry with {GHP} ECONNRESET"})

        repo = TelemetrySessionTextRepository(db)
        typed = await repo.search_in_session(session_id=sid, query="type")
        assert typed.rows == []

        found = await repo.search_in_session(session_id=sid, query="ECONNRESET")
        assert found.scan == "complete"
        assert [r["seq"] for r in found.rows] == [2, 4]
        for row in found.rows:
            assert (
                _js_slice(row["snippet"], row["snippet_offset"], row["match_length"])
                == "ECONNRESET"
            )
        assert GHP not in found.rows[1]["snippet"]
        assert found.rows[0]["speaker"] == "assistant"
        assert found.rows[1]["speaker"] is None

        stemmed = await repo.search_in_session(session_id=sid, query="resetting")
        assert [r["seq"] for r in stemmed.rows] == [3]
        assert stemmed.rows[0]["snippet_offset"] >= 0

    async def test_dash_prefixed_flags_are_text_not_negation(self, db: Any) -> None:
        """``-rf`` is a flag, not "not rf": only units that hold it match."""
        seed = _Seed(db)
        sid = await seed.session()
        await seed.unit(sid, 1, "run rm -rf /tmp/build first", family=sid)
        await seed.unit(sid, 2, "rm the stale lockfile", family=sid)
        await seed.unit(sid, 3, "deploy the api", family=sid)
        await seed.unit(sid, 4, "rm the file, then rf it", family=sid)
        repo = TelemetrySessionTextRepository(db)

        # Both words, any position: seq 4 holds "rm" and "rf" too.
        phrase = await repo.search_in_session(session_id=sid, query="rm -rf")
        assert [r["seq"] for r in phrase.rows] == [1, 4]
        row = phrase.rows[0]
        assert _js_slice(row["snippet"], row["snippet_offset"], row["match_length"]) == "rm -rf"

        # Seq 4 holds the word "rf"; seqs 2 and 3 are what a negation matched.
        flag = await repo.search_in_session(session_id=sid, query="-rf")
        assert [r["seq"] for r in flag.rows] == [1, 4]

    @pytest.mark.parametrize(
        ("query", "seqs"),
        [
            ("redis timeout", [2]),
            # Review round 4: the in-session find reads `-term` / `or` as
            # words, so the link must not carry them ("worker eviction",
            # "redis valkey" match neither seq 4 nor seq 5).
            ("worker -eviction", [4]),
            ("redis or valkey", [2, 5, 6]),
            ('"redis eviction"', [6]),
        ],
    )
    async def test_finds_every_cross_session_hit_on_its_deep_link(
        self, db: Any, query: str, seqs: list[int]
    ) -> None:
        """Every team-search hit is found again in-session under the q its link carries."""
        seed = _Seed(db)
        sid = await seed.session()
        await seed.unit(sid, 1, "deploy the api", family=sid)
        await seed.unit(sid, 2, "the timeout came from redis", family=sid)
        await seed.unit(sid, 3, "the worker hit an eviction storm", family=sid)
        await seed.unit(sid, 4, "the worker restarted cleanly", family=sid)
        await seed.unit(sid, 5, "we moved the cache to valkey", family=sid)
        await seed.unit(sid, 6, "redis eviction is off", family=sid)
        await seed.watermark(sid, sid, 6)
        repo = TelemetrySessionTextRepository(db)

        team = await repo.search_families(query=query)
        matches = [m for h in team.hits for m in h.matches]
        assert sorted(m.seq for m in matches) == seqs

        for match in matches:
            q = link_query(match.snippet, match.highlights, query)
            found = await repo.search_in_session(session_id=match.session_id, query=q)
            assert found.scan == "complete"
            row = next((r for r in found.rows if r["seq"] == match.seq), None)
            assert row is not None, (query, q, match.seq)
            assert row["snippet_offset"] >= 0

    async def test_tail_reads_codex_and_claude_blocks_one_at_a_time(self, db: Any) -> None:
        """Content arrays are read block by block: no JSON text, no glued tokens."""
        seed = _Seed(db)
        sid = await seed.session(tool="codex")
        hex64 = "c3" * 32
        await seed.event(
            sid,
            1,
            "assistant_message",
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [
                        {"type": "output_text", "text": PROSE},
                        {"type": "output_text", "text": hex64},
                    ],
                },
            },
        )
        await seed.event(
            sid,
            2,
            "user_message",
            {
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": PROSE},
                        {"type": "text", "text": hex64},
                    ],
                }
            },
        )
        repo = TelemetrySessionTextRepository(db)
        found = await repo.search_in_session(session_id=sid, query="before you start")
        assert [r["seq"] for r in found.rows] == [1, 2]
        for row in found.rows:
            assert hex64 not in row["snippet"]
            assert "output_text" not in row["snippet"]
        assert (await repo.search_in_session(session_id=sid, query="output_text")).rows == []

    async def test_tail_skips_codex_event_msg_copies_and_injected_context(self, db: Any) -> None:
        """An unprojected Codex session: one hit per message, none in AGENTS.md."""
        seed = _Seed(db)
        sid = await seed.session(tool="codex")

        def item(role: str, kind: str, text: str) -> dict:
            return {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": role,
                    "content": [{"type": kind, "text": text}],
                },
            }

        await seed.event(
            sid,
            1,
            "user_message",
            item("user", "input_text", "# AGENTS.md instructions for /repo\n\nDeploy rules."),
        )
        await seed.event(sid, 2, "user_message", item("user", "input_text", "deploy the worker"))
        await seed.event(
            sid,
            3,
            "user_message",
            {
                "type": "event_msg",
                "payload": {"type": "user_message", "message": "deploy the worker"},
            },
        )
        await seed.event(
            sid, 4, "assistant_message", item("assistant", "output_text", "Deploy finished.")
        )
        await seed.event(
            sid,
            5,
            "assistant_message",
            {
                "type": "event_msg",
                "payload": {"type": "agent_message", "message": "Deploy finished."},
            },
        )
        repo = TelemetrySessionTextRepository(db)
        assert await repo.projected_seq(sid) == -1
        found = await repo.search_in_session(session_id=sid, query="deploy")
        assert found.scan == "complete"
        assert [r["seq"] for r in found.rows] == [2, 4]

    async def test_keyset_pagination(self, db: Any) -> None:
        seed = _Seed(db)
        sid = await seed.session()
        for seq in range(1, 6):
            await seed.unit(sid, seq, f"deploy step {seq}", family=sid)
        await seed.watermark(sid, sid, 5)
        repo = TelemetrySessionTextRepository(db)
        first = await repo.search_in_session(session_id=sid, query="deploy", limit=2)
        assert [r["seq"] for r in first.rows] == [1, 2]
        rest = await repo.search_in_session(session_id=sid, query="deploy", after_seq=2)
        assert [r["seq"] for r in rest.rows] == [3, 4, 5]

    async def test_stale_rule_session_falls_back_to_the_raw_tail(self, db: Any) -> None:
        seed = _Seed(db)
        sid = await seed.session()
        # Stored under older rules: the L1 row still holds the token.
        await seed.unit(sid, 1, f"deploy with {GHP}", family=sid, with_event=False)
        await seed.event(sid, 1, "user_message", {"text": f"deploy with {GHP}"})
        await seed.watermark(sid, sid, 1, rule_version="e1+r3")
        repo = TelemetrySessionTextRepository(db)
        assert await repo.projected_seq(sid) == -1
        found = await repo.search_in_session(session_id=sid, query="deploy")
        assert [r["seq"] for r in found.rows] == [1]
        assert found.rows[0]["speaker"] is None  # read from the raw event
        assert GHP not in found.rows[0]["snippet"]
        guess = await repo.search_in_session(session_id=sid, query=GHP[:10])
        assert guess.rows == []

    async def test_purged_source_events_do_not_shorten_the_page(self, db: Any) -> None:
        seed = _Seed(db)
        sid = await seed.session()
        await seed.unit(sid, 1, "deploy one", family=sid, with_event=False)
        for seq in (2, 3, 4):
            await seed.unit(sid, seq, f"deploy step {seq}", family=sid)
        await seed.watermark(sid, sid, 4)
        repo = TelemetrySessionTextRepository(db)
        first = await repo.search_in_session(session_id=sid, query="deploy", limit=2)
        assert [r["seq"] for r in first.rows] == [2, 3]

    async def test_watermark_defaults_to_unprojected(self, db: Any) -> None:
        seed = _Seed(db)
        sid = await seed.session()
        repo = TelemetrySessionTextRepository(db)
        assert await repo.projected_seq(sid) == -1

    async def test_speaker_filter_covers_l1_and_the_raw_tail(self, db: Any) -> None:
        """``speaker=human`` cannot return a parent, compaction, or assistant hit."""
        seed = _Seed(db)
        sid = await seed.session()
        await seed.unit(sid, 1, "deploy the api", family=sid, speaker="human")
        await seed.unit(sid, 2, "Deploy finished in the api.", family=sid, speaker="assistant")
        await seed.unit(sid, 3, "deploy the subagent brief", family=sid, speaker="parent_agent")

        def user(text: str, **extra: object) -> dict:
            return _claude_user(text, **extra)

        await seed.event(sid, 4, "user_message", user("deploy the worker"))
        await seed.event(
            sid, 5, "assistant_message", _claude_assistant("Deploy finished for the worker.")
        )
        await seed.event(sid, 6, "user_message", user("deploy summary kept", isCompactSummary=True))
        await seed.event(
            sid,
            7,
            "user_message",
            user("[Workflow harness — build] deploy the job"),
        )
        child = await seed.session(parent="ext-root", ext="ext-child")
        await seed.event(child, 1, "user_message", user("deploy the worker please"))

        repo = TelemetrySessionTextRepository(db)
        human = await repo.search_in_session(session_id=sid, query="deploy", speakers=["human"])
        assert [r["seq"] for r in human.rows] == [1, 4]
        assert {r["speaker"] for r in human.rows} <= {"human", None}

        assistant = await repo.search_in_session(
            session_id=sid, query="deploy", speakers=["assistant"]
        )
        assert [r["seq"] for r in assistant.rows] == [2, 5]

        brief = await repo.search_in_session(
            session_id=sid, query="deploy", speakers=["parent_agent"]
        )
        assert [r["seq"] for r in brief.rows] == [3, 7]

        summary = await repo.search_in_session(
            session_id=sid, query="deploy", speakers=["compaction"]
        )
        assert [r["seq"] for r in summary.rows] == [6]

        # Omitted speaker is every speaker. Tail hits still have no speaker.
        everything = await repo.search_in_session(session_id=sid, query="deploy")
        assert [r["seq"] for r in everything.rows] == [1, 2, 3, 4, 5, 6, 7]
        assert [r["speaker"] for r in everything.rows] == [
            "human",
            "assistant",
            "parent_agent",
            None,
            None,
            None,
            None,
        ]

        child_human = await repo.search_in_session(
            session_id=child, query="deploy", speakers=["human"]
        )
        assert child_human.rows == []
        child_all = await repo.search_in_session(session_id=child, query="deploy")
        assert [r["seq"] for r in child_all.rows] == [1]
        assert child_all.rows[0]["speaker"] is None


@needs_db
class TestListTurnsAgainstPostgres:
    async def test_human_turns_preview_and_keyset(self, db: Any) -> None:
        seed = _Seed(db)
        sid = await seed.session()
        # Lowest unit_index is the turn. The later chunk is the same prompt.
        await seed.unit(sid, 1, "  fix\n\n the   lock  ", family=sid, speaker="human")
        await seed.unit(
            sid,
            1,
            "later chunk that is not the turn",
            family=sid,
            speaker="human",
            unit_index=1,
            with_event=False,
        )
        # No assistant before the next human: the reply after seq 4 is not this turn's.
        await seed.unit(sid, 4, "thanks", family=sid, speaker="human")
        await seed.unit(sid, 2, "you are reviewing the lock", family=sid, speaker="parent_agent")
        await seed.unit(sid, 3, "thinking about the lock", family=sid, speaker="reasoning")
        await seed.unit(sid, 5, "reply that belongs to the second turn " + ("y" * 200), family=sid)
        await seed.unit(
            sid,
            5,
            "second assistant unit is not the preview",
            family=sid,
            unit_index=1,
            with_event=False,
        )
        # Same seq as the human turn is not "after" it.
        await seed.unit(
            sid,
            1,
            "same seq assistant",
            family=sid,
            speaker="assistant",
            unit_index=2,
            with_event=False,
        )

        repo = TelemetrySessionTextRepository(db)
        first = await repo.list_turns(session_id=sid, limit=1)
        assert len(first) == 1
        assert first[0]["seq"] == 1
        assert first[0]["speaker"] == "human"
        assert first[0]["text"] == "fix the lock"
        # The next human is seq 4, which is not on this page. No assistant sits between them.
        assert first[0]["assistant_text"] is None

        rest = await repo.list_turns(session_id=sid, after_seq=1, limit=10)
        assert [r["seq"] for r in rest] == [4]
        assert rest[0]["text"] == "thanks"
        preview = rest[0]["assistant_text"]
        assert preview is not None
        assert preview.startswith("reply that belongs to the second turn")
        assert len(preview) == 180
        assert "second assistant unit" not in preview

        empty = await seed.session(ext="ext-empty")
        assert await repo.list_turns(session_id=empty) == []

    async def test_stale_rules_are_not_served(self, db: Any) -> None:
        seed = _Seed(db)
        sid = await seed.session()
        await seed.unit(sid, 1, f"deploy with {GHP}", family=sid, speaker="human")
        await seed.watermark(sid, sid, 1, rule_version="e1+r3")
        repo = TelemetrySessionTextRepository(db)
        assert await repo.list_turns(session_id=sid) == []
