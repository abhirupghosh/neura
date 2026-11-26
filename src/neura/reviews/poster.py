"""Live review poster (LIVE-CONTRACT 3.6, WP-B).

``ReviewPoster`` is the only code that writes review output to GitHub. It publishes a run (one
``COMMENT`` review carrying the P0-P1 inline comments, or P0-P2 when
``NEURA_REVIEW_INLINE_P2=1``, capped by ``NEURA_REVIEW_MAX_INLINE`` with default 8 while
never dropping blocking P0/P1 findings; the sticky summary with stable IDs and dispositions for
summary-only P2s; the advisory ``neura-review`` check run), posts threaded replies for the
conversation and recheck paths, and resolves or unresolves finding threads.

Guarantees:

* **Posting flag.** ``REVIEW_POSTING=off`` in the environment beats the per-repo
  ``review_repo_settings.posting_enabled`` flag; when either is off every method logs the payload
  it would have sent and returns without calling GitHub (``0`` / ``False``).
* **Idempotent.** Inline comments are keyed by fingerprint (the finding marker of existing bot
  comments on the PR), the summary by its locator marker, the check run by the run's stored id,
  and replies by ``(job_id, tool, finding_fp)`` in the reply marker. A retried job never doubles a
  post.
* **Advisory only.** The check run concludes ``neutral`` (F2, D16); a requested ``failure`` is
  downgraded and logged.
* **Disputes win.** A thread is never resolved while the finding is ``disputed`` or flagged
  ``disputed_by_human`` (F4).
* **Loop guard.** No more than three consecutive bot replies in a thread without a human comment.
"""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from uuid import UUID

import structlog

from neura.reviews import render_bridge as rb
from neura.reviews.github_review_client import ReviewGitHubClient, ReviewThread

logger = structlog.get_logger(__name__)

BOT_LOGIN = "neura[bot]"
MAX_CONSECUTIVE_BOT_REPLIES = 3
_SHA40 = frozenset("0123456789abcdef")

CheckState = Literal["in_progress", "completed"]
CheckConclusion = Literal["neutral", "success", "failure"]


@dataclass(frozen=True)
class ThreadRef:
    repo: str
    pr_number: int
    github_thread_id: str | None
    in_reply_to_comment_id: int | None


@dataclass
class PublishResult:
    run_id: str
    posted: bool
    review_id: int | None = None
    inline_posted: int = 0
    inline_skipped: int = 0
    inline_unanchored: list[str] = field(default_factory=list)
    """Fingerprints GitHub could not anchor (422); kept in the summary and post_error."""
    summary_comment_id: int | None = None
    check_run_id: int | None = None
    reason: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)


class PosterStore(Protocol):
    """The reads and writes the poster needs. ``SqlPosterStore`` is the Postgres one."""

    async def get_run(self, run_id: str) -> dict[str, Any] | None: ...
    async def list_findings(self, repo: str, pr_number: int) -> list[dict[str, Any]]: ...
    async def get_finding(self, finding_id: str) -> dict[str, Any] | None: ...
    async def posting_enabled(self, repo: str) -> bool: ...
    async def check_enabled(self, repo: str) -> bool: ...
    async def mark_finding_posted(
        self,
        finding_id: str,
        *,
        comment_id: int,
        node_id: str | None,
        thread_id: str | None,
        run_id: str,
    ) -> None: ...
    async def set_finding_thread(self, finding_id: str, thread_id: str) -> None: ...
    async def mark_finding_resolved(self, finding_id: str, *, sha: str | None) -> None: ...
    async def update_run_post(self, run_id: str, **fields: Any) -> None: ...


def posting_globally_enabled(env: Mapping[str, str] | None = None) -> bool:
    value = (env if env is not None else os.environ).get("REVIEW_POSTING", "on")
    return value.strip().lower() not in {"off", "0", "false", "no", "disabled"}


def _is_ours(comment: Mapping[str, Any]) -> bool:
    """True only for the App's bot account.

    REST reports the App as ``neura[bot]`` (a login no human can register). GraphQL
    drops the ``[bot]`` suffix, so the bare login counts only with ``__typename == "Bot"``;
    otherwise a human account named ``neura`` could forge our markers.
    """
    user = comment.get("user") or comment.get("author") or {}
    login = str(user.get("login") or "").lower()
    if login == BOT_LOGIN:
        return True
    kind = user.get("__typename") or user.get("type")
    return login == BOT_LOGIN.removesuffix("[bot]") and kind == "Bot"


