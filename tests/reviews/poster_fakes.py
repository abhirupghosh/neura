"""In-memory GitHub and store fakes for the poster and action-apply tests."""

from __future__ import annotations

import itertools
from typing import Any

from neura.reviews.github_review_client import ReviewThread
from neura.reviews.poster import BOT_LOGIN

from .helpers import golden_review

RUN_ID = "11111111-1111-4111-8111-111111111111"
JOB_ID = "22222222-2222-4222-8222-222222222222"


class FakeGitHub:
    """Behaves like ``ReviewGitHubClient`` over a tiny in-memory PR."""

    def __init__(self) -> None:
        self._ids = itertools.count(1000)
        self.review_comments: list[dict[str, Any]] = []
        self.issue_comments: list[dict[str, Any]] = []
        self.reviews: list[dict[str, Any]] = []
        self.checks: dict[int, dict[str, Any]] = {}
        self.resolved: dict[str, bool] = {}
        self.calls: list[str] = []

    def _bot(self) -> dict[str, Any]:
        return {"login": BOT_LOGIN}

    async def create_review(self, repo, pr, *, commit_id, body, comments):
        self.calls.append("create_review")
        rid = next(self._ids)
        for c in comments:
            self.review_comments.append(
                {
                    "id": next(self._ids),
                    "node_id": f"PRRC_{len(self.review_comments)}",
                    "body": c["body"],
                    "user": self._bot(),
                    "review_id": rid,
                    "in_reply_to_id": None,
                    "path": c["path"],
                    "line": c["line"],
                }
            )
        self.reviews.append({"id": rid, "commit_id": commit_id, "comments": comments})
        return {"id": rid}

    async def list_review_comments_for_review(self, repo, pr, review_id):
        return [c for c in self.review_comments if c.get("review_id") == review_id]

    async def list_review_comments(self, repo, pr):
        return list(self.review_comments)

    async def create_review_comment(
        self, repo, pr, *, commit_id, path, start_line, end_line, body, side="RIGHT"
    ):
        self.calls.append("create_review_comment")
        c = {
            "id": next(self._ids),
            "body": body,
            "user": self._bot(),
            "in_reply_to_id": None,
            "path": path,
            "line": end_line,
        }
        self.review_comments.append(c)
        return c

    async def reply_to_review_comment(self, repo, pr, comment_id, body):
        self.calls.append("reply")
        c = {"id": next(self._ids), "body": body, "user": self._bot(), "in_reply_to_id": comment_id}
        self.review_comments.append(c)
        return c

    def human_reply(self, root_id: int, body: str, login: str = "alice") -> None:
        self.review_comments.append(
            {
                "id": next(self._ids),
                "body": body,
                "user": {"login": login},
                "in_reply_to_id": root_id,
            }
        )

    async def list_issue_comments(self, repo, pr):
        return list(self.issue_comments)

    async def create_issue_comment(self, repo, pr, body):
        self.calls.append("create_issue_comment")
        c = {"id": next(self._ids), "body": body, "user": self._bot()}
        self.issue_comments.append(c)
        return c

    async def update_issue_comment(self, repo, comment_id, body):
        self.calls.append("update_issue_comment")
        for c in self.issue_comments:
            if c["id"] == comment_id:
                c["body"] = body
        return {"id": comment_id}

    async def create_check_run(
        self, repo, *, head_sha, external_id, status, conclusion, title, summary
    ):
        self.calls.append("create_check_run")
        cid = next(self._ids)
        self.checks[cid] = {"status": status, "conclusion": conclusion, "title": title}
        return {"id": cid}

    async def update_check_run(self, repo, check_run_id, *, status, conclusion, title, summary):
        self.calls.append("update_check_run")
        self.checks[check_run_id] = {"status": status, "conclusion": conclusion, "title": title}
        return {"id": check_run_id}

    async def list_review_threads(self, repo, pr):
        threads = []
        for root in (c for c in self.review_comments if c.get("in_reply_to_id") is None):
            chain = [root] + [
                c for c in self.review_comments if c.get("in_reply_to_id") == root["id"]
            ]
            tid = f"PRRT_{root['id']}"
            threads.append(
                ReviewThread(
                    thread_id=tid,
                    is_resolved=self.resolved.get(tid, False),
                    is_outdated=False,
                    root_comment_id=root["id"],
                    root_comment_node_id=root.get("node_id"),
                    root_body=root["body"],
                    comments=tuple(
                        {
                            "databaseId": c["id"],
                            "body": c["body"],
                            "author": {
                                "__typename": "Bot"
                                if c["user"]["login"].endswith("[bot]")
                                else "User",
                                "login": c["user"]["login"].removesuffix("[bot]"),
                            },
                        }
                        for c in chain
                    ),
                )
            )
        return threads

    async def resolve_thread(self, thread_id):
        self.calls.append("resolve_thread")
        self.resolved[thread_id] = True
        return True

    async def unresolve_thread(self, thread_id):
        self.calls.append("unresolve_thread")
        self.resolved[thread_id] = False
        return True


class FakeStore:
    def __init__(self, doc: dict[str, Any] | None = None) -> None:
        doc = doc or golden_review()
        self.run: dict[str, Any] = {
            "id": RUN_ID,
            "repo": doc["pr"]["repo"],
            "pr_number": doc["pr"]["number"],
            "head_sha": doc["head_sha"],
            "review_doc": doc,
            "confidence_score": doc.get("confidence_score"),
            "sticky_comment_id": None,
            "check_run_id": None,
            "github_review_id": None,
        }
        self.findings: dict[str, dict[str, Any]] = {}
        for i, f in enumerate(doc["findings"]):
            fid = f"33333333-3333-4333-8333-33333333333{i}"
            self.findings[fid] = {
                "id": fid,
                "repo": self.run["repo"],
                "pr_number": self.run["pr_number"],
                "fingerprint": f["fingerprint"],
                "status": "open",
                "severity": f["severity"],
                "blocking": f.get("blocking", False),
                "path": f["anchor"]["path"],
                "start_line": f["anchor"]["start_line"],
                "end_line": f["anchor"]["end_line"],
                "suggestion": f.get("suggestion"),
                "fix_prompt": f.get("fix_prompt"),
                "github_comment_id": None,
                "github_thread_id": None,
                "disputed_by_human": False,
            }
        self.posting = True
        self.check = True
        self.resolved_sha: dict[str, str | None] = {}

    async def get_run(self, run_id):
        return dict(self.run) if run_id == RUN_ID else None

    async def list_findings(self, repo, pr_number):
        return [dict(f) for f in self.findings.values()]

    async def get_finding(self, finding_id):
        f = self.findings.get(finding_id)
        return dict(f) if f else None

    async def posting_enabled(self, repo):
        return self.posting

    async def check_enabled(self, repo):
        return self.check

    async def mark_finding_posted(self, finding_id, *, comment_id, node_id, thread_id, run_id):
        f = self.findings[finding_id]
        f["github_comment_id"] = comment_id
        f["github_review_comment_node_id"] = node_id
        if thread_id:
            f["github_thread_id"] = thread_id

    async def set_finding_thread(self, finding_id, thread_id):
        self.findings[finding_id]["github_thread_id"] = thread_id

    async def mark_finding_resolved(self, finding_id, *, sha):
        self.resolved_sha[finding_id] = sha

    async def update_run_post(self, run_id, **fields):
        self.run.update(fields)

    def by_fp(self, fp: str) -> dict[str, Any]:
        return next(f for f in self.findings.values() if f["fingerprint"] == fp)
