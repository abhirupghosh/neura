"""Mint, list or revoke the neura-review bot token (LIVE-CONTRACT 3.2).

    uv run python scripts/review_bot_token.py mint --env daytona-e2e [--name NAME]
    uv run python scripts/review_bot_token.py list
    uv run python scripts/review_bot_token.py revoke <token id or fingerprint>

Connects with ``DATABASE_URL`` (postgres URL). ``mint`` prints the token once,
on stdout only, for the founder to store; Neura keeps only its SHA-256. Nothing
here logs the token.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from urllib.parse import unquote, urlparse

from neura.db.connection import DatabasePool
from neura.server.review_bot_auth import (
    LAUNCHER_SCOPES,
    ReviewBotTokenRepository,
    mint_token,
)


def _pool() -> DatabasePool:
    url = os.environ.get("DATABASE_URL") or ""
    parsed = urlparse(url.replace("postgresql+asyncpg://", "postgresql://"))
    if parsed.scheme not in ("postgres", "postgresql") or not parsed.hostname:
        raise SystemExit("DATABASE_URL must be a postgres URL")
    return DatabasePool(
        host=parsed.hostname,
        port=parsed.port or 5432,
        user=unquote(parsed.username or "postgres"),
        password=unquote(parsed.password or ""),
        db=(parsed.path or "/postgres").lstrip("/"),
        minsize=1,
        maxsize=2,
    )


async def _main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="review_bot_token")
    sub = parser.add_subparsers(dest="cmd", required=True)
    mint = sub.add_parser("mint")
    mint.add_argument("--env", required=True)
    mint.add_argument("--name")
    mint.add_argument(
        "--launcher",
        action="store_true",
        help="mint the host launcher token (scope reviews:launcher only)",
    )
    sub.add_parser("list")
    revoke = sub.add_parser("revoke")
    revoke.add_argument("ident")
    args = parser.parse_args(argv)

    pool = _pool()
    await pool.connect()
    try:
        repo = ReviewBotTokenRepository(pool)
        if args.cmd == "mint":
            token = mint_token(args.env)
            kw = {"scopes": LAUNCHER_SCOPES} if args.launcher else {}
            label = "review-launcher" if args.launcher else "review-bot"
            row = await repo.create(token, name=args.name or f"{label} {args.env}", **kw)
            print(json.dumps({"id": row["id"], "fingerprint": row["fingerprint"]}), file=sys.stderr)
            print(token)
            return 0
        if args.cmd == "list":
            for row in await repo.list():
                print(json.dumps(row, default=str))
            return 0
        count = await repo.revoke(args.ident)
        print(json.dumps({"revoked": count}))
        return 0 if count else 1
    finally:
        await pool.disconnect()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main(sys.argv[1:])))
