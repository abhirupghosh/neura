"""GitHub + Slack fan-out for workbench claim/progress/ask-user.

Extracted from the unmounted orchestrator FastMCP server. Workbench
registration sets ``_FANOUT_APP``. Ticket comments go to GitHub Issues.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import structlog
from fastapi import FastAPI

from neura.agent_orchestrator import slack_notifier, ticket_writer
from neura.agent_orchestrator.pool import get_pool
from neura.agent_orchestrator.repositories import TicketProgressRepository

logger = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# Fan-out dependencies (NEU-4)
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class FanoutDeps:
    """Container for the deps the post_progress/claim/release fan-out needs.

    Resolved lazily on every fan-out call by :func:`_get_fanout_deps` so
    that the order in which the FastAPI app factory mounts MCP servers
    and attaches ``app.state.ctx`` doesn't matter — the lookup happens
    when the tool actually runs, not at registration time. Every field
    is optional — a ``None`` slot collapses the fan-out for that side
    into ``mirror_status='skipped'``.

    Pre-NEURA-617 this dataclass was *snapshotted* into ``_FANOUT_DEPS``
    at registration time. If ``app.state.ctx`` wasn't attached yet
    (which it isn't in ``main.py`` — ctx lands AFTER ``register_*_mcp``
    calls), every field stayed ``None`` for the lifetime of the
    process, silently disabling Slack DMs from ``ask_user_question``
    and Linear fan-out from ``post_progress`` / ``claim_ticket``.

    Ticket comment writeback is GitHub-only (Phase D); this container
    exposes the deps the Slack mirror still needs.
    """

    slack_client: Any = None
    user_identity_link_repo: Any = None
    github_issue_repo: Any = None


_FANOUT_DEPS_OVERRIDE: FanoutDeps | None = None
"""Optional explicit override. Tests may patch this via
``monkeypatch.setattr(fanout, '_FANOUT_DEPS_OVERRIDE', ...)``
to inject a hand-built :class:`FanoutDeps` without standing up a real
``app.state.ctx``. When ``None`` (production default), the deps are
read lazily off ``_FANOUT_APP.state.ctx`` on every call."""

_FANOUT_APP: FastAPI | None = None
"""Reference to the FastAPI app stashed at registration time. The
fan-out helpers read ``_FANOUT_APP.state.ctx`` on every call so the
context can be attached AFTER registration without breaking the
fan-out. ``None`` outside of registered apps (the override is the
escape hatch for unit tests)."""


def _get_fanout_deps() -> FanoutDeps:
    """Resolve the current fan-out deps.

    Order of precedence:

    1. ``_FANOUT_DEPS_OVERRIDE`` if set — exists so tests can inject a
       pre-built :class:`FanoutDeps` without standing up a full app
       context (used by every existing unit test).
    2. Lazy lookup against ``_FANOUT_APP.state.ctx`` on every call so
       registration ordering in ``main.py`` doesn't matter (NEURA-617).
    3. Empty :class:`FanoutDeps` when neither is available — every
       mirror collapses to ``mirror_status='skipped'`` and the tool
       still succeeds at its primary DB write.
    """
    if _FANOUT_DEPS_OVERRIDE is not None:
        return _FANOUT_DEPS_OVERRIDE
    app = _FANOUT_APP
    if app is None:
        return FanoutDeps()
    ctx = getattr(app.state, "ctx", None)
    if ctx is None:
        return FanoutDeps()
    return FanoutDeps(
        slack_client=getattr(ctx, "slack_client", None),
        user_identity_link_repo=getattr(ctx, "user_identity_link_repo", None),
        github_issue_repo=getattr(ctx, "github_issue_repo", None),
    )


def _first_github_assignee_login(issue: dict[str, Any]) -> str | None:
    """Extract the first assignee login from a cached github_issues row."""
    raw = issue.get("assignees_json")
    assignees: list[Any]
    if isinstance(raw, str):
        import json

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return None
        assignees = parsed if isinstance(parsed, list) else []
    elif isinstance(raw, list):
        assignees = raw
    else:
        assignees = []
    for entry in assignees:
        if isinstance(entry, dict):
            login = str(entry.get("login") or "").strip()
            if login:
                return login
        elif isinstance(entry, str) and entry.strip():
            return entry.strip()
    return None


async def _resolve_assignee_email(ticket_id: str) -> str | None:
    """Resolve a ticket assignee's Neura-user email for Slack DM.

    GitHub path: parse ``owner/repo#number``, load the issue from the
    ``github_issues`` cache, take the first assignee login, then join
    ``user_identity_links`` (``provider='github'``) → ``users.email``.

    Returns ``None`` (caller collapses to ``mirror_status='skipped'``)
    when the ticket is non-GitHub shaped, cache/identity is missing, or
    the user has not linked their GitHub identity.
    """
    from neura.agent_orchestrator.ticket_id import parse_github_ticket_id

    gh_ref = parse_github_ticket_id(ticket_id)
    if gh_ref is None:
        return None

    deps = _get_fanout_deps()
    issue_repo = deps.github_issue_repo
    if issue_repo is None:
        return None

    try:
        get_by_repo = getattr(issue_repo, "get_by_repo_number", None)
        if callable(get_by_repo):
            issue = await get_by_repo(gh_ref.repo_full_name, gh_ref.number)
        else:
            issue = await issue_repo.get(
                None,
                gh_ref.number,
                repo_full_name=gh_ref.repo_full_name,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "orchestrator_mcp.assignee_lookup_failed",
            ticket_id=ticket_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return None
    if not issue:
        return None

    login = _first_github_assignee_login(issue)
    if not login:
        return None

    try:
        from neura.agent_orchestrator.pool import get_pool

        pool = await get_pool()
    except Exception:  # noqa: BLE001
        return None
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT u.email FROM users u "
            "JOIN user_identity_links l ON l.user_id::text = u.id::text "
            "WHERE l.provider = 'github' AND lower(l.external_id) = lower($1) "
            "  AND u.is_active = TRUE "
            "LIMIT 1",
            login,
        )
    if row is None:
        return None
    email = row["email"]
    return str(email) if email else None


async def _fanout_progress(
    *,
    progress_id: str,
    ticket_id: str,
    user_id: str,
    claim_token: str | None,
    summary: str,
    details: str | None,
    evidence_refs: list[dict[str, Any]] | None,
) -> None:
    """Background fan-out for ``post_progress``.

    Runs the Linear comment and Slack DM in parallel via
    :func:`asyncio.gather` (``return_exceptions=True``) so a Linear
    outage does not break the Slack mirror and vice-versa. After both
    arms settle the helper writes the mirror state back to the
    ``ticket_progress`` row via
    :meth:`TicketProgressRepository.update_mirror_state`.
    """
    deps = _get_fanout_deps()
    try:
        pool = await get_pool()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "orchestrator_mcp.fanout_pool_unavailable",
            progress_id=progress_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return
    progress_repo = TicketProgressRepository(pool)

    linear_body = ticket_writer.format_progress_comment_body(
        summary=summary,
        details=details,
        evidence_refs=evidence_refs,
        claim_token=claim_token,
    )
    assignee_email = await _resolve_assignee_email(ticket_id)

    linear_coro = ticket_writer.post_ticket_comment(
        ticket_id=ticket_id,
        user_id=user_id,
        body_md=linear_body,
    )
    slack_coro = slack_notifier.post_progress_dm(
        ticket_id=ticket_id,
        assignee_email=assignee_email or "",
        summary=summary,
        details=details,
        claim_token=claim_token,
        slack_client=deps.slack_client,
        progress_repo=progress_repo,
    )

    linear_res, slack_res = await asyncio.gather(linear_coro, slack_coro, return_exceptions=True)

    # Unpack — any unexpected exception from a fan-out arm is logged
    # and treated as a failed mirror so the row doesn't lie about its
    # state. Inner failures already collapsed to ``status='failed'``
    # via the non-raising contract.
    linear_comment_id: str | None = None
    mirrored_to_linear = False
    if isinstance(linear_res, ticket_writer.CommentResult):
        mirrored_to_linear = linear_res.status == "ok"
        linear_comment_id = linear_res.comment_id
    elif isinstance(linear_res, BaseException):
        logger.warning(
            "orchestrator_mcp.fanout_linear_raised",
            progress_id=progress_id,
            error=f"{type(linear_res).__name__}: {linear_res}",
        )

    slack_thread_ts: str | None = None
    slack_channel: str | None = None
    mirrored_to_slack = False
    if isinstance(slack_res, slack_notifier.SlackDmResult):
        mirrored_to_slack = slack_res.status == "ok"
        slack_thread_ts = slack_res.thread_ts
        slack_channel = slack_res.channel
    elif isinstance(slack_res, BaseException):
        logger.warning(
            "orchestrator_mcp.fanout_slack_raised",
            progress_id=progress_id,
            error=f"{type(slack_res).__name__}: {slack_res}",
        )

    try:
        await progress_repo.update_mirror_state(
            progress_id,
            slack_thread_ts=slack_thread_ts,
            slack_channel=slack_channel,
            linear_comment_id=linear_comment_id,
            mirrored_to_linear=mirrored_to_linear,
            mirrored_to_slack=mirrored_to_slack,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "orchestrator_mcp.fanout_writeback_failed",
            progress_id=progress_id,
            error=f"{type(exc).__name__}: {exc}",
        )


async def _fanout_claim(
    *,
    ticket_id: str,
    user_id: str,
    claim_token: str,
    ttl_seconds: int,
    agent_label: str | None = None,
) -> None:
    """Background fan-out for ``claim_ticket``.

    Posts a "claim opened" Linear comment and Slack DM in parallel.
    No DB writeback — claim mirror state lives in the
    ``ticket_progress`` table only; the claim row itself doesn't carry
    mirror columns (claims are short-lived and re-comment-able).
    """
    deps = _get_fanout_deps()
    linear_body = ticket_writer.format_claim_comment_body(
        claim_token=claim_token,
        claimed_by_user=user_id,
        ttl_seconds=ttl_seconds,
        agent_label=agent_label,
    )
    assignee_email = await _resolve_assignee_email(ticket_id)
    await asyncio.gather(
        ticket_writer.post_ticket_comment(
            ticket_id=ticket_id,
            user_id=user_id,
            body_md=linear_body,
        ),
        slack_notifier.post_claim_dm(
            ticket_id=ticket_id,
            assignee_email=assignee_email or "",
            ttl_seconds=ttl_seconds,
            agent_label=agent_label,
            slack_client=deps.slack_client,
        ),
        return_exceptions=True,
    )


async def _fanout_release(
    *,
    ticket_id: str,
    user_id: str,
    claim_token: str,
    reason: str,
) -> None:
    """Background fan-out for ``release_ticket``."""
    deps = _get_fanout_deps()
    linear_body = ticket_writer.format_release_comment_body(claim_token=claim_token, reason=reason)
    assignee_email = await _resolve_assignee_email(ticket_id)
    await asyncio.gather(
        ticket_writer.post_ticket_comment(
            ticket_id=ticket_id,
            user_id=user_id,
            body_md=linear_body,
        ),
        slack_notifier.post_release_dm(
            ticket_id=ticket_id,
            assignee_email=assignee_email or "",
            reason=reason,
            slack_client=deps.slack_client,
        ),
        return_exceptions=True,
    )


_FANOUT_TASKS: set[asyncio.Task[Any]] = set()
"""Strong references to in-flight fan-out tasks.

