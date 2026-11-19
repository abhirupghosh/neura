"""The ``reply`` job handler: answer PR conversation in the review's own CLI session.

LIVE-CONTRACT sections 3.4, 4 and 5 (WP-C). The worker (``handlers.py``, WP-A) imports this module
lazily and calls :func:`handle` for every ``reply`` job. A reply job carries one ``review_inbox``
row of kind ``command``, ``thread_reply``, ``mention`` or ``review_submitted``; this handler:

1. refuses what must never get an answer (bots, our own comments, conversation turned off, the
   per-PR reply cap);
2. answers ``@platform help`` / ``review`` / ``rest`` / ``waive`` without a sandbox (fixed text);
3. otherwise loads the PR's active ``review_sessions`` archive, prepares the repo at the PR's
   current head (``RunnerBridge.prepare_review``), builds a ``neura_review.agent.turn.AgentTurn``
   (event as untrusted data, current finding statuses, ``Head moved`` delta when the head moved,
   a rollover brief in case the archive is unusable) and runs it with ``RunnerBridge.run_turn``:
   the CLI resumes the review's session (``claude --resume`` / ``codex exec resume``);
4. stores the next archive (``SessionStore.append_turn``, or ``start`` after a rollover);
5. hands the agent's actions to WP-B's ``action_apply.apply_actions``, which enforces the actor
   rules from the inbox row (never from the model) and posts through the poster. A rejected
   turn becomes the single apology reply there.

``neura_review``, WP-A's ``handlers``/``limits``/``runner_bridge`` and WP-B's ``action_apply``
are imported lazily, so this module imports on any branch that has the 089 models.
"""

from __future__ import annotations

import dataclasses
import importlib
import re
import subprocess
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import timedelta
from typing import Any

import structlog

from neura.reviews.limits import SANDBOX_FREE_VERBS, rate_caps

log = structlog.get_logger(__name__)

KINDS = frozenset({"command", "thread_reply", "mention", "review_submitted"})
STATIC_VERBS = SANDBOX_FREE_VERBS  # answered with fixed text, no sandbox
AGENT_VERBS = frozenset({"explain", "dismiss", "wrong", "defer"})
PER_PR_DAY_REPLIES = 40
REPLY_TIME_S = 300
REPLY_TOKENS = 208_000
REPLY_TURNS = 20

HELP_TEXT = (
    "**neura-review** commands (one per line, at the start of a line):\n\n"
    "- `@platform review [full|incremental]`: review the current head again\n"
    "- `@platform rest`: continue the files a budget-limited review did not reach\n"
    "- `@platform explain [fingerprint]`: explain a finding in more depth\n"
    "- `@platform dismiss [fingerprint] <reason>`: dismiss a finding\n"
    "- `@platform wrong [fingerprint] <reason>`: dispute a finding\n"
    "- `@platform defer [fingerprint] <reason>`: accept a finding, fix it later\n"
    "- `@platform help`: this list\n\n"
    "In a finding's own thread the fingerprint is optional. You can also just reply in a thread "
    "or mention `@platform` with a question."
)
REPLY_CAP_NOTICE = (
    "**neura-review** has reached today's reply limit on this PR; "
    "a maintainer can still act on the findings directly."
)
_FIX_ASK = re.compile(
    r"\b(?:propose|suggest|show|give|write)\b[^.?!\n]{0,40}\b(?:fix|change|patch|suggestion)\b"
    r"|\bhow (?:do|would|should) (?:i|we|you) fix\b|\bcan you fix\b",
    re.I,
)


# ------------------------------------------------------------------ lazy imports


def _job_result(status: str, reason: str | None = None, **kw: Any) -> Any:
    from neura.reviews.handlers import JobResult

    return JobResult(status, reason, **kw)


def _apply_module() -> Any:
    return importlib.import_module("neura.reviews.action_apply")


def _poster_module() -> Any:
    return importlib.import_module("neura.reviews.poster")


def _per_pr_day_replies() -> int:
    try:
        from neura.reviews.limits import rate_caps

        return int(rate_caps().per_pr_day_replies)
    except (ImportError, AttributeError):
        return PER_PR_DAY_REPLIES


