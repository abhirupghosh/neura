"""Tests for :class:`neura.db.repositories.document_repo.DocumentRepository`.

Two layers:

* **Pure helpers** -- ``generate_share_token`` entropy/length/uniqueness and
  ``_decode`` JSONB-metadata coercion -- need no DB.
* **CRUD over a fake pool** -- a recording ``FakeDatabasePool`` asserts the SQL
  + params each method emits without a live Postgres (the production translator
  is exercised by the live-DSN integration suite at the bottom, which skips when
  no DSN is exported).
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from neura.db.repositories.document_repo import (
    DocumentRepository,
    _decode,
    _json_or_default,
    generate_share_token,
)

# ---------------------------------------------------------------------------
# Pure helpers (no DB)
# ---------------------------------------------------------------------------


class TestGenerateShareToken:
    def test_returns_nonempty_url_safe_string(self) -> None:
        token = generate_share_token()
        assert token
        # token_urlsafe(16) -> 22 chars, URL-safe alphabet only.
        assert all(c.isalnum() or c in "-_" for c in token)

    def test_length_is_stable(self) -> None:
        assert len(generate_share_token()) == 22

    def test_tokens_are_unique(self) -> None:
        tokens = {generate_share_token() for _ in range(1000)}
        assert len(tokens) == 1000


class TestDecode:
    def test_json_string_metadata_parsed_to_dict(self) -> None:
        row = _decode({"metadata": json.dumps({"k": "v"})})
        assert row["metadata"] == {"k": "v"}

    def test_none_metadata_becomes_empty_dict(self) -> None:
        assert _decode({"metadata": None})["metadata"] == {}

    def test_dict_metadata_passthrough(self) -> None:
        row = _decode({"metadata": {"already": True}})
        assert row["metadata"] == {"already": True}

    def test_invalid_json_string_becomes_empty_dict(self) -> None:
        assert _decode({"metadata": "{not json"})["metadata"] == {}

    def test_uuid_id_stringified(self) -> None:
        # Regression (caught by live E2E): asyncpg returns the UUID PK as a
        # uuid.UUID, but DocumentResponse.id is a str — _decode must stringify.
        doc_id = uuid.uuid4()
        row = _decode({"id": doc_id, "metadata": None})
        assert row["id"] == str(doc_id)
        assert isinstance(row["id"], str)

    def test_str_id_passthrough(self) -> None:
        assert _decode({"id": "abc", "metadata": None})["id"] == "abc"

    def test_json_or_default_none(self) -> None:
        assert _json_or_default(None) == "{}"

    def test_json_or_default_dict(self) -> None:
        assert json.loads(_json_or_default({"a": 1})) == {"a": 1}


# ---------------------------------------------------------------------------
# CRUD over a recording fake pool
# ---------------------------------------------------------------------------


class FakeDatabasePool:
    """Records every query/args and returns programmed rows in order."""

    dialect = "postgres"

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []
        self._responses: list[list[dict]] = []

    def queue(self, rows: list[dict]) -> None:
        self._responses.append(rows)

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.calls.append((query, args))
        if self._responses:
            return self._responses.pop(0)
        return []


def _row(**overrides: Any) -> dict:
    base = {
        "id": str(uuid.uuid4()),
        "project_id": "proj-1",
        "owner_user_id": "user-1",
        "repo_full_name": None,
        "name": "Doc",
        "doc_type": "markdown",
        "visibility": "project",
        "share_token": "tok",
        "storage_key": "documents/proj-1/abc/doc.md",
        "content_type": "text/markdown; charset=utf-8",
        "size_bytes": 10,
        "checksum_sha256": "deadbeef",
        "metadata": {},
        "created_at": None,
        "updated_at": None,
    }
    base.update(overrides)
    return base


class TestCreate:
    async def test_insert_then_read_back(self) -> None:
        pool = FakeDatabasePool()
        # create() issues an INSERT (no rows) then get() reads back.
        pool.queue([])  # INSERT
        pool.queue([_row(name="Created")])  # get()
        repo = DocumentRepository(pool)  # type: ignore[arg-type]

        row = await repo.create(
            project_id="proj-1",
            owner_user_id="user-1",
            name="Created",
            doc_type="markdown",
            storage_key="documents/proj-1/abc/doc.md",
            content_type="text/markdown; charset=utf-8",
            size_bytes=10,
            checksum_sha256="deadbeef",
        )
        assert row["name"] == "Created"
        # First call is the INSERT into documents.
        insert_sql, insert_args = pool.calls[0]
        assert "INSERT INTO documents" in insert_sql
        assert "%s::jsonb" in insert_sql
        # id + share_token are minted in Python (args[0] is a uuid, share_token present).
        assert uuid.UUID(insert_args[0])
        assert insert_args[7]  # share_token position
        # metadata defaults to "{}" json.
        assert insert_args[-1] == "{}"

    async def test_create_falls_back_when_readback_empty(self) -> None:
        pool = FakeDatabasePool()
        pool.queue([])  # INSERT
        pool.queue([])  # get() returns nothing
        repo = DocumentRepository(pool)  # type: ignore[arg-type]
        row = await repo.create(
            project_id="p",
            owner_user_id="u",
            name="n",
            doc_type="html",
            storage_key="k",
            content_type="text/html; charset=utf-8",
            size_bytes=1,
            checksum_sha256=None,
        )
        # Fallback dict still carries id + share_token for the caller.
        assert "id" in row
        assert "share_token" in row


class TestGet:
    async def test_get_decodes_metadata(self) -> None:
        pool = FakeDatabasePool()
        pool.queue([_row(metadata=json.dumps({"a": 1}))])
        repo = DocumentRepository(pool)  # type: ignore[arg-type]
        row = await repo.get("doc-1")
        assert row is not None
        assert row["metadata"] == {"a": 1}
        sql, args = pool.calls[0]
        assert "WHERE id = %s" in sql
        assert args == ("doc-1",)

    async def test_get_returns_none_when_absent(self) -> None:
        pool = FakeDatabasePool()
        pool.queue([])
        repo = DocumentRepository(pool)  # type: ignore[arg-type]
        assert await repo.get("missing") is None


class TestGetByShareToken:
    async def test_queries_by_token(self) -> None:
        pool = FakeDatabasePool()
        pool.queue([_row(share_token="abc")])
        repo = DocumentRepository(pool)  # type: ignore[arg-type]
        row = await repo.get_by_share_token("abc")
        assert row is not None
        sql, args = pool.calls[0]
        assert "WHERE share_token = %s" in sql
        assert args == ("abc",)

    async def test_missing_token_returns_none(self) -> None:
        pool = FakeDatabasePool()
        pool.queue([])
        repo = DocumentRepository(pool)  # type: ignore[arg-type]
        assert await repo.get_by_share_token("nope") is None


class TestListForProject:
    async def test_orders_by_created_desc_and_decodes(self) -> None:
        pool = FakeDatabasePool()
        pool.queue([_row(name="a", metadata=None), _row(name="b", metadata=None)])
        repo = DocumentRepository(pool)  # type: ignore[arg-type]
        rows = await repo.list_for_project("proj-1")
        assert [r["name"] for r in rows] == ["a", "b"]
        assert all(r["metadata"] == {} for r in rows)
        sql, args = pool.calls[0]
        assert "WHERE project_id = %s" in sql
        assert "ORDER BY created_at DESC" in sql
        assert args == ("proj-1",)


class TestUpdateMeta:
    async def test_patches_only_supplied_fields(self) -> None:
        pool = FakeDatabasePool()
        pool.queue([])  # UPDATE
        pool.queue([_row(name="New")])  # get()
        repo = DocumentRepository(pool)  # type: ignore[arg-type]
        await repo.update_meta("doc-1", name="New", visibility="public")
        update_sql, update_args = pool.calls[0]
        assert update_sql.startswith("UPDATE documents SET ")
        assert "name = %s" in update_sql
        assert "visibility = %s" in update_sql
        assert "repo_full_name" not in update_sql
        # params: name, visibility, then the doc id last.
        assert update_args == ("New", "public", "doc-1")

    async def test_repo_full_name_set_flag_writes_null(self) -> None:
        pool = FakeDatabasePool()
        pool.queue([])  # UPDATE
        pool.queue([_row()])  # get()
        repo = DocumentRepository(pool)  # type: ignore[arg-type]
        await repo.update_meta("doc-1", repo_full_name=None, repo_full_name_set=True)
        update_sql, update_args = pool.calls[0]
        assert "repo_full_name = %s" in update_sql
        assert update_args == (None, "doc-1")

    async def test_no_fields_skips_update_and_reads(self) -> None:
        pool = FakeDatabasePool()
        pool.queue([_row(name="unchanged")])  # only get()
        repo = DocumentRepository(pool)  # type: ignore[arg-type]
        row = await repo.update_meta("doc-1")
        assert row is not None and row["name"] == "unchanged"
        # Exactly one call -- the readback; no UPDATE issued.
        assert len(pool.calls) == 1
        assert pool.calls[0][0].startswith("SELECT")


class TestDelete:
    async def test_delete_emits_delete_sql(self) -> None:
        pool = FakeDatabasePool()
        pool.queue([])
        repo = DocumentRepository(pool)  # type: ignore[arg-type]
        await repo.delete("doc-1")
        sql, args = pool.calls[0]
        assert sql == "DELETE FROM documents WHERE id = %s"
        assert args == ("doc-1",)


# ---------------------------------------------------------------------------
# Live-DSN integration (skips without a Postgres DSN) -- mirrors test_todo_repo.
# ---------------------------------------------------------------------------


def _resolve_test_dsn() -> str | None:
    for key in (
        "DOCUMENTS_TEST_DATABASE_URL",
        "TODO_TEST_DATABASE_URL",
        "CODE_SESSION_TEST_DATABASE_URL",
        "AGENT_WORKBENCH_TEST_DATABASE_URL",
        "AGENT_WORKBENCH_DATABASE_URL",
        "DESIGN_SYSTEM_DATABASE_URL",
    ):
        v = os.environ.get(key)
        if v:
            return v
    return None


_DSN = _resolve_test_dsn()

_BOOTSTRAP_SQL = """
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS public.documents (
    id              UUID PRIMARY KEY,
    project_id      VARCHAR(64) NOT NULL,
    owner_user_id   VARCHAR(64) NOT NULL,
    repo_full_name  TEXT,
    name            TEXT NOT NULL,
    doc_type        TEXT NOT NULL,
    visibility      TEXT NOT NULL DEFAULT 'project',
    share_token     TEXT NOT NULL UNIQUE,
    storage_key     TEXT NOT NULL UNIQUE,
    content_type    TEXT NOT NULL,
    size_bytes      BIGINT NOT NULL,
    checksum_sha256 TEXT,
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


@pytest.fixture()
def _dsn_guard() -> None:
    if _DSN is None:
        pytest.skip(
            "document repo integration tests require a Postgres DSN "
            "(DOCUMENTS_TEST_DATABASE_URL or a shared test DSN)."
        )


@pytest.fixture()
async def live_repo(_dsn_guard: None) -> AsyncIterator[DocumentRepository]:
    import asyncpg

    from neura.db.connection import translate_placeholders

    async def _register_codecs(conn: Any) -> None:
        await conn.set_type_codec(
            "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
        )

    class _Adapter:
        dialect = "postgres"

        def __init__(self, raw: Any) -> None:
            self._raw = raw

        @property
        def pool(self) -> Any:
            return self._raw

        async def execute(self, query: str, args: tuple = ()) -> list[dict]:
            pg_query = translate_placeholders(query, len(args))
            async with self._raw.acquire() as conn:
                rows = await conn.fetch(pg_query, *args)
                return [dict(r) for r in rows]

    assert _DSN is not None
    pool = await asyncpg.create_pool(dsn=_DSN, min_size=1, max_size=2, init=_register_codecs)
    try:
        async with pool.acquire() as conn:
            await conn.execute(_BOOTSTRAP_SQL)
            await conn.execute("TRUNCATE public.documents")
        yield DocumentRepository(_Adapter(pool))  # type: ignore[arg-type]
    finally:
        try:
            async with pool.acquire() as conn:
                await conn.execute("TRUNCATE public.documents")
        finally:
            await pool.close()


class TestLiveCrud:
    async def test_create_get_list_update_delete_roundtrip(
        self, live_repo: DocumentRepository
    ) -> None:
        created = await live_repo.create(
            project_id="proj-live",
            owner_user_id="user-live",
            name="Live Doc",
            doc_type="markdown",
            storage_key=f"documents/proj-live/{uuid.uuid4().hex}/live.md",
            content_type="text/markdown; charset=utf-8",
            size_bytes=42,
            checksum_sha256="abc123",
            metadata={"k": "v"},
        )
        doc_id = created["id"]
        assert created["name"] == "Live Doc"
        assert created["metadata"] == {"k": "v"}

        fetched = await live_repo.get(doc_id)
        assert fetched is not None and fetched["share_token"] == created["share_token"]

        by_token = await live_repo.get_by_share_token(created["share_token"])
        assert by_token is not None and by_token["id"] == doc_id

        listed = await live_repo.list_for_project("proj-live")
        assert [d["id"] for d in listed] == [doc_id]

        updated = await live_repo.update_meta(doc_id, name="Renamed", visibility="public")
        assert updated is not None
        assert updated["name"] == "Renamed"
        assert updated["visibility"] == "public"

        await live_repo.delete(doc_id)
        assert await live_repo.get(doc_id) is None

    async def test_share_tokens_unique_across_inserts(self, live_repo: DocumentRepository) -> None:
        tokens = set()
        for i in range(5):
            row = await live_repo.create(
                project_id="p",
                owner_user_id="u",
                name=f"d{i}",
                doc_type="markdown",
                storage_key=f"documents/p/{uuid.uuid4().hex}/d.md",
                content_type="text/markdown; charset=utf-8",
                size_bytes=1,
                checksum_sha256=None,
            )
            tokens.add(row["share_token"])
        assert len(tokens) == 5
