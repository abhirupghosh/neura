"""Shadow-mode storage for neura-review runs and findings.

Revision ID: 087_review_findings
Revises: 086_native_finalize_admission

Neura becomes the system of record for our own code review agent
(neura-review), first in shadow mode: runs and findings are ingested and
shown, nothing is posted to GitHub. Design: review-corpus
``docs/research/review-agent/DESIGN.md`` section 4.2 and ``neura.md``
("Proposed integration seam"). Three tables:

* ``review_runs``: one row per (tenant, repo, pr, head_sha, runner, attempt),
  the idempotency key of ``POST /api/reviews/runs``. ``review_sha256`` is the
  hash of the canonical review document, so a replay of the same document is
  a no-op and a different document under the same key is a conflict.
  ``review_doc`` keeps the validated document for re-derivation while the
  schema is young. Columns the ingest cannot fill yet (cost, GitHub ids,
  versions) are nullable and reserved for later phases, so those phases do
  not need another migration.
* ``review_findings``: one logical finding across pushes, unique on
  (tenant, repo, pr, fingerprint). The fingerprint comes from neura-review
  and excludes line numbers, so a finding that moves keeps its row. The run
  links are ``ON DELETE SET NULL``: deleting an old run never deletes a finding
  that later runs also saw.
* ``review_finding_events``: append-only history per finding with a
  monotonic 0-based ``seq`` (the ``code_session_events`` pattern). A trigger
  rejects UPDATE; DELETE stays possible so a finding (and its history) can be
  purged.

Conventions: ``TEXT`` + ``CHECK`` instead of native enums (as in 050 and 073),
UUID ids from ``gen_random_uuid()``, ``tenant_id`` with forced row-level
security keyed on ``app.current_tenant_id`` (as in 060). ``repo`` is stored
lowercased by the repository so case variants cannot split a PR's identity.

Postgres-only, like every migration in this tree.
"""

from __future__ import annotations

from alembic import op

revision = "087_review_findings"
down_revision = "086_native_finalize_admission"
branch_labels = None
depends_on = None

TENANT_DEFAULT = "platform"
TENANT_SETTING = "app.current_tenant_id"

RUNS = "review_runs"
FINDINGS = "review_findings"
EVENTS = "review_finding_events"
TABLES = (RUNS, FINDINGS, EVENTS)

RUNNERS = ("claude", "codex", "grok")
TRIGGERS = (
    "opened",
    "ready_for_review",
    "synchronize",
    "comment_command",
    "manual",
    "local",
    "replay",
)
TIERS = ("low", "medium", "high")
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
MODES = ("full", "incremental")
RUN_STATUSES = (
    "queued",
    "running",
    "completed",
    "degraded",
    "failed",
    "cancelled",
    "superseded",
    "skipped_budget",
)
SEVERITIES = ("P0", "P1", "P2", "P3")
SIDES = ("LEFT", "RIGHT")
CONFIDENCES = (0, 25, 50, 75, 100)
VERIFICATIONS = ("verified", "unverified", "refuted_by_verifier")
FINDING_STATUSES = (
    "open",
    "fixed",
    "dismissed",
    "disputed",
    "defended",
    "withdrawn",
    "deferred",
    "resolved_unchanged",
    "stale",
    "superseded",
)
STATUS_SOURCES = (
    "review_run",
    "verifier_recheck",
    "defend_withdraw",
    "maintainer_dismiss",
    "outdated",
    "resolved",
    "reply",
    "companion_ui",
)
EVENT_KINDS = (
    "created",
    "reseen",
    "moved",
    "reopened",
    "posted",
    "fixed",
    "dismissed",
    "disputed",
    "defended",
    "withdrawn",
    "deferred",
    "resolved_unchanged",
    "stale",
    "superseded",
    "sibling_recheck",
)


def _in(column: str, values: tuple[str, ...] | tuple[int, ...]) -> str:
    rendered = ", ".join(f"'{v}'" if isinstance(v, str) else str(v) for v in values)
    return f"{column} IN ({rendered})"


def _nullable_in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IS NULL OR {_in(column, values)}"