def _reply_caps() -> tuple[int, int, int]:
    try:
        from neura.reviews.limits import caps_for

        c = caps_for("reply")
        return int(c.time_s), int(c.tokens_in + c.tokens_out), int(c.turns)
    except (ImportError, AttributeError, KeyError):
        return REPLY_TIME_S, REPLY_TOKENS, REPLY_TURNS


def _labels(repo: str, pr_number: int, job_id: str) -> dict[str, str]:
    try:
        from neura.reviews.runner_bridge import sandbox_labels

        return sandbox_labels(repo, pr_number, job_id)
    except ImportError:
        return {
            "neura-review": "1",
            "repo": repo.lower().replace("/", ".")[:63],
            "pr": str(pr_number),
            "job": str(job_id),
        }


# ------------------------------------------------------------------ pure helpers


def _get(row: Any, key: str, default: Any = None) -> Any:
    if row is None:
        return default
    if isinstance(row, Mapping):
        return row.get(key, default)
    return getattr(row, key, default)


def command_of(inbox: Mapping[str, Any]) -> dict[str, Any] | None:
    cmd = inbox.get("command")
    if isinstance(cmd, Mapping) and cmd.get("type", "command") == "command" and cmd.get("verb"):
        return dict(cmd)
    return None


def is_ours(inbox: Mapping[str, Any]) -> bool:
    login = str(inbox.get("actor_login") or "").lower()
    body = str(inbox.get("body") or "")
    return login.startswith("neura") or "<!-- neura-review:reply" in body


def finding_by_id(
    findings: Sequence[Mapping[str, Any]], finding_id: Any
) -> Mapping[str, Any] | None:
    if finding_id is None:
        return None
    return next((f for f in findings if str(f.get("id")) == str(finding_id)), None)


def target_fingerprint(
    inbox: Mapping[str, Any],
    findings: Sequence[Mapping[str, Any]],
    command: Mapping[str, Any] | None,
) -> str | None:
    """The finding under discussion: the command's fingerprint, else the thread's finding."""
    if command and command.get("fingerprint"):
        return str(command["fingerprint"]).lower()
    f = finding_by_id(findings, inbox.get("finding_id"))
    return str(f["fingerprint"]) if f and f.get("fingerprint") else None


def in_thread(inbox: Mapping[str, Any]) -> bool:
    return bool(inbox.get("github_thread_id") or inbox.get("in_reply_to_id"))


def stance_of(body: str) -> str | None:
    try:
        from neura_review.feedback.classifier import LexiconClassifier
    except ImportError:
        return None
    c = LexiconClassifier().classify(body or "")
    if c is None or c.cls is None:
        return None
    return str(getattr(c.cls, "value", c.cls))


def _review_reply(note: Mapping[str, Any], head: str) -> str:
    """The answer to ``@platform review`` from what the router recorded on the inbox row."""
    outcome = note.get("review_command")
    if outcome == "already_queued":
        return (
            f"**neura-review** A review of `{head}` is already queued or running; "
            "this command did not start another."
        )
    if outcome == "upgraded_full":
        return (
            f"**neura-review** An incremental review of `{head}` was already queued; it will "
            "run as a full review instead."
        )
    if outcome == "incremental_in_progress":
        return (
            f"**neura-review** An incremental review of `{head}` is already running, so this "
            "command did not start a full one. Ask again once it posts."
        )
    if outcome == "budget_pr_day":
        return (
            f"**neura-review** Did not queue a review of `{head}`: this PR reached its limit "
            f"of {rate_caps().per_pr_day_reviews} reviews a day. Ask again later."
        )
    if outcome == "budget_repo_hour":
        return (
            f"**neura-review** Did not queue a review of `{head}`: this repository reached its "
            f"limit of {rate_caps().per_repo_hour_sandboxes} agent sandboxes an hour. "
            "Ask again later."
        )
    if outcome == "stale_head":
        return (
            f"**neura-review** Did not queue a review of `{head}`: a newer head of this PR is "
            "already recorded. Ask again if the PR's head is still this commit."
        )
    if outcome == "not_allowed":
        return (
            "**neura-review** Only repository owners, members and collaborators can start "
            "a review; this command did not queue one."
        )
    if outcome == "pr_unreadable":
        return (
            f"**neura-review** Could not read this PR from GitHub, so no review of `{head}` "
            "was queued. Try again in a moment."
        )
    if outcome == "no_head":
        return "**neura-review** Could not find this PR's head commit, so no review was queued."
    if outcome is None:
        return f"**neura-review** Queued a review of `{head}`."  # a row from before notes
    mode = "incremental" if note.get("review_mode") == "incremental" else "full"
    article = "an" if mode == "incremental" else "a"
    return f"**neura-review** Queued {article} {mode} review of `{head}`."


