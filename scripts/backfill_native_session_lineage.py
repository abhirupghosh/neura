"""Link native Codex snapshots stored before revision 085 to their parent sessions.

A Codex sub-agent thread is shown only inside its parent session; the server derives
the parent from row 0 of the snapshot's own bytes when it stores the row. Rows stored
before ``085_native_session_lineage`` have no lineage row, so they are still listed
on their own. This reads only row 0 of each such rollout (an inline row is decrypted,
at most 9 MiB; an object-stored one streams its first authenticated chunks from R2)
and records the lineage (``NULL`` parent for a root, so a row is never read twice).
It writes only ``employee_session_lineage`` (insert-only, idempotent) and never
prints native content.

Needs the main ``DATABASE_URL`` (revision 085 applied),
``SESSION_STATE_ENCRYPTION_KEY`` and, for object-stored rows, the R2 credentials the
API uses. ``--limit`` bounds the batch; the run walks every candidate once, oldest
first, so a row that fails (counted) never blocks the rest.

Usage:

    infisical run -- uv run python scripts/backfill_native_session_lineage.py
    infisical run -- uv run python scripts/backfill_native_session_lineage.py --limit 20

Exit codes: 0 every candidate linked; 1 some row failed (re-run to retry them).
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Sequence


async def _amain(argv: Sequence[str] | None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, default=20, help="Rows per batch, 1..100")
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 100:
        parser.error("--limit must be 1..100")

    from neura.config import get_settings
    from neura.db.connection import DatabasePool
    from neura.sessions.service import build_employee_session_service

    settings = get_settings()
    pool = DatabasePool(
        host=settings.POSTGRES_HOST,
        port=settings.POSTGRES_PORT,
        user=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        db=settings.POSTGRES_DATABASE,
        dialect="postgres",
        ssl=settings.postgres_ssl_mode,
    )
    await pool.connect()
    totals = {"checked": 0, "children": 0, "roots": 0, "failed": 0}
    try:
        service = build_employee_session_service(settings, pool)
        after = None
        while True:
            batch = await service.backfill_lineage(limit=args.limit, after=after)
            for key in totals:
                totals[key] += batch[key]
            if batch["after"] is None:
                break
            after = batch["after"]
    finally:
        await pool.disconnect()
    print(json.dumps(totals))
    return 1 if totals["failed"] else 0


def main(argv: Sequence[str] | None = None) -> None:
    raise SystemExit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