def _check_title(score: int | None) -> str:
    return f"neura-review: confidence {score}/5" if score else "neura-review"


class ReviewPoster:
    def __init__(
        self,
        store: PosterStore,
        github: ReviewGitHubClient,
        *,
        env: Mapping[str, str] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sessions: Callable[[str, int], Awaitable[Sequence[Mapping[str, Any]]]] | None = None,
    ) -> None:
        self._store = store
        self._gh = github
        self._env = env
        self._now = now
        self._sessions = sessions

    @classmethod
    def for_installation(cls, store: PosterStore, installation_id: int) -> ReviewPoster:
        from neura.github.client import GitHubClient

        return cls(store, ReviewGitHubClient(GitHubClient.from_installation(installation_id)))

    # ------------------------------------------------------------------ gating

    async def _may_post(self, repo: str, what: str, payload: Mapping[str, Any]) -> bool:
        if posting_globally_enabled(self._env) and await self._store.posting_enabled(repo):
            return True
        logger.info("review_post_suppressed", repo=repo, what=what, payload=dict(payload))
        return False

    async def _run(self, run_id: UUID | str) -> dict[str, Any]:
        run = await self._store.get_run(str(run_id))
        if run is None:
            raise LookupError(f"review run {run_id} not found")
        return run

    # ------------------------------------------------------------------ publish

    async def set_review_reaction(
        self,
        repo: str,
        pr_number: int,
        state: Literal["in_progress", "completed", "failed"],
        *,
        head_sha: str | None = None,
    ) -> bool:
        """PR-body status, touching only this App's eyes and thumbs-up reactions."""
        desired = {"in_progress": "eyes", "completed": "+1", "failed": None}[state]
        if not await self._may_post(repo, "set_review_reaction", {"pr": pr_number, "state": state}):
            return False
        if state == "completed" and (
            head_sha is None or await self._gh.get_pr_head(repo, pr_number) != head_sha
        ):
            desired = None
        reactions = await self._gh.list_pr_reactions(repo, pr_number)
        ours = [r for r in reactions if _is_ours(r) and r.get("content") in {"eyes", "+1"}]
        for reaction in ours:
            if reaction["content"] != desired:
                await self._gh.delete_pr_reaction(repo, pr_number, int(reaction["id"]))
        if desired is not None and not any(r["content"] == desired for r in ours):
            await self._gh.add_pr_reaction(repo, pr_number, desired)
        return True

    async def link_landed_comments(
        self, repo: str, pr_number: int, *, run_id: UUID | str
    ) -> list[str]:
        """Fingerprints of our finding comments live on the PR, each linked to its row.

        For a publish that failed after GitHub accepted the review: the comments exist but the
        poster never linked them. Matched by the finding marker, as ``publish_review`` finds
        existing comments; a row with no ``github_comment_id`` gets the comment's id.
        """
        rows = {f["fingerprint"]: f for f in await self._store.list_findings(repo, pr_number)}
        landed: list[str] = []
        for c in await self._gh.list_review_comments(repo, pr_number):
            fp = rb.finding_fingerprint_of(c.get("body")) if _is_ours(c) else None
            if not fp:
                continue
            landed.append(fp)
            row = rows.get(fp)
            if row is not None and not row.get("github_comment_id"):
                await self._store.mark_finding_posted(
                    str(row["id"]),
                    comment_id=int(c["id"]),
                    node_id=c.get("node_id"),
                    thread_id=None,
                    run_id=str(run_id),
                )
        return landed

    async def publish_stacked(self, run_id: UUID | str) -> PublishResult:
        """Publish a run that carries a stacked child's findings onto its parent PR.

        Like :meth:`publish_review` (posting flags, fingerprint dedupe, sticky summary) but with
        no check run: the parent's own review already reported on its head.
        """
        return await self.publish_review(run_id, check=False)

    async def publish_review(
        self, run_id: UUID | str, *, check: bool = True, skip_inline: Sequence[str] = ()
    ) -> PublishResult:
        run = await self._run(run_id)
        repo, pr, head = run["repo"], int(run["pr_number"]), run["head_sha"]
        doc = run.get("review_doc")
        result = PublishResult(run_id=str(run_id), posted=False)
        if not doc:
            if run.get("status") == "cancelled" and run.get("status_reason") == "oversized":
                return await self._publish_oversized(run, result)
            result.reason = "no_review_doc"
            return result
        rendered = rb.render_review_doc(
            doc,
            max_inline=rb.max_inline_from_env(self._env),
            narrative=await self._narrative(run_id),
            env=self._env,
        )
        result.payload = {
            "inline": [p.github_payload() for p in rendered.inline],
            "summary": rendered.summary,
        }
        if not await self._may_post(repo, "publish_review", result.payload):
            result.reason = "posting_disabled"
            await self._store.update_run_post(
                str(run_id), post_error={"reason": "posting_disabled"}
            )
            return result

        findings = {f["fingerprint"]: f for f in await self._store.list_findings(repo, pr)}
        existing = {
            fp: c
            for c in await self._gh.list_review_comments(repo, pr)
            if _is_ours(c) and (fp := rb.finding_fingerprint_of(c.get("body")))
        }
        to_post = []
        summary_only = set(skip_inline)
        for post in rendered.inline:
            row = findings.get(post.fingerprint)
            if post.fingerprint in existing or (row and row.get("github_comment_id")):
                result.inline_skipped += 1
                if row and not row.get("github_comment_id") and post.fingerprint in existing:
                    c = existing[post.fingerprint]
                    await self._store.mark_finding_posted(
                        str(row["id"]),
                        comment_id=int(c["id"]),
                        node_id=c.get("node_id"),
                        thread_id=None,
                        run_id=str(run_id),
                    )
                continue
            if post.fingerprint in summary_only:
                result.inline_skipped += 1  # carried forward: in the summary, never posted again
                continue
            to_post.append(post)

        try:
            if to_post:
                await self._post_inline(run, head, to_post, findings, result)
            result.summary_comment_id = await self._upsert_summary(run, rendered.summary)
            if check and await self._store.check_enabled(repo):
                result.check_run_id = await self._check(run, "completed", "neutral", rendered.score)
        except Exception as exc:
            await self._store.update_run_post(
                str(run_id), post_error={"reason": "github_error", "error": str(exc)[:500]}
            )
            raise
        result.posted = True
        fields: dict[str, Any] = {
            "posted_at": self._now(),
            "post_error": (
                {"reason": "inline_unanchored", "fingerprints": result.inline_unanchored}
                if result.inline_unanchored
                else None
            ),
        }
        if result.review_id:
            fields["github_review_id"] = result.review_id
        await self._store.update_run_post(str(run_id), **fields)
        return result

    async def _publish_oversized(
        self, run: Mapping[str, Any], result: PublishResult
    ) -> PublishResult:
        body = rb.render_oversized_summary(run["repo"], int(run["pr_number"]), run["head_sha"])
        result.payload = {"inline": [], "summary": body}
        if not await self._may_post(run["repo"], "publish_review", result.payload):
            result.reason = "posting_disabled"
            await self._store.update_run_post(
                result.run_id, post_error={"reason": "posting_disabled"}
            )
            return result
        try:
            result.summary_comment_id = await self._upsert_summary(run, body)
        except Exception as exc:
            await self._store.update_run_post(
                result.run_id, post_error={"reason": "github_error", "error": str(exc)[:500]}
            )
            raise
        await self._store.update_run_post(result.run_id, posted_at=self._now(), post_error=None)
        result.posted = True
        result.reason = "oversized"
        return result

    async def _post_inline(
        self,
        run: Mapping[str, Any],
        head: str,
        to_post: Sequence[rb.InlinePost],
        findings: Mapping[str, Mapping[str, Any]],
        result: PublishResult,
    ) -> None:
        """One review with every inline comment; if GitHub cannot anchor one of them (422, e.g. a
        line outside the PR diff at head), post them one review each and skip only the bad ones,
        so a single misplaced anchor never loses the rest of the review."""
        repo, pr = run["repo"], int(run["pr_number"])
        try:
            review = await self._gh.create_review(
                repo, pr, commit_id=head, body="", comments=[p.github_payload() for p in to_post]
            )
        except Exception as exc:
            if getattr(exc, "status_code", None) != 422 or len(to_post) == 1:
                if getattr(exc, "status_code", None) == 422:
                    result.inline_unanchored.append(to_post[0].fingerprint)
                    logger.warning(
                        "review_inline_unanchored",
                        repo=repo,
                        pr=pr,
                        fp=to_post[0].fingerprint,
                        error=str(exc)[:300],
                    )
                    return
                raise
            for post in to_post:
                await self._post_inline(run, head, [post], findings, result)
            return
        result.review_id = result.review_id or review.get("id")
        result.inline_posted += len(to_post)
        await self._link_comments(run, to_post, findings, review_id=review.get("id"))

    async def _link_comments(
        self,
        run: Mapping[str, Any],
        posted: Sequence[rb.InlinePost],
        findings: Mapping[str, Mapping[str, Any]],
        *,
        review_id: int | None,
    ) -> None:
        repo, pr = run["repo"], int(run["pr_number"])
        comments = (
            await self._gh.list_review_comments_for_review(repo, pr, review_id) if review_id else []
        )
        by_fp = {rb.finding_fingerprint_of(c.get("body")): c for c in comments}
        threads = {t.root_comment_id: t for t in await self._gh.list_review_threads(repo, pr)}
        for post in posted:
            row, c = findings.get(post.fingerprint), by_fp.get(post.fingerprint)
            if row is None or c is None:
                logger.warning("review_post_unlinked", repo=repo, pr=pr, fp=post.fingerprint)
                continue
            thread = threads.get(c.get("id"))
            await self._store.mark_finding_posted(
                str(row["id"]),
                comment_id=int(c["id"]),
                node_id=c.get("node_id"),
                thread_id=thread.thread_id if thread else None,
                run_id=str(run["id"]),
            )

    async def _with_coding_sessions(self, run: Mapping[str, Any], body: str) -> str:
        """Name the sessions that produced this pull request.

        A lookup miss posts the review as it was.
        """
        if self._sessions is None:
            return body
        from neura.reviews.pr_session_comment import (
            append_coding_sessions,
            coding_sessions_section,
            public_origin,
        )

        try:
            rows = await self._sessions(str(run["repo"]), int(run["pr_number"]))
            section = coding_sessions_section(rows or [], origin=public_origin(self._env))
        except Exception:
            logger.warning(
                "reviews.pr_sessions_unavailable",
                repo=run.get("repo"),
                pr=run.get("pr_number"),
                exc_info=True,
            )
            return body
        return append_coding_sessions(body, section)

    async def _upsert_summary(self, run: Mapping[str, Any], body: str) -> int:
        body = await self._with_coding_sessions(run, body)
        repo, pr = run["repo"], int(run["pr_number"])
        locator = rb.summary_locator(repo, pr)
        comment_id = run.get("sticky_comment_id")
        if not comment_id:
            for c in await self._gh.list_issue_comments(repo, pr):
                if _is_ours(c) and rb.summary_locator_of(c.get("body")) == locator:
                    comment_id = c["id"]
                    break
        if comment_id:
            await self._gh.update_issue_comment(repo, int(comment_id), body)
        else:
            comment_id = (await self._gh.create_issue_comment(repo, pr, body))["id"]
        await self._store.update_run_post(str(run["id"]), sticky_comment_id=int(comment_id))
        return int(comment_id)

    async def _check(
        self, run: Mapping[str, Any], state: CheckState, conclusion: str | None, score: int | None
    ) -> int:
        repo = run["repo"]
        if state == "completed":
            if conclusion != "neutral":
                logger.warning(
                    "review_check_forced_neutral", requested=conclusion, run=str(run["id"])
                )
            conclusion = "neutral"
        else:
            conclusion = None
        title = _check_title(score)
        summary = "Advisory review by neura-review. This check never blocks a merge."
        if run.get("check_run_id"):
            await self._gh.update_check_run(
                repo,
                int(run["check_run_id"]),
                status=state,
                conclusion=conclusion,
                title=title,
                summary=summary,
            )
            return int(run["check_run_id"])
        created = await self._gh.create_check_run(
            repo,
            head_sha=run["head_sha"],
            external_id=str(run["id"]),
            status=state,
            conclusion=conclusion,
            title=title,
            summary=summary,
        )
        await self._store.update_run_post(str(run["id"]), check_run_id=int(created["id"]))
        return int(created["id"])

    async def set_check(
        self, run_id: UUID | str, state: CheckState, conclusion: CheckConclusion | None
    ) -> int:
        run = await self._run(run_id)
        payload = {"state": state, "conclusion": conclusion}
        if not await self._store.check_enabled(run["repo"]) or not await self._may_post(
            run["repo"], "set_check", payload
        ):
            return 0
        return await self._check(run, state, conclusion, run.get("confidence_score"))

    async def _narrative(self, run_id: UUID | str) -> dict[str, Any] | None:
        """The run's stored narrative document (A7.1), or None. Every summary render reads it, so a
        later recheck or re-publish keeps the block; a missing store method or a read error only
        leaves the block out, never the summary."""
        getter = getattr(self._store, "get_narrative", None)
        if not callable(getter):
            return None
        try:
            row = await getter(str(run_id))
        except Exception:
            logger.warning("reviews.narrative_read_failed", run_id=str(run_id), exc_info=True)
            return None
        doc = (row or {}).get("doc")
        return doc if isinstance(doc, Mapping) else None

    async def update_summary(self, run_id: UUID | str) -> int:
        run = await self._run(run_id)
        doc = run.get("review_doc")
        if not doc:
            return 0
        findings = await self._store.list_findings(run["repo"], int(run["pr_number"]))
        body = rb.render_updated_summary(
            doc,
            {f["fingerprint"]: f["status"] for f in findings},
            narrative=await self._narrative(run_id),
            env=self._env,
            max_inline=rb.max_inline_from_env(self._env),
        )
        if not await self._may_post(run["repo"], "update_summary", {"summary": body}):
            return 0
        return await self._upsert_summary(run, body)

    # ------------------------------------------------------------------ replies

    async def _thread(
        self, repo: str, pr: int, thread_id: str | None, root_id: int | None
    ) -> ReviewThread | None:
        for t in await self._gh.list_review_threads(repo, pr):
            if (thread_id and t.thread_id == thread_id) or (
                root_id and t.root_comment_id == root_id
            ):
                return t
        return None

    async def reply(
        self,
        thread: ThreadRef,
        body_md: str,
        *,
        job_id: UUID | str,
        finding_fp: str | None,
        tool: str,
        once_per_thread: bool = False,
    ) -> int:
        """Reply in ``thread``; idempotent on ``(job_id, tool, finding_fp)``.

        ``once_per_thread``: any earlier reply of ours with the same ``tool`` (and finding) in
        this thread counts as already posted, whatever job wrote it, so a fallback note is
        posted at most once per thread and never again on a retry or a later failed turn.
        """
        body = rb.reply_body(body_md, job_id=str(job_id), finding_fp=finding_fp, tool=tool)
        if not await self._may_post(
            thread.repo, "reply", {"thread": thread.__dict__, "body": body}
        ):
            return 0
        key = (str(job_id), tool, finding_fp)

        def matches(c: Mapping[str, Any]) -> bool:
            m = rb.parse_reply_marker(c.get("body")) if _is_ours(c) else None
            if not m:
                return False
            if once_per_thread:
                return (m.get("tool"), m.get("finding")) == (tool, finding_fp)
            return (m.get("job"), m.get("tool"), m.get("finding")) == key

        if thread.in_reply_to_comment_id is None and thread.github_thread_id is None:
            for c in await self._gh.list_issue_comments(thread.repo, thread.pr_number):
                if matches(c):
                    return int(c["id"])
            return int(
                (await self._gh.create_issue_comment(thread.repo, thread.pr_number, body))["id"]
            )

        gh_thread = await self._thread(
            thread.repo, thread.pr_number, thread.github_thread_id, thread.in_reply_to_comment_id
        )
        root_id = thread.in_reply_to_comment_id or (
            gh_thread.root_comment_id if gh_thread else None
        )
        if root_id is None:
            raise LookupError(
                f"thread {thread.github_thread_id} not found on {thread.repo}#{thread.pr_number}"
            )
        if gh_thread is not None:
            for c in gh_thread.comments:
                if matches(c):
                    return int(c["databaseId"])
            if _trailing_bot_replies(gh_thread.comments) >= MAX_CONSECUTIVE_BOT_REPLIES:
                logger.warning(
                    "review_reply_loop_guard", repo=thread.repo, thread=gh_thread.thread_id
                )
                return 0
        created = await self._gh.reply_to_review_comment(
            thread.repo, thread.pr_number, int(root_id), body
        )
        return int(created["id"])

    async def suggest(
        self,
        *,
        repo: str,
        pr_number: int,
        head_sha: str,
        path: str,
        start_line: int,
        end_line: int,
        body_md: str,
        thread: ThreadRef | None,
        job_id: UUID | str,
        finding_fp: str | None,
    ) -> int:
        """Post a suggestion: in-thread when the anchor matches, else a new inline comment."""
        if thread is not None:
            return await self.reply(
                thread, body_md, job_id=job_id, finding_fp=finding_fp, tool="suggest_change"
            )
        body = rb.reply_body(
            body_md, job_id=str(job_id), finding_fp=finding_fp, tool="suggest_change"
        )
        if not await self._may_post(repo, "suggest", {"path": path, "body": body}):
            return 0
        key = (str(job_id), "suggest_change", finding_fp)
        for c in await self._gh.list_review_comments(repo, pr_number):
            m = rb.parse_reply_marker(c.get("body")) if _is_ours(c) else None
            if m and (m.get("job"), m.get("tool"), m.get("finding")) == key:
                return int(c["id"])
        created = await self._gh.create_review_comment(
            repo,
            pr_number,
            commit_id=head_sha,
            path=path,
            start_line=start_line,
            end_line=end_line,
            body=body,
        )
        return int(created["id"])

    # ------------------------------------------------------------------ resolve

    async def _finding_thread(self, finding: Mapping[str, Any]) -> ReviewThread | None:
        thread = await self._thread(
            finding["repo"],
            int(finding["pr_number"]),
            finding.get("github_thread_id"),
            finding.get("github_comment_id"),
        )
        if thread and thread.thread_id != finding.get("github_thread_id"):
            await self._store.set_finding_thread(str(finding["id"]), thread.thread_id)
        return thread

    async def resolve_thread(
        self, finding_id: UUID | str, *, fixed_sha: str, job_id: UUID | str
    ) -> bool:
        if len(fixed_sha) != 40 or not set(fixed_sha) <= _SHA40:
            raise ValueError("fixed_sha must be a 40-character lowercase hex sha")
        finding = await self._store.get_finding(str(finding_id))
        if finding is None:
            raise LookupError(f"finding {finding_id} not found")
        if finding.get("disputed_by_human") or finding.get("status") == "disputed":
            logger.info("review_resolve_refused_disputed", finding=str(finding_id))
            return False
        repo, pr = finding["repo"], int(finding["pr_number"])
        if not await self._may_post(
            repo, "resolve_thread", {"finding": str(finding_id), "sha": fixed_sha}
        ):
            return False
        thread = await self._finding_thread(finding)
        if thread is None:
            logger.warning("review_resolve_no_thread", finding=str(finding_id))
            return False
        if _human_after_bot(thread.comments):
            # Someone is talking in the thread; the verifier does not get the last word over them.
            logger.info("review_resolve_refused_human_reply", finding=str(finding_id))
            return False
        await self.reply(
            ThreadRef(repo, pr, thread.thread_id, thread.root_comment_id),
            f"Fixed in {fixed_sha}",
            job_id=job_id,
            finding_fp=finding["fingerprint"],
            tool="resolve_thread",
        )
        ok = thread.is_resolved or await self._gh.resolve_thread(thread.thread_id)
        if ok:
            await self._store.mark_finding_resolved(str(finding_id), sha=fixed_sha)
        return ok

    async def unresolve_thread(
        self, finding_id: UUID | str, *, job_id: UUID | str, reason: str
    ) -> bool:
        finding = await self._store.get_finding(str(finding_id))
        if finding is None:
            raise LookupError(f"finding {finding_id} not found")
        repo, pr = finding["repo"], int(finding["pr_number"])
        if not await self._may_post(
            repo, "unresolve_thread", {"finding": str(finding_id), "reason": reason}
        ):
            return False
        thread = await self._finding_thread(finding)
        if thread is None:
            return False
        await self.reply(
            ThreadRef(repo, pr, thread.thread_id, thread.root_comment_id),
            f"Reopened: {reason}",
            job_id=job_id,
            finding_fp=finding["fingerprint"],
            tool="unresolve",
        )
        ok = (not thread.is_resolved) or await self._gh.unresolve_thread(thread.thread_id)
        if ok:
            await self._store.mark_finding_resolved(str(finding_id), sha=None)
        return ok