def asked_for_fix(body: str, stance: str | None) -> bool:
    return bool(_FIX_ASK.search(body or "")) or (stance or "").replace("-", "_") in {
        "fix_request",
        "request_fix",
    }


def static_reply(
    verb: str,
    command: Mapping[str, Any],
    head_sha: str,
    note: Mapping[str, Any] | None = None,
) -> str:
    """The fixed answer to a command; ``note`` is the inbox payload the router annotated."""
    if verb == "help":
        return HELP_TEXT
    if verb == "review":
        return _review_reply(note or {}, head_sha[:12])
    if verb == "rest":
        return "**neura-review** Queued the files the last review did not reach."
    return (
        "**neura-review** Coverage waivers are recorded by a maintainer in Neura for now; "
        "this command did not change anything."
    )


def diff_lines(mirror: Any, base_sha: str, head_sha: str) -> dict[str, frozenset[int]]:
    """Right-side lines each file's hunks cover at head (where a suggestion may be anchored)."""
    proc = subprocess.run(  # noqa: S603 - fixed argv
        [
            "git",
            "-C",
            str(mirror),
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "-U3",
            f"{base_sha}...{head_sha}",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
        env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "HOME": "/nonexistent"},
    )
    out: dict[str, set[int]] = {}
    path: str | None = None
    hunk = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
    for line in proc.stdout.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
            continue
        m = hunk.match(line)
        if m and path:
            start, count = int(m.group(1)), int(m.group(2) or "1")
            out.setdefault(path, set()).update(range(start, start + count))
    return {p: frozenset(v) for p, v in out.items()}


def finding_views(findings: Sequence[Mapping[str, Any]]) -> tuple[Any, ...]:
    from neura_review.agent.turn import FindingView

    views = []
    for f in findings:
        fp = f.get("fingerprint")
        if not isinstance(fp, str) or not re.fullmatch(r"[0-9a-f]{16}", fp):
            continue
        views.append(
            FindingView(
                fingerprint=fp,
                severity=str(f.get("severity") or "P3"),
                title=str(f.get("title") or ""),
                status=str(f.get("status") or "open"),
                path=f.get("path"),
                start_line=f.get("start_line"),
                end_line=f.get("end_line"),
                body=str(f.get("body") or f.get("body_md") or ""),
                category=f.get("category"),
            )
        )
    return tuple(views)


# ------------------------------------------------------------------ the handler


def _command_finding(ctx: Any, fp: str | None) -> Mapping[str, Any] | None:
    command = command_of(ctx.inbox)
    if not command or not command.get("fingerprint") or not fp:
        return None
    return next(
        (
            f
            for f in ctx.findings or []
            if f.get("fingerprint") == fp
            and (f.get("github_thread_id") or f.get("github_comment_id"))
        ),
        None,
    )


async def _consume_human_status(ctx: Any) -> None:
    inbox = ctx.inbox
    if inbox.get("kind") != "thread_reply":
        return
    finding = finding_by_id(ctx.findings or [], inbox.get("finding_id"))
    if finding is None:
        return
    store = (ctx.extras or {}).get("status_store")
    if store is None:
        if ctx.review_repo is None:
            return
        from neura.reviews.status_bridge import PgFindingStatusStore

        store = PgFindingStatusStore(ctx.review_repo._db)
    from neura.reviews.status_bridge import consume_inbox_event

    change = await consume_inbox_event(inbox, finding, store, tenant_id=ctx.tenant_id)
    refresh = getattr(store, "get_finding", None)
    if callable(refresh) and isinstance(finding, dict):
        current = await refresh(str(finding["id"]), tenant_id=ctx.tenant_id)
        if current is not None:
            finding.update(current)
    elif change is not None and isinstance(finding, dict):
        finding["status"] = change.to_status
        finding["disputed_by_human"] = (
            bool(finding.get("disputed_by_human")) or change.disputed_by_human
        )


