"""One-shot cutover with natural-key remapping for the NEURA-646 race.

When a session in source has the same (user_id, tool, external_session_id)
as a session already in target (because the daemon shipped to /api/telemetry/events
after the cutover redeploy), the target keeps its own UUID. Events in source
referencing the source UUID must be remapped to the target UUID before insert.

Process:
  1. devices: insert with ON CONFLICT DO NOTHING (no UUIDs referenced by events)
  2. sessions: insert with ON CONFLICT DO NOTHING; BUILD a remap dict
       {source_session_id -> target_session_id} for all sessions in source,
       where target_session_id is the id of the row that ACTUALLY ENDS UP
       in target (either the source id, or a pre-existing target id)
  3. events: read source row-by-row, REMAP session_id via the dict, insert
       with a target-less ON CONFLICT DO NOTHING

The events clause is deliberately target-less. Telemetry migration 014 adds
``uq_telemetry_events_session_idempotency (session_id, idempotency_key)`` and
the operator contract step that follows it drops the old global
``uq_telemetry_events_idempotency``; a clause naming ``(idempotency_key)``
stops being plannable at that point (SQLSTATE 42P10) and this script would
die on the first events chunk, after devices and sessions had already been
written. Target-less is also simply more correct here: the script writes
explicit ``id`` and ``seq``, so it has to absorb the primary key and
``(session_id, seq)`` just as much as the idempotency key.

This handles both directions of the natural-key race:
  - source-only session: remap is identity (source_id -> source_id)
  - shared session: remap source_id -> existing target_id
"""

from __future__ import annotations

import asyncio
import os
import sys

import asyncpg


_DEVICE_COLS = ("id", "user_id", "hostname", "os", "daemon_version",
                "first_seen_at", "last_seen_at")
_SESSION_COLS = ("id", "user_id", "device_id", "tool", "external_session_id",
                 "started_at", "last_event_at", "cwd", "repo_owner", "repo_name",
                 "branch", "base_commit", "created_at")
_EVENT_COLS = ("id", "session_id", "seq", "idempotency_key", "type",
               "payload", "occurred_at", "ingested_at")

CHUNK = 500


def _placeholders(n: int) -> str:
    return ", ".join(f"${i+1}" for i in range(n))


async def _count(c, t):
    return int(await c.fetchval(f"SELECT COUNT(*) FROM {t}") or 0)


async def main():
    src_dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    tgt_dsn = os.environ["TELEMETRY_DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    src = await asyncpg.connect(src_dsn)
    tgt = await asyncpg.connect(tgt_dsn)

    try:
        # ----- devices ----------------------------------------------------
        before_d = await _count(tgt, "telemetry_devices")
        dev_sql = (f"INSERT INTO telemetry_devices ({', '.join(_DEVICE_COLS)}) "
                   f"VALUES ({_placeholders(len(_DEVICE_COLS))}) "
                   f"ON CONFLICT (user_id, hostname) DO NOTHING")
        rows = await src.fetch(f"SELECT {', '.join(_DEVICE_COLS)} FROM telemetry_devices ORDER BY id")
        await tgt.executemany(dev_sql, [tuple(r[c] for c in _DEVICE_COLS) for r in rows])
        after_d = await _count(tgt, "telemetry_devices")
        print(f"[devices] before={before_d} src={len(rows)} after={after_d} delta={after_d - before_d}")

        # ----- sessions ---------------------------------------------------
        before_s = await _count(tgt, "telemetry_sessions")
        sess_sql = (f"INSERT INTO telemetry_sessions ({', '.join(_SESSION_COLS)}) "
                    f"VALUES ({_placeholders(len(_SESSION_COLS))}) "
                    f"ON CONFLICT (user_id, tool, external_session_id) DO NOTHING")
        src_sessions = await src.fetch(f"SELECT {', '.join(_SESSION_COLS)} FROM telemetry_sessions ORDER BY id")
        await tgt.executemany(sess_sql, [tuple(r[c] for c in _SESSION_COLS) for r in src_sessions])
        after_s = await _count(tgt, "telemetry_sessions")
        print(f"[sessions] before={before_s} src={len(src_sessions)} after={after_s} delta={after_s - before_s}")

        # ----- build remap dict ------------------------------------------
        remap = {}
        for r in src_sessions:
            tgt_id = await tgt.fetchval(
                "SELECT id FROM telemetry_sessions WHERE user_id=$1 AND tool=$2 AND external_session_id=$3",
                r["user_id"], r["tool"], r["external_session_id"]
            )
            remap[r["id"]] = tgt_id  # could be src id or a different target id
        n_remapped = sum(1 for k, v in remap.items() if k != v)
        print(f"[remap] {len(remap)} sessions, {n_remapped} required remap (natural-key conflicts)")

        # ----- events with remap ------------------------------------------
        before_e = await _count(tgt, "telemetry_events")
        evt_sql = (f"INSERT INTO telemetry_events ({', '.join(_EVENT_COLS)}) "
                   f"VALUES ({_placeholders(len(_EVENT_COLS))}) "
                   f"ON CONFLICT DO NOTHING")
        src_total = await _count(src, "telemetry_events")
        print(f"[events] source rows: {src_total}")
        inserted = skipped = 0
        async with src.transaction():
            cur = src.cursor(f"SELECT {', '.join(_EVENT_COLS)} FROM telemetry_events ORDER BY id", prefetch=CHUNK)
            batch = []
            async for r in cur:
                tgt_session_id = remap.get(r["session_id"])
                if tgt_session_id is None:
                    skipped += 1
                    continue
                row = (r["id"], tgt_session_id, r["seq"], r["idempotency_key"],
                       r["type"], r["payload"], r["occurred_at"], r["ingested_at"])
                batch.append(row)
                if len(batch) >= CHUNK:
                    await tgt.executemany(evt_sql, batch)
                    inserted += len(batch)
                    batch.clear()
                    if inserted % 10000 == 0:
                        print(f"[events] inserted {inserted}/{src_total}")
            if batch:
                await tgt.executemany(evt_sql, batch)
                inserted += len(batch)
        after_e = await _count(tgt, "telemetry_events")
        print(f"[events] before={before_e} src={src_total} after={after_e} delta={after_e - before_e}")
        print(f"[events] inserted-or-deduped={inserted} skipped(orphan)={skipped}")

        # ----- summary -----------------------------------------------------
        print()
        print("=" * 60)
        print("FINAL")
        print("=" * 60)
        for t in ("telemetry_devices", "telemetry_sessions", "telemetry_events"):
            sc = await _count(src, t)
            tc = await _count(tgt, t)
            status = "OK" if tc >= sc else "SHORT"
            print(f"  {t:<22} src={sc:<8} tgt={tc:<8} {status}")
        print()
        return 0
    finally:
        await src.close()
        await tgt.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