def _trailing_bot_replies(comments: Sequence[Mapping[str, Any]]) -> int:
    n = 0
    for c in reversed(comments):
        if not _is_ours(c):
            break
        n += 1
    return n


def _human_after_bot(comments: Sequence[Mapping[str, Any]]) -> bool:
    """True when the newest comment in the thread is from someone other than us."""
    return bool(comments) and len(comments) > 1 and not _is_ours(comments[-1])


class SqlPosterStore:
    """``PosterStore`` over the review tables (087 plus the 089 live columns)."""

    def __init__(self, repo: Any, *, tenant_id: str | None = None) -> None:
        from neura.db.tenant_context import DEFAULT_TENANT_ID

        self._repo = repo
        self._tenant = tenant_id or DEFAULT_TENANT_ID

    async def _rows(self, query: str, *args: Any) -> list[dict[str, Any]]:
        async with self._repo._scoped(self._tenant) as conn:
            return await self._repo._fetch(conn, query, *args)

    async def _exec(self, query: str, *args: Any) -> None:
        await self._rows(query + " RETURNING 1", *args)

    async def get_narrative(self, run_id: str) -> dict[str, Any] | None:
        """The stored narrative of a run (migration 100); None before 100 is applied."""
        from neura.db.repositories.review_repo import _decode, _missing_table

        try:
            rows = await self._rows(
                "SELECT doc FROM review_narratives WHERE tenant_id = %s AND run_id = %s::uuid",
                self._tenant,
                run_id,
            )
        except Exception as exc:
            if not _missing_table(exc):
                raise
            return None
        return _decode(rows[0], ("doc",)) if rows else None

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        from neura.db.repositories.review_repo import _decode

        rows = await self._rows("SELECT * FROM review_runs WHERE id = %s::uuid", run_id)
        if not rows:
            return None
        run = _decode(rows[0], ("review_doc", "error", "post_error"))
        # Ingest may have mapped a drifted fingerprint onto an existing row (any run mode);
        # present the doc under the row's fingerprint so the poster skips what is posted.
        if run.get("review_doc"):
            identities = await self._rows(
                "SELECT e.payload->>'external_finding_id' AS external_finding_id, f.fingerprint "
                "FROM review_finding_events e JOIN review_findings f "
                "ON f.id = e.finding_id AND f.tenant_id = e.tenant_id "
                "WHERE e.tenant_id = %s AND e.run_id = %s::uuid",
                self._tenant,
                run_id,
            )
            by_id = {r["external_finding_id"]: r["fingerprint"] for r in identities}
            doc = run["review_doc"]
            run["review_doc"] = {
                **doc,
                "findings": [
                    {**f, "fingerprint": by_id.get(f["id"], f["fingerprint"])}
                    for f in doc.get("findings") or []
                ],
            }
        return run

    async def list_findings(self, repo: str, pr_number: int) -> list[dict[str, Any]]:
        return await self._rows(
            "SELECT * FROM review_findings WHERE repo = %s AND pr_number = %s", repo, pr_number
        )

    async def get_finding(self, finding_id: str) -> dict[str, Any] | None:
        rows = await self._rows("SELECT * FROM review_findings WHERE id = %s::uuid", finding_id)
        return rows[0] if rows else None

    async def _settings(self, repo: str, column: str) -> bool:
        rows = await self._rows(
            f"SELECT {column} AS v FROM review_repo_settings WHERE repo = %s", repo
        )
        return bool(rows[0]["v"]) if rows else True

    async def posting_enabled(self, repo: str) -> bool:
        return await self._settings(repo, "posting_enabled")

    async def check_enabled(self, repo: str) -> bool:
        return await self._settings(repo, "check_enabled")

    async def mark_finding_posted(
        self,
        finding_id: str,
        *,
        comment_id: int,
        node_id: str | None,
        thread_id: str | None,
        run_id: str,
    ) -> None:
        await self._exec(
            "UPDATE review_findings SET github_comment_id = %s, "
            "github_review_comment_node_id = %s, "
            "github_thread_id = COALESCE(%s, github_thread_id), "
            "posted_at = COALESCE(posted_at, now()), updated_at = now() WHERE id = %s::uuid",
            comment_id,
            node_id,
            thread_id,
            finding_id,
        )

    async def set_finding_thread(self, finding_id: str, thread_id: str) -> None:
        await self._exec(
            "UPDATE review_findings SET github_thread_id = %s, updated_at = now() "
            "WHERE id = %s::uuid",
            thread_id,
            finding_id,
        )

    async def mark_finding_resolved(self, finding_id: str, *, sha: str | None) -> None:
        await self._exec(
            "UPDATE review_findings SET resolved_by_bot_sha = %s, updated_at = now() "
            "WHERE id = %s::uuid",
            sha,
            finding_id,
        )

    _RUN_FIELDS = frozenset(
        {"posted_at", "post_error", "sticky_comment_id", "check_run_id", "github_review_id"}
    )

    async def update_run_post(self, run_id: str, **fields: Any) -> None:
        import json

        bad = set(fields) - self._RUN_FIELDS
        if bad:
            raise ValueError(f"unknown run fields {sorted(bad)}")
        if not fields:
            return
        sets, args = [], []
        for name, value in fields.items():
            if name == "post_error":
                sets.append("post_error = %s::jsonb")
                args.append(None if value is None else json.dumps(value))
            else:
                sets.append(f"{name} = %s")
                args.append(value)
        await self._exec(
            f"UPDATE review_runs SET {', '.join(sets)}, updated_at = now() WHERE id = %s::uuid",
            *args,
            run_id,
        )


