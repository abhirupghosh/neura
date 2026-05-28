"""Merge alembic heads ``040`` (github PR cache) and ``042`` (user identity links).

Revision ID: 043
Revises: 040, 042
Create Date: 2026-05-28

Both branches forked from ``039_linear_issues_parent_id`` and landed
independently on ``main`` (``040`` via the github-repo-view PR, ``041``→``042``
via the automations / identity-link PRs). This is a no-op merge to give
alembic a single head.
"""

from __future__ import annotations

revision = "043"
down_revision = ("040", "042")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
