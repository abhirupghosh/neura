"""Search over the L1 session text (``telemetry_session_text_repo``).

Unit tests (no database) pin the snippet helpers — highlight spans and
literal windows in UTF-16 code units, the unit JavaScript slices by — and the
in-session search's split between projected L1 rows and the unprojected raw
tail. The integration tests need ``TELEMETRY_TEST_DATABASE_URL`` pointing at a
TimescaleDB with the telemetry Alembic tree at head; they seed sessions, raw
events and L1 rows directly and run the real SQL.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio

from neura.db.repositories.telemetry_session_text_repo import (
    HL_START,
    HL_STOP,
    FamilySearchFilters,
    TelemetrySessionTextRepository,
    parse_headline,
    window_snippet,
)

GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"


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
    ) -> None:
        self.watermark = watermark
        self.l1 = l1 or []
        self.tail = tail or []
        self.raises = raises
        self.calls: list[tuple[str, tuple]] = []

    async def projected_seq(self, session_id: str) -> int:
        return self.watermark

    async def _timed(self, statements, *, timeout_ms):  # type: ignore[override]
        (query, args) = statements[0]
        self.calls.append((query, args))
        if self.raises is not None:
            raise self.raises
        return [self.tail if "FROM telemetry_events e" in query.split("\n")[0] else self.l1]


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


def _tail_row(seq: int, text: str) -> dict:
    return {
        "id": f"evt-{seq}",
        "seq": seq,
        "type": "user_message",
        "occurred_at": None,
        "message_text": text,
    }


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

    async def test_tail_hit_inside_a_secret_has_no_highlight(self) -> None:
        repo = _StubRepo(watermark=-1, tail=[_tail_row(2, f"use {GHP}")])
        found = await repo.search_in_session(session_id="s1", query=GHP[4:14])
        assert GHP[4:14] not in found.rows[0]["snippet"]
        assert found.rows[0]["snippet_offset"] == -1

    async def test_l1_row_without_source_event_is_skipped(self) -> None:
        row = _l1_row(3, "deploy") | {"event_id": None}
        repo = _StubRepo(watermark=10, l1=[row])
        found = await repo.search_in_session(session_id="s1", query="deploy")
        assert found.rows == []

    async def test_timeout_is_reported_not_raised(self) -> None:
        repo = _StubRepo(watermark=10, raises=QueryCanceledError("canceling statement"))
        found = await repo.search_in_session(session_id="s1", query="deploy")
        assert found.scan == "timed_out"
        assert found.rows == []

    async def test_other_errors_propagate(self) -> None:
        repo = _StubRepo(watermark=10, raises=RuntimeError("boom"))
        with pytest.raises(RuntimeError, match="boom"):
            await repo.search_in_session(session_id="s1", query="deploy")


class TestFamilySearchNoDb:
    async def test_short_query_is_skipped(self) -> None:
        repo = _StubRepo(watermark=-1)
        found = await repo.search_families(query="x")
        assert found.scan == "skipped"
        assert repo.calls == []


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
    ) -> None:
        if with_event:
            event_type = "user_message" if speaker == "human" else "assistant_message"
            await self.event(sid, seq, event_type, {"text": text})
        await self.pool.execute(
            "INSERT INTO telemetry_session_text (session_id, seq, unit_index, "
            "family_root_session_id, speaker, occurred_at, user_id, tool, repo_owner, "
            "repo_name, branch, text) VALUES (%s::uuid, %s, 0, %s::uuid, %s, %s, %s, %s, "
            "'abhirupghosh', %s, 'main', %s)",
            (sid, seq, family, speaker, at or T0 + timedelta(minutes=seq), user, tool, repo, text),
        )

    async def watermark(self, sid: str, family: str, projected_seq: int) -> None:
        await self.pool.execute(
            "INSERT INTO telemetry_session_text_state (session_id, family_root_session_id, "
            "root_complete, projected_seq, rule_version) VALUES (%s::uuid, %s::uuid, TRUE, %s, "
            "'test')",
            (sid, family, projected_seq),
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

    async def test_watermark_defaults_to_unprojected(self, db: Any) -> None:
        seed = _Seed(db)
        sid = await seed.session()
        repo = TelemetrySessionTextRepository(db)
        assert await repo.projected_seq(sid) == -1
