"""Validate and apply agent actions (LIVE-CONTRACT section 4, WP-B).

The reply agent (WP-C) and the verifier (WP-D) return ``{"actions": [...], "notes": str}``.
Nothing the model says about who asked for what is trusted: the actor comes from the inbox row
(``ActorContext``) and every action is checked against the actor rules of the section 4 table
before anything is posted. One invalid or forbidden action rejects the whole turn, which then
gets at most one short public note per thread
(``APOLOGY``); the details are logged as ``reviews.turn_rejected``.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import structlog

from neura.reviews.poster import BOT_LOGIN, ReviewPoster, ThreadRef

logger = structlog.get_logger(__name__)

MAX_ACTIONS = 6
MAX_BODY = 6000
MIN_REASON = 8
# The one public note a rejected agent turn may leave, at most once per thread. No person is paged
# by it; the details go to the worker log (``reviews.turn_rejected``) for the team.
APOLOGY = "I could not answer this one automatically."
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
BLOCKING_SEVERITIES = frozenset({"P0", "P1"})

_FP = re.compile(r"^[0-9a-f]{16}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

Source = Literal["reply_agent", "verifier"]

# tool -> (required keys, optional keys)
_SCHEMA: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "reply": (frozenset({"thread", "body_md"}), frozenset()),
    "suggest_change": (
        frozenset({"path", "start_line", "end_line", "replacement", "rationale_md"}),
        frozenset(),
    ),
    "explain": (frozenset({"fingerprint", "explanation_md"}), frozenset()),
    "resolve_thread": (frozenset({"fingerprint", "fixed_sha", "verifier_run"}), frozenset()),
    "unresolve": (frozenset({"fingerprint", "reason"}), frozenset()),
    "dismiss": (frozenset({"fingerprint", "reason"}), frozenset()),
    "wrong": (frozenset({"fingerprint", "reason"}), frozenset()),
    "defer": (frozenset({"fingerprint", "reason"}), frozenset()),
    "withdraw": (frozenset({"fingerprint", "reason"}), frozenset()),
    "request_rereview": (frozenset({"reason"}), frozenset()),
    "noop": (frozenset({"reason"}), frozenset()),
}
TOOLS = frozenset(_SCHEMA)
_STATUS_OF = {
    "dismiss": "dismissed",
    "wrong": "disputed",
    "defer": "deferred",
    "withdraw": "withdrawn",
}
_SOURCE_OF = {
    "dismiss": "maintainer_dismiss",
    "wrong": "reply",
    "defer": "reply",
    "withdraw": "defend_withdraw",
}


class ActionError(ValueError):
    pass


@dataclass(frozen=True)
class ActorContext:
    """Who triggered the turn, taken from the ``review_inbox`` row, never from the model."""

    login: str | None
    association: str | None
    is_bot: bool
    is_pr_author: bool
    owns_authoring_agent: bool = False
    inbox_id: str | None = None
    command_verb: str | None = None
    command_fingerprint: str | None = None
    asked_for_fix: bool = False

    @property
    def trusted(self) -> bool:
        return not self.is_bot and (self.association or "").upper() in TRUSTED_ASSOCIATIONS

    @property
    def human(self) -> bool:
        return bool(self.login) and not self.is_bot


@dataclass
class ApplyContext:
    repo: str
    pr_number: int
    head_sha: str
    job_id: str
    source: Source
    actor: ActorContext | None
    findings: Sequence[Mapping[str, Any]]
    current_thread: ThreadRef | None = None
    current_fingerprint: str | None = None
    diff_lines: Mapping[str, frozenset[int]] = field(default_factory=dict)
    set_status: Callable[..., Awaitable[None]] | None = None
    record_event: Callable[..., Awaitable[None]] | None = None
    enqueue_review: Callable[..., Awaitable[None]] | None = None

    def finding(self, fp: str) -> Mapping[str, Any]:
        for f in self.findings:
            if f.get("fingerprint") == fp:
                return f
        raise ActionError(f"unknown finding {fp}")


@dataclass
class ApplyResult:
    applied: int = 0
    rejected: bool = False
    errors: list[str] = field(default_factory=list)
    posted: list[int] = field(default_factory=list)


def _str(args: Mapping[str, Any], key: str, *, max_len: int | None = None, min_len: int = 1) -> str:
    value = args.get(key)
    if not isinstance(value, str) or len(value.strip()) < min_len:
        raise ActionError(f"{key} must be a string of at least {min_len} characters")
    if max_len is not None and len(value) > max_len:
        raise ActionError(f"{key} exceeds {max_len} characters")
    return value


def _int(args: Mapping[str, Any], key: str) -> int:
    value = args.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ActionError(f"{key} must be an integer >= 1")
    return value


def validate_shape(action: Any) -> tuple[str, dict[str, Any]]:
    """Structural validation mirroring ``actions.schema.json`` (additionalProperties false)."""
    if not isinstance(action, Mapping):
        raise ActionError("action must be an object")
    if set(action) != {"tool", "args"}:
        raise ActionError("action must have exactly 'tool' and 'args'")
    tool, args = action["tool"], action["args"]
    if tool not in _SCHEMA:
        raise ActionError(f"unknown tool {tool!r}")
    if not isinstance(args, Mapping):
        raise ActionError("args must be an object")
    required, optional = _SCHEMA[tool]
    missing, extra = required - set(args), set(args) - required - optional
    if missing or extra:
        raise ActionError(f"{tool}: missing {sorted(missing)} extra {sorted(extra)}")
    args = dict(args)
    if "fingerprint" in args and (
        not isinstance(args["fingerprint"], str) or not _FP.match(args["fingerprint"])
    ):
        raise ActionError("fingerprint must be 16 lowercase hex")
    if "reason" in args:
        _str(args, "reason", min_len=MIN_REASON if tool not in {"noop", "request_rereview"} else 1)
    if tool == "reply":
        if args["thread"] not in ("current", "pr"):
            raise ActionError("thread must be 'current' or 'pr'")
        _str(args, "body_md", max_len=MAX_BODY)
    elif tool == "suggest_change":
        _str(args, "path")
        start, end = _int(args, "start_line"), _int(args, "end_line")
        if end < start:
            raise ActionError("end_line before start_line")
        if not isinstance(args["replacement"], str) or "```" in args["replacement"]:
            raise ActionError("replacement must be a string without code fences")
        _str(args, "rationale_md", max_len=MAX_BODY)
    elif tool == "explain":
        _str(args, "explanation_md", max_len=MAX_BODY)
    elif tool == "resolve_thread":
        if not isinstance(args["fixed_sha"], str) or not _SHA.match(args["fixed_sha"]):
            raise ActionError("fixed_sha must be 40 lowercase hex")
        if not isinstance(args["verifier_run"], str) or not _UUID.match(args["verifier_run"]):
            raise ActionError("verifier_run must be a uuid")
    return tool, args


def check_actor(tool: str, args: Mapping[str, Any], ctx: ApplyContext) -> None:
    """The section 4 "who may trigger it" column, enforced from the inbox actor."""
    actor = ctx.actor
    if ctx.source == "verifier":
        if tool not in {"resolve_thread", "unresolve", "noop"}:
            raise ActionError(f"verifier may not emit {tool}")
    elif tool == "resolve_thread":
        raise ActionError("only the verifier path may resolve a thread")
    finding = ctx.finding(args["fingerprint"]) if "fingerprint" in args else None

    if (
        tool == "resolve_thread"
        and finding is not None
        and (finding.get("disputed_by_human") or finding.get("status") == "disputed")
    ):
        raise ActionError("finding is disputed by a human")
    if ctx.source == "verifier":
        return
    if actor is None or not actor.human:
        # Agent turns are always driven by a human inbox event (bots are ignored by the router).
        if tool not in {"noop"}:
            raise ActionError("no human actor for this turn")
        return
    if tool == "unresolve" and not actor.trusted:
        raise ActionError("unresolve needs a trusted human")
    if tool in {"dismiss", "wrong", "defer"}:
        if actor.command_verb != tool:
            raise ActionError(f"{tool} must be issued by the human as a command")
        target = actor.command_fingerprint or ctx.current_fingerprint
        if target != args["fingerprint"]:
            raise ActionError("command targets a different finding")
        clears = tool in {"dismiss", "defer"}
        if (
            clears
            and finding is not None
            and (finding.get("severity") in BLOCKING_SEVERITIES or finding.get("blocking"))
            and (not actor.trusted or actor.is_pr_author or actor.owns_authoring_agent)
        ):
            raise ActionError("clearing a blocking finding needs a non-author maintainer")
    if tool == "withdraw" and args["fingerprint"] not in {
        ctx.current_fingerprint,
        actor.command_fingerprint,
    }:
        # The agent may only concede the finding the human is talking about, never another one a
        # comment body talked it into.
        raise ActionError("withdraw must target the finding under discussion")
    if tool == "request_rereview" and not actor.trusted:
        raise ActionError("request_rereview needs a trusted human")
    if tool == "suggest_change":
        lines = ctx.diff_lines.get(args["path"])
        if not lines or not set(range(args["start_line"], args["end_line"] + 1)) <= lines:
            raise ActionError("suggestion lines are outside the PR diff at head")
        fp = ctx.current_fingerprint
        has_fix = bool(fp) and any(
            f.get("fingerprint") == fp and (f.get("suggestion") or f.get("fix_prompt"))
            for f in ctx.findings
        )
        if not (actor.asked_for_fix or has_fix):
            raise ActionError("no fix was asked for and the finding has no concrete fix")


def _suggestion_body(args: Mapping[str, Any]) -> str:
    replacement = args["replacement"].rstrip("\n")
    return f"{args['rationale_md'].strip()}\n\n```suggestion\n{replacement}\n```"


async def apply_actions(payload: Any, ctx: ApplyContext, poster: ReviewPoster) -> ApplyResult:
    """Validate the whole turn, then apply it in order. Any invalid action rejects the turn."""
    result = ApplyResult()
    validated: list[tuple[str, dict[str, Any]]] = []
    try:
        if not isinstance(payload, Mapping) or not isinstance(payload.get("actions"), list):
            raise ActionError("payload must be an object with an 'actions' list")
        actions = payload["actions"]
        if len(actions) > MAX_ACTIONS:
            raise ActionError(f"at most {MAX_ACTIONS} actions per turn")
        for i, action in enumerate(actions):
            try:
                tool, args = validate_shape(action)
                check_actor(tool, args, ctx)
            except ActionError as exc:
                raise ActionError(f"action {i}: {exc}") from exc
            validated.append((tool, args))
    except ActionError as exc:
        result.rejected = True
        result.errors.append(str(exc))
        logger.error(
            "reviews.turn_rejected",
            job=ctx.job_id,
            repo=ctx.repo,
            pr=ctx.pr_number,
            finding=ctx.current_fingerprint,
            source=ctx.source,
            error=str(exc),
        )
        thread = ctx.current_thread or ThreadRef(ctx.repo, ctx.pr_number, None, None)
        if ctx.source == "reply_agent":
            posted = await poster.reply(
                thread,
                APOLOGY,
                job_id=ctx.job_id,
                finding_fp=ctx.current_fingerprint,
                tool="apology",
                once_per_thread=True,
            )
            if posted:
                result.posted.append(posted)
                if ctx.current_thread is not None:
                    await _record_bot_reply(
                        ctx, ctx.current_fingerprint, "apology", APOLOGY, posted
                    )
        return result

    for tool, args in validated:
        posted = await _apply_one(tool, args, ctx, poster)
        result.applied += 1
        if posted:
            result.posted.append(posted)
    return result


# Bodies stored with a bot reply event; GitHub caps comments at 65536 characters.
MAX_RECORDED_REPLY_CHARS = 65_536


async def _record_bot_reply(
    ctx: ApplyContext, fp: str | None, tool: str, body_md: str, comment_id: int
) -> None:
    """Record a reply the bot posted on a finding's thread as a ``replied`` event.

    The Reviews panel reads these so a finding's thread shows both sides. Best effort:
    the comment is already on GitHub, so a failed write is logged, never raised.
    """
    if ctx.record_event is None or not fp:
        return
    try:
        finding = ctx.finding(fp)
    except ActionError:
        return
    try:
        await ctx.record_event(
            finding_id=str(finding["id"]),
            event="replied",
            payload={
                "source": "bot",
                "tool": tool,
                "body_md": body_md[:MAX_RECORDED_REPLY_CHARS],
                "comment_id": int(comment_id),
                "job_id": ctx.job_id,
            },
            actor=BOT_LOGIN,
        )
    except Exception:
        logger.warning("reviews.bot_reply_unrecorded", job=ctx.job_id, finding=fp, exc_info=True)


def _thread_for(ctx: ApplyContext, fp: str | None) -> ThreadRef:
    if fp:
        f = ctx.finding(fp)
        if f.get("github_comment_id") or f.get("github_thread_id"):
            return ThreadRef(
                ctx.repo, ctx.pr_number, f.get("github_thread_id"), f.get("github_comment_id")
            )
    return ctx.current_thread or ThreadRef(ctx.repo, ctx.pr_number, None, None)


async def _apply_one(
    tool: str, args: dict[str, Any], ctx: ApplyContext, poster: ReviewPoster
) -> int | None:
    fp = args.get("fingerprint")
    if tool == "noop":
        logger.info("review_action_noop", job=ctx.job_id, reason=args["reason"])
        return None
    if tool == "reply":
        on_finding = args["thread"] != "pr" and ctx.current_thread is not None
        thread = (
            ctx.current_thread
            if on_finding and ctx.current_thread is not None
            else ThreadRef(ctx.repo, ctx.pr_number, None, None)
        )
        posted = await poster.reply(
            thread,
            args["body_md"],
            job_id=ctx.job_id,
            finding_fp=ctx.current_fingerprint,
            tool="reply",
        )
        if posted and on_finding:
            await _record_bot_reply(ctx, ctx.current_fingerprint, "reply", args["body_md"], posted)
        return posted
    if tool == "explain":
        finding = ctx.finding(fp)
        posted = await poster.reply(
            _thread_for(ctx, fp),
            args["explanation_md"],
            job_id=ctx.job_id,
            finding_fp=fp,
            tool="explain",
        )
        if ctx.record_event is not None:
            await ctx.record_event(
                finding_id=str(finding["id"]),
                event="explanation",
                payload={"explanation_md": args["explanation_md"], "job_id": ctx.job_id},
                actor=ctx.actor.login if ctx.actor else None,
            )
        return posted
    if tool == "suggest_change":
        thread = ctx.current_thread
        if thread is not None:
            anchor = ctx.finding(ctx.current_fingerprint) if ctx.current_fingerprint else {}
            same = (anchor.get("path"), anchor.get("start_line"), anchor.get("end_line")) == (
                args["path"],
                args["start_line"],
                args["end_line"],
            )
            thread = thread if same else None
        body = _suggestion_body(args)
        posted = await poster.suggest(
            repo=ctx.repo,
            pr_number=ctx.pr_number,
            head_sha=ctx.head_sha,
            path=args["path"],
            start_line=args["start_line"],
            end_line=args["end_line"],
            body_md=body,
            thread=thread,
            job_id=ctx.job_id,
            finding_fp=ctx.current_fingerprint,
        )
        if posted and thread is not None:
            await _record_bot_reply(ctx, ctx.current_fingerprint, "suggest_change", body, posted)
        return posted
    if tool == "resolve_thread":
        finding = ctx.finding(fp)
        await poster.resolve_thread(
            str(finding["id"]), fixed_sha=args["fixed_sha"], job_id=ctx.job_id
        )
        return None
    if tool == "unresolve":
        finding = ctx.finding(fp)
        await poster.unresolve_thread(str(finding["id"]), job_id=ctx.job_id, reason=args["reason"])
        return None
    if tool in _STATUS_OF:
        finding = ctx.finding(fp)
        if ctx.set_status is None:
            raise ActionError(f"{tool}: no status writer configured")
        await ctx.set_status(
            finding_id=str(finding["id"]),
            status=_STATUS_OF[tool],
            source=_SOURCE_OF[tool],
            actor=ctx.actor.login if ctx.actor else "neura-review",
            reason=args["reason"],
            inbox_id=ctx.actor.inbox_id if ctx.actor else None,
        )
        return None
    if tool == "request_rereview":
        if ctx.enqueue_review is None:
            raise ActionError("request_rereview: no enqueuer configured")
        await ctx.enqueue_review(
            repo=ctx.repo,
            pr_number=ctx.pr_number,
            head_sha=ctx.head_sha,
            reason=args["reason"],
            mode="full",
        )
        return None
    raise ActionError(f"unhandled tool {tool}")  # pragma: no cover


__all__ = [
    "APOLOGY",
    "ActionError",
    "ActorContext",
    "ApplyContext",
    "ApplyResult",
    "TOOLS",
    "apply_actions",
    "check_actor",
    "validate_shape",
]
