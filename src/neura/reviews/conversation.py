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

import importlib
import re
import subprocess
from collections.abc import Mapping, Sequence
from typing import Any

import structlog

log = structlog.get_logger(__name__)

KINDS = frozenset({"command", "thread_reply", "mention", "review_submitted"})
STATIC_VERBS = frozenset({"help", "review", "rest", "waive"})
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


def asked_for_fix(body: str, stance: str | None) -> bool:
    return bool(_FIX_ASK.search(body or "")) or (stance or "").replace("-", "_") in {
        "fix_request",
        "request_fix",
    }


def static_reply(verb: str, command: Mapping[str, Any], head_sha: str) -> str:
    if verb == "help":
        return HELP_TEXT
    if verb == "review":
        mode = command.get("mode") or "incremental"
        return (
            f"**neura-review** Queued a {mode} review of `{head_sha[:12]}`. "
            "One review runs per head."
        )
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


__all__ = ["HELP_TEXT", "KINDS"]
