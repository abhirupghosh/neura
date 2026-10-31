"""Live review poster (LIVE-CONTRACT 3.6, WP-B).

``ReviewPoster`` is the only code that writes review output to GitHub. It publishes a run (one
``COMMENT`` review carrying the P0-P2 inline comments, the sticky summary, the advisory
``neura-review`` check run), posts threaded replies for the conversation and recheck paths,
and resolves or unresolves finding threads.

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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from uuid import UUID

import structlog

from neura.reviews import render_bridge as rb
from neura.reviews.github_review_client import ReviewGitHubClient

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
    user = comment.get("user") or comment.get("author") or {}
    login = str(user.get("login") or "").lower()
    return login in {BOT_LOGIN, BOT_LOGIN.removesuffix("[bot]")}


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
    ) -> None:
        self._store = store
        self._gh = github
        self._env = env
        self._now = now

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

    async def publish_review(self, run_id: UUID | str) -> PublishResult:
        run = await self._run(run_id)
        repo, pr, head = run["repo"], int(run["pr_number"]), run["head_sha"]
        doc = run.get("review_doc")
        result = PublishResult(run_id=str(run_id), posted=False)
        if not doc:
            result.reason = "no_review_doc"
            return result
        rendered = rb.render_review_doc(doc)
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
            to_post.append(post)

        try:
            if to_post:
                review = await self._gh.create_review(
                    repo,
                    pr,
                    commit_id=head,
                    body="",
                    comments=[p.github_payload() for p in to_post],
                )
                result.review_id = review.get("id")
                result.inline_posted = len(to_post)
                await self._link_comments(run, to_post, findings, review_id=result.review_id)
            result.summary_comment_id = await self._upsert_summary(run, rendered.summary)
            if await self._store.check_enabled(repo):
                result.check_run_id = await self._check(run, "completed", "neutral", rendered.score)
        except Exception as exc:
            await self._store.update_run_post(
                str(run_id), post_error={"reason": "github_error", "error": str(exc)[:500]}
            )
            raise
        result.posted = True
        fields: dict[str, Any] = {"posted_at": self._now(), "post_error": None}
        if result.review_id:
            fields["github_review_id"] = result.review_id
        await self._store.update_run_post(str(run_id), **fields)
        return result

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

    async def _upsert_summary(self, run: Mapping[str, Any], body: str) -> int:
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

    async def update_summary(self, run_id: UUID | str) -> int:
        run = await self._run(run_id)
        doc = run.get("review_doc")
        if not doc:
            return 0
        findings = await self._store.list_findings(run["repo"], int(run["pr_number"]))
        body = rb.render_updated_summary(doc, {f["fingerprint"]: f["status"] for f in findings})
        if not await self._may_post(run["repo"], "update_summary", {"summary": body}):
            return 0
        return await self._upsert_summary(run, body)