async def handle(ctx: Any) -> Any:  # ctx: neura.reviews.handlers.JobContext
    job, inbox = ctx.job, ctx.inbox
    if inbox is None:
        return _job_result("skipped", "no_inbox")
    if inbox.get("kind") not in KINDS:
        return _job_result("skipped", "unsupported_kind")
    if inbox.get("actor_is_bot") or inbox.get("consumed_by") == "ignored" or is_ours(inbox):
        return _job_result("skipped", "bot_actor")
    await _consume_human_status(ctx)
    if not _get(ctx.settings, "conversation_enabled", True):
        return _job_result("skipped", "conversation_disabled")

    repo, pr, head = job["repo"], int(job["pr_number"]), job["head_sha"]
    command = command_of(inbox)
    verb = str(command["verb"]) if command else None
    findings = list(ctx.findings or [])
    fp = target_fingerprint(inbox, findings, command)
    applier = (ctx.extras or {}).get("apply_actions") or (
        (ctx.extras or {}).get("apply_module") or _apply_module()
    ).apply_actions

    # The per-PR reply cap covers static answers too: otherwise anyone who can comment could make
    # the bot post one comment per `@platform help` without limit.
    if ctx.jobs_repo is not None:
        replies_today = await ctx.jobs_repo.count_jobs_since(
            ctx.now - timedelta(days=1),
            kind="reply",
            repo=repo,
            pr_number=pr,
            exclude_job=job["id"],
            tenant_id=ctx.tenant_id,
        )
        if replies_today >= _per_pr_day_replies():
            if replies_today == _per_pr_day_replies():  # one notice per PR per window
                notice = {
                    "actions": [
                        {
                            "tool": "reply",
                            "args": {
                                "thread": "pr",
                                "body_md": REPLY_CAP_NOTICE,
                            },
                        }
                    ],
                    "notes": "reply cap",
                }
                await _apply(ctx, applier, notice, fp=None, diff={}, stance=None)
            return _job_result("failed", "budget")
    if verb in STATIC_VERBS:
        payload = {
            "actions": [
                {
                    "tool": "reply",
                    "args": {
                        "thread": "current",
                        "body_md": static_reply(
                            verb,
                            command or {},
                            head,
                            inbox.get("payload") or {},
                        ),
                    },
                }
            ],
            "notes": f"static:{verb}",
        }
        applied = await _apply(ctx, applier, payload, fp=fp, diff={}, stance=None)
        return _job_result(
            "succeeded",
            f"static_{verb}",
            actions_applied=applied.applied,
            result={"static": verb},
            actions=payload,
        )

    if ctx.installation_id is None:
        return _job_result("failed", "no_installation")

    run = ctx.run
    base_sha = _get(run, "base_sha") or (ctx.extras or {}).get("base_sha")
    if not base_sha:
        return _job_result("failed", "no_base_sha")

    session = await ctx.sessions.active(repo, pr) if ctx.sessions is not None else None
    archive_bytes = await ctx.sessions.load(session) if session is not None else None
    over_context = bool(session) and _needs_rollover(ctx.sessions, session)
    time_s, tokens, max_turns = _reply_caps()
    from neura.reviews.staging import reply_pin

    # A PR that had the staging ensemble (A4) keeps its pinned reviewer, so the reply continues
    # the ensemble's codex session instead of rolling over to today's authorship choice.
    pin = await reply_pin(ctx)

    from neura.reviews.runner_bridge import PackFailedError, PackInputsMissingError

    try:
        prepared = await ctx.runner.prepare_review(
            job_id=str(job["id"]),
            repo=repo,
            pr_number=pr,
            base_sha=base_sha,
            head_sha=head,
            installation_id=ctx.installation_id,
            mode="incremental",
            time_s=time_s,
            tokens=tokens,
            **({"reviewer_pin": pin} if pin is not None else {}),
        )
    except (PackInputsMissingError, PackFailedError) as exc:
        reason = "pack_inputs_missing" if isinstance(exc, PackInputsMissingError) else "pack_failed"
        log.error(f"reviews.{reason}", job_id=str(job["id"]), error=str(exc))
        return _job_result("failed", reason, result={"detail": str(exc)[:500]})
    try:
        turn, resuming = _build_turn(
            ctx,
            prepared,
            session,
            archive_bytes,
            over_context,
            findings,
            fp,
            command,
            max_turns=max_turns,
        )
        mirror = getattr(prepared.job, "mirror", None)
        diff = diff_lines(mirror, base_sha, head) if mirror else {}
        result = await ctx.runner.run_turn(turn, labels=turn.labels)
    finally:
        cleanup = getattr(prepared, "cleanup", None)
        if callable(cleanup):
            cleanup()

    usage = _usage(result)
    log.info(
        "reviews.reply_turn",
        job_id=str(job["id"]),
        status=result.status,
        reason=result.reason,
        resumed=result.resumed,
        rolled_over=result.rolled_over,
        cli_session_id=result.cli_session_id,
        argv=result.argv[:8],
        turn=turn.job.turn,
    )
    await _store_session(ctx, session, resuming, result, run, head)
    if result.status == "failed":
        return _job_result("failed", result.reason, usage=usage, result=result.to_dict())

    if result.status == "completed":
        payload: dict[str, Any] = {
            "actions": [a.to_dict() for a in result.actions],
            "notes": result.notes,
        }
    else:  # rejected: the applier refuses it as a whole and posts the one apology reply
        payload = {"actions": None, "notes": result.reason or "rejected"}
    applied = await _apply(ctx, applier, payload, fp=fp, diff=diff, stance=turn.event.stance)
    return _job_result(
        "succeeded",
        result.reason if result.status != "completed" else None,
        usage=usage,
        actions_applied=applied.applied,
        result=result.to_dict(),
        actions=payload,
    )


