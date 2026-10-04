"""Integration tests for the digest export feed (telemetry migration 027).

Opt in with ``TELEMETRY_TEST_DATABASE_URL`` pointing at a TimescaleDB with the
telemetry Alembic tree at head. Digests are written by the real job with the
model mocked (the helpers of ``tests/test_telemetry_session_digest_integration``),
then read back through
:meth:`~neura.db.repositories.telemetry_session_digest_repo.TelemetrySessionDigestRepository.export_page`:
the triggers' change stamps and tombstones, the keyset, the settle horizon,
the re-scrub / orphan / purge paths reaching the feed, and the write bounds
the settle window is sized over.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
import pytest_asyncio

import neura.telemetry.session_digest_derivation as sdd
from neura.db.repositories.telemetry_repo import TelemetryEventRepository
from neura.db.repositories.telemetry_session_digest_repo import TelemetrySessionDigestRepository
from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.session_text_derivation import bound_write_transaction
from neura.telemetry.session_text_derivation import run_backfill as project_all
from tests.test_telemetry_repo import _DatabasePoolAdapter
from tests.test_telemetry_session_digest_integration import (
    FakeClient,
    answer,
    human_family,
    run,
)
from tests.test_telemetry_session_text_integration import GHP, _Seeder, c_user, m

_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)


def _dsn() -> str:
    assert _DSN is not None
    return _DSN.replace("postgresql+asyncpg://", "postgresql://", 1)


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    c = await asyncpg.connect(_dsn())
    try:
        await c.execute(
            "TRUNCATE telemetry_sessions, telemetry_devices, telemetry_productivity_state, "
            "telemetry_session_edges, telemetry_session_digest_tombstones CASCADE"
        )
        yield c
    finally:
        await c.close()


@pytest_asyncio.fixture
async def repo(conn: asyncpg.Connection) -> AsyncIterator[TelemetrySessionDigestRepository]:
    pool = await asyncpg.create_pool(dsn=_dsn(), min_size=1, max_size=2)
    try:
        yield TelemetrySessionDigestRepository(_DatabasePoolAdapter(pool))  # type: ignore[arg-type]
    finally:
        await pool.close()


async def _page(repo: TelemetrySessionDigestRepository, **kw: Any) -> Any:
    kw.setdefault("after", None)
    kw.setdefault("limit", 50)
    kw.setdefault("settle_seconds", 0)
    return await repo.export_page(**kw)


def _key(item: dict[str, Any]) -> tuple[Any, str]:
    return item["changed_at"], str(item["family_root_session_id"])


async def _two_digested_families(conn: asyncpg.Connection) -> tuple[str, str]:
    seed = _Seeder(conn)
    first, _ = await human_family(seed)
    second, _ = await human_family(seed, prompt="Another family")
    await project_all(conn)
    stats = await run(conn, FakeClient())
    assert stats["digested"] == 2
    return first, second


async def test_writes_stamp_changed_at_and_a_delete_leaves_a_tombstone(
    conn: asyncpg.Connection,
) -> None:
    first, second = await _two_digested_families(conn)
    stamp = "SELECT changed_at, generated_at FROM telemetry_session_digests "
    stamp += "WHERE family_root_session_id = $1::uuid"
    before = await conn.fetchrow(stamp, first)
    assert before["changed_at"] >= before["generated_at"]

    # Any rewrite moves the stamp, not generated_at (that is the model's time).
    await conn.execute(
        "UPDATE telemetry_session_digests SET redaction_version = '0' "
        "WHERE family_root_session_id = $1::uuid",
        first,
    )
    after = await conn.fetchrow(stamp, first)
    assert after["changed_at"] > before["changed_at"]
    assert after["generated_at"] == before["generated_at"]

    await conn.execute(
        "DELETE FROM telemetry_session_digests WHERE family_root_session_id = $1::uuid", second
    )
    tomb = await conn.fetchval(
        "SELECT deleted_at FROM telemetry_session_digest_tombstones "
        "WHERE family_root_session_id = $1::uuid",
        second,
    )
    assert tomb is not None and tomb > after["changed_at"]


async def test_export_pages_in_change_order_behind_the_settle_horizon(
    conn: asyncpg.Connection, repo: TelemetrySessionDigestRepository
) -> None:
    first, second = await _two_digested_families(conn)

    # Just written: inside the settle window, nothing is served yet.
    fresh = await _page(repo, settle_seconds=300)
    assert fresh.items == [] and fresh.has_more is False

    whole = await _page(repo)
    assert [i["kind"] for i in whole.items] == ["digest", "digest"]
    assert {i["family_root_session_id"] for i in whole.items} == {first, second}
    assert whole.items == sorted(whole.items, key=_key)
    assert whole.has_more is False
    item = whole.items[0]
    assert item["title"] == "Fix the stale alembic head in neura"
    # JSON columns are decoded; the change stamp rides along.
    assert isinstance(item["decisions"], list) and isinstance(item["artifacts"], dict)
    assert item["changed_at"] <= whole.horizon

    # One at a time through the keyset gives the same sequence.
    one = await _page(repo, limit=1)
    assert one.has_more is True and one.items == whole.items[:1]
    two = await _page(repo, limit=1, after=_key(one.items[0]))
    assert two.has_more is False and two.items == whole.items[1:]
    assert (await _page(repo, after=_key(two.items[0]))).items == []


async def test_rescrubs_and_orphans_reach_the_feed(
    conn: asyncpg.Connection, repo: TelemetrySessionDigestRepository
) -> None:
    first, second = await _two_digested_families(conn)
    caught_up = await _page(repo)
    cursor = _key(caught_up.items[-1])

    # A digest stored under an older redactor, holding what the current one removes.
    await conn.execute(
        "UPDATE telemetry_session_digests SET redaction_version = '0', title = $2, "
        "gotchas = $3::jsonb WHERE family_root_session_id = $1::uuid",
        first,
        f"Leaked {GHP}",
        json.dumps([{"symptom": GHP, "cause": "", "fix": ""}]),
    )
    # Before the job re-scrubs it, the feed already serves it redacted.
    pending = await _page(repo, after=cursor)
    assert [i["family_root_session_id"] for i in pending.items] == [first]
    assert GHP not in json.dumps(pending.items[0], default=str)

    # The other family's root became somebody's child: the job drops its digest.
    await conn.execute(
        "UPDATE telemetry_session_text_state SET family_root_session_id = $2::uuid "
        "WHERE session_id = $1::uuid",
        second,
        first,
    )
    stats = await sdd.run_upkeep(conn)
    assert stats["rescrubbed"] == 1 and stats["orphaned_deleted"] == 1

    changes = await _page(repo, after=cursor)
    by_root = {i["family_root_session_id"]: i for i in changes.items}
    assert set(by_root) == {first, second}
    assert by_root[first]["kind"] == "digest"
    assert by_root[first]["redaction_version"] == REDACTION_VERSION
    assert GHP not in by_root[first]["title"]
    assert by_root[second] == {
        "family_root_session_id": second,
        "changed_at": by_root[second]["changed_at"],
        "kind": "deleted",
    }
    assert changes.items == sorted(changes.items, key=_key)


async def test_a_digest_written_again_clears_its_tombstone(
    conn: asyncpg.Connection, repo: TelemetrySessionDigestRepository
) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    await run(conn, FakeClient())
    await conn.execute(
        "DELETE FROM telemetry_session_digests WHERE family_root_session_id = $1::uuid", root
    )
    assert [i["kind"] for i in (await _page(repo)).items] == ["deleted"]

    # New activity makes the family eligible again; the job writes a fresh digest.
    await seed.event(root, "user_message", m(30), c_user("Also add a CI guard"))
    await project_all(conn)
    await run(conn, FakeClient(answer(title="Second pass")))

    items = (await _page(repo)).items
    assert [(i["kind"], i["family_root_session_id"]) for i in items] == [("digest", root)]
    assert items[0]["title"] == "Second pass"
    assert (
        await conn.fetchval(
            "SELECT count(*) FROM telemetry_session_digest_tombstones "
            "WHERE family_root_session_id = $1::uuid",
            root,
        )
        == 0
    )


async def test_a_keyset_walk_over_digests_and_tombstones_matches_the_whole_page(
    conn: asyncpg.Connection, repo: TelemetrySessionDigestRepository
) -> None:
    """One item per page across both tables: every page boundary is a merge boundary."""
    seed = _Seeder(conn)
    a, _ = await human_family(seed)
    b, _ = await human_family(seed, prompt="Second family")
    c, _ = await human_family(seed, prompt="Third family")
    await project_all(conn)
    assert (await run(conn, FakeClient()))["digested"] == 3
    # Digest A, then tombstone B, then a rewrite of C: digests and tombstones interleave.
    await conn.execute(
        "DELETE FROM telemetry_session_digests WHERE family_root_session_id = $1::uuid", b
    )
    await conn.execute(
        "UPDATE telemetry_session_digests SET title = 'Rewritten' "
        "WHERE family_root_session_id = $1::uuid",
        c,
    )

    whole = await _page(repo)
    assert [(i["kind"], i["family_root_session_id"]) for i in whole.items] == [
        ("digest", a),
        ("deleted", b),
        ("digest", c),
    ]
    assert whole.has_more is False

    walked: list[dict[str, Any]] = []
    flags: list[bool] = []
    after = None
    while True:
        page = await _page(repo, limit=1, after=after)
        if not page.items:
            break
        walked += page.items
        flags.append(page.has_more)
        after = _key(page.items[-1])
    assert walked == whole.items
    assert flags == [True, True, False]

    # Two per page: the second page starts mid-merge and still lines up.
    first = await _page(repo, limit=2)
    second = await _page(repo, limit=2, after=_key(first.items[-1]))
    assert (first.has_more, second.has_more) == (True, False)
    assert first.items + second.items == whole.items


async def test_the_substrate_purge_tombstones_every_digest(
    conn: asyncpg.Connection, repo: TelemetrySessionDigestRepository
) -> None:
    """``TRUNCATE … CASCADE`` fires no row trigger; the statement trigger covers it."""
    first, second = await _two_digested_families(conn)
    cursor = _key((await _page(repo)).items[-1])

    pool = await asyncpg.create_pool(dsn=_dsn(), min_size=1, max_size=1)
    try:
        await TelemetryEventRepository(_DatabasePoolAdapter(pool)).purge_substrate()  # type: ignore[arg-type]
    finally:
        await pool.close()

    assert await conn.fetchval("SELECT count(*) FROM telemetry_session_digests") == 0
    # Both families come back as deletions after the cursor the collector held.
    changes = await _page(repo, after=cursor)
    assert {i["family_root_session_id"] for i in changes.items} == {first, second}
    assert all(i["kind"] == "deleted" for i in changes.items)
    assert changes.items == sorted(changes.items, key=_key)


async def test_digest_writes_are_bounded_while_idle_in_the_transaction(
    conn: asyncpg.Connection,
) -> None:
    """The settle window is sized over these bounds; ``statement_timeout`` alone is not one."""
    async with conn.transaction():
        await bound_write_transaction(conn)
        shown = {
            name: await conn.fetchval(f"SHOW {name}")
            for name in ("lock_timeout", "statement_timeout", "idle_in_transaction_session_timeout")
        }
    assert shown == {
        "lock_timeout": "2s",
        "statement_timeout": "30s",
        "idle_in_transaction_session_timeout": "1min",
    }
    # SET LOCAL: the connection's own settings come back after the transaction.
    assert await conn.fetchval("SHOW idle_in_transaction_session_timeout") == "0"
