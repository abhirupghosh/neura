"""Phase 2 lookup table: ``tool_taxonomy`` + seed (NEURA-647).

The companion table to migration ``002_fact_events``. Maps
``(provider, raw_tool_name)`` → ``(canonical_name, category)`` so the
derivation service in :mod:`neura.telemetry.derivation.event` can
project Claude's ``Bash``, Codex's ``exec_command``, the various MCP
``mcp__*`` tools, and future built-ins onto a stable rollup vocabulary
without hard-coding the mapping into Python source.

Why a separate migration:

* The schema definition (`002_fact_events`) and the rolling seed data
  (this migration + future seed-only migrations) evolve on different
  cadences. Splitting them keeps the schema commit lean and the seed
  commit greppable as "this is what the taxonomy looked like on day
  N".
* When a new built-in tool ships (Codex's June release, Claude Code's
  next ``Skill`` rev), the update is a new migration ``00X_*_seed.py``
  doing ``INSERT ... ON CONFLICT (provider, tool_name_raw) DO NOTHING``.
  The schema migration stays untouched.

Seed values are pulled from a live ``telemetry_events`` enumeration
(see PR body for the exact query). Re-running this migration is
idempotent — every insert is ``ON CONFLICT (provider, tool_name_raw)
DO NOTHING``. A separate ``scripts/seed_tool_taxonomy.py --discover``
flow (later commit in this PR) scans the telemetry DB for unseen
``(provider, raw)`` pairs and proposes mappings for the next seed
migration.

Not a hypertable. Few hundred rows max, non-time-series semantics —
plain BTREE on the natural-key PK ``(provider, tool_name_raw)`` is the
correct shape.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "003"
down_revision = "002"
branch_labels = None
depends_on = None


# Seed values for ``tool_taxonomy``. Each tuple is
# ``(provider, tool_name_raw, tool_name_canonical, category)``. Pulled
# from the live ``telemetry_events`` distinct-tool query (>3-day window
# on the prod telemetry DB) documented in the PR body. Sorted by
# (provider, raw_name) within each provider block so adding a new
# entry is obvious in code review.
#
# Canonical name conventions:
#
# * ``shell`` — any bash/exec_command flavour. First-token classification
#   (``git`` / ``uv`` / ``pytest`` / ``gh`` / ``docker``) is derived
#   separately at extraction time into ``bash_command_class``; the
#   canonical name stays bucket-level so per-bucket rollups stay clean.
# * ``file_read`` / ``file_edit`` / ``file_write`` — Claude's Read /
#   Edit / Write trio plus Codex's ``view_image`` (which behaves like
#   a read against an image). The ``file_path`` column captures the
#   actual path.
# * ``search`` — Glob / Grep (Claude) and any future search-class tools.
# * ``subagent_*`` — ``Task*`` family (Claude) + ``spawn_agent`` etc.
#   (Codex). ``subagent_spawn`` is the canonical name for the spawn
#   itself; the ``subagent_type`` column captures which subagent slug.
# * ``plan_*`` — TodoWrite / EnterPlanMode / ExitPlanMode / update_plan.
# * ``browser_*`` — Codex's pre-Bridge browser tools.
# * ``mcp_list`` — Codex's MCP introspection.
#
# MCP server tools (``mcp__<server>__<tool>``) are intentionally not in
# the seed: they're discovered dynamically per-server and bucket as
# ``category='mcp'`` via the fallback in the derivation service.
_TAXONOMY_SEED: tuple[tuple[str, str, str, str], ...] = (
    # ---------------- Claude built-ins ----------------
    ("claude", "Agent", "subagent_spawn", "agent"),
    ("claude", "AskUserQuestion", "ask_user", "agent"),
    ("claude", "Bash", "shell", "shell"),
    ("claude", "CronCreate", "cron_create", "agent"),
    ("claude", "Edit", "file_edit", "filesystem"),
    ("claude", "EnterPlanMode", "plan_enter", "plan"),
    ("claude", "EnterWorktree", "worktree_enter", "agent"),
    ("claude", "ExitPlanMode", "plan_exit", "plan"),
    ("claude", "ExitWorktree", "worktree_exit", "agent"),
    ("claude", "Glob", "search", "search"),
    ("claude", "Grep", "search", "search"),
    ("claude", "Monitor", "monitor", "agent"),
    ("claude", "PushNotification", "push_notification", "agent"),
    ("claude", "Read", "file_read", "filesystem"),
    ("claude", "ScheduleWakeup", "schedule_wakeup", "agent"),
    ("claude", "SendMessage", "send_message", "agent"),
    ("claude", "SendUserFile", "send_file", "agent"),
    ("claude", "Skill", "skill_invoke", "agent"),
    ("claude", "StructuredOutput", "structured_output", "agent"),
    ("claude", "Task", "subagent_spawn", "agent"),
    ("claude", "TaskCreate", "subagent_spawn", "agent"),
    ("claude", "TaskGet", "subagent_get", "agent"),
    ("claude", "TaskList", "subagent_list", "agent"),
    ("claude", "TaskOutput", "subagent_output", "agent"),
    ("claude", "TaskStop", "subagent_stop", "agent"),
    ("claude", "TaskUpdate", "subagent_update", "agent"),
    ("claude", "TeamCreate", "team_create", "agent"),
    ("claude", "TeamDelete", "team_delete", "agent"),
    ("claude", "TodoWrite", "plan_update", "plan"),
    ("claude", "ToolSearch", "tool_search", "agent"),
    ("claude", "WebFetch", "web_fetch", "network"),
    ("claude", "WebSearch", "web_search", "network"),
    ("claude", "Workflow", "workflow", "agent"),
    ("claude", "Write", "file_write", "filesystem"),
    ("claude", "bash", "shell", "shell"),
    # ---------------- Codex built-ins ----------------
    ("codex", "browser_close", "browser_close", "network"),
    ("codex", "browser_console_messages", "browser_console", "network"),
    ("codex", "browser_evaluate", "browser_eval", "network"),
    ("codex", "browser_navigate", "browser_navigate", "network"),
    ("codex", "browser_resize", "browser_resize", "network"),
    ("codex", "browser_run_code_unsafe", "browser_eval", "network"),
    ("codex", "browser_snapshot", "browser_snapshot", "network"),
    ("codex", "browser_tabs", "browser_tabs", "network"),
    ("codex", "browser_take_screenshot", "browser_screenshot", "network"),
    ("codex", "close_agent", "subagent_stop", "agent"),
    ("codex", "exec_command", "shell", "shell"),
    ("codex", "list_mcp_resources", "mcp_list", "mcp"),
    ("codex", "read_thread_terminal", "agent_read", "agent"),
    ("codex", "send_input", "shell_stdin", "shell"),
    ("codex", "spawn_agent", "subagent_spawn", "agent"),
    ("codex", "update_plan", "plan_update", "plan"),
    ("codex", "view_image", "file_read", "filesystem"),
    ("codex", "wait_agent", "subagent_wait", "agent"),
    ("codex", "write_stdin", "shell_stdin", "shell"),
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        "tool_taxonomy",
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("tool_name_raw", sa.Text(), nullable=False),
        sa.Column("tool_name_canonical", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.PrimaryKeyConstraint("provider", "tool_name_raw"),
        sa.CheckConstraint(
            "category IN ('shell','filesystem','search','agent','plan','network','mcp','other')",
            name="ck_tool_taxonomy_category",
        ),
    )

    # Inline literal INSERT — every seed value is a repository-controlled
    # constant from the module-level tuple, so no user input flows
    # through here and parameterised-query overhead is unnecessary.
    # ``ON CONFLICT DO NOTHING`` keeps re-runs against a partial table
    # safe (e.g. operator hand-seeded a couple of rows for testing).
    if _TAXONOMY_SEED:
        rendered_rows = ", ".join(
            f"('{provider}', '{raw}', '{canonical}', '{category}')"
            for provider, raw, canonical, category in _TAXONOMY_SEED
        )
        op.execute(
            "INSERT INTO tool_taxonomy "
            "(provider, tool_name_raw, tool_name_canonical, category) "
            f"VALUES {rendered_rows} "
            "ON CONFLICT (provider, tool_name_raw) DO NOTHING"
        )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_table("tool_taxonomy")
