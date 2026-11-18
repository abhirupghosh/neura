"""Review MCP: action audit, agent feedback, and three finding event kinds.

Revision ID: 098_review_mcp
Revises: 096_review_launcher_presence

neura-review LIVE-CONTRACT amendment A6.3 (proposed): the hosted review MCP at
``/mcp/reviews`` (``neura.reviews_mcp``).

* ``review_mcp_audit_log``: one row per action-tool call (``set_finding_status``,
  ``request_rereview``, ``rate_finding``, ``submit_feedback``), accepted, refused or failed:
  the user, the API token id, the tool, its arguments and its result.
* ``review_mcp_feedback``: what coding agents tell us through the MCP. ``kind='tool'`` is
  feedback about an MCP tool (what the agent tried, what went wrong or was missing).
  ``kind='finding_rating'`` rates one review finding ``useful``, ``wrong`` or ``unclear``; the
  rating is also fed to the review's own feedback model as a weak signal (a D12
  ``ReactionAdded`` by an ``agent`` actor), whose ``reaction``, ``signal``, ``polarity`` and
  ``weight`` are stored with it.
* ``review_finding_events.event`` gains ``fix_claimed`` (an agent says a finding is fixed; a
  recheck decides), ``rereview_requested`` and ``reaction`` (a rating's weak signal). A6.3 names
  the first two; ``reaction`` is Neura's own.

Numbering: PR #501 adds ``097_user_github_tokens`` off ``096_review_launcher_presence`` too.
Whichever merges second must point its ``down_revision`` at the other so Alembic keeps one
head (and update ``tests/test_migration_heads.py``).

Both tables are tenant-scoped with forced row-level security, like the other review tables.
Postgres-only. Downgrade drops the tables and restores the 089 event CHECK (after deleting rows
of the new kinds, which the old CHECK would reject).
"""

from __future__ import annotations

from alembic import op

revision = "098_review_mcp"
down_revision = "096_review_launcher_presence"
branch_labels = None
depends_on = None

TENANT_SETTING = "app.current_tenant_id"
TENANT_DEFAULT = "platform"
AUDIT = "review_mcp_audit_log"
FEEDBACK = "review_mcp_feedback"
NEW_TABLES = (AUDIT, FEEDBACK)

# 087's kinds plus 089's live kinds: the CHECK as 089 left it.
EVENT_KINDS_089 = (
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
    "explanation",
    "replied",
    "suggested",
    "resolved",
    "unresolved",
    "recheck_failed",
)
MCP_EVENT_KINDS = ("fix_claimed", "rereview_requested", "reaction")
EVENT_KINDS = EVENT_KINDS_089 + MCP_EVENT_KINDS
EVENT_CHECK = "review_finding_events_event_check"

AUDIT_TOOLS = ("set_finding_status", "request_rereview", "rate_finding", "submit_feedback")
FEEDBACK_KINDS = ("tool", "finding_rating")
SEVERITIES = ("low", "medium", "high", "blocker")
RATINGS = ("useful", "wrong", "unclear")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    tenant = f"tenant_id VARCHAR(64) NOT NULL DEFAULT '{TENANT_DEFAULT}'"
    repo_check = "CHECK (repo IS NULL OR repo ~ '^[^/[:space:]]+/[^/[:space:]]+$')"

    op.execute(f"""
        CREATE TABLE {AUDIT} (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            {tenant},
            user_id VARCHAR(36) NOT NULL REFERENCES users(id),
            token_id TEXT,
            tool TEXT NOT NULL CHECK ({_in("tool", AUDIT_TOOLS)}),
            repo TEXT {repo_check},
            pr_number INTEGER CHECK (pr_number IS NULL OR pr_number >= 1),
            arguments JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            result JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            outcome TEXT NOT NULL CHECK (outcome IN ('accepted', 'refused', 'error')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute(f"CREATE INDEX ix_{AUDIT}_pr ON {AUDIT} (tenant_id, repo, pr_number, created_at)")
    op.execute(f"CREATE INDEX ix_{AUDIT}_user ON {AUDIT} (user_id, created_at)")

    op.execute(f"""
        CREATE TABLE {FEEDBACK} (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            {tenant},
            kind TEXT NOT NULL CHECK ({_in("kind", FEEDBACK_KINDS)}),
            user_id VARCHAR(36) NOT NULL REFERENCES users(id),
            token_id TEXT,
            agent TEXT CHECK (agent IS NULL OR length(agent) <= 100),
            tool_name TEXT CHECK (tool_name IS NULL OR length(tool_name) <= 100),
            tried TEXT CHECK (tried IS NULL OR length(tried) <= 4000),
            problem TEXT CHECK (problem IS NULL OR length(problem) <= 4000),
            severity TEXT CHECK (severity IS NULL OR {_in("severity", SEVERITIES)}),
            repo TEXT {repo_check},
            pr_number INTEGER CHECK (pr_number IS NULL OR pr_number >= 1),
            run_id TEXT CHECK (run_id IS NULL OR length(run_id) <= 100),
            finding_id UUID REFERENCES review_findings(id) ON DELETE SET NULL,
            fingerprint TEXT CHECK (fingerprint IS NULL OR fingerprint ~ '^[0-9a-f]{{16}}$'),
            rating TEXT CHECK (rating IS NULL OR {_in("rating", RATINGS)}),
            reason TEXT CHECK (reason IS NULL OR length(reason) <= 2000),
            reaction TEXT,
            signal TEXT,
            polarity SMALLINT CHECK (polarity IS NULL OR polarity IN (-1, 0, 1)),
            weight REAL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_{FEEDBACK}_shape CHECK (
                (kind = 'tool' AND tool_name IS NOT NULL AND problem IS NOT NULL
                    AND severity IS NOT NULL AND rating IS NULL)
                OR (kind = 'finding_rating' AND rating IS NOT NULL AND reason IS NOT NULL
                    AND fingerprint IS NOT NULL AND repo IS NOT NULL AND pr_number IS NOT NULL)
            )
        )
    """)
    op.execute(f"CREATE INDEX ix_{FEEDBACK}_time ON {FEEDBACK} (tenant_id, kind, created_at DESC)")
    op.execute(f"CREATE INDEX ix_{FEEDBACK}_finding ON {FEEDBACK} (finding_id)")

    op.execute(f"ALTER TABLE review_finding_events DROP CONSTRAINT {EVENT_CHECK}")
    op.execute(
        f"ALTER TABLE review_finding_events ADD CONSTRAINT {EVENT_CHECK} "
        f"CHECK ({_in('event', EVENT_KINDS)})"
    )

    clause = f"tenant_id = current_setting('{TENANT_SETTING}', true)"
    for table in NEW_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY rls_{table}_tenant_isolation ON {table} "
            f"USING ({clause}) WITH CHECK ({clause})"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute(f"ALTER TABLE review_finding_events DROP CONSTRAINT IF EXISTS {EVENT_CHECK}")
    # As 089's downgrade: drop the rows the old CHECK rejects. The table has forced RLS, so
    # bind the default tenant (v1 is single-tenant) for a role that does not bypass RLS.
    op.execute(f"SELECT set_config('{TENANT_SETTING}', '{TENANT_DEFAULT}', true)")
    op.execute(
        "DELETE FROM review_finding_events WHERE "
        f"event IN ({', '.join(repr(k) for k in MCP_EVENT_KINDS)})"
    )
    op.execute(
        f"ALTER TABLE review_finding_events ADD CONSTRAINT {EVENT_CHECK} "
        f"CHECK ({_in('event', EVENT_KINDS_089)})"
    )
