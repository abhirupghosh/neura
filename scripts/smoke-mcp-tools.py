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

Optional flags:

- ``--include-writes`` exercises the create/add writers (gated by a
  separate ``DESIGN_SYSTEM_TEST_DATABASE_URL`` to keep it out of prod).
- ``--refresh`` issues ``REFRESH MATERIALIZED VIEW component_full``
  (and the four siblings) against the pool. Useful when you've just
  seeded a batch of rows in production and want them to surface in the
  ``list_*`` / ``search_*`` tools immediately, without waiting for the
  next cron tick. Safe against prod — refreshes are idempotent and use
  ``CONCURRENTLY`` when the view's unique index allows.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import sys
import time
import traceback
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from neura.design_system.inputs import (
    ComponentCreate,
    PageCreate,
    SectionComponentAdd,
    SectionCreate,
    TokenCreate,
)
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
from neura.design_system.writers import (
    ComponentsWriter,
    PagesWriter,
    SectionComponentWriter,
    SectionsWriter,
    TokensWriter,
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


_REFRESH_VIEWS: list[str] = [
    "component_full",
    "section_full",
    "screen_full",
    "page_full",
    "flow_full",
]
"""Materialized views ``--refresh`` walks through. Order mirrors the
hierarchy the read tools traverse (component -> section -> screen -> page
-> flow), so a partial failure half-way through still leaves the cheaper
views fresh."""


async def _smoke(*, include_writes: bool = False, refresh: bool = False) -> int:
    """Run every probe against the live DB. Returns process exit code.

    Args:
        include_writes: When ``True``, additionally exercise the writer
            classes against the connection. Write probes:

            - INSERT a component, section, page, and a section_component
              link row, each scoped with a random ``__smoke_<hex>``
              slug so concurrent runs don't collide.
            - INSERT a token in a generated family-name pair.

            Writes are gated behind a flag — the default smoke run is
            read-only and safe to point at production. To exercise
            writes, point at a throwaway database via
            ``DESIGN_SYSTEM_TEST_DATABASE_URL`` (overrides
            ``DESIGN_SYSTEM_DATABASE_URL`` for the duration of the
            run) and pass ``--include-writes``.
        refresh: When ``True``, also issue ``REFRESH MATERIALIZED VIEW
            <name>`` for each of ``component_full`` / ``section_full`` /
            ``screen_full`` / ``page_full`` / ``flow_full``. Tries
            ``CONCURRENTLY`` first and falls back to the blocking form
            if Postgres reports the view has no unique index. Safe to
            run against production — the refresh is idempotent and
            ``CONCURRENTLY`` does not lock readers.
    """
    if include_writes and (test_url := os.getenv("DESIGN_SYSTEM_TEST_DATABASE_URL")):
        # Route writes at the test DB by overriding the URL the pool
        # helper reads. We re-export it back to the parent env after,
        # which is fine because this is a one-shot script.
        os.environ["DESIGN_SYSTEM_DATABASE_URL"] = test_url

    print(f"DESIGN_SYSTEM_DATABASE_URL set: {bool(os.getenv('DESIGN_SYSTEM_DATABASE_URL'))}")
    print(f"include_writes: {include_writes}")
    print(f"refresh: {refresh}")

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

    if include_writes:
        # Each write probe acquires its own connection so the transaction
        # boundary is per-probe. We tag every fixture row with a random
        # 6-hex suffix so the script is safe to run repeatedly against
        # the same test DB.
        tag = secrets.token_hex(3)

        async def _create_component() -> Any:
            payload = ComponentCreate(
                slug=f"__smoke_comp_{tag}",
                name="Smoke Component",
                when_used="Smoke test prose, long enough.",
                how_behaves="Smoke test prose, long enough.",
                interactions="Smoke test prose, long enough.",
                information="Smoke test prose, long enough.",
            )
            async with pool.acquire() as conn:
                return await ComponentsWriter(conn).create(payload, created_by="smoke@abhirupghosh.com")

        async def _create_section() -> Any:
            payload = SectionCreate(
                slug=f"__smoke_sec_{tag}",
                name="Smoke Section",
                when_used="Smoke test prose, long enough.",
                how_behaves="Smoke test prose, long enough.",
                interactions="Smoke test prose, long enough.",
                information="Smoke test prose, long enough.",
            )
            async with pool.acquire() as conn:
                return await SectionsWriter(conn).create(payload, created_by="smoke@abhirupghosh.com")

        async def _create_page() -> Any:
            payload = PageCreate(
                slug=f"__smoke_pg_{tag}",
                name="Smoke Page",
                when_used="Smoke test prose, long enough.",
                how_behaves="Smoke test prose, long enough.",
                interactions="Smoke test prose, long enough.",
                information="Smoke test prose, long enough.",
            )
            async with pool.acquire() as conn:
                return await PagesWriter(conn).create(payload, created_by="smoke@abhirupghosh.com")

        async def _create_token() -> Any:
            payload = TokenCreate(
                family="color",
                name=f"__smoke/{tag}",
                value={"hex": "#abcdef"},
            )
            async with pool.acquire() as conn:
                return await TokensWriter(conn).create(payload, created_by="smoke@abhirupghosh.com")

        async def _add_section_component() -> Any:
            payload = SectionComponentAdd(
                section_slug=f"__smoke_sec_{tag}",
                component_slug=f"__smoke_comp_{tag}",
                position=1,
            )
            async with pool.acquire() as conn:
                return await SectionComponentWriter(conn).create(payload)

        probes.extend(
            [
                ("ComponentsWriter.create()", _create_component),
                ("SectionsWriter.create()", _create_section),
                ("PagesWriter.create()", _create_page),
                ("TokensWriter.create()", _create_token),
                ("SectionComponentWriter.create()", _add_section_component),
            ]
        )

    if refresh:
        # Each view refresh is its own probe so a failure on one is
        # visible in the report without aborting the others. We mirror
        # the same CONCURRENTLY-then-fallback strategy the
        # ``refresh_views`` MCP tool uses.
        def _make_refresh(view: str) -> Callable[[], Awaitable[Any]]:
            async def _refresh() -> str:
                import asyncpg

                # New connection per view so a failure mid-stream doesn't
                # poison the next probe's transaction state.
                async with pool.acquire() as conn:
                    try:
                        await conn.execute(f'REFRESH MATERIALIZED VIEW CONCURRENTLY "{view}"')
                        return "concurrent"
                    except asyncpg.exceptions.FeatureNotSupportedError as exc:
                        # The view lacks a unique index — fall back to
                        # the blocking refresh.
                        if "CONCURRENTLY" not in str(exc).upper():
                            raise
                async with pool.acquire() as conn2:
                    await conn2.execute(f'REFRESH MATERIALIZED VIEW "{view}"')
                return "non_concurrent"

            return _refresh

        for v in _REFRESH_VIEWS:
            probes.append((f"REFRESH MATERIALIZED VIEW {v}", _make_refresh(v)))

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
    parser = argparse.ArgumentParser(
        description="Smoke-test the design-system MCP tools against a live DB.",
    )
    parser.add_argument(
        "--include-writes",
        action="store_true",
        help=(
            "Additionally exercise the create_* / add_* tools. "
            "Routes through DESIGN_SYSTEM_TEST_DATABASE_URL when set, "
            "otherwise uses DESIGN_SYSTEM_DATABASE_URL — do NOT enable "
            "this against production."
        ),
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help=(
            "Additionally REFRESH MATERIALIZED VIEW for component_full, "
            "section_full, screen_full, page_full, and flow_full so "
            "recently-created rows surface in list_* / search_* tools "
            "immediately. CONCURRENTLY when supported (no read lock); "
            "falls back to a brief blocking REFRESH otherwise. Safe "
            "against production."
        ),
    )
    args = parser.parse_args()
    return asyncio.run(
        _smoke(include_writes=args.include_writes, refresh=args.refresh),
    )


if __name__ == "__main__":
    sys.exit(main())
