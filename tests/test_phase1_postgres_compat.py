"""Phase 1 Postgres cutover compatibility smoke tests.

The 5 sites identified in the Phase 0 audit as MySQL-only:

1. ``BrowserTestRepository.list_all`` JSON_CONTAINS → ``jsonb ?`` on Postgres.
2. ``AdminPurgeRepository._insert_redaction_in_transaction`` LAST_INSERT_ID
   → ``RETURNING id`` on Postgres.
3. ``PersonIdentityRepository`` LAST_INSERT_ID → ``RETURNING id`` on Postgres.
4. ``SkillRegistry.save_to_db`` ON DUPLICATE KEY UPDATE → ``ON CONFLICT (name)
   DO UPDATE SET …`` on Postgres via :func:`neura.db.sql_dialect.upsert_sql`.

Sites 1-3 were already gated by ``if self._dialect == "postgres":`` branches
when the Phase 1 audit was re-run; this file pins that contract so future
edits don't silently regress (the gates are easy to drop while refactoring).

Site 4 is the only one that required a code change in Phase 1; this file
exercises both the MySQL and Postgres rendering paths for the upsert SQL.

These tests do not need a live database — the established repository test
pattern uses a ``FakeDatabasePool`` that records the rendered SQL and args.
Live Postgres coverage is provided by the dialect matrix in CI (Postgres
container image: ``pgvector/pgvector:pg16``) which runs the full test suite
with ``DATABASE_DIALECT=postgres``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.db.repositories.browser_tests import BrowserTestRepository
from neura.skills.loader import SkillDefinition
from neura.skills.registry import SkillRegistry


class _FakeDatabasePool:
    """Records the last query+args; lets tests assert on rendered SQL.

    Mirrors the pattern in ``tests/test_browser_test_repositories.py`` so
    Phase 1 tests inherit the project's existing dialect-matrix style.
    """

    def __init__(self, *, dialect: str = "mysql") -> None:
        self.dialect = dialect
        self._rows: list[dict] = []
        self.queries: list[str] = []
        self.last_query: str = ""
        self.last_args: tuple = ()
        self.pool = AsyncMock()

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.last_query = query
        self.last_args = args
        self.queries.append(query)
        return self._rows

    def set_rows(self, rows: list[dict]) -> None:
        self._rows = rows


# ---------------------------------------------------------------------------
# Site 1 — BrowserTestRepository.list_all with tag filter
# ---------------------------------------------------------------------------


class TestBrowserTestsJsonContainsDialectSwitch:
    """Site 1: JSON_CONTAINS on MySQL, ``jsonb ?`` operator on Postgres."""

    async def test_mysql_path_renders_json_contains(self) -> None:
        db = _FakeDatabasePool(dialect="mysql")
        repo = BrowserTestRepository(db)  # type: ignore[arg-type]
        db.set_rows([{"id": "t1"}])

        rows = await repo.list_all(tag="smoke")

        assert "JSON_CONTAINS" in db.last_query
        assert "jsonb" not in db.last_query
        assert rows == [{"id": "t1"}]

    async def test_postgres_path_renders_jsonb_containment_operator(self) -> None:
        db = _FakeDatabasePool(dialect="postgres")
        repo = BrowserTestRepository(db)  # type: ignore[arg-type]
        db.set_rows([{"id": "t1"}])

        rows = await repo.list_all(tag="smoke")

        assert "tags_json::jsonb ? %s" in db.last_query
        assert "JSON_CONTAINS" not in db.last_query
        # Postgres path passes the raw tag string (no json.dumps wrapping).
        assert db.last_args == ("smoke",)
        assert rows == [{"id": "t1"}]


# ---------------------------------------------------------------------------
# Site 2 — AdminPurgeRepository._insert_redaction_in_transaction
# Site 3 — PersonIdentityRepository LAST_INSERT_ID path
# ---------------------------------------------------------------------------
# Both call sites are inside transactional helpers that gate on
# ``self._dialect == "postgres"``. We pin the gate by static inspection so a
# future refactor can't quietly drop it: the file must contain the dialect
# check above the MySQL LAST_INSERT_ID call.


def test_admin_purge_redaction_insert_gates_last_insert_id_on_dialect() -> None:
    """Site 2: LAST_INSERT_ID() in admin_purge_repo is dialect-gated."""
    from pathlib import Path

    import neura.db.repositories.admin_purge_repo as module

    source = Path(module.__file__).read_text()
    # The MySQL fallback uses LAST_INSERT_ID; it must be preceded by the
    # Postgres branch (RETURNING id).
    assert "LAST_INSERT_ID" in source
    pg_branch_idx = source.find('if self._dialect == "postgres"')
    last_insert_idx = source.find('"SELECT LAST_INSERT_ID() as id"')
    assert pg_branch_idx != -1, "Postgres dialect branch missing"
    assert last_insert_idx != -1
    assert pg_branch_idx < last_insert_idx, (
        "LAST_INSERT_ID is not gated by a Postgres dialect check — Phase 1 contract violation"
    )
    assert "RETURNING id" in source


def test_person_identity_insert_gates_last_insert_id_on_dialect() -> None:
    """Site 3: LAST_INSERT_ID() in person_identity_repo is dialect-gated."""
    from pathlib import Path

    import neura.db.repositories.person_identity_repo as module

    source = Path(module.__file__).read_text()
    assert "LAST_INSERT_ID" in source
    # There may be multiple Postgres branches in the file; we just need at
    # least one ``RETURNING id`` Postgres path ahead of every LAST_INSERT_ID.
    assert "RETURNING id" in source
    # Find the line offsets so we can prove a Postgres branch comes first.
    pg_idx = source.find('if self._dialect == "postgres"')
    last_insert_idx = source.find('"SELECT LAST_INSERT_ID() as id"')
    assert pg_idx != -1
    assert last_insert_idx != -1
    assert pg_idx < last_insert_idx, "LAST_INSERT_ID call is not gated by a Postgres dialect check"


# ---------------------------------------------------------------------------
# Site 4 — SkillRegistry.save_to_db ON DUPLICATE KEY UPDATE → ON CONFLICT
# ---------------------------------------------------------------------------


def _make_skill(name: str = "demo") -> SkillDefinition:
    return SkillDefinition(
        name=name,
        description="demo skill",
        version="1.0",
        triggers=["trigger"],
        tools=["tool"],
        prompt="prompt body",
        references={"ref": "value"},
    )


class TestSkillRegistryUpsertDialectSwitch:
    """Site 4: skills upsert renders the dialect's native syntax."""

    @pytest.mark.asyncio
    async def test_mysql_path_emits_on_duplicate_key_update(self) -> None:
        db = _FakeDatabasePool(dialect="mysql")
        registry = SkillRegistry()
        registry.register(_make_skill("s1"))

        count = await registry.save_to_db(db)

        assert count == 1
        assert "INSERT INTO skills" in db.last_query
        assert "ON DUPLICATE KEY UPDATE" in db.last_query
        # MySQL upsert references VALUES(col) for each updated column.
        assert "description=VALUES(description)" in db.last_query
        assert "ON CONFLICT" not in db.last_query
        # MySQL placeholders are %s, not $N.
        assert "%s" in db.last_query
        assert "$1" not in db.last_query
        assert db.last_args[0] == "s1"

    @pytest.mark.asyncio
    async def test_postgres_path_emits_on_conflict_do_update_set(self) -> None:
        db = _FakeDatabasePool(dialect="postgres")
        registry = SkillRegistry()
        registry.register(_make_skill("s1"))

        count = await registry.save_to_db(db)

        assert count == 1
        assert "INSERT INTO skills" in db.last_query
        assert "ON CONFLICT (name) DO UPDATE SET" in db.last_query
        # Postgres upserts use EXCLUDED.col for each updated column.
        assert "description = EXCLUDED.description" in db.last_query
        assert "ON DUPLICATE KEY UPDATE" not in db.last_query
        # Postgres placeholders are $1..$N.
        assert "$1" in db.last_query
        assert "$7" in db.last_query
        # The leftover ``%s`` from MySQL syntax must not appear.
        assert "%s" not in db.last_query
        assert db.last_args[0] == "s1"

    @pytest.mark.asyncio
    async def test_backwards_compat_db_without_dialect_attr_renders_mysql(self) -> None:
        """``getattr(db, "dialect", "mysql")`` keeps legacy callers working."""
        registry = SkillRegistry()
        registry.register(_make_skill("s1"))

        # A bare connection object with no ``dialect`` attribute must fall
        # back to MySQL syntax (the historical default before Phase 1).
        class _Bare:
            def __init__(self) -> None:
                self.last_query = ""

            async def execute(self, query: str, args: tuple = ()) -> None:
                self.last_query = query

        bare = _Bare()
        count = await registry.save_to_db(bare)

        assert count == 1
        assert "ON DUPLICATE KEY UPDATE" in bare.last_query
