"""Append-only, project-bound advisory deployment evidence in the main application DB."""

from __future__ import annotations

from alembic import op

revision = "080_deployment_plane"
down_revision = "079_comment_objective_v2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE TABLE deployment_plane_releases (
            seq BIGSERIAL UNIQUE NOT NULL,
            id UUID PRIMARY KEY,
            project_id VARCHAR(36) NOT NULL REFERENCES projects(project_id),
            name VARCHAR(128) NOT NULL,
            manifest_hash TEXT NOT NULL CHECK (manifest_hash ~ '^[0-9a-f]{64}$'),
            manifest JSONB NOT NULL CHECK (octet_length(manifest::text) <= 65536),
            created_by VARCHAR(36) NOT NULL REFERENCES users(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            UNIQUE (project_id, manifest_hash),
            UNIQUE (project_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE deployment_plane_targets (
            project_id VARCHAR(36) NOT NULL,
            release_id UUID NOT NULL,
            repository VARCHAR(201) NOT NULL,
            commit_sha TEXT NOT NULL CHECK (commit_sha ~ '^[0-9a-f]{40}$'),
            environment TEXT NOT NULL CHECK (environment IN ('preview','preprod','production')),
            service VARCHAR(128) NOT NULL,
            PRIMARY KEY (project_id, release_id, repository, commit_sha, environment, service),
            FOREIGN KEY (project_id, release_id)
                REFERENCES deployment_plane_releases(project_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE deployment_plane_observations (
            seq BIGSERIAL UNIQUE NOT NULL,
            id UUID PRIMARY KEY,
            project_id VARCHAR(36) NOT NULL REFERENCES projects(project_id),
            release_id UUID,
            repository VARCHAR(201),
            commit_sha TEXT,
            environment TEXT,
            service VARCHAR(128),
            kind TEXT NOT NULL CHECK (kind IN (
                'provider_sync','deployment','ci','runtime_version','canary',
                'feature','dependency','approval','shadow')),
            source_id VARCHAR(128) NOT NULL,
            source_event_id VARCHAR(128) NOT NULL,
            producer_id VARCHAR(128) NOT NULL,
            trust TEXT NOT NULL CHECK (trust IN (
                'operator_reported','provider_authenticated','runtime_probe','derived')),
            actor_user_id VARCHAR(36) NOT NULL REFERENCES users(id),
            observed_at TIMESTAMPTZ NOT NULL,
            ingested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            expires_at TIMESTAMPTZ NOT NULL,
            payload JSONB NOT NULL CHECK (
                octet_length(payload::text) <= 32768 AND payload->>'kind' = kind),
            idempotency_key TEXT NOT NULL CHECK (idempotency_key ~ '^[0-9a-f]{64}$'),
            content_hash TEXT NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
            UNIQUE (project_id, idempotency_key),
            FOREIGN KEY (project_id, release_id)
                REFERENCES deployment_plane_releases(project_id, id),
            FOREIGN KEY (project_id, release_id, repository, commit_sha, environment, service)
                REFERENCES deployment_plane_targets
                (project_id, release_id, repository, commit_sha, environment, service),
            CHECK (
                (release_id IS NULL AND repository IS NULL AND commit_sha IS NULL
                    AND environment IS NULL AND service IS NULL)
                OR (release_id IS NOT NULL AND repository IS NOT NULL AND commit_sha IS NOT NULL
                    AND environment IS NOT NULL AND service IS NOT NULL)),
            CHECK (observed_at <= ingested_at + interval '5 minutes'),
            CHECK (expires_at >= ingested_at + interval '29 days'
                AND expires_at <= ingested_at + interval '3651 days')
        )
    """)
    op.execute("""
        CREATE TABLE deployment_plane_configs (
            seq BIGSERIAL UNIQUE NOT NULL,
            id UUID PRIMARY KEY,
            project_id VARCHAR(36) NOT NULL REFERENCES projects(project_id),
            config JSONB NOT NULL CHECK (octet_length(config::text) <= 65536),
            created_by VARCHAR(36) NOT NULL REFERENCES users(id),
            ingested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
        )
    """)
    for name, table, columns in (
        ("releases_history", "releases", "project_id, seq DESC"),
        (
            "observations_history",
            "observations",
            "project_id, release_id, observed_at DESC, seq DESC",
        ),
        ("observations_expiry", "observations", "project_id, expires_at"),
        ("configs_history", "configs", "project_id, seq DESC"),
    ):
        op.execute(f"CREATE INDEX deployment_plane_{name} ON deployment_plane_{table}({columns})")
    op.execute("""
        CREATE FUNCTION deployment_plane_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME = 'deployment_plane_observations' AND TG_OP = 'DELETE' THEN
                IF OLD.expires_at <= clock_timestamp() THEN
                    RETURN OLD;
                END IF;
            END IF;
            RAISE EXCEPTION 'deployment plane history is immutable';
        END $$
    """)
    for table in ("releases", "targets", "observations", "configs"):
        op.execute(f"""
            CREATE TRIGGER deployment_plane_{table}_immutable
            BEFORE UPDATE OR DELETE ON deployment_plane_{table}
            FOR EACH ROW EXECUTE FUNCTION deployment_plane_immutable()
        """)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in ("observations", "targets", "configs", "releases"):
        op.execute(f"DROP TABLE deployment_plane_{table}")
    op.execute("DROP FUNCTION deployment_plane_immutable()")
