"""Live review storage: the job queue, the event inbox, CLI sessions, repo settings.

Revision ID: 089_review_live
Revises: 088_review_run_intake

neura-review goes live (``neura-review/docs/LIVE-CONTRACT.md`` section 3.1):
Neura queues review, reply and re-check jobs for a worker, normalizes GitHub
review events into an inbox, and keeps the CLI session each PR's agent
continues across turns.

* ``review_repo_settings``: per-repo flags and limits. An absent row means
  every default (posting on, check on, conversation on, 3000 lines, 150 files,
  600 s debounce).
* ``review_inbox``: one row per (delivery, kind). ``finding_id`` is set when the
  event is in one of our finding threads. ``consumed_by`` records which
  handler took it (``ignored`` for our own and other bots' comments).
* ``review_jobs``: the queue. ``dedupe_key`` is unique among live jobs
  (``pending``, ``claimed``, ``running``), so a redelivery or a repeated event
  never queues twice. ``review_jobs_claimable`` serves the
  ``FOR UPDATE SKIP LOCKED`` claim.
* ``review_sessions``: the CLI session of a PR's agent; at most one
  ``active`` per (tenant, repo, pr).
* ``user_api_tokens`` gains ``kind`` and ``scopes``: a ``review_bot`` row has no
  user and carries ``reviews:*`` scopes. ``user_id`` becomes nullable with a
  CHECK tying it to the kind, so every existing (user) row is unchanged and the
  user lookup (an inner join on ``users``) can never match a bot token.
* ``review_findings`` and ``review_runs`` gain the posting columns, and the
  finding event log accepts the live event kinds.

Postgres-only, like every migration in this tree. Downgrade drops the new
tables, deletes ``review_bot`` token rows and restores the 088 shape.
"""

from __future__ import annotations

from alembic import op

revision = "089_review_live"
down_revision = "088_review_run_intake"
branch_labels = None
depends_on = None

TENANT_DEFAULT = "platform"
TENANT_SETTING = "app.current_tenant_id"

SETTINGS = "review_repo_settings"
INBOX = "review_inbox"
JOBS = "review_jobs"
SESSIONS = "review_sessions"
NEW_TABLES = (SETTINGS, INBOX, JOBS, SESSIONS)

JOB_KINDS = ("review", "reply", "recheck")
JOB_STATUSES = (
    "pending",
    "claimed",
    "running",
    "succeeded",
    "failed",
    "cancelled",
    "skipped",
    "superseded",
)
LIVE_JOB_STATUSES = ("pending", "claimed", "running")
INBOX_KINDS = (
    "push",
    "command",
    "thread_reply",
    "mention",
    "thread_resolved",
    "thread_unresolved",
    "review_submitted",
    "pr_closed",
    "comment",
)
INBOX_CONSUMERS = ("reply", "recheck", "status", "review", "ignored")
SESSION_REVIEWERS = ("claude", "codex")
SESSION_STATUSES = ("active", "rolled_over", "broken")
TOKEN_KINDS = ("user", "review_bot")

