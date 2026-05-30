"""TodoDailyBrief — the daily to-do brief as an Automation kind (project 016).

The morning to-do brief rides the project-014 Automations primitive instead
of bespoke scheduling/delivery infrastructure (spec
``docs/projects/016-neura-todo-layer/spec.md`` §"Brief = Automation"). One
``automations`` row binds this kind to a schedule + the owner; the
runner spins a Chat per run (ADR-0019 "Run = Chat"), and the kind reads the
owner's open commitments straight from the to-do projection and folds them
into three typed block lists:

* ``todo_open_list``      — every live (``active`` / snoozed-elapsed) item.
* ``todo_overdue``        — the subset whose ``due_at`` is in the past.
* ``todo_captured_today`` — items captured inside the lookback window.

Design choices, documented per the house "make a reasonable choice and
write it down" rule and mirroring the precedent kinds
(:mod:`neura.automations.kinds.github_ship_brief`,
:mod:`neura.automations.kinds.meeting_brief`):

1. **Owner-scoped, repository-enforced (spec premise #5).** Every read goes
   through :class:`~neura.db.repositories.todo_repo.TodoRepository` gated on
   ``ctx.owner_user_id`` — there is no un-scoped path to a row, so one
   user's brief can never surface another user's commitments. The runner
   threads the *resolved* owner (fan-out child → the per-person user; leaf
   run → the automation owner) onto ``RunContext.owner_user_id``; the kind
   refuses to run without it rather than silently widening the read.

2. **Deterministic from the projection — no LLM in the hot path.** The
   brief is a pure fold over the owner's rows: reruns against the same data
   are byte-stable (this is what makes the ``respx``/fixture test
   deterministic). ``default_model_config`` exists only so the *reply-to-act*
   turn (the user answering "snooze #2 to Friday, done #1" in the chat) has a
   model to drive; the brief render itself never calls it.

3. **Reply-to-act via the to-do MCP write tools.** ``default_tool_grants``
   allowlists the hosted ``todo`` MCP server (snooze / complete / set-due /
   create / list — the write surface delivered in the MCP phase). Because
   each run *is* a Chat, granting those tools turns the in-app brief into the
   PA act-on-it loop for free: the chat agent executes the user's natural-
   language follow-up against the owner-scoped to-do tools. The grant is an
   allowlist string here; the runner/agent binds it to the live MCP server.

4. **``scope='user'`` by default; org fan-out is a documented hook.**
   v1 is the founder as user zero, so the kind reads a single owner. Org
   rollout (one child run per attendee, routed via ``user_identity_links``)
   is the *same* fan-out mechanism :mod:`meeting_brief` already drives — see
   :meth:`TodoDailyBrief._org_fan_out_user_id`. The hook reads the resolved
   per-person ``user_id`` out of ``ctx.fan_out_context`` exactly as
   ``meeting_brief`` does; no org rollout is *built* here (spec non-goal:
   "leave a hook, do not build org rollout").

5. **Read-time fields honoured.** The repository already folds
   ``priority_score`` (Σ value·weight over ``todo_priority_factors``) and
   surfaces snooze-elapsed rows as ``active`` at read time, so the kind
   never recomputes priority or second-guesses a snooze — it consumes the
   projected rows verbatim and sorts open items by ``(priority desc, due
   asc)`` for a stable, scannable order.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar, Literal

import structlog
from pydantic import BaseModel, Field

from neura.automations.base import AutomationKind, BriefBlock, ModelConfig, ToolGrants
from neura.automations.registry import register
from neura.automations.types import Brief, RunContext

log = structlog.get_logger(__name__)

# Hard cap on items rendered per list so a runaway backlog can't produce a
# multi-hundred-block brief. Anything beyond the cap is still counted in the
# summary headline so the brief never lies about scale.
_MAX_ITEMS_PER_LIST = 50

# The hosted to-do MCP server name (project 002 conventions). Granting it as
# the run's tool allowlist is what wires the in-app reply-to-act loop: the
# chat agent calls these owner-scoped write tools when the user answers the
# brief in natural language. Isolated as a module constant so a future
# server rename is a one-line change (the same isolation pattern the NEURA-619
# orchestrator rename used).
TODO_MCP_SERVER = "todo"


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


class TodoDailyBriefInputs(BaseModel):
    """User-facing config for one ``TodoDailyBrief`` instance."""

    captured_window_hours: int = Field(
        default=24,
        ge=1,
        le=24 * 7,
        description=(
            "Lookback window for the 'captured today' list — items created "
            "inside this many hours are surfaced as newly-captured."
        ),
    )
    include_suggested: bool = Field(
        default=False,
        description=(
            "When true, unconfirmed (``suggested``) items also appear in the "
            "open list. Default false: v1 confirms every inferred to-do over "
            "Slack first, so the brief shows confirmed commitments only."
        ),
    )


# ---------------------------------------------------------------------------
# Brief blocks
# ---------------------------------------------------------------------------


class TodoBriefSummaryBlock(BriefBlock):
    """Hero card: the day's open / overdue / captured counts."""

    type: Literal["todo_daily_brief.summary"] = "todo_daily_brief.summary"
    headline: str
    open_count: int
    overdue_count: int
    captured_today_count: int
    window_hours: int


