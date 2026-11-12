"""Guard the duplicate main-DB copies of the telemetry ingestion tables.

Migration ``053_telemetry_ingestion`` created ``telemetry_devices`` /
``telemetry_sessions`` / ``telemetry_events`` on the **main** app DB
(``DATABASE_URL``), and ``054`` widened the event-type CHECK there. The
NEURA-646 cutover then moved ingestion to the Timescale instance: every
telemetry repository is constructed against ``build_telemetry_pool()`` in
:mod:`neura.bootstrap`, so writes and the ingest/read routes only ever
touch ``TELEMETRY_DATABASE_URL``.

That leaves two hazards, and this module guards both:

1. **Reintroduction.** A new module could start issuing SQL against the
   main-DB copies — silently reading tables that no longer receive writes.
   ``test_only_allowlisted_modules_mention_the_telemetry_tables`` pins the
   exact set of files allowed to name those tables.
2. **Rebinding.** ``bootstrap.py`` could be edited to construct a telemetry
   repository against the main ``db_pool``, sending ingestion back to the
   wrong database. ``test_bootstrap_binds_every_telemetry_repo_to_the_telemetry_pool``
   asserts the pool identifier at each construction site.

Both tests are pure source-text checks: no DB, no network, no imports of
the modules under inspection. That is deliberate — they run in CI, which
sets no telemetry DSN, they have zero import side effects, and they fail
loudly on the exact regressions described above.

NOTE (2026-10-13): nothing reads the main-DB copies any more, so their drop
is unblocked (a separate migration; not written yet). The last reader was
``DatabaseViewRepository`` (``/api/database-views``, the "Open as table"
surface): it was bound to the main ``db_pool`` and selected the telemetry
families from the stale copies. Its telemetry families now live in
``database_views_telemetry.py`` (``DatabaseViewTelemetrySource``), built only
from the ``telemetry_db`` pool the bootstrap hands the repository, and
``database_views.py`` no longer names the tables at all (it left the
allowlist). ``test_bootstrap_binds_database_views_to_both_pools`` and
``test_database_view_telemetry_source_is_built_only_from_the_telemetry_pool``
pin that wiring. See ``docs/telemetry-analytics.md`` section 8.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "src/neura"

# Match the ingestion table names but not the Timescale fact tables, whose
# names embed a different stem (``telemetry_fact_events`` etc.).
TABLE_RE = re.compile(r"(?:^|[^a-z_])telemetry_(?:events|sessions|devices)\b")

# Every file permitted to name the ingestion tables, with the reason each
# one is legitimate. Derived by grepping the tree, then classifying each hit.
ALLOWLISTED_MODULES: frozenset[str] = frozenset(
    {
        # --- Telemetry repositories: bound to the telemetry pool in bootstrap.
        "src/neura/db/repositories/telemetry_repo.py",
        # Pure SQL-fragment builders (family walk, parent probe) that only
        # telemetry_repo.py composes into its queries; no pool of its own.
        "src/neura/telemetry/session_lineage.py",
        "src/neura/db/repositories/telemetry_agg_repo.py",
        "src/neura/db/repositories/telemetry_parallelism_repo.py",
        "src/neura/db/repositories/telemetry_git_context_repo.py",
        # L1 session-text search: bound to the telemetry pool in bootstrap;
        # joins telemetry_events for the matched event's id and raw tail.
        "src/neura/db/repositories/telemetry_session_text_repo.py",
        # L2 session digests: bound to the telemetry pool in bootstrap;
        # missing_reason reads telemetry_sessions.last_event_at for the
        # family's last activity, as the digest job's candidate query does.
        "src/neura/db/repositories/telemetry_session_digest_repo.py",
        # ProductivityRepository is bound to the telemetry pool in bootstrap; its insights
        # full-text read (prompt_event_rows) selects page-bounded telemetry_events rows.
        # The main-DB ProductivityGithubRepository in the same file never names them.
        "src/neura/db/repositories/productivity_repo.py",
        # --- Row-mirror dataclasses: docstrings describing the row shape.
        "src/neura/db/models/telemetry.py",
        # --- Telemetry Alembic tree (alembic_telemetry.ini): owns the tables
        #     on the Timescale instance. Whole directory is legitimate.
        "src/neura/db/migrations_telemetry/__init__.py",
        "src/neura/db/migrations_telemetry/versions/001_initial.py",
        "src/neura/db/migrations_telemetry/versions/002_fact_events.py",
        "src/neura/db/migrations_telemetry/versions/003_tool_taxonomy.py",
        "src/neura/db/migrations_telemetry/versions/004_fact_sessions.py",
        "src/neura/db/migrations_telemetry/versions/006_parallelism_transitions.py",
        "src/neura/db/migrations_telemetry/versions/007_widen_event_types.py",
        "src/neura/db/migrations_telemetry/versions/008_chat_network.py",
        "src/neura/db/migrations_telemetry/versions/009_file_access_and_repo_source.py",
        "src/neura/db/migrations_telemetry/versions/011_knowledge_touch_and_session_repos.py",
        "src/neura/db/migrations_telemetry/versions/014_scope_event_idempotency.py",
        "src/neura/db/migrations_telemetry/versions/015_split_hook_blocks.py",
        "src/neura/db/migrations_telemetry/versions/016_repo_source_file_paths.py",
        "src/neura/db/migrations_telemetry/versions/017_git_contexts.py",
        "src/neura/db/migrations_telemetry/versions/018_productivity_facts.py",
        "src/neura/db/migrations_telemetry/versions/019_session_pr_linkage.py",
        "src/neura/db/migrations_telemetry/versions/020_prompt_quality_facts.py",
        "src/neura/db/migrations_telemetry/versions/021_prompt_quality_jev.py",
        "src/neura/db/migrations_telemetry/versions/023_commit_attribution.py",
        "src/neura/db/migrations_telemetry/versions/024_session_text.py",
        "src/neura/db/migrations_telemetry/versions/025_session_digests.py",
        "src/neura/db/migrations_telemetry/versions/027_digest_export_feed.py",
        "src/neura/db/migrations_telemetry/versions/028_session_repo_inference.py",
        "src/neura/db/migrations_telemetry/versions/029_workflow_run_kind.py",
        "src/neura/db/migrations_telemetry/versions/030_task_notification_speaker.py",
        "src/neura/db/migrations_telemetry/versions/031_session_lineage.py",
        # 033: the calibration table's FK to telemetry_sessions (telemetry tree).
        "src/neura/db/migrations_telemetry/versions/033_efficiency_inputs.py",
        # 034: drops ix_telemetry_events_session_seq (telemetry tree).
        "src/neura/db/migrations_telemetry/versions/034_fact_compression_and_index_trim.py",
        # --- Main-tree migrations that created/widened the duplicate copies.
        #     Historical; retirement plan in docs/telemetry-analytics.md §8.
        "src/neura/db/migrations/versions/053_telemetry_ingestion.py",
        "src/neura/db/migrations/versions/054_widen_telemetry_event_types.py",
        # --- Telemetry pool factory: docstring only.
        "src/neura/db/telemetry_pool.py",
        # --- Derivation + rollup layer: SQL runs on a telemetry-pool
        #     connection handed in by the caller (queue/jobs/telemetry_rollups.py
        #     resolves the pool via get_telemetry_pool()).
        "src/neura/telemetry/__init__.py",
        "src/neura/telemetry/branching.py",
        "src/neura/telemetry/parallelism.py",
        "src/neura/telemetry/productivity_derivation.py",
        "src/neura/telemetry/repo_derivation.py",
        # session_pr_derivation runs on the telemetry pool (queue job /
        # backfill script); main-DB github_prs is read via a separate lookup.
        "src/neura/telemetry/session_pr_derivation.py",
        "src/neura/telemetry/session_prs.py",
        # prompt_quality_derivation runs on the telemetry pool (queue job /
        # backfill script); session_failure_modes names the tables it is fed
        # from in its docstring only.
        "src/neura/telemetry/prompt_quality_derivation.py",
        "src/neura/telemetry/session_failure_modes.py",
        # jev_scoring runs on the same telemetry-pool connection as prompt_quality_derivation.
        "src/neura/telemetry/jev_scoring.py",
        # session_text_derivation runs on the telemetry pool (queue job / backfill
        # script); session_text names the table it reads in its docstring only.
        "src/neura/telemetry/session_text_derivation.py",
        "src/neura/telemetry/session_text.py",
        # session_digest_derivation runs on the telemetry pool (queue job /
        # backfill script), like the L1 projection it reads.
        "src/neura/telemetry/session_digest_derivation.py",
        # session_start_repair runs only on the TELEMETRY_DATABASE_URL connection
        # scripts/repair_session_start_times.py opens.
        "src/neura/telemetry/session_start_repair.py",
        # Shared family reads and attribution writes are invoked through
        # existing derivation/repository callers with telemetry-pool connections.
        "src/neura/telemetry/session_family_read.py",
        "src/neura/telemetry/repo_attribution_write.py",
        # repo_attribution_derivation (jev repository attribution) runs on the
        # telemetry pool too (queue/jobs/repo_inference.py, backfill script).
        "src/neura/telemetry/repo_attribution_derivation.py",
        # originating_sessions' AsyncpgTelemetryReader is built on a
        # telemetry-pool connection (queue/jobs/comment_objective.py, backfill
        # script); main-DB comments are read through a separate MainStore.
        "src/neura/telemetry/originating_sessions.py",
        "src/neura/telemetry/transitions.py",
        "src/neura/telemetry/derivation/__init__.py",
        "src/neura/telemetry/derivation/event.py",
        "src/neura/queue/jobs/telemetry_rollups.py",
        # --- Field catalog: provenance labels ("telemetry_sessions.tool") shown
        #     in the UI as the source of a column. Metadata strings, not SQL.
        "src/neura/database_views/field_catalog.py",
        # --- Database-view telemetry families: DatabaseViewTelemetrySource is
        #     built only from the ``telemetry_db`` pool DatabaseViewRepository
        #     receives (bootstrap passes telemetry_db_pool); both pinned below.
        "src/neura/db/repositories/database_views_telemetry.py",
    }
)

_REINTRODUCTION_HINT = (
    "A NEW file here means a main-DB telemetry access path may have been "
    "reintroduced. Bind it to the telemetry pool (see neura.db.telemetry_pool."
    "build_telemetry_pool) or, if the reference is genuinely inert (a docstring, "
    "a provenance label), add it to ALLOWLISTED_MODULES with a comment saying "
    "why. A file that DISAPPEARED from the allowlist is good news -- delete its "
    "entry. Background: docs/telemetry-analytics.md section 8."
)

# The telemetry repositories and the local name of the pool each must be
# constructed with. ``db_pool`` is the main app pool used elsewhere in the
# same bootstrap function -- passing it here is the regression we guard.
TELEMETRY_REPOSITORIES: tuple[str, ...] = (
    "TelemetryDeviceRepository",
    "TelemetrySessionRepository",
    "TelemetryEventRepository",
    "TelemetryAggregateRepository",
    "TelemetryParallelismRepository",
    "TelemetryGitContextRepository",
    "TelemetryPromptCoachRepository",
    "ProductivityRepository",
)
TELEMETRY_POOL_IDENTIFIER = "telemetry_db_pool"
MAIN_POOL_IDENTIFIER = "db_pool"


def _python_files(root: Path) -> list[Path]:
    return [path for path in sorted(root.rglob("*.py")) if "__pycache__" not in path.parts]


def test_only_allowlisted_modules_mention_the_telemetry_tables() -> None:
    mentions = {
        path.relative_to(REPO_ROOT).as_posix()
        for path in _python_files(BACKEND_ROOT)
        if TABLE_RE.search(path.read_text(encoding="utf-8"))
    }

    assert mentions == set(ALLOWLISTED_MODULES), _REINTRODUCTION_HINT


def test_bootstrap_binds_every_telemetry_repo_to_the_telemetry_pool() -> None:
    source = (BACKEND_ROOT / "bootstrap.py").read_text(encoding="utf-8")

    for repository in TELEMETRY_REPOSITORIES:
        good = f"{repository}({TELEMETRY_POOL_IDENTIFIER})"
        bad = f"{repository}({MAIN_POOL_IDENTIFIER})"
        assert good in source, (
            f"{repository} must be constructed as {good} in bootstrap.py so "
            "telemetry data lands on TELEMETRY_DATABASE_URL, not the main app DB."
        )
        assert bad not in source, (
            f"{repository} is constructed against the main pool ({bad}). That "
            "sends telemetry reads/writes to the stale main-DB copies of the "
            "ingestion tables. Use the telemetry pool instead."
        )


def test_bootstrap_binds_database_views_to_both_pools() -> None:
    """Views/links on the main pool, the telemetry families on the telemetry pool."""
    source = (BACKEND_ROOT / "bootstrap.py").read_text(encoding="utf-8")

    assert (
        f"DatabaseViewRepository({MAIN_POOL_IDENTIFIER}, "
        f"telemetry_db={TELEMETRY_POOL_IDENTIFIER})" in source
    ), (
        "DatabaseViewRepository must receive the telemetry pool as telemetry_db, "
        "or its telemetry families list nothing (or, worse, a later edit points "
        "them back at the stale main-DB copies)."
    )
    assert f"telemetry_db={MAIN_POOL_IDENTIFIER}" not in source


def test_database_view_telemetry_source_is_built_only_from_the_telemetry_pool() -> None:
    """``DatabaseViewTelemetrySource`` is constructed in one place, from ``telemetry_db``."""
    construction = re.compile(r"(?<!class )DatabaseViewTelemetrySource\(")
    sites = {
        path.relative_to(REPO_ROOT).as_posix(): len(
            construction.findall(path.read_text(encoding="utf-8"))
        )
        for path in _python_files(BACKEND_ROOT)
        if construction.search(path.read_text(encoding="utf-8"))
    }
    assert sites == {"src/neura/db/repositories/database_views.py": 1}
    source = (BACKEND_ROOT / "db/repositories/database_views.py").read_text(encoding="utf-8")
    assert "DatabaseViewTelemetrySource(telemetry_db)" in source
