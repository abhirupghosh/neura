#!/usr/bin/env python3
"""Exhaustively probe every design-system MCP repo against a real Postgres.

This is the defense-in-depth companion to
``tests/design_system/test_repositories_schema_parity.py``. The parity
suite ensures the repo SQL matches a snapshot of the production schema
checked in under ``tests/fixtures/``. This script does the same probe
against the **actual** production (or staging) database, so anyone can
run a 30-second sanity check after a deploy or schema migration.

Usage::

    export DESIGN_SYSTEM_DATABASE_URL=postgres://...neura-design-system...
    uv run python scripts/smoke-mcp-tools.py

The script:

1. Connects via the existing :mod:`neura.design_system.pool` helpers (so
   the same DSN parsing / SSL handling the FastAPI app uses is exercised).
2. Invokes every ``list_*`` and ``get_*`` repo method against the live DB.
3. Prints a PASS/FAIL table.
4. Exits non-zero if **any** method raises.

Empty result sets are PASSes — the assertion is "the SELECT runs without
``UndefinedColumnError``", not "the DB has data". The four production
bugs that prompted this script (list_flows / list_pages / list_screens /
get_token) all surfaced as ``UndefinedColumnError`` 500s; rerunning this
script after the fix returns 7 PASSes.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
import traceback
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from neura.design_system.pool import (
    DesignSystemNotConfiguredError,
    close_pool,
    get_pool,
)
from neura.design_system.repositories import (
    ComponentsRepo,
    FlowsRepo,
    HealthRepo,
    PagesRepo,
    PrototypesRepo,
    ScreensRepo,
    SectionsRepo,
    SequencesRepo,
    TokensRepo,
)


@dataclass(frozen=True)
class ProbeResult:
    """One row in the smoke-test output table."""

    name: str
    ok: bool
    duration_ms: int
    detail: str


async def _run(name: str, fn: Callable[[], Awaitable[Any]]) -> ProbeResult:
    """Execute ``fn`` and convert the outcome to a row in the report."""
    t0 = time.perf_counter()
    try:
        result = await fn()
    except Exception:  # noqa: BLE001 — we render the traceback below
        duration_ms = int((time.perf_counter() - t0) * 1000)
        return ProbeResult(
            name=name,
            ok=False,
            duration_ms=duration_ms,
            detail=traceback.format_exc(limit=2).strip().splitlines()[-1],
        )
    duration_ms = int((time.perf_counter() - t0) * 1000)
    summary = _summarize(result)
    return ProbeResult(name=name, ok=True, duration_ms=duration_ms, detail=summary)


def _summarize(value: Any) -> str:
    """Compact, log-friendly representation of a repo return value."""
    if value is None:
        return "None"
    if isinstance(value, list):
        return f"list[{len(value)}]"
    if isinstance(value, dict):
        return f"dict[{len(value)}]"
    if hasattr(value, "slug"):
        return f"<{type(value).__name__} slug={value.slug!r}>"
    return type(value).__name__


async def _smoke() -> int:
    """Run every probe against the live DB. Returns process exit code."""
    print(f"DESIGN_SYSTEM_DATABASE_URL set: {bool(os.getenv('DESIGN_SYSTEM_DATABASE_URL'))}")

    try:
        pool = await get_pool()
    except DesignSystemNotConfiguredError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 2

    sentinel = uuid.uuid4()
    probes: list[tuple[str, Callable[[], Awaitable[Any]]]] = [
        # Hierarchy — list paths (these are the four tools that 500'd)
        ("ComponentsRepo.list()", lambda: ComponentsRepo(pool).list()),
        (
            "ComponentsRepo.list(status='approved')",
            lambda: ComponentsRepo(pool).list(status="approved"),
        ),
        ("SectionsRepo.list()", lambda: SectionsRepo(pool).list()),
        ("ScreensRepo.list()", lambda: ScreensRepo(pool).list()),
        (
            "ScreensRepo.list(status='approved')",
            lambda: ScreensRepo(pool).list(status="approved"),
        ),
        ("PagesRepo.list()", lambda: PagesRepo(pool).list()),
        (
            "PagesRepo.list(status='approved')",
            lambda: PagesRepo(pool).list(status="approved"),
        ),
        ("FlowsRepo.list()", lambda: FlowsRepo(pool).list()),
        (
            "FlowsRepo.list(status='approved')",
            lambda: FlowsRepo(pool).list(status="approved"),
        ),
        # Hierarchy — get paths (slug guaranteed-missing → exercises SQL only)
        ("ComponentsRepo.get('__smoke__')", lambda: ComponentsRepo(pool).get("__smoke__")),
        ("SectionsRepo.get('__smoke__')", lambda: SectionsRepo(pool).get("__smoke__")),
        ("ScreensRepo.get('__smoke__')", lambda: ScreensRepo(pool).get("__smoke__")),
        ("PagesRepo.get('__smoke__')", lambda: PagesRepo(pool).get("__smoke__")),
        ("FlowsRepo.get('__smoke__')", lambda: FlowsRepo(pool).get("__smoke__")),
        # Hierarchy — full materialized-view path
        ("ComponentsRepo.full('__smoke__')", lambda: ComponentsRepo(pool).full("__smoke__")),
        ("SectionsRepo.full('__smoke__')", lambda: SectionsRepo(pool).full("__smoke__")),
        ("ScreensRepo.full('__smoke__')", lambda: ScreensRepo(pool).full("__smoke__")),
        ("PagesRepo.full('__smoke__')", lambda: PagesRepo(pool).full("__smoke__")),
        ("FlowsRepo.full('__smoke__')", lambda: FlowsRepo(pool).full("__smoke__")),
        # Tokens — list_families used to raise on status/version
        ("TokensRepo.list_families()", lambda: TokensRepo(pool).list_families()),
        (
            "TokensRepo.list_by_family('color')",
            lambda: TokensRepo(pool).list_by_family("color"),
        ),
        (
            "TokensRepo.get('color', '__smoke__')",
            lambda: TokensRepo(pool).get("color", "__smoke__"),
        ),
        # Sequences
        ("SequencesRepo.list()", lambda: SequencesRepo(pool).list()),
        ("SequencesRepo.get('__smoke__')", lambda: SequencesRepo(pool).get("__smoke__")),
        # Prototypes — uses an unmappable sentinel uuid so we just exercise SQL
        (
            "PrototypesRepo.list_for('component', <uuid>)",
            lambda: PrototypesRepo(pool).list_for("component", sentinel),
        ),
        (
            "PrototypesRepo.canonical('component', <uuid>)",
            lambda: PrototypesRepo(pool).canonical("component", sentinel),
        ),
        # Health — touches every counted table
        ("HealthRepo.row_counts()", lambda: HealthRepo(pool).row_counts()),
    ]

    results: list[ProbeResult] = []
    for name, fn in probes:
        results.append(await _run(name, fn))

    # Render report.
    name_w = max(len(r.name) for r in results)
    print()
    print(f"{'PROBE':<{name_w}}  {'OK':<4}  {'ms':>5}  detail")
    print("-" * (name_w + 30))
    for r in results:
        mark = "PASS" if r.ok else "FAIL"
        print(f"{r.name:<{name_w}}  {mark:<4}  {r.duration_ms:>5}  {r.detail}")

    passed = sum(1 for r in results if r.ok)
    failed = len(results) - passed
    print()
    print(f"Total: {len(results)}, passed: {passed}, failed: {failed}")

    await close_pool()

    return 0 if failed == 0 else 1


def main() -> int:
    return asyncio.run(_smoke())


if __name__ == "__main__":
    sys.exit(main())
