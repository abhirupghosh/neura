"""Classify the author of a GitHub PR comment into a ``reviewer_kind``.

Project 031 mines ``github_pr_comments`` as a review-feedback corpus, and
the single most load-bearing dimension is *who* wrote the comment: a
human reviewer, an AI review bot, or CI noise. Mixing the three poisons
every downstream aggregate (accept rate, time-to-fix, comment density),
so we stamp the kind at ingest rather than deriving it at query time from
a login LIKE-list that drifts.

The two allowlists below are a judgement call and therefore explicit:

* ``_AI_REVIEWER_LOGINS`` — bots that post *review feedback on the diff*
  (Greptile, CodeRabbit, Cursor Bugbot, Copilot's reviewer, Sourcery,
  Ellipsis, Codium, Devin, and our own neura-review via
  ``neura``). Their comments belong in the corpus.
* ``_CI_BOT_LOGINS`` — bots that post *status/automation chatter*
  (Actions, Codecov, Dependabot, Renovate, deploy-preview bots, Sentry,
  Socket, Linear). Their comments are not review feedback.

An unrecognised bot is deliberately ``'unknown'``, **not** ``'ci_bot'``:
a new AI reviewer showing up under a login we have not seen yet is far
more likely than not, and silently filing it as CI noise would drop real
review feedback out of the corpus with no signal that it happened.
``'unknown'`` is greppable; a wrong ``'ci_bot'`` is not.

Pure functions, no I/O — both :mod:`neura.github.sync` and
:mod:`neura.github.webhook_processor` call this, and the tests need no
database.

The returned kind is constrained by the ``ck_github_pr_comments_reviewer_kind``
CHECK constraint installed by migration ``073_github_pr_comment_mining``;
:data:`REVIEWER_KINDS` mirrors it and the test suite asserts they agree.
"""

from __future__ import annotations

#: Every value ``classify_author`` may return. Must stay in lockstep with
#: the ``ck_github_pr_comments_reviewer_kind`` CHECK constraint.
REVIEWER_KINDS: frozenset[str] = frozenset({"human", "ai_reviewer", "ci_bot", "unknown"})

_BOT_SUFFIX = "[bot]"

_AI_REVIEWER_LOGINS: frozenset[str] = frozenset(
    {
        "greptile-apps",
        "greptileai",
        "coderabbitai",
        "cursor",
        "bugbot",
        "copilot-pull-request-reviewer",
        "copilot",
        "sourcery-ai",
        "ellipsis-dev",
        "codium-ai",
        "devin-ai-integration",
        # neura-review posts as the Neura GitHub App (LIVE-CONTRACT F3).
        "neura",
    }
)

_CI_BOT_LOGINS: frozenset[str] = frozenset(
    {
        "github-actions",
        "codecov",
        "dependabot",
        "renovate",
        "vercel",
        "netlify",
        "railway-app",
        "sentry-io",
        "socket-security",
        "linear",
    }
)


def normalize_login(login: str | None) -> str:
    """Lowercase a login and strip GitHub's ``[bot]`` display suffix.

    GitHub renders app accounts as ``greptile-apps[bot]`` in webhook
    payloads but ``greptile-apps`` in some REST responses, and casing is
    not guaranteed — normalize both away before any allowlist lookup.
    """
    if not isinstance(login, str):
        return ""
    normalized = login.strip().lower()
    if normalized.endswith(_BOT_SUFFIX):
        normalized = normalized[: -len(_BOT_SUFFIX)]
    return normalized.strip()


def classify_author(login: str | None, user_type: str | None) -> tuple[str, bool]:
    """Return ``(reviewer_kind, is_bot)`` for a comment author.

    Args:
        login: GitHub ``user.login`` (``None`` on ghosted/deleted users).
        user_type: GitHub ``user.type`` — ``User`` / ``Bot`` /
            ``Organization``. Authoritative when present; the ``[bot]``
            suffix is the fallback signal because some cached payloads
            omit ``type``.

    Returns:
        A tuple of the ``reviewer_kind`` (always a member of
        :data:`REVIEWER_KINDS`) and whether the author is a bot account.
    """
    normalized = normalize_login(login)
    raw = login.strip().lower() if isinstance(login, str) else ""
    is_bot = user_type == "Bot" or raw.endswith(_BOT_SUFFIX)

    if not normalized:
        # A deleted/ghosted author carries no signal either way.
        return "unknown", is_bot
    if normalized in _AI_REVIEWER_LOGINS:
        return "ai_reviewer", is_bot
    if normalized in _CI_BOT_LOGINS:
        return "ci_bot", is_bot
    if is_bot:
        # Unrecognised bot — see the module docstring for why this is not
        # 'ci_bot'.
        return "unknown", True
    return "human", False
