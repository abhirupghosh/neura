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

from neura.design_system.deleters import (
    BlockDeleter,
    SectionComponentRemover,
)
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

# ---------------------------------------------------------------------------
# Production guard — refuse to run destructive probes against prod
# ---------------------------------------------------------------------------


_PROD_DSN_MARKERS: tuple[str, ...] = (
    "viaduct.proxy.rlwy.net",  # Railway managed Postgres external hostname.
    "api.neura.abhirupghosh.com",  # Production Neura API hostname (defensive).
    "neura-design-system.production",
)
"""Substrings that flag a connection URL as production-shaped.

Used by ``--include-deletes`` to refuse to run destructive probes
against a DSN that looks like a real environment. We match on
substrings rather than parsed hostnames so an SSH-tunnel or proxy
indirection (which would re-host the URL on localhost) still trips
the guard if the path embeds the Railway alias."""


def _looks_like_prod(*dsns: str | None) -> str | None:
    """Return the first DSN that contains a prod marker, or ``None``."""
    for dsn in dsns:
        if not dsn:
            continue
        for marker in _PROD_DSN_MARKERS:
            if marker in dsn:
                return dsn
    return None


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


async def _smoke(
    *,
    include_writes: bool = False,
    include_deletes: bool = False,
    refresh: bool = False,
) -> int:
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
        include_deletes: When ``True``, additionally exercise the
            delete + remove tools end-to-end. Each probe creates its
            own fixture row, asserts the soft delete deprecates it,
            then asserts the hard delete physically removes it. Also
            wires a section+component link and asserts the link remover
            re-densifies positions. **Refuses to run when the DSN
            matches any production marker** (Railway proxy hostname,
            api.neura.abhirupghosh.com). The override exists so an operator
            can validate the workflow against a throwaway DB without
            accidentally wiping prod rows.
        refresh: When ``True``, also issue ``REFRESH MATERIALIZED VIEW
            <name>`` for each of ``component_full`` / ``section_full`` /
            ``screen_full`` / ``page_full`` / ``flow_full``. Tries
            ``CONCURRENTLY`` first and falls back to the blocking form
            if Postgres reports the view has no unique index. Safe to
            run against production — the refresh is idempotent and
            ``CONCURRENTLY`` does not lock readers.
    """
    if (include_writes or include_deletes) and (
        test_url := os.getenv("DESIGN_SYSTEM_TEST_DATABASE_URL")
    ):
        # Route destructive probes at the test DB by overriding the URL
        # the pool helper reads. Applies to both --include-writes and
        # --include-deletes — the latter's docstring promises the same
        # behaviour, and without this override `DELETE FROM` would land
        # on whatever DESIGN_SYSTEM_DATABASE_URL points at.
        os.environ["DESIGN_SYSTEM_DATABASE_URL"] = test_url

    # Hard guardrail before we open the pool: refuse to run destructive
    # probes against a DSN that looks like production. We check BOTH
    # the active URL and the original env var so we can't be fooled by
    # the test-URL override above.
    if include_deletes:
        offender = _looks_like_prod(
            os.getenv("DESIGN_SYSTEM_DATABASE_URL"),
            os.getenv("DESIGN_SYSTEM_TEST_DATABASE_URL"),
        )
        if offender is not None:
            print(
                "\nREFUSING to run --include-deletes against a production-shaped DSN.\n"
                f"  matched marker in: {offender}\n"
                "  destructive probes (DELETE FROM) must use a throwaway DB.\n"
                "  set DESIGN_SYSTEM_TEST_DATABASE_URL to a non-prod host and retry.\n",
                file=sys.stderr,
            )
            return 2

    print(f"DESIGN_SYSTEM_DATABASE_URL set: {bool(os.getenv('DESIGN_SYSTEM_DATABASE_URL'))}")
    print(f"include_writes: {include_writes}")
    print(f"include_deletes: {include_deletes}")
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

    if include_deletes:
        # Each delete probe creates its own fresh fixture row tagged
        # with a unique hex suffix so concurrent invocations don't
        # collide with each other or with the include_writes batch
        # above (different tag). The probe then:
        #
        #   1. soft-deletes the row, asserts status flips to 'deprecated',
        #   2. hard-deletes the row, asserts it's physically gone via
        #      a follow-up SELECT, and
        #   3. exercises the section_component remove + re-densification
        #      on a separate (section, component, component) wiring.
        #
        # The probes use raw SQL for the post-conditions so we're not
        # trusting the deleter's return value alone — same "round-trip
        # confirmed via SELECT" discipline the pytest suite uses.
        del_tag = secrets.token_hex(3)

        async def _soft_delete_component() -> Any:
            slug = f"__smoke_delete_component__{del_tag}"
            async with pool.acquire() as conn:
                await ComponentsWriter(conn).create(
                    ComponentCreate(
                        slug=slug,
                        name="Smoke Soft-Delete",
                        when_used="Smoke test prose, long enough.",
                        how_behaves="Smoke test prose, long enough.",
                        interactions="Smoke test prose, long enough.",
                        information="Smoke test prose, long enough.",
                    ),
                    created_by="smoke@abhirupghosh.com",
                )
                resp = await BlockDeleter(conn).delete(
                    kind="component",
                    slug=slug,
                    hard=False,
                    force=False,
                    deleted_by="smoke@abhirupghosh.com",
                )
                # Round-trip confirmation: read the status back.
                status = await conn.fetchval("SELECT status FROM components WHERE slug = $1", slug)
                assert status == "deprecated", (
                    f"expected status=deprecated after soft delete, got {status!r}"
                )
                # Clean up: hard delete to remove the row from the test DB.
                await BlockDeleter(conn).delete(
                    kind="component",
                    slug=slug,
                    hard=True,
                    force=True,
                    deleted_by="smoke@abhirupghosh.com",
                )
            return resp

        async def _hard_delete_component() -> Any:
            slug = f"__smoke_hard_delete_component__{del_tag}"
            async with pool.acquire() as conn:
                await ComponentsWriter(conn).create(
                    ComponentCreate(
                        slug=slug,
                        name="Smoke Hard-Delete",
                        when_used="Smoke test prose, long enough.",
                        how_behaves="Smoke test prose, long enough.",
                        interactions="Smoke test prose, long enough.",
                        information="Smoke test prose, long enough.",
                    ),
                    created_by="smoke@abhirupghosh.com",
                )
                resp = await BlockDeleter(conn).delete(
                    kind="component",
                    slug=slug,
                    hard=True,
                    force=False,
                    deleted_by="smoke@abhirupghosh.com",
                )
                exists = await conn.fetchval("SELECT 1 FROM components WHERE slug = $1", slug)
                assert exists is None, "expected row physically gone after hard delete"
            return resp

        async def _remove_section_component() -> Any:
            sec_slug = f"__smoke_remove_sec__{del_tag}"
            comp_slug = f"__smoke_remove_comp__{del_tag}"
            async with pool.acquire() as conn:
                await SectionsWriter(conn).create(
                    SectionCreate(
                        slug=sec_slug,
                        name="Smoke Remove Section",
                        when_used="Smoke test prose, long enough.",
                        how_behaves="Smoke test prose, long enough.",
                        interactions="Smoke test prose, long enough.",
                        information="Smoke test prose, long enough.",
                    ),
                    created_by="smoke@abhirupghosh.com",
                )
                await ComponentsWriter(conn).create(
                    ComponentCreate(
                        slug=comp_slug,
                        name="Smoke Remove Component",
                        when_used="Smoke test prose, long enough.",
                        how_behaves="Smoke test prose, long enough.",
                        interactions="Smoke test prose, long enough.",
                        information="Smoke test prose, long enough.",
                    ),
                    created_by="smoke@abhirupghosh.com",
                )
                await SectionComponentWriter(conn).create(
                    SectionComponentAdd(section_slug=sec_slug, component_slug=comp_slug, position=1)
                )
                resp = await SectionComponentRemover(conn).remove(
                    section_slug=sec_slug, component_slug=comp_slug
                )
                # Round-trip confirmation: read the link table back.
                count = await conn.fetchval(
                    "SELECT COUNT(*) FROM section_components "
                    "WHERE section_id = (SELECT id FROM sections WHERE slug = $1) "
                    "AND component_id = (SELECT id FROM components WHERE slug = $2)",
                    sec_slug,
                    comp_slug,
                )
                assert int(count) == 0, "expected link row gone after remove"
                # Clean up the fixture blocks.
                await BlockDeleter(conn).delete(
                    kind="section",
                    slug=sec_slug,
                    hard=True,
                    force=True,
                    deleted_by="smoke@abhirupghosh.com",
                )
                await BlockDeleter(conn).delete(
                    kind="component",
                    slug=comp_slug,
                    hard=True,
                    force=True,
                    deleted_by="smoke@abhirupghosh.com",
                )
            return resp

        probes.extend(
            [
                ("BlockDeleter(component, soft) round-trip", _soft_delete_component),
                ("BlockDeleter(component, hard) round-trip", _hard_delete_component),
                ("SectionComponentRemover round-trip", _remove_section_component),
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
        "--include-deletes",
        action="store_true",
        help=(
            "Additionally exercise the delete_* / remove_* tools "
            "end-to-end (create -> soft delete -> hard delete -> verify "
            "row gone via SELECT). REFUSES to run if the DSN matches a "
            "production marker. Use DESIGN_SYSTEM_TEST_DATABASE_URL to "
            "point at a throwaway DB."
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
        _smoke(
            include_writes=args.include_writes,
            include_deletes=args.include_deletes,
            refresh=args.refresh,
        ),
    )


if __name__ == "__main__":
    sys.exit(main())
