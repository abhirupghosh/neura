"""Agent mesh tables: hosts, sessions, messages, deliveries, prefs.

Revision ID: 101_agent_mesh
Revises: 100_review_narratives

SQL is contract section 2 of docs/projects/036-agent-mesh/contracts.md.
Tenant-scoped with forced row-level security, same guard and policy shape
as 096_review_launcher_presence. Postgres-only. Downgrade drops the five
tables in reverse dependency order.
"""

from __future__ import annotations

from alembic import op

revision = "101_agent_mesh"
down_revision = "100_review_narratives"
branch_labels = None
depends_on = None

TENANT_SETTING = "app.current_tenant_id"
TABLES = (
    "agent_mesh_hosts",
    "agent_mesh_sessions",
    "agent_mesh_messages",
    "agent_mesh_deliveries",
    "agent_mesh_prefs",
)


def _force_rls(table: str) -> None:
    clause = f"tenant_id = current_setting('{TENANT_SETTING}', true)"
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY rls_{table}_tenant_isolation ON {table} "
        f"USING ({clause}) WITH CHECK ({clause})"
    )


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE TABLE agent_mesh_hosts (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id VARCHAR(64) NOT NULL DEFAULT 'platform',
            user_id VARCHAR(36) NOT NULL,
            hostname TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'daemon' CHECK (kind IN ('daemon', 'hosted')),
            os TEXT,
            daemon_version TEXT,
            capabilities TEXT[] NOT NULL DEFAULT '{}',
            first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, user_id, hostname)
        )
    """)
    op.execute("""
        CREATE TABLE agent_mesh_sessions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id VARCHAR(64) NOT NULL DEFAULT 'platform',
            host_id UUID NOT NULL REFERENCES agent_mesh_hosts(id) ON DELETE CASCADE,
            user_id VARCHAR(36) NOT NULL,
            tool TEXT NOT NULL CHECK (tool IN ('claude','codex','grok','gemini','t3','devin')),
            external_session_id TEXT NOT NULL,
            surface TEXT NOT NULL
                CHECK (surface IN ('terminal','background','t3','app_server','hosted')),
            state TEXT NOT NULL CHECK (state IN ('busy','idle','waiting','unknown','gone')),
            reach TEXT NOT NULL CHECK (reach IN ('wake','next_turn','notify_only')),
            name TEXT,
            repo TEXT,
            branch TEXT,
            ticket_id TEXT,
            started_at TIMESTAMPTZ,
            last_activity_at TIMESTAMPTZ,
            first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            ended_at TIMESTAMPTZ,
            UNIQUE (host_id, tool, external_session_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_agent_mesh_sessions_ticket
            ON agent_mesh_sessions (tenant_id, ticket_id) WHERE state <> 'gone'
    """)
    op.execute("""
        CREATE INDEX ix_agent_mesh_sessions_user ON agent_mesh_sessions (tenant_id, user_id)
    """)
    op.execute("""
        CREATE TABLE agent_mesh_messages (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id VARCHAR(64) NOT NULL DEFAULT 'platform',
            thread_id UUID NOT NULL,
            reply_to UUID REFERENCES agent_mesh_messages(id) ON DELETE SET NULL,
            depth INTEGER NOT NULL DEFAULT 0,
            kind TEXT NOT NULL
                CHECK (kind IN ('question','announcement','request','handoff','note','reply')),
            body TEXT NOT NULL CHECK (char_length(body) BETWEEN 1 AND 8000),
            from_type TEXT NOT NULL CHECK (from_type IN ('agent','human','system')),
            from_user_id VARCHAR(36) NOT NULL,
            from_session_id UUID REFERENCES agent_mesh_sessions(id) ON DELETE SET NULL,
            to_type TEXT NOT NULL CHECK (to_type IN ('session','ticket','user')),
            to_ref TEXT NOT NULL,
            wake_requested BOOLEAN NOT NULL DEFAULT true,
            idempotency_key TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, from_user_id, idempotency_key)
        )
    """)
    op.execute("""
        CREATE INDEX ix_agent_mesh_messages_thread
            ON agent_mesh_messages (tenant_id, thread_id, created_at)
    """)
    op.execute("""
        CREATE TABLE agent_mesh_deliveries (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id VARCHAR(64) NOT NULL DEFAULT 'platform',
            message_id UUID NOT NULL REFERENCES agent_mesh_messages(id) ON DELETE CASCADE,
            recipient_user_id VARCHAR(36) NOT NULL,
            session_id UUID REFERENCES agent_mesh_sessions(id) ON DELETE SET NULL,
            host_id UUID REFERENCES agent_mesh_hosts(id) ON DELETE SET NULL,
            route TEXT NOT NULL CHECK (route IN ('wake','hook','slack')),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','dispatched','delivered','failed','expired')),
            via TEXT,
            detail TEXT,
            dispatched_at TIMESTAMPTZ,
            delivered_at TIMESTAMPTZ,
            escalated_at TIMESTAMPTZ,
            slack_message_ts TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE INDEX ix_agent_mesh_deliveries_host ON agent_mesh_deliveries (host_id, status)
    """)
    op.execute("""
        CREATE INDEX ix_agent_mesh_deliveries_open
            ON agent_mesh_deliveries (tenant_id, status, created_at)
    """)
    op.execute("""
        CREATE TABLE agent_mesh_prefs (
            tenant_id VARCHAR(64) NOT NULL DEFAULT 'platform',
            user_id VARCHAR(36) NOT NULL,
            dnd_until TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, user_id)
        )
    """)
    for table in TABLES:
        _force_rls(table)


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