class TodoItemRow(BaseModel):
    """One to-do rendered inside a list block.

    A flat, render-friendly projection of a ``todos`` row. ``priority_score``
    is the repository's read-time fold (``None`` when the item has no
    factors); ``ordinal`` is the 1-based position the user references in a
    reply-to-act follow-up ("done #1").
    """

    ordinal: int
    todo_id: str
    title: str
    status: str
    due_at: datetime | None = None
    due_is_inferred: bool = False
    priority_score: float | None = None
    captured_at: datetime | None = None


class TodoOpenListBlock(BriefBlock):
    """``todo_open_list`` — every live commitment, priority-ordered."""

    type: Literal["todo_daily_brief.todo_open_list"] = "todo_daily_brief.todo_open_list"
    items: list[TodoItemRow] = Field(default_factory=list)
    truncated: bool = False


class TodoOverdueBlock(BriefBlock):
    """``todo_overdue`` — open items whose ``due_at`` is already in the past."""

    type: Literal["todo_daily_brief.todo_overdue"] = "todo_daily_brief.todo_overdue"
    items: list[TodoItemRow] = Field(default_factory=list)
    truncated: bool = False


class TodoCapturedTodayBlock(BriefBlock):
    """``todo_captured_today`` — items captured inside the lookback window."""

    type: Literal["todo_daily_brief.todo_captured_today"] = "todo_daily_brief.todo_captured_today"
    items: list[TodoItemRow] = Field(default_factory=list)
    truncated: bool = False


# ---------------------------------------------------------------------------
# Kind
# ---------------------------------------------------------------------------