Python 3.12 only keeps weak references to tasks; without this set, fan-out
coroutines spawned by ``_schedule_fanout`` could be garbage-collected
mid-flight. Mirrors the pattern used in ``neura.flows.review_response`` and
``neura.flows.coding_task``.
"""


def _schedule_fanout(coro: Any, *, log_key: str, **log_kwargs: Any) -> None:
    """Fire-and-forget ``asyncio.create_task`` with exception logging.

    The task is added to a module-level set so the event loop keeps a
    strong reference until completion (per Python 3.12's task-GC
    contract). A done callback discards the task from the set and logs
    any exception so we never silently lose a fan-out failure.
    """
    task = asyncio.create_task(coro)
    _FANOUT_TASKS.add(task)

    def _on_done(t: asyncio.Task[Any]) -> None:
        _FANOUT_TASKS.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.warning(
                f"orchestrator_mcp.{log_key}_task_failed",
                error=f"{type(exc).__name__}: {exc}",
                **log_kwargs,
            )

    task.add_done_callback(_on_done)


def _question_blocks(
    *, question_id: str, prompt: str, options: list[str] | None
) -> list[dict[str, Any]]:
    """Build a Slack Block Kit message body for a question.

    Short option lists become button actions; longer lists or
    unstructured questions become a "Reply" button that opens a modal
    (the modal itself is opened by the Slack interactivity webhook,
    so the button's ``value`` carries the bare question_id without
    an answer).
    """
    body = f":question: *Agent needs your input* — question for ticket\n\n>{prompt[:2000]}"
    blocks: list[dict[str, Any]] = [{"type": "section", "text": {"type": "mrkdwn", "text": body}}]
    if options and len(options) <= 5:
        action_blocks = [
            {
                "type": "button",
                "text": {"type": "plain_text", "text": opt[:75], "emoji": True},
                "value": f"{question_id}:{opt[:75]}",
                "action_id": f"answer_option_{i}",
            }
            for i, opt in enumerate(options)
        ]
        blocks.append(
            {
                "type": "actions",
                "block_id": f"question:{question_id}",
                "elements": action_blocks,
            }
        )
    else:
        # Encourage the user to reply in-thread; the interactivity
        # webhook treats a thread reply via Reply button as a modal.
        blocks.append(
            {
                "type": "actions",
                "block_id": f"question:{question_id}",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Reply", "emoji": True},
                        "value": question_id,
                        "action_id": "open_answer_modal",
                    }
                ],
            }
        )
    return blocks


async def _post_question_to_slack(
    *,
    slack_client: Any,
    assignee_email: str,
    ticket_id: str,
    question_id: str,
    prompt: str,
    options: list[str] | None,
) -> str | None:
    """Post the question to the assignee's Slack DM. Returns the message ts.

    Every early-return branch emits a ``logger.warning`` (NEURA-617) so a
    misconfigured email, a deactivated Slack user, or a closed DM channel
    is greppable in Railway logs instead of silently producing a
    ``ticket_question`` row with ``slack_message_ts IS NULL``.
    """
    user_id = await slack_client.lookup_user_by_email(assignee_email)
    if not user_id:
        logger.warning(
            "orchestrator_mcp.ask_user_question_slack_skipped",
            reason="lookup_user_by_email_returned_none",
            question_id=question_id,
            ticket_id=ticket_id,
            email=assignee_email,
        )
        return None
    channel = await slack_client.open_dm(user_id)
    if not channel:
        logger.warning(
            "orchestrator_mcp.ask_user_question_slack_skipped",
            reason="open_dm_returned_none",
            question_id=question_id,
            ticket_id=ticket_id,
            email=assignee_email,
            slack_user_id=user_id,
        )
        return None
    blocks = _question_blocks(question_id=question_id, prompt=prompt, options=options)
    resp = await slack_client.post_blocks(
        channel=channel,
        text=f"Question on {ticket_id}: {prompt[:200]}",
        blocks=blocks,
        thread_ts=None,
    )
    if isinstance(resp, dict):
        ts = resp.get("ts")
        if ts:
            return str(ts)
        logger.warning(
            "orchestrator_mcp.ask_user_question_slack_skipped",
            reason="post_blocks_response_missing_ts",
            question_id=question_id,
            ticket_id=ticket_id,
            email=assignee_email,
            slack_user_id=user_id,
            channel=channel,
            resp_keys=sorted(resp.keys()),
        )
        return None
    logger.warning(
        "orchestrator_mcp.ask_user_question_slack_skipped",
        reason="post_blocks_returned_non_dict",
        question_id=question_id,
        ticket_id=ticket_id,
        email=assignee_email,
        slack_user_id=user_id,
        channel=channel,
        resp_type=type(resp).__name__,
    )
    return None