def _policy(table: str) -> str:
    return f"rls_{table}_tenant_isolation"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")

    op.execute(f"""
        CREATE TABLE {RUNS} (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id VARCHAR(64) NOT NULL DEFAULT '{TENANT_DEFAULT}',
            repo TEXT NOT NULL CHECK (repo ~ '^[^/[:space:]]+/[^/[:space:]]+$'),
            pr_number INTEGER NOT NULL CHECK (pr_number >= 1),
            head_sha TEXT NOT NULL CHECK (head_sha ~ '^[0-9a-f]{{40}}$'),
            base_sha TEXT NOT NULL CHECK (base_sha ~ '^[0-9a-f]{{40}}$'),
            merge_base_sha TEXT
                CHECK (merge_base_sha IS NULL OR merge_base_sha ~ '^[0-9a-f]{{40}}$'),
            runner TEXT NOT NULL CHECK ({_in("runner", RUNNERS)}),
            attempt INTEGER NOT NULL DEFAULT 1 CHECK (attempt >= 1),
            external_run_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            review_sha256 TEXT NOT NULL CHECK (review_sha256 ~ '^[0-9a-f]{{64}}$'),
            trigger TEXT CHECK ({_nullable_in("trigger", TRIGGERS)}),
            model TEXT NOT NULL,
            tier TEXT NOT NULL CHECK ({_in("tier", TIERS)}),
            effort TEXT NOT NULL CHECK ({_in("effort", EFFORTS)}),
            mode TEXT NOT NULL CHECK ({_in("mode", MODES)}),
            status TEXT NOT NULL CHECK ({_in("status", RUN_STATUSES)}),
            status_reason TEXT,
            confidence_score SMALLINT
                CHECK (confidence_score IS NULL OR confidence_score BETWEEN 1 AND 5),
            summary_md TEXT NOT NULL DEFAULT '',
            coverage JSONB NOT NULL DEFAULT '[]'::jsonb,
            files_total INTEGER NOT NULL DEFAULT 0 CHECK (files_total >= 0),
            files_reviewed INTEGER NOT NULL DEFAULT 0 CHECK (files_reviewed >= 0),
            findings_count INTEGER NOT NULL DEFAULT 0 CHECK (findings_count >= 0),
            prompt_versions JSONB,
            review_doc JSONB NOT NULL,
            ingested_by TEXT,
            -- Reserved for later phases (poster, cost accounting, versions).
            skill_version TEXT,
            checks_version TEXT,
            taxonomy_version TEXT,
            kb_docs_version TEXT,
            isolation TEXT,
            conclusion TEXT,
            tokens_in BIGINT CHECK (tokens_in IS NULL OR tokens_in >= 0),
            tokens_out BIGINT CHECK (tokens_out IS NULL OR tokens_out >= 0),
            cost_usd NUMERIC(12, 6) CHECK (cost_usd IS NULL OR cost_usd >= 0),
            duration_ms BIGINT CHECK (duration_ms IS NULL OR duration_ms >= 0),
            github_review_id BIGINT,
            sticky_comment_id BIGINT,
            check_run_id BIGINT,
            error JSONB,
            superseded_by UUID REFERENCES {RUNS}(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_review_runs_identity
                UNIQUE (tenant_id, repo, pr_number, head_sha, runner, attempt),
            CONSTRAINT ck_review_runs_files CHECK (files_reviewed <= files_total)
        )
    """)
    op.execute(
        f"CREATE INDEX ix_review_runs_pr ON {RUNS} (tenant_id, repo, pr_number, created_at DESC)"
    )

    op.execute(f"""
        CREATE TABLE {FINDINGS} (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id VARCHAR(64) NOT NULL DEFAULT '{TENANT_DEFAULT}',
            repo TEXT NOT NULL,
            pr_number INTEGER NOT NULL CHECK (pr_number >= 1),
            fingerprint TEXT NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{{16}}$'),
            first_run_id UUID REFERENCES {RUNS}(id) ON DELETE SET NULL,
            last_run_id UUID REFERENCES {RUNS}(id) ON DELETE SET NULL,
            last_seen_head_sha TEXT NOT NULL CHECK (last_seen_head_sha ~ '^[0-9a-f]{{40}}$'),
            external_finding_id TEXT NOT NULL,
            path TEXT NOT NULL,
            start_line INTEGER NOT NULL CHECK (start_line >= 1),
            end_line INTEGER NOT NULL CHECK (end_line >= start_line),
            side TEXT NOT NULL CHECK ({_in("side", SIDES)}),
            existing_code TEXT NOT NULL DEFAULT '',
            taxonomy_class TEXT NOT NULL,
            mechanism_key TEXT NOT NULL,
            category TEXT NOT NULL,
            severity TEXT NOT NULL CHECK ({_in("severity", SEVERITIES)}),
            confidence SMALLINT NOT NULL CHECK ({_in("confidence", CONFIDENCES)}),
            blocking BOOLEAN NOT NULL DEFAULT FALSE,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            suggestion TEXT,
            fix_prompt TEXT NOT NULL,
            evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
            claims_to_check JSONB NOT NULL DEFAULT '[]'::jsonb,
            prompt_versions JSONB,
            verification TEXT CHECK ({_nullable_in("verification", VERIFICATIONS)}),
            github_comment_id BIGINT,
            github_thread_id TEXT,
            status TEXT NOT NULL DEFAULT 'open' CHECK ({_in("status", FINDING_STATUSES)}),
            status_source TEXT CHECK ({_nullable_in("status_source", STATUS_SOURCES)}),
            status_actor TEXT,
            status_reason TEXT,
            status_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_review_findings_fingerprint
                UNIQUE (tenant_id, repo, pr_number, fingerprint)
        )
    """)
    op.execute(f"CREATE INDEX ix_review_findings_last_run ON {FINDINGS} (last_run_id)")
    op.execute(f"CREATE INDEX ix_review_findings_first_run ON {FINDINGS} (first_run_id)")

    op.execute(f"""
        CREATE TABLE {EVENTS} (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id VARCHAR(64) NOT NULL DEFAULT '{TENANT_DEFAULT}',
            finding_id UUID NOT NULL REFERENCES {FINDINGS}(id) ON DELETE CASCADE,
            run_id UUID REFERENCES {RUNS}(id) ON DELETE SET NULL,
            seq INTEGER NOT NULL CHECK (seq >= 0),
            event TEXT NOT NULL CHECK ({_in("event", EVENT_KINDS)}),
            payload JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            actor TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_review_finding_events_seq UNIQUE (finding_id, seq)
        )
    """)
    op.execute(f"CREATE INDEX ix_review_finding_events_run ON {EVENTS} (run_id)")

    # Append-only: history rows are never rewritten. DELETE stays allowed so a
    # purge (or the cascade from a deleted finding) can remove them. The one
    # UPDATE let through is the ON DELETE SET NULL of run_id when a run is
    # deleted (retention): every other column must be unchanged. The payload
    # keeps external_run_id, so the history still names the run.
    op.execute(f"""
        CREATE FUNCTION {EVENTS}_reject_update() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.run_id IS NOT NULL AND NEW.run_id IS NULL
               AND (NEW.id, NEW.tenant_id, NEW.finding_id, NEW.seq, NEW.event,
                    NEW.payload, NEW.actor, NEW.created_at)
                   IS NOT DISTINCT FROM
                   (OLD.id, OLD.tenant_id, OLD.finding_id, OLD.seq, OLD.event,
                    OLD.payload, OLD.actor, OLD.created_at) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION '{EVENTS} is append-only'
                USING ERRCODE = 'restrict_violation';
        END;
        $$
    """)
    op.execute(
        f"CREATE TRIGGER trg_{EVENTS}_append_only BEFORE UPDATE ON {EVENTS} "
        f"FOR EACH ROW EXECUTE FUNCTION {EVENTS}_reject_update()"
    )

    clause = f"tenant_id = current_setting('{TENANT_SETTING}', true)"
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {_policy(table)} ON {table} USING ({clause}) WITH CHECK ({clause})"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"DROP TABLE IF EXISTS {EVENTS}")
    op.execute(f"DROP FUNCTION IF EXISTS {EVENTS}_reject_update()")
    op.execute(f"DROP TABLE IF EXISTS {FINDINGS}")
    op.execute(f"DROP TABLE IF EXISTS {RUNS}")