class InstallationRoutingPoster:
    """One worker-wide poster: each call posts through the installation of its repo.

    The worker builds a single poster at start (``handlers.build_poster``) while every repo
    can sit under a different App installation, so the per-installation ``ReviewPoster`` is
    resolved per call from the run, finding or thread it acts on, and cached.
    """

    def __init__(
        self,
        store: PosterStore,
        installation_for: Callable[[str], Any],
        *,
        make: Callable[[PosterStore, int], ReviewPoster] = ReviewPoster.for_installation,
        sessions: Callable[[str, int], Awaitable[Sequence[Mapping[str, Any]]]] | None = None,
    ) -> None:
        self._store = store
        self._installation_for = installation_for
        self._make = make
        self._sessions = sessions
        self._posters: dict[int, ReviewPoster] = {}

    async def _for_repo(self, repo: str) -> ReviewPoster:
        installation = await self._installation_for(repo)
        if installation is None:
            raise LookupError(f"no GitHub App installation recorded for {repo}")
        key = int(installation)
        if key not in self._posters:
            poster = self._make(self._store, key)
            if self._sessions is not None and isinstance(poster, ReviewPoster):
                poster._sessions = self._sessions
            self._posters[key] = poster
        return self._posters[key]

    async def _for_run(self, run_id: UUID | str) -> ReviewPoster:
        run = await self._store.get_run(str(run_id))
        if run is None:
            raise LookupError(f"review run {run_id} not found")
        return await self._for_repo(run["repo"])

    async def _for_finding(self, finding_id: UUID | str) -> ReviewPoster:
        finding = await self._store.get_finding(str(finding_id))
        if finding is None:
            raise LookupError(f"finding {finding_id} not found")
        return await self._for_repo(finding["repo"])

    async def publish_review(self, run_id: UUID | str, **kwargs: Any) -> PublishResult:
        """``check`` and ``skip_inline`` reach the per-installation poster unchanged."""
        return await (await self._for_run(run_id)).publish_review(run_id, **kwargs)

    async def publish_stacked(self, run_id: UUID | str) -> PublishResult:
        """A cross-layer run on a parent PR: published without a check run."""
        return await (await self._for_run(run_id)).publish_stacked(run_id)

    async def link_landed_comments(
        self, repo: str, pr_number: int, *, run_id: UUID | str
    ) -> list[str]:
        return await (await self._for_repo(repo)).link_landed_comments(
            repo, pr_number, run_id=run_id
        )

    async def set_review_reaction(
        self, repo: str, pr_number: int, state: str, *, head_sha: str | None = None
    ) -> bool:
        return await (await self._for_repo(repo)).set_review_reaction(
            repo, pr_number, state, head_sha=head_sha
        )

    async def set_check(self, run_id: UUID | str, *args: Any, **kwargs: Any) -> int:
        return await (await self._for_run(run_id)).set_check(run_id, *args, **kwargs)

    async def update_summary(self, run_id: UUID | str) -> int:
        return await (await self._for_run(run_id)).update_summary(run_id)

    async def reply(self, thread: ThreadRef, *args: Any, **kwargs: Any) -> int:
        return await (await self._for_repo(thread.repo)).reply(thread, *args, **kwargs)

    async def suggest(self, *, repo: str, **kwargs: Any) -> int:
        return await (await self._for_repo(repo)).suggest(repo=repo, **kwargs)

    async def resolve_thread(self, finding_id: UUID | str, **kwargs: Any) -> bool:
        return await (await self._for_finding(finding_id)).resolve_thread(finding_id, **kwargs)

    async def unresolve_thread(self, finding_id: UUID | str, **kwargs: Any) -> bool:
        return await (await self._for_finding(finding_id)).unresolve_thread(finding_id, **kwargs)


def build_review_poster(*, review_repo: Any, jobs_repo: Any, **_: Any) -> InstallationRoutingPoster:
    """The worker's poster (``handlers.build_poster`` calls this with its repositories)."""
    from neura.reviews.pr_session_comment import sessions_for_pr

    return InstallationRoutingPoster(
        SqlPosterStore(review_repo),
        jobs_repo.latest_installation,
        sessions=sessions_for_pr,
    )
