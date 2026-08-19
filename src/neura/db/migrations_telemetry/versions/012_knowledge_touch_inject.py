"""Allow ``inject`` on knowledge-touch (instruction pack vs explicit Read).

Revision ID: 012
Revises: 011

Claude ``nested_memory``, Grok ``agents_md_files``, and Codex
``world_state.agents_md`` are auto-injected context — not tool Reads.
They land as ``action='inject'`` with ``extras.origin`` of
``injected_root`` or ``injected_nested``.
"""

from __future__ import annotations

from alembic import op

revision = "012"
down_revision = "011"
branch_labels = None
depends_on = None

_ACTIONS = (
    "read",
    "edit",
    "write",
    "search",
    "patch",
    "create",
    "delete",
    "rename",
    "inject",
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    rendered = ",".join(f"'{v}'" for v in _ACTIONS)
    op.execute(
        "ALTER TABLE telemetry_fact_knowledge_touch "
        "DROP CONSTRAINT IF EXISTS ck_knowledge_touch_action"
    )
    op.execute(
        "ALTER TABLE telemetry_fact_knowledge_touch "
        f"ADD CONSTRAINT ck_knowledge_touch_action CHECK (action IN ({rendered}))"
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    old = ",".join(
        f"'{v}'"
        for v in (
            "read",
            "edit",
            "write",
            "search",
            "patch",
            "create",
            "delete",
            "rename",
        )
    )
    op.execute(
        "ALTER TABLE telemetry_fact_knowledge_touch "
        "DROP CONSTRAINT IF EXISTS ck_knowledge_touch_action"
    )
    op.execute(
        "ALTER TABLE telemetry_fact_knowledge_touch "
        f"ADD CONSTRAINT ck_knowledge_touch_action CHECK (action IN ({old}))"
    )