@register
class TodoDailyBrief(AutomationKind):
    """Per-user daily to-do brief (project 016, v1).

    ``scope='user'`` per founder-as-user-zero; org fan-out (one child run
    per attendee via ``user_identity_links``) is the same mechanism
    :class:`~neura.automations.kinds.meeting_brief.MeetingBrief` already
    drives and is left as a documented hook (see
    :meth:`_org_fan_out_user_id`), not built.
    """

    name: ClassVar[str] = "todo_daily_brief"
    version: ClassVar[int] = 1
    inputs_schema: ClassVar[type[BaseModel]] = TodoDailyBriefInputs
    block_types: ClassVar[list[type[BriefBlock]]] = [
        TodoBriefSummaryBlock,
        TodoOpenListBlock,
        TodoOverdueBlock,
        TodoCapturedTodayBlock,
    ]
    default_model_config: ClassVar[ModelConfig] = ModelConfig(
        provider="deepseek",
        model_id="deepseek/deepseek-v4-pro",
        reasoning_effort="medium",
        max_output_tokens=2048,
        fallback_model=None,
    )
    # Grant the owner-scoped to-do MCP write surface so the in-app
    # reply-to-act loop ("snooze #2 to Friday, done #1") executes (spec
    # §"Brief = Automation" → Run-is-a-chat). The brief render itself uses
    # no tools; the grant is for the follow-up turn.
    default_tool_grants: ClassVar[ToolGrants] = ToolGrants(
        mcp_servers=[TODO_MCP_SERVER],
        dollar_cap=0.5,
    )
    # Daily brief. The *instance* schedule is what actually fires; on
    # create the API seeds it from the owner's Slack-profile timezone (the
    # ``default_schedule_tz`` here is the org fallback when no per-user tz
    # is known yet — see ``_default_schedule_tz_for_owner``). ``07:09`` is
    # an off-:00 minute on purpose so a fleet of per-user briefs doesn't all
    # land on the tick at the same instant.
    default_schedule_cron: ClassVar[str] = "9 7 * * *"
    default_schedule_tz: ClassVar[str] = "UTC"

    async def run(self, ctx: RunContext) -> Brief:
        inputs: TodoDailyBriefInputs = ctx.inputs  # type: ignore[assignment]
        owner_user_id = self._resolve_owner(ctx)
        if not owner_user_id:
            # No resolved owner == nothing safe to read. Refuse loudly
            # rather than widen the query: the runner treats the raise as a
            # strike-2 fallback and the user sees a forensic block, never
            # another user's commitments.
            raise RuntimeError("TodoDailyBrief requires a resolved owner_user_id on the RunContext")

        repo = self._resolve_repo(ctx)
        if repo is None:
            # The DB pool isn't wired (legacy non-DB worker / unit harness
            # without a pool). Land a single, honest summary so the chat
            # thread isn't blank instead of crashing the run.
            await ctx.chat.write_tool_result(
                call_id="todo_daily_brief.bootstrap",
                result=None,
                error={"type": "db_pool_missing"},
            )
            return Brief(
                blocks=[
                    TodoBriefSummaryBlock(
                        headline="To-do storage is not configured.",
                        open_count=0,
                        overdue_count=0,
                        captured_today_count=0,
                        window_hours=inputs.captured_window_hours,
                    )
                ]
            )

        now = datetime.now(UTC)
        window_start = now - timedelta(hours=inputs.captured_window_hours)

        rows = await self._fetch_open_todos(
            ctx=ctx,
            repo=repo,
            owner_user_id=owner_user_id,
            include_suggested=inputs.include_suggested,
        )

        # Sort: highest priority first, then soonest due, then most-recent
        # capture. Deterministic tie-break on id keeps reruns byte-stable.
        rows.sort(key=lambda r: self._sort_key(r), reverse=False)

        open_rows = rows
        overdue_rows = [r for r in rows if self._is_overdue(r, now=now)]
        captured_rows = [r for r in rows if self._is_captured_in_window(r, since=window_start)]

        open_block = self._build_list_block(TodoOpenListBlock, open_rows)
        overdue_block = self._build_list_block(TodoOverdueBlock, overdue_rows)
        captured_block = self._build_list_block(TodoCapturedTodayBlock, captured_rows)

        summary = TodoBriefSummaryBlock(
            headline=self._headline(
                open_count=len(open_rows),
                overdue_count=len(overdue_rows),
                captured_today_count=len(captured_rows),
            ),
            open_count=len(open_rows),
            overdue_count=len(overdue_rows),
            captured_today_count=len(captured_rows),
            window_hours=inputs.captured_window_hours,
        )

        return Brief(blocks=[summary, open_block, overdue_block, captured_block])

    # ------------------------------------------------------------------
    # Slack DM delivery (project 016 §"Backend — Slack delivery")
    # ------------------------------------------------------------------

    async def deliver_slack_dm(
        self,
        *,
        brief: Brief,
        slack_client: Any,
        owner_slack_user_id: str,
        base_url: str | None = None,
    ) -> dict[str, Any] | None:
        """DM the already-built brief to the owner with Done/Snooze/Open buttons.

        Thin adapter over the brief-agnostic Slack renderer
        (:func:`neura.slack.brief_delivery.deliver_brief_dm`): it supplies the
        to-do-specific per-item ``item_actions`` hook (Done / Snooze / Open) and
        a deterministic fallback text, then delegates the Block Kit render + DM.

        The brief passed in is whatever :meth:`run` produced for this owner, so
        owner-scoping is already enforced upstream (the kind only reads the
        owner's rows). Slack is read + buttons in v1; the button callbacks land
        on the shared signed ``/slack/interactivity`` endpoint and dispatch to
        the owner-gated repo mutations. Returns the Slack API response, or
        ``None`` when the DM can't be delivered (non-fatal — the in-app brief
        still ran).
        """
        from neura.slack.brief_delivery import deliver_brief_dm
        from neura.slack.todo_brief import make_item_actions

        fallback = self._slack_fallback_text(brief)
        return await deliver_brief_dm(
            slack_client=slack_client,
            owner_slack_user_id=owner_slack_user_id,
            brief=brief,
            fallback_text=fallback,
            item_actions=make_item_actions(base_url=base_url),
        )

    @staticmethod
    def _slack_fallback_text(brief: Brief) -> str:
        """Notification/preview text for the DM (the summary headline)."""
        for block in brief.blocks:
            headline = getattr(block, "headline", None)
            if isinstance(headline, str) and headline.strip():
                return headline.strip()
        return "Your daily to-do brief"

    # ------------------------------------------------------------------
    # Owner / repo resolution (test-overridable, mirrors precedent kinds)
    # ------------------------------------------------------------------

    def _resolve_owner(self, ctx: RunContext) -> str | None:
        """Resolve the owner whose to-dos this brief reads.

        Prefers the org fan-out per-person user (the documented org hook),
        then the runner-resolved ``ctx.owner_user_id``. Returns ``None`` when
        neither is present so :meth:`run` can refuse rather than widen.
        """
        fan_out_user = self._org_fan_out_user_id(ctx)
        if fan_out_user:
            return fan_out_user
        return ctx.owner_user_id or None

    def _org_fan_out_user_id(self, ctx: RunContext) -> str | None:
        """Org-rollout hook (NOT built in v1 — see module docstring §4).

        When an org-scope ``TodoDailyBrief`` is fanned out one-run-per-person
        (the same path :class:`MeetingBrief` uses), each child run carries the
        resolved Neura ``user_id`` in ``ctx.fan_out_context['user_id']`` —
        already mapped from the attendee via ``user_identity_links`` by the
        fan-out resolver. The kind just reads it here; no org rollout logic
        lives in this kind. Returns ``None`` for the v1 ``scope='user'`` leaf
        run (no fan-out context), which falls through to ``ctx.owner_user_id``.
        """
        if not ctx.fan_out_context:
            return None
        candidate = ctx.fan_out_context.get("user_id")
        return str(candidate) if isinstance(candidate, str) and candidate else None

    def _resolve_repo(self, ctx: RunContext) -> Any | None:
        """Return a :class:`TodoRepository` bound to the runner's DB pool.

        Lazy import keeps the kind importable in unit tests that stub the DB
        out, and lets a test inject its own repo by passing one as
        ``ctx.db_pool`` (any object exposing the ``TodoRepository`` read
        surface) or by overriding this method. Returns ``None`` when no pool
        is wired so :meth:`run` can degrade to an empty brief.
        """
        pool = ctx.db_pool
        if pool is None:
            return None
        # A test may inject a ready-made repository directly as ``db_pool``;
        # honour it without re-wrapping.
        if hasattr(pool, "list_todos"):
            return pool
        from neura.db.repositories.todo_repo import TodoRepository

        return TodoRepository(pool)

    @staticmethod
    def _default_schedule_tz_for_owner(slack_tz: str | None) -> str:
        """Resolve the per-instance schedule tz from the owner's Slack profile.

        The brief defaults to "daily at the owner's Slack-profile local time"
        (spec §"Brief = Automation"). The create-automation API calls this
        with the owner's Slack ``tz`` (from ``users.profile.tz`` via the Slack
        client) and stamps the result onto the new ``automations`` row's
        ``schedule_tz``; the cron stays ``default_schedule_cron``. Falls back
        to the kind's ``default_schedule_tz`` (UTC) when the owner has no
        Slack tz on file. Kept as a pure static helper so it is trivially
        testable and free of any Slack-client import at module load.
        """
        if slack_tz and slack_tz.strip():
            return slack_tz.strip()
        return TodoDailyBrief.default_schedule_tz

    # ------------------------------------------------------------------
    # Fetch + classify
    # ------------------------------------------------------------------

    async def _fetch_open_todos(
        self,
        *,
        ctx: RunContext,
        repo: Any,
        owner_user_id: str,
        include_suggested: bool,
    ) -> list[dict[str, Any]]:
        """Return the owner's open to-dos via the owner-scoped repo read.

        ``list_todos`` already excludes terminal rows and surfaces
        snooze-elapsed rows as ``active`` (read-time), so the kind consumes
        the projection verbatim. ``suggested`` rows are dropped unless the
        instance opts in. Any repo error degrades to an empty list with a
        forensic tool-result, never a crash (tool-boundary posture shared
        with the precedent kinds).
        """
        call_id = f"todo.list_todos:{owner_user_id}"
        await ctx.chat.write_tool_use(
            call_id=call_id,
            tool_name="todo.list_todos",
            arguments={"owner_user_id": owner_user_id, "include_suggested": include_suggested},
        )
        try:
            rows = await repo.list_todos(owner_user_id=owner_user_id)
        except Exception as exc:  # noqa: BLE001 - tool boundary
            log.warning(
                "todo_daily_brief.list_failed",
                automation_run_id=ctx.automation_run_id,
                exc_info=True,
            )
            await ctx.chat.write_tool_result(
                call_id=call_id,
                result=None,
                error={"type": "todo_list_failed", "detail": repr(exc)},
            )
            return []

        kept = [
            dict(row)
            for row in (rows or [])
            if include_suggested or row.get("status") != "suggested"
        ]
        await ctx.chat.write_tool_result(
            call_id=call_id,
            result={"open_count": len(kept)},
        )
        return kept

    @staticmethod
    def _is_overdue(row: dict[str, Any], *, now: datetime) -> bool:
        due = row.get("due_at")
        if not isinstance(due, datetime):
            return False
        return _as_aware(due) < now

    @staticmethod
    def _is_captured_in_window(row: dict[str, Any], *, since: datetime) -> bool:
        created = row.get("created_at")
        if not isinstance(created, datetime):
            return False
        return _as_aware(created) >= since

    @staticmethod
    def _sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
        """Stable ordering key: priority desc, due asc, captured desc, id.

        Higher priority sorts first, so we negate it; ``None`` priority sinks
        to the bottom. ``due``/``created`` missing values sort last among
        their group. The trailing id makes the order total + deterministic.
        """
        priority = _coerce_priority(row.get("priority_score"))
        neg_priority = -priority if priority is not None else float("inf")

        due = row.get("due_at")
        due_key = _as_aware(due).timestamp() if isinstance(due, datetime) else float("inf")

        created = row.get("created_at")
        created_key = (
            -_as_aware(created).timestamp() if isinstance(created, datetime) else float("inf")
        )
        return (neg_priority, due_key, created_key, str(row.get("id") or ""))

    # ------------------------------------------------------------------
    # Block builders
    # ------------------------------------------------------------------

    def _build_list_block(
        self,
        block_cls: type[TodoOpenListBlock | TodoOverdueBlock | TodoCapturedTodayBlock],
        rows: list[dict[str, Any]],
    ) -> TodoOpenListBlock | TodoOverdueBlock | TodoCapturedTodayBlock:
        truncated = len(rows) > _MAX_ITEMS_PER_LIST
        items = [self._row_to_item(row, ordinal=i + 1) for i, row in enumerate(rows)]
        items = items[:_MAX_ITEMS_PER_LIST]
        return block_cls(items=items, truncated=truncated)

    @staticmethod
    def _row_to_item(row: dict[str, Any], *, ordinal: int) -> TodoItemRow:
        priority = _coerce_priority(row.get("priority_score"))
        return TodoItemRow(
            ordinal=ordinal,
            todo_id=str(row.get("id") or ""),
            title=str(row.get("title") or ""),
            status=str(row.get("status") or ""),
            due_at=row.get("due_at") if isinstance(row.get("due_at"), datetime) else None,
            due_is_inferred=bool(row.get("due_is_inferred")),
            priority_score=priority,
            captured_at=(
                row.get("created_at") if isinstance(row.get("created_at"), datetime) else None
            ),
        )

    @staticmethod
    def _headline(*, open_count: int, overdue_count: int, captured_today_count: int) -> str:
        """Deterministic headline rendered as the summary card's H2.

        The summary block carries the same counts as structured fields, so
        the frontend never parses this string.
        """
        if open_count == 0:
            return "No open to-dos — you're all clear."
        overdue_clause = ""
        if overdue_count:
            overdue_clause = (
                f", {overdue_count} overdue" if overdue_count != open_count else " — all overdue"
            )
        captured_clause = ""
        if captured_today_count:
            captured_clause = f", {captured_today_count} new"
        return (
            f"{open_count} open to-do{'s' if open_count != 1 else ''}"
            f"{overdue_clause}{captured_clause}"
        )


def _as_aware(value: datetime) -> datetime:
    """Coerce a naive datetime to UTC-aware for safe comparison."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _coerce_priority(value: Any) -> float | None:
    """Normalize a folded ``priority_score`` (Decimal/int/float/None) to float|None.

    The repository folds ``priority_score`` as a :class:`~decimal.Decimal`
    (Σ value·weight) or ``None`` when the item has no factors; booleans are
    rejected so a stray ``True`` never reads as ``1.0``.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal | int | float):
        return float(value)
    return None