def _needs_rollover(sessions: Any, session: Mapping[str, Any]) -> bool:
    check = getattr(sessions, "needs_rollover", None)
    if callable(check):
        return bool(check(session))
    from neura_review.agent.turn import needs_rollover

    return needs_rollover(session.get("context_tokens"), session.get("status"))


def _build_turn(
    ctx: Any,
    prepared: Any,
    session: Mapping[str, Any] | None,
    archive_bytes: bytes | None,
    over_context: bool,
    findings: list[dict[str, Any]],
    fp: str | None,
    command: Mapping[str, Any] | None,
    *,
    max_turns: int,
) -> tuple[Any, bool]:
    from neura_review.agent.turn import (
        AgentTurn,
        TurnEvent,
        build_rollover_brief,
        head_delta_from_mirror,
    )
    from neura_review.runner.job import Budgets, SessionSpec
    from neura_review.runner.session import SessionArchive, new_session

    job, inbox = ctx.job, ctx.inbox
    time_s, tokens, _ = _reply_caps()
    base_job = prepared.job
    policy_rollover = (
        session is not None
        and getattr(prepared, "choice", None) is not None
        and session["reviewer"] != base_job.reviewer
    )
    reviewer = str(session["reviewer"]) if session and not policy_rollover else base_job.reviewer
    model = base_job.model
    if reviewer != base_job.reviewer:
        # Never switch CLIs mid-session (D2): keep the session's reviewer and the run's model.
        model = str(_get(ctx.run, "model") or model)
    resuming = (
        archive_bytes is not None
        and not over_context
        and session is not None
        and not policy_rollover
    )
    if resuming:
        assert session is not None
        spec = SessionSpec(persist=True, id=str(session["cli_session_id"]), resume=True)
        turn_no = int(session["turn"]) + 1
    else:
        spec = new_session(reviewer)
        turn_no = 0
    turn_job = dataclasses.replace(
        base_job,
        reviewer=reviewer,
        model=model,
        session=spec,
        turn=turn_no,
        budgets=Budgets(time_s=time_s, tokens=tokens),
    )
    archive = None
    if resuming:
        assert session is not None and archive_bytes is not None
        archive = SessionArchive.from_store(
            archive_bytes,
            sha256=str(session["archive_sha256"]),
            reviewer=reviewer,
            cli_session_id=str(session["cli_session_id"]),
            turn=int(session["turn"]),
            head_sha=str(session["head_sha"]),
        )
    views = finding_views(findings)
    delta = None
    if session is not None and session.get("head_sha") and session["head_sha"] != job["head_sha"]:
        mirror = getattr(base_job, "mirror", None)
        if mirror is not None:
            open_paths = [
                str(f.get("path"))
                for f in findings
                if f.get("path")
                and f.get("status") in (None, "open", "disputed", "defended", "stale")
            ]
            delta = head_delta_from_mirror(
                mirror, str(session["head_sha"]), job["head_sha"], open_paths
            )
    body = str(inbox.get("body") or "")
    stance = stance_of(body)
    event = TurnEvent(
        kind=inbox["kind"],
        actor_login=str(inbox.get("actor_login") or ""),
        body=body,
        actor_association=inbox.get("actor_association"),
        actor_is_pr_author=bool(inbox.get("actor_is_pr_author")),
        stance=stance,
        command=command,
        finding_fingerprint=fp,
        in_thread=in_thread(inbox) or _command_finding(ctx, fp) is not None,
        inbox_id=str(inbox["id"]) if inbox.get("id") else None,
    )
    brief = build_rollover_brief(
        repo=job["repo"],
        pr_number=int(job["pr_number"]),
        title=_get(ctx.run, "title"),
        findings=views,
        recent_events=(ctx.extras or {}).get("recent_events") or (),
    )
    turn = AgentTurn(
        job=turn_job,
        event=event,
        findings=views,
        archive=archive,
        expected_sha256=str(session["archive_sha256"]) if resuming and session else None,
        head_delta=delta,
        rollover_brief=brief,
        max_turns=max_turns,
        labels=_labels(job["repo"], int(job["pr_number"]), str(job["id"])),
    )
    return turn, resuming


