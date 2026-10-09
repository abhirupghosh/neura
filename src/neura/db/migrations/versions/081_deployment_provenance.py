"""Immutable registrations and aggregate shadow assessments (main application DB)."""

from alembic import op

revision = "081_deployment_provenance"
down_revision = "080_deployment_plane"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE TABLE deployment_plane_registrations (
            seq BIGSERIAL UNIQUE NOT NULL,
            id UUID PRIMARY KEY,
            project_id VARCHAR(36) NOT NULL REFERENCES projects(project_id),
            kind TEXT NOT NULL CHECK (kind IN ('policy','canary','source','dependency','approval')),
            registration_key VARCHAR(128) NOT NULL,
            version VARCHAR(128) NOT NULL,
            digest TEXT NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
            registration JSONB NOT NULL CHECK (octet_length(registration::text) <= 65536),
            created_by VARCHAR(36) NOT NULL REFERENCES users(id),
            ingested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            UNIQUE (project_id,id),
            UNIQUE (project_id,kind,registration_key,version)
        )
    """)
    op.execute("""
        CREATE TABLE deployment_plane_assessments (
            seq BIGSERIAL UNIQUE NOT NULL,
            id UUID PRIMARY KEY,
            project_id VARCHAR(36) NOT NULL,
            release_id UUID NOT NULL,
            registration_id UUID NOT NULL,
            assessment JSONB NOT NULL CHECK (octet_length(assessment::text) <= 1048576),
            digest TEXT NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
            created_by VARCHAR(36) NOT NULL REFERENCES users(id),
            ingested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            FOREIGN KEY (project_id,release_id)
                REFERENCES deployment_plane_releases(project_id,id),
            FOREIGN KEY (project_id,registration_id)
                REFERENCES deployment_plane_registrations(project_id,id),
            UNIQUE (project_id,digest)
        )
    """)
    for table in ("registrations", "assessments"):
        op.execute(
            f"CREATE INDEX deployment_plane_{table}_history ON "
            f"deployment_plane_{table}(project_id,seq DESC)"
        )
        op.execute(f"""
            CREATE TRIGGER deployment_plane_{table}_immutable
            BEFORE UPDATE OR DELETE ON deployment_plane_{table}
            FOR EACH ROW EXECUTE FUNCTION deployment_plane_immutable()
        """)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE deployment_plane_assessments")
    op.execute("DROP TABLE deployment_plane_registrations")
