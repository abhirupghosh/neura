"""Contracts shared by digest and attribution family readers."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from neura.telemetry import repo_attribution_derivation as rad
from neura.telemetry import session_digest_derivation as sdd
from neura.telemetry import session_family_read as reads


class Connection:
    def __init__(self):
        self.scopes = []
        self.execute = AsyncMock()
        self.fetch = AsyncMock()
        self.fetchval = AsyncMock()

    @asynccontextmanager
    async def transaction(self, **kwargs):
        self.scopes.append(kwargs)
        try:
            yield
        finally:
            self.scopes.append("closed")


def row(seq):
    return {
        "session_id": "root" if seq % 2 == 0 else "child",
        "seq": seq,
        "speaker": "human",
        "occurred_at": datetime(2026, 10, 1, tzinfo=UTC),
        "text": f"step {seq}",
    }


@pytest.mark.parametrize(
    "total,expected,gap",
    [(0, [], (0, None)), (4, [0, 1, 2, 3], (0, None)), (10, [0, 1, 8, 9], (6, 2))],
)
async def test_window_preserves_order_boundaries_and_omissions(monkeypatch, total, expected, gap):
    monkeypatch.setattr(reads, "MAX_FAMILY_UNITS", 4)
    conn = Connection()
    if total > 4:
        conn.fetch.side_effect = [[row(0), row(1)], [row(9), row(8)]]
    else:
        conn.fetch.return_value = [row(i) for i in range(total)]
    window = await reads.load_units(conn, "root", total)
    assert isinstance(window.units, tuple)
    assert [u.seq for u in window.units] == expected
    assert [u.is_root for u in window.units] == [i % 2 == 0 for i in expected]
    assert (window.unloaded, window.unloaded_at) == gap
    for call in conn.fetch.call_args_list:
        sql, root, *limit = call.args
        assert root == "root"
        assert "length(t.text) > 6000" in sql
        assert "left(t.text, 4000)" in sql and "right(t.text, 2000)" in sql
        assert limit == ([2] if total > 4 else [])
    if total > 4:
        assert (
            "ORDER BY t.occurred_at DESC, t.session_id DESC, t.seq DESC, t.unit_index DESC"
            in conn.fetch.call_args.args[0]
        )
    else:
        assert (
            "ORDER BY t.occurred_at, t.session_id, t.seq, t.unit_index"
            in conn.fetch.call_args.args[0]
        )
    assert conn.scopes == []  # The consumer owns the encompassing read scope.


async def test_read_scope_bounds_statements_and_propagates_failure():
    conn = Connection()
    with pytest.raises(RuntimeError, match="cancelled"):
        async with reads.bounded_read(conn):
            conn.execute.assert_awaited_once_with("SET LOCAL statement_timeout = '60s'")
            raise RuntimeError("cancelled")
    assert conn.scopes == [{"readonly": True}, "closed"]


async def test_catch_up_preserves_candidate_identity_and_order():
    conn = Connection()
    assert await reads.filter_caught_up(conn, []) == []
    conn.fetch.assert_not_awaited()
    assert conn.scopes == []
    candidates = [SimpleNamespace(root_id=root) for root in ("ready", "behind", "missing", "ready")]
    conn.fetch.return_value = [
        {"root": "ready", "caught_up": True},
        {"root": "behind", "caught_up": False},
    ]
    result = await reads.filter_caught_up(conn, candidates)
    assert len(result) == 2 and result[0] is candidates[0] and result[1] is candidates[3]
    assert conn.fetch.call_args.args[1] == [c.root_id for c in candidates]
    assert "bool_and(st.projected_seq >= " in conn.fetch.call_args.args[0]
    assert conn.scopes == [{"readonly": True}, "closed"]
    for valid in (None, False, True):
        conn.fetchval.return_value = valid
        assert await reads.family_index_ready(conn) is (valid is True)


@pytest.mark.parametrize("loader", [sdd.load_family, rad.load_evidence])
async def test_missing_root_short_circuits_both_consumers(loader):
    conn = Connection()
    conn.fetchval.return_value = datetime(2026, 10, 1, tzinfo=UTC)
    conn.fetch.return_value = []
    assert await loader(conn, "root") is None
    conn.fetch.assert_awaited_once()
    assert conn.scopes == [{"readonly": True}, "closed"]