async def _store_session(
    ctx: Any, session: Mapping[str, Any] | None, resuming: bool, result: Any, run: Any, head: str
) -> None:
    if ctx.sessions is None or result.archive is None:
        if result.archive_error:
            log.warning("reviews.reply_session_not_archived", reason=result.archive_error)
        return
    job = ctx.job
    try:
        if resuming and not result.rolled_over and session is not None:
            await ctx.sessions.append_turn(
                session,
                head_sha=head,
                archive=result.archive.data,
                context_tokens=result.context_tokens,
            )
        else:
            await ctx.sessions.start(
                repo=job["repo"],
                pr_number=int(job["pr_number"]),
                reviewer=result.archive.reviewer,
                cli_session_id=result.archive.cli_session_id,
                head_sha=head,
                archive=result.archive.data,
                origin_run_id=str(_get(run, "id")) if _get(run, "id") else None,
                context_tokens=result.context_tokens,
            )
    except Exception:  # noqa: BLE001 - the answer still goes out; the next turn rolls over
        log.warning("reviews.reply_session_store_failed", job_id=str(job["id"]), exc_info=True)


def _usage(result: Any) -> dict[str, Any]:
    try:
        from neura.reviews.runner_bridge import usage_dict

        return usage_dict(result.usage)
    except ImportError:
        u = result.usage
        return {"tokens_in": u.input_tokens, "tokens_out": u.output_tokens, "turns": u.turns}