# 087's event kinds plus the live ones.
EVENT_KINDS_087 = (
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
LIVE_EVENT_KINDS = (
    "explanation",
    "replied",
    "suggested",
    "resolved",
    "unresolved",
    "recheck_failed",
)
EVENT_KINDS = EVENT_KINDS_087 + LIVE_EVENT_KINDS
EVENT_CHECK = "review_finding_events_event_check"

_SHA_RE = "'^[0-9a-f]{40}$'"


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _policy(table: str) -> str:
    return f"rls_{table}_tenant_isolation"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    tenant = f"tenant_id VARCHAR(64) NOT NULL DEFAULT '{TENANT_DEFAULT}'"
    repo_check = "CHECK (repo ~ '^[^/[:space:]]+/[^/[:space:]]+$')"

    op.execute(f"""
        CREATE TABLE {SETTINGS} (
            {tenant},
            repo TEXT NOT NULL {repo_check},
            posting_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            check_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            conversation_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            max_changed_lines INTEGER NOT NULL DEFAULT 3000 CHECK (max_changed_lines >= 1),
            max_changed_files INTEGER NOT NULL DEFAULT 150 CHECK (max_changed_files >= 1),
            debounce_seconds INTEGER NOT NULL DEFAULT 600 CHECK (debounce_seconds >= 0),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, repo)
        )
    """)

    op.execute(f"""
        CREATE TABLE {INBOX} (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            {tenant},
            delivery_id TEXT NOT NULL,
            kind TEXT NOT NULL CHECK ({_in("kind", INBOX_KINDS)}),
            repo TEXT NOT NULL {repo_check},
            pr_number INTEGER NOT NULL CHECK (pr_number >= 1),
            head_sha TEXT CHECK (head_sha IS NULL OR head_sha ~ {_SHA_RE}),
            finding_id UUID REFERENCES review_findings(id) ON DELETE SET NULL,
            github_comment_id BIGINT,
            github_thread_id TEXT,
            in_reply_to_id BIGINT,
            actor_login TEXT NOT NULL,
            actor_association TEXT,
            actor_is_bot BOOLEAN NOT NULL,
            actor_is_pr_author BOOLEAN NOT NULL,
            body TEXT,
            command JSONB,
            payload JSONB NOT NULL,
            consumed_by TEXT CHECK (consumed_by IS NULL OR {_in("consumed_by", INBOX_CONSUMERS)}),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        f"CREATE UNIQUE INDEX review_inbox_delivery ON {INBOX} (tenant_id, delivery_id, kind)"
    )
    op.execute(f"CREATE INDEX review_inbox_pr ON {INBOX} (tenant_id, repo, pr_number, created_at)")

    op.execute(f"""
        CREATE TABLE {JOBS} (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            {tenant},
            kind TEXT NOT NULL CHECK ({_in("kind", JOB_KINDS)}),
            repo TEXT NOT NULL {repo_check},
            pr_number INTEGER NOT NULL CHECK (pr_number >= 1),
            head_sha TEXT NOT NULL CHECK (head_sha ~ {_SHA_RE}),
            run_id UUID REFERENCES review_runs(id) ON DELETE SET NULL,
            inbox_id UUID REFERENCES {INBOX}(id) ON DELETE SET NULL,
            dedupe_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK ({_in("status", JOB_STATUSES)}),
            status_reason TEXT,
            not_before TIMESTAMPTZ NOT NULL DEFAULT now(),
            attempts SMALLINT NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            max_attempts SMALLINT NOT NULL DEFAULT 2 CHECK (max_attempts >= 1),
            claimed_by TEXT,
            lease_expires_at TIMESTAMPTZ,
            sandbox_id TEXT,
            usage JSONB,
            actions JSONB,
            result JSONB,
            error JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        f"CREATE UNIQUE INDEX review_jobs_live_dedupe ON {JOBS} (tenant_id, dedupe_key) "
        f"WHERE {_in('status', LIVE_JOB_STATUSES)}"
    )
    op.execute(
        f"CREATE INDEX review_jobs_claimable ON {JOBS} (not_before) WHERE status = 'pending'"
    )
    op.execute(f"CREATE INDEX review_jobs_pr ON {JOBS} (tenant_id, repo, pr_number, status)")
    op.execute(
        f"CREATE INDEX review_jobs_leases ON {JOBS} (lease_expires_at) "
        "WHERE status IN ('claimed', 'running')"
    )

    op.execute(f"""
        CREATE TABLE {SESSIONS} (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            {tenant},
            repo TEXT NOT NULL {repo_check},
            pr_number INTEGER NOT NULL CHECK (pr_number >= 1),
            reviewer TEXT NOT NULL CHECK ({_in("reviewer", SESSION_REVIEWERS)}),
            cli_session_id TEXT NOT NULL,
            origin_run_id UUID REFERENCES review_runs(id) ON DELETE SET NULL,
            head_sha TEXT NOT NULL CHECK (head_sha ~ {_SHA_RE}),
            turn INTEGER NOT NULL DEFAULT 0 CHECK (turn >= 0),
            archive_path TEXT NOT NULL,
            archive_sha256 TEXT NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{{64}}$'),
            context_tokens INTEGER,
            status TEXT NOT NULL DEFAULT 'active' CHECK ({_in("status", SESSION_STATUSES)}),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        f"CREATE UNIQUE INDEX review_sessions_active ON {SESSIONS} (tenant_id, repo, pr_number) "
        "WHERE status = 'active'"
    )

    op.execute(
        "ALTER TABLE review_findings "
        "ADD COLUMN github_review_comment_node_id TEXT, "
        "ADD COLUMN posted_at TIMESTAMPTZ, "
        "ADD COLUMN resolved_by_bot_sha TEXT "
        f"CHECK (resolved_by_bot_sha IS NULL OR resolved_by_bot_sha ~ {_SHA_RE}), "
        "ADD COLUMN disputed_by_human BOOLEAN NOT NULL DEFAULT FALSE"
    )
    op.execute(
        "ALTER TABLE review_runs ADD COLUMN posted_at TIMESTAMPTZ, ADD COLUMN post_error JSONB"
    )
    op.execute(f"ALTER TABLE review_finding_events DROP CONSTRAINT {EVENT_CHECK}")
    op.execute(
        f"ALTER TABLE review_finding_events ADD CONSTRAINT {EVENT_CHECK} "
        f"CHECK ({_in('event', EVENT_KINDS)})"
    )

    op.execute("ALTER TABLE user_api_tokens ALTER COLUMN user_id DROP NOT NULL")
    op.execute(
        "ALTER TABLE user_api_tokens "
        "ADD COLUMN kind TEXT NOT NULL DEFAULT 'user', "
        "ADD COLUMN scopes TEXT[] NOT NULL DEFAULT '{}'"
    )
    op.execute(
        "ALTER TABLE user_api_tokens ADD CONSTRAINT ck_user_api_tokens_kind CHECK ("
        "(kind = 'user' AND user_id IS NOT NULL) OR (kind = 'review_bot' AND user_id IS NULL))"
    )

    clause = f"tenant_id = current_setting('{TENANT_SETTING}', true)"
    for table in NEW_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {_policy(table)} ON {table} USING ({clause}) WITH CHECK ({clause})"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE user_api_tokens DROP CONSTRAINT IF EXISTS ck_user_api_tokens_kind")
    op.execute("DELETE FROM user_api_tokens WHERE kind <> 'user' OR user_id IS NULL")
    op.execute("ALTER TABLE user_api_tokens DROP COLUMN IF EXISTS scopes")
    op.execute("ALTER TABLE user_api_tokens DROP COLUMN IF EXISTS kind")
    op.execute("ALTER TABLE user_api_tokens ALTER COLUMN user_id SET NOT NULL")

    op.execute(
        f"DELETE FROM review_finding_events WHERE event IN "
        f"({', '.join(repr(v) for v in LIVE_EVENT_KINDS)})"
    )
    op.execute(f"ALTER TABLE review_finding_events DROP CONSTRAINT IF EXISTS {EVENT_CHECK}")
    op.execute(
        f"ALTER TABLE review_finding_events ADD CONSTRAINT {EVENT_CHECK} "
        f"CHECK ({_in('event', EVENT_KINDS_087)})"
    )
    op.execute("ALTER TABLE review_runs DROP COLUMN IF EXISTS post_error")
    op.execute("ALTER TABLE review_runs DROP COLUMN IF EXISTS posted_at")
    for column in (
        "disputed_by_human",
        "resolved_by_bot_sha",
        "posted_at",
        "github_review_comment_node_id",
    ):
        op.execute(f"ALTER TABLE review_findings DROP COLUMN IF EXISTS {column}")
    op.execute(f"DROP TABLE IF EXISTS {SESSIONS}")
    op.execute(f"DROP TABLE IF EXISTS {JOBS}")
    op.execute(f"DROP TABLE IF EXISTS {INBOX}")
    op.execute(f"DROP TABLE IF EXISTS {SETTINGS}")
