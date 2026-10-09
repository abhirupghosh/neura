"""Join the native-session and deployment-plane migration branches.

Revision ID: 082_merge_sessions_plane
Revises: 080_native_sessions, 081_deployment_provenance
"""

from __future__ import annotations

revision = "082_merge_sessions_plane"
down_revision = ("080_native_sessions", "081_deployment_provenance")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