async def _apply(
    ctx: Any,
    applier: Callable[..., Awaitable[Any]],
    payload: Mapping[str, Any],
    *,
    fp: str | None,
    diff: Mapping[str, frozenset[int]],
    stance: str | None,
) -> Any:
    extras = ctx.extras or {}
    aa = extras.get("apply_module") or _apply_module()
    pm = extras.get("poster_module") or _poster_module()
    job, inbox = ctx.job, ctx.inbox
    command = command_of(inbox)
    body = str(inbox.get("body") or "")
    actor = aa.ActorContext(
        login=inbox.get("actor_login"),
        association=inbox.get("actor_association"),
        is_bot=bool(inbox.get("actor_is_bot")),
        is_pr_author=bool(inbox.get("actor_is_pr_author")),
        owns_authoring_agent=bool((ctx.extras or {}).get("owns_authoring_agent")),
        inbox_id=str(inbox["id"]) if inbox.get("id") else None,
        command_verb=str(command["verb"]) if command else None,
        command_fingerprint=str(command["fingerprint"]).lower()
        if command and command.get("fingerprint")
        else None,
        asked_for_fix=asked_for_fix(body, stance),
    )
    thread = None
    if target := _command_finding(ctx, fp):
        thread = pm.ThreadRef(
            job["repo"],
            int(job["pr_number"]),
            target.get("github_thread_id"),
            target.get("github_comment_id"),
        )
    elif in_thread(inbox):
        thread = pm.ThreadRef(
            job["repo"],
            int(job["pr_number"]),
            inbox.get("github_thread_id"),
            inbox.get("github_comment_id"),
        )
    actx = aa.ApplyContext(
        repo=job["repo"],
        pr_number=int(job["pr_number"]),
        head_sha=job["head_sha"],
        job_id=str(job["id"]),
        source="reply_agent",
        actor=actor,
        findings=list(ctx.findings or []),
        current_thread=thread,
        current_fingerprint=fp,
        diff_lines=dict(diff),
        set_status=(ctx.extras or {}).get("set_status") or _status_writer(ctx),
        record_event=(ctx.extras or {}).get("record_event") or _event_writer(ctx),
        enqueue_review=(ctx.extras or {}).get("enqueue_review"),
    )
    return await applier(payload, actx, ctx.poster)


# ------------------------------------------------------------------ storage callbacks

_STATUS_EVENT = {
    "dismissed": "dismissed",
    "disputed": "disputed",
    "deferred": "deferred",
    "withdrawn": "withdrawn",
}


def _event_writer(ctx: Any) -> Callable[..., Awaitable[None]] | None:
    repo = ctx.review_repo
    if repo is None or not hasattr(repo, "_append_event"):
        return None

    async def record_event(
        *, finding_id: str, event: str, payload: Mapping[str, Any], actor: str | None
    ) -> None:
        async with repo._scoped(ctx.tenant_id) as conn:
            await conn.execute(
                "SELECT 1 FROM review_findings WHERE id = $1::uuid FOR UPDATE", finding_id
            )
            await repo._append_event(
                conn, ctx.tenant_id, finding_id, _get(ctx.run, "id"), event, dict(payload), actor
            )

    return record_event


def _status_writer(ctx: Any) -> Callable[..., Awaitable[None]] | None:
    """Writes a status the applier already authorized; WP-D's status bridge wins when it exists."""
    try:
        bridge = importlib.import_module("neura.reviews.status_bridge")
        writer = getattr(bridge, "status_writer", None)
        if callable(writer):
            return writer(ctx)
    except ImportError:
        pass
    repo = ctx.review_repo
    if repo is None or not hasattr(repo, "_append_event"):
        return None

    async def set_status(
        *, finding_id: str, status: str, source: str, actor: str, reason: str, inbox_id: str | None
    ) -> None:
        async with repo._scoped(ctx.tenant_id) as conn:
            await conn.execute(
                "UPDATE review_findings SET status = $2, status_source = $3, "
                "updated_at = now() WHERE id = $1::uuid",
                finding_id,
                status,
                source,
            )
            await repo._append_event(
                conn,
                ctx.tenant_id,
                finding_id,
                _get(ctx.run, "id"),
                _STATUS_EVENT.get(status, status),
                {"reason": reason, "inbox_id": inbox_id, "source": source},
                actor,
            )

    return set_status


__all__ = ["HELP_TEXT", "KINDS", "handle"]
