"""Tests for WebsiteInquiryRepository (project 030).

The load-bearing case is :class:`TestJsonEncoding` — a regression lock
mirroring ``tests/test_telemetry_helpers.py::test_returns_json_string_not_dict``.
The main app ``DatabasePool`` registers **no** asyncpg JSONB codec, so
binding a bare ``dict`` to a ``jsonb`` parameter raises
``DataError: ... (expected str, got dict)`` and 500s the ingest route.
That is exactly the regression fixed in c125530f for telemetry; this
table takes the same client-controlled text, so it needs the same lock.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from neura.db.repositories.website_inquiry_repo import (
    WebsiteInquiryRepository,
    _json_for_jsonb,
    _sanitize_for_jsonb,
)


class FakeDatabasePool:
    """In-memory fake for DatabasePool."""

    def __init__(self) -> None:
        self._rows: list[dict] = []
        self.last_query: str = ""
        self.last_args: tuple = ()
        self.queries: list[str] = []
        self.query_args: list[tuple] = []
        self.pool = None

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.last_query = query
        self.last_args = args
        self.queries.append(query)
        self.query_args.append(args)
        return list(self._rows)

    def set_rows(self, rows: list[dict]) -> None:
        self._rows = rows


@pytest.fixture()
def db() -> FakeDatabasePool:
    return FakeDatabasePool()


@pytest.fixture()
def repo(db: FakeDatabasePool) -> WebsiteInquiryRepository:
    return WebsiteInquiryRepository(db=db)


def _decoded(rendered: str | None) -> object:
    assert rendered is not None
    return json.loads(rendered)


class TestJsonEncoding:
    """Regression lock: the context encoder emits ``str``, never ``dict``."""

    def test_returns_json_string_not_dict(self) -> None:
        rendered = _json_for_jsonb({"k": "v"})
        assert isinstance(rendered, str)
        assert rendered == '{"k": "v"}'

    def test_none_passes_through(self) -> None:
        assert _json_for_jsonb(None) is None

    def test_strips_nul_byte(self) -> None:
        rendered = _json_for_jsonb({"message": "before\x00after"})
        assert _decoded(rendered) == {"message": "beforeafter"}

    def test_strips_lone_high_surrogate(self) -> None:
        rendered = _json_for_jsonb({"referrer": "a" + chr(0xD800) + "b"})
        assert _decoded(rendered) == {"referrer": "ab"}

    def test_strips_lone_low_surrogate(self) -> None:
        rendered = _json_for_jsonb({"referrer": "a" + chr(0xDC00) + "b"})
        assert _decoded(rendered) == {"referrer": "ab"}

    def test_preserves_valid_surrogate_pair(self) -> None:
        payload = {"systems": "Salesforce 😀 SAP"}
        assert _decoded(_json_for_jsonb(payload)) == payload

    def test_literal_backslash_u0000_text_survives(self) -> None:
        """NEURA-658: sanitizing pre-dumps must not eat the literal text.

        A prospect pasting the six characters ``\\u0000`` into the
        message box is discussing a bug, not triggering one.
        """
        payload = {"message": "we hit a \\u0000 in the export"}
        assert _decoded(_json_for_jsonb(payload)) == payload

    def test_sanitizes_nested_structures(self) -> None:
        payload = {"attribution": {"utm_source": "lin\x00kedin"}, "tags": ["a\x00b"]}
        assert _sanitize_for_jsonb(payload) == {
            "attribution": {"utm_source": "linkedin"},
            "tags": ["ab"],
        }

    def test_is_idempotent_on_clean_payloads(self) -> None:
        payload = {"pagePath": "/book-a-demo"}
        assert _sanitize_for_jsonb(_sanitize_for_jsonb(payload)) == payload


class TestInsertInquiry:
    @pytest.mark.asyncio
    async def test_binds_context_as_json_string(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-1"}])
        await repo.insert_inquiry(
            request_id="req-1",
            form_type="demo",
            name="Ada Lovelace",
            work_email="ada@example.com",
            company="Analytical Engines Ltd",
            context={"pagePath": "/book-a-demo"},
        )
        context_arg = db.last_args[8]
        assert isinstance(context_arg, str), (
            "context must be json.dumps'd before binding — the main pool has "
            "no asyncpg JSONB codec, so a bare dict raises DataError."
        )
        assert json.loads(context_arg) == {"pagePath": "/book-a-demo"}

    @pytest.mark.asyncio
    async def test_missing_context_binds_empty_object(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-1"}])
        await repo.insert_inquiry(
            request_id="req-1",
            form_type="contact",
            name="Ada",
            work_email="ada@example.com",
            company="AE",
        )
        assert db.last_args[8] == "{}"

    @pytest.mark.asyncio
    async def test_uses_on_conflict_do_nothing_returning_id(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-1"}])
        result = await repo.insert_inquiry(
            request_id="req-1",
            form_type="demo",
            name="Ada",
            work_email="ada@example.com",
            company="AE",
        )
        assert result == "row-1"
        assert "ON CONFLICT (request_id) DO NOTHING" in db.last_query
        assert "RETURNING id" in db.last_query

    @pytest.mark.asyncio
    async def test_returns_none_on_conflict(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        """No returned row is the dedup signal the route branches on."""
        db.set_rows([])
        assert (
            await repo.insert_inquiry(
                request_id="req-1",
                form_type="demo",
                name="Ada",
                work_email="ada@example.com",
                company="AE",
            )
            is None
        )


class TestTextColumnSanitization:
    """``text`` columns need the same treatment as the jsonb one.

    A NUL in a ``text`` bind is Postgres ``22021 character not in
    repertoire``; a lone surrogate cannot even be UTF-8 encoded, so
    asyncpg raises ``UnicodeEncodeError`` before the wire. Either one
    is a 500 on the store-of-record route.
    """

    @pytest.mark.asyncio
    async def test_strips_nul_from_free_text_columns(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-1"}])
        await repo.insert_inquiry(
            request_id="req-1",
            form_type="demo",
            name="Ada\x00 Lovelace",
            work_email="ada\x00@example.com",
            company="Analytical\x00 Engines",
            systems="epic\x00cerner",
            topic="tri\x00age",
            message="hel\x00lo",
        )
        name, work_email, company, systems, topic, message = db.last_args[2:8]
        assert name == "Ada Lovelace"
        assert work_email == "ada@example.com"
        assert company == "Analytical Engines"
        assert systems == "epiccerner"
        assert topic == "triage"
        assert message == "hello"

    @pytest.mark.asyncio
    async def test_strips_lone_surrogates_from_free_text_columns(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-1"}])
        await repo.insert_inquiry(
            request_id="req-1",
            form_type="demo",
            name="Ada" + chr(0xD800),
            work_email="ada@example.com",
            company="AE",
            systems="epic" + chr(0xD83D),
        )
        assert db.last_args[2] == "Ada"
        assert db.last_args[5] == "epic"
        # Every bound text value must survive a UTF-8 encode — that is
        # the exact step asyncpg performs.
        for value in db.last_args[2:8]:
            if isinstance(value, str):
                value.encode("utf-8")

    @pytest.mark.asyncio
    async def test_preserves_valid_astral_characters(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-1"}])
        await repo.insert_inquiry(
            request_id="req-1",
            form_type="demo",
            name="Ada",
            work_email="ada@example.com",
            company="AE",
            systems="Salesforce 😀 SAP",
        )
        assert db.last_args[5] == "Salesforce 😀 SAP"

    @pytest.mark.asyncio
    async def test_none_values_stay_none(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-1"}])
        await repo.insert_inquiry(
            request_id="req-1",
            form_type="contact",
            name="Ada",
            work_email="ada@example.com",
            company="AE",
        )
        assert db.last_args[5] is None
        assert db.last_args[6] is None
        assert db.last_args[7] is None


class TestGetIdByRequestId:
    @pytest.mark.asyncio
    async def test_returns_existing_id(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-9"}])
        assert await repo.get_id_by_request_id("req-1") == "row-9"
        assert db.last_args == ("req-1",)

    @pytest.mark.asyncio
    async def test_returns_none_when_absent(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([])
        assert await repo.get_id_by_request_id("req-1") is None


class TestReadSideDecoding:
    @pytest.mark.asyncio
    async def test_tolerates_str_context_from_driver(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-1", "context": '{"pagePath": "/x"}'}])
        row = await repo.get("row-1")
        assert row is not None
        assert row["context"] == {"pagePath": "/x"}

    @pytest.mark.asyncio
    async def test_tolerates_dict_context_from_driver(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-1", "context": {"pagePath": "/x"}}])
        row = await repo.get("row-1")
        assert row is not None
        assert row["context"] == {"pagePath": "/x"}


class TestListInquiries:
    @pytest.mark.asyncio
    async def test_orders_newest_first_with_a_total_tiebreak(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        """Two inquiries can share received_at; without the id tiebreak an
        offset page can repeat or skip one of them."""
        db.set_rows([{"total": 7}])
        rows, total = await repo.list_inquiries(limit=3, offset=3)
        assert total == 7
        assert "ORDER BY received_at DESC, id DESC" in db.last_query
        assert "LIMIT %s OFFSET %s" in db.last_query
        assert db.last_args == (3, 3)
        assert len(rows) == 1  # the fake returns the same rows for both queries

    @pytest.mark.asyncio
    async def test_no_filters_emits_no_where_clause(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"total": 0}])
        await repo.list_inquiries()
        count_query = db.queries[0]
        assert "COUNT(*)" in count_query
        assert "WHERE" not in count_query
        assert db.query_args[0] == ()

    @pytest.mark.asyncio
    async def test_status_filter_applies_to_both_queries(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        """A total that ignored the filter would misreport the table."""
        db.set_rows([{"total": 2}])
        await repo.list_inquiries(processing_status="snapshot_done", limit=10, offset=0)
        count_query, page_query = db.queries[0], db.queries[1]
        assert "processing_status = %s" in count_query
        assert "processing_status = %s" in page_query
        assert db.query_args[0] == ("snapshot_done",)
        assert db.query_args[1] == ("snapshot_done", 10, 0)

    @pytest.mark.asyncio
    async def test_both_filters_combine(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"total": 1}])
        await repo.list_inquiries(processing_status="pending", form_type="demo")
        assert "processing_status = %s AND form_type = %s" in db.last_query
        assert db.query_args[1][:2] == ("pending", "demo")

    @pytest.mark.asyncio
    async def test_decodes_context_from_a_json_string(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-1", "context": '{"pagePath": "/x"}', "total": 1}])
        rows, _ = await repo.list_inquiries()
        assert rows[0]["context"] == {"pagePath": "/x"}

    @pytest.mark.asyncio
    async def test_zero_rows_gives_zero_total(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([])
        rows, total = await repo.list_inquiries()
        assert rows == []
        assert total == 0

    @pytest.mark.asyncio
    async def test_list_never_selects_the_snapshot_blob(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        """posthog_snapshot is ~150-250 KB/row; at limit=200 selecting it
        would pull tens of MB and json.loads every one — to compute one
        boolean the database can compute itself."""
        db.set_rows([{"total": 1}])
        await repo.list_inquiries(limit=200)
        page_query = db.queries[1]
        assert "SELECT *" not in page_query
        assert "posthog_snapshot," not in page_query
        assert " posthog_snapshot " not in page_query
        assert "(posthog_snapshot IS NOT NULL) AS has_snapshot" in page_query

    @pytest.mark.asyncio
    async def test_list_resolves_the_recording_flag_in_sql(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        """The table needs ``hasSessionRecording`` but not the blob.

        The ``jsonb_typeof`` guard keeps the result tri-state: a NULL
        snapshot, a snapshot written before the job recorded the flag,
        and a non-boolean value all come back as SQL NULL rather than
        ``false``, and the cast cannot error on a shape we did not write.
        """
        db.set_rows([{"total": 1}])
        await repo.list_inquiries()
        page_query = db.queries[1]
        assert "jsonb_typeof(posthog_snapshot -> 'hasSessionRecording')" in page_query
        assert "(posthog_snapshot ->> 'hasSessionRecording')::boolean" in page_query
        assert "AS has_session_recording" in page_query
        # Still no blob: the guard above must not have smuggled it back.
        assert "SELECT *" not in page_query

    @pytest.mark.asyncio
    async def test_list_selects_the_columns_the_table_renders(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"total": 1}])
        await repo.list_inquiries()
        page_query = db.queries[1]
        for column in (
            "id",
            "request_id",
            "form_type",
            "name",
            "work_email",
            "company",
            "systems",
            "topic",
            "message",
            "context",
            "submitted_at",
            "received_at",
            "posthog_snapshot_at",
            "processing_status",
            "created_at",
        ):
            assert column in page_query, column

    @pytest.mark.asyncio
    async def test_detail_still_selects_everything(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        """The drawer is the one place the snapshot is actually rendered."""
        db.set_rows([{"id": "row-1", "context": "{}"}])
        await repo.get("row-1")
        assert "SELECT * FROM website_inquiries WHERE id = %s" in db.last_query


class TestListPendingForSnapshot:
    @pytest.mark.asyncio
    async def test_filters_on_pending_and_settle_window(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        now = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
        db.set_rows([{"id": "row-1", "context": '{"posthogDistinctId": "abc"}'}])
        rows = await repo.list_pending_for_snapshot(
            older_than=timedelta(minutes=30),
            now=now,
            limit=10,
        )
        assert rows[0]["context"] == {"posthogDistinctId": "abc"}
        assert "posthog_snapshot IS NULL" in db.last_query
        assert "processing_status = 'pending'" in db.last_query
        assert "received_at < %s" in db.last_query
        assert db.last_args == (datetime(2026, 8, 9, 11, 30, tzinfo=UTC), 10)


class TestSetPosthogSnapshot:
    @pytest.mark.asyncio
    async def test_writes_snapshot_as_json_string(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        stamped = datetime(2026, 8, 9, 12, 30, tzinfo=UTC)
        db.set_rows([{"id": "row-1", "context": "{}", "posthog_snapshot": "{}"}])
        await repo.set_posthog_snapshot(
            "row-1",
            processing_status="snapshot_done",
            snapshot={"personEvents": []},
            snapshot_at=stamped,
        )
        assert db.last_args[0] == "snapshot_done"
        assert db.last_args[1] == stamped
        assert isinstance(db.last_args[2], str)
        assert json.loads(db.last_args[2]) == {"personEvents": []}
        assert db.last_args[3] == "row-1"
        assert "posthog_snapshot = %s::jsonb" in db.last_query

    @pytest.mark.asyncio
    async def test_skipped_status_leaves_snapshot_untouched(
        self, repo: WebsiteInquiryRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "row-1", "context": "{}"}])
        await repo.set_posthog_snapshot(
            "row-1",
            processing_status="snapshot_skipped",
            snapshot_at=datetime(2026, 8, 9, 12, 30, tzinfo=UTC),
        )
        assert "posthog_snapshot =" not in db.last_query
        assert db.last_args[0] == "snapshot_skipped"
