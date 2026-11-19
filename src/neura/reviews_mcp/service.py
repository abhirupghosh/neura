"""What the review MCP tools do, without the MCP transport (LIVE-CONTRACT A6.3).

Reads reuse the Reviews UI backend: the inbox query (``ReviewRepository.list_inbox``) and the
panel rows (``api_reviews_panel.load_panel_rows`` and ``build_panel``); the merge verdict comes
from :mod:`neura.reviews.verdict`, the same rule as the UI.

Actions are Neura-side only. Nothing here calls GitHub: no post, reaction, resolve or approval,
as the user or as the bot. What the existing bot paths do afterwards (a recheck or review job
posting as ``neura[bot]``) is unchanged.

* ``set_finding_status(fixed)`` never sets ``fixed``: it records a ``fix_claimed`` event and
  queues a ``recheck`` job at the PR's current head; the verifier decides (F4, D12).
* ``set_finding_status(wontfix)`` is a D12 ``DismissRequested`` from an ``agent`` actor through
  the status bridge: a non-blocking finding becomes ``dismissed``, a blocking one ``disputed``.
* ``set_finding_status(dispute)`` is a D12 ``DisputeRequested`` from an ``agent`` actor: the
  agent argues the finding is wrong; it becomes ``disputed`` (still blocking if it was) for a
  human or defend-or-withdraw to decide. It never dismisses anything.
* ``request_rereview`` queues a ``review`` job the way ``@platform review`` does.
* ``rate_finding`` feeds the review's feedback model a weak signal (a D12 ``ReactionAdded`` by an
  ``agent``) and stores the rating; ``submit_feedback`` stores feedback about the MCP itself.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from neura.db.models.review import NewReviewJob, QueuedReviewRun
from neura.db.repositories.review_repo import (
    InboxFilters,
    attach_replies,
    pr_state,
)
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.reviews.verdict import (
    VERDICT_KINDS,
    derive_verdict,
    input_from_inbox_row,
    input_from_panel,
)
from neura.reviews_mcp.auth import SCOPE_ACT, SCOPE_READ, ReviewsCaller
from neura.reviews_mcp.store import (
    FINDING_STATUSES,
    SEVERITIES,
    TRUSTED_ASSOCIATIONS,
    FindingSearch,
)
from neura.reviews_mcp.untrusted import envelope, paths_for, wrap
from neura.server.mcp_auth import MCPToolError

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{16}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SHA_PREFIX_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")

SET_STATUSES = ("fixed", "wontfix", "dispute")
# A7.1: every model-written string of a narrative (PR-derived, untrusted).
NARRATIVE_UNTRUSTED_PATHS: tuple[str, ...] = (
    "$.narrative.validation_notes[*]",
    "$.narrative.risk.rationale[*]",
    *(
        f"$.narrative.behavior_changes[*].{f}"
        for f in ("headline", "previous", "updated", "files[*]", "test_files[*]")
    ),
    "$.narrative.tour[*].claims[*]",
    "$.narrative.tour[*].files[*]",
    "$.narrative.diagram.nodes[*].label",
    "$.narrative.diagram.nodes[*].chips[*]",
    "$.narrative.diagram.edges[*].label",
)
# Statuses an agent's request may move to ``disputed``: the ones the verdict already counts.
DISPUTABLE_FROM = frozenset({"open", "disputed"})
MAX_LIST_REVIEWS = 50
MAX_SEARCH_FINDINGS = 100
LIST_SCAN_CAP = 500
"""Inbox rows one ``list_reviews`` call scans when it filters by verdict."""
REASON_MIN, REASON_MAX = 8, 2000
REREVIEWS_PER_PR_HOUR = 3
RECHECKS_PER_PR_HOUR = 6
MAX_THREAD = 100

RATING_REACTIONS = {"useful": "+1", "wrong": "-1", "unclear": "confused"}
"""A rating as the GitHub reaction the review's feedback model already weighs (D9 weak signal)."""
FEEDBACK_SEVERITIES = ("low", "medium", "high", "blocker")


def _iso(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def _jsonify(value: Any) -> Any:
    return json.loads(json.dumps(value, default=_iso))


def _err(code: str, message: str, **details: Any) -> MCPToolError:
    return MCPToolError(category="client", code=code, message=message, details=details or None)


def require_scope(caller: ReviewsCaller, scope: str) -> None:
    if not caller.has(scope):
        raise MCPToolError(
            category="client",
            code="insufficient_scope",
            message=f"This token does not carry {scope}. Mint a token with that scope.",
            details={"required": scope, "held": sorted(caller.scopes)},
        )


def check_repo(repo: str) -> str:
    if not isinstance(repo, str) or not REPO_RE.match(repo):
        raise _err("invalid_input", "repo must be 'owner/name'.")
    return repo.lower()


def check_fingerprint(fingerprint: str) -> str:
    if not isinstance(fingerprint, str) or not FINGERPRINT_RE.match(fingerprint):
        raise _err("invalid_input", "fingerprint must be 16 lowercase hex characters.")
    return fingerprint


def check_reason(reason: str, *, field_name: str = "reason") -> str:
    text = (reason or "").strip()
    if len("".join(text.split())) < REASON_MIN or len(text) > REASON_MAX:
        raise _err(
            "invalid_input",
            f"{field_name} must be {REASON_MIN} to {REASON_MAX} characters of written reason.",
        )
    return text


def encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"o": offset}).encode()).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        pad = "=" * (-len(cursor) % 4)
        offset = json.loads(base64.urlsafe_b64decode(cursor + pad))["o"]
    except (ValueError, KeyError, TypeError) as exc:
        raise _err("invalid_cursor", "cursor is not one this server issued.") from exc
    if not isinstance(offset, int) or offset < 0 or offset > 100_000:
        raise _err("invalid_cursor", "cursor is not one this server issued.")
    return offset


def _parse_time(value: str | None, name: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise _err("invalid_input", f"{name} must be an ISO 8601 date or time.") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass
class ReviewsService:
    """The tools' logic over injected stores (real ones in production, fakes in tests)."""

    review_repo: Any
    jobs_reader: Any
    jobs_repo: Any
    status_store: Any
    store: Any
    tenant_id: str = DEFAULT_TENANT_ID
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    # ================================================================== reads

    async def list_reviews(
        self,
        caller: ReviewsCaller,
        *,
        repo: str | None = None,
        state: str = "open",
        verdict: str | None = None,
        author: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        require_scope(caller, SCOPE_READ)
        repo_l = check_repo(repo) if repo else None
        if state not in ("open", "closed", "all"):
            raise _err("invalid_input", "state must be open, closed or all.")
        if verdict is not None and verdict not in VERDICT_KINDS:
            raise _err("invalid_input", f"verdict must be one of {', '.join(VERDICT_KINDS)}.")
        limit = max(1, min(int(limit), MAX_LIST_REVIEWS))
        offset = decode_cursor(cursor)
        page = limit if verdict is None else 100
        out: list[dict[str, Any]] = []
        scanned = 0
        next_offset: int | None = None
        while True:
            rows, total = await self.review_repo.list_inbox(
                InboxFilters(repo=repo_l, author=author, state=state, limit=page, offset=offset),
                tenant_id=self.tenant_id,
            )
            for i, row in enumerate(rows):
                scanned += 1
                v = derive_verdict(input_from_inbox_row(row))
                if verdict is None or v.kind == verdict:
                    out.append(_review_row(row, v))
                if len(out) >= limit:
                    next_offset = offset + i + 1
                    break
            else:
                offset += len(rows)
                if not rows or offset >= total:
                    next_offset = None
                    break
                if scanned >= LIST_SCAN_CAP:
                    next_offset = offset
                    break
                continue
            break
        if next_offset is not None and next_offset >= total:
            next_offset = None
        fields = ("title", "head_branch", "base_branch", "run_status_reason")
        return envelope(
            _jsonify(
                {
                    "reviews": out,
                    "next_cursor": encode_cursor(next_offset) if next_offset is not None else None,
                    "scanned": scanned,
                }
            ),
            paths_for("$.reviews[*]", fields),
        )

    async def _panel_rows(self, repo: str, pr_number: int) -> Any:
        from neura.server.api_reviews_panel import load_panel_rows

        rows = await load_panel_rows(
            self.review_repo,
            self.jobs_reader,
            repo=repo,
            pr_number=pr_number,
            tenant_id=self.tenant_id,
        )
        if not rows.runs and not rows.findings:
            raise _err("not_found", f"No review found for {repo}#{pr_number}.")
        return rows

    async def get_review(
        self,
        caller: ReviewsCaller,
        *,
        repo: str,
        pr_number: int,
        head_sha: str | None = None,
        include_threads: bool = False,
    ) -> dict[str, Any]:
        require_scope(caller, SCOPE_READ)
        repo_l = check_repo(repo)
        rows = await self._panel_rows(repo_l, pr_number)
        if head_sha:
            if not SHA_PREFIX_RE.match(head_sha):
                raise _err("invalid_input", "head_sha must be 7 to 40 hex characters.")
            wanted = head_sha.lower()
            at_head = [r for r in rows.runs if str(r.get("head_sha", "")).startswith(wanted)]
            if not at_head:
                raise _err("not_found", f"No review run of {repo_l}#{pr_number} at {head_sha}.")
            panel = rows.build(runs=at_head)
        else:
            panel = rows.build()
        verdict = derive_verdict(input_from_panel(panel))
        inp = input_from_panel(panel)
        threads = _threads(rows) if include_threads else {}
        findings = []
        for f in panel.findings:
            item = {
                "id": f.id,
                "fingerprint": f.fingerprint,
                "severity": f.severity,
                "category": f.category,
                "title": f.title,
                "path": f.path,
                "start_line": f.start_line,
                "end_line": f.end_line,
                "status": f.status,
                "status_source": f.status_source,
                "status_reason": f.status_reason,
                "blocking": f.blocking,
                "taxonomy_class": f.taxonomy_class,
                "verification": {"verdict": f.verification},
                "fix_prompt": f.fix_prompt,
                "github_comment_url": f.github_comment_url,
                "thread_count": len(f.replies),
            }
            if include_threads:
                item["thread"] = threads.get(f.id, [])
            findings.append(item)
        run = panel.run
        payload = {
            "repo": repo_l,
            "pr_number": pr_number,
            "pr": (
                {
                    "title": panel.pr.title,
                    "author": panel.pr.author,
                    "url": panel.pr.url,
                    "state": panel.pr.state,
                    "draft": panel.pr.draft,
                    "base_branch": panel.pr.base_branch,
                    "head_branch": panel.pr.head_branch,
                    "head_sha": panel.pr.head_sha,
                    "additions": panel.pr.additions,
                    "deletions": panel.pr.deletions,
                }
                if panel.pr
                else None
            ),
            "run": (
                {
                    "run_id": run.id,
                    "head_sha": run.head_sha,
                    "base_sha": run.base_sha,
                    "status": run.status,
                    "status_reason": run.status_reason,
                    "confidence_score": run.score,
                    "reviewer": run.runner,
                    "model": run.model,
                    "mode": run.mode,
                    "trigger": run.trigger,
                    "summary_md": run.summary_md,
                    "created_at": run.created_at,
                    "posted_at": run.posted_at,
                }
                if run
                else None
            ),
            "verdict": {
                **verdict.to_dict(),
                "counts": {
                    **dict(inp.open_counts),
                    "open_total": inp.open_total,
                    "blocking": inp.blocking_count,
                },
                "review_count": inp.review_count,
                "job_active": inp.job_active,
            },
            "findings": findings,
            "jobs": [
                {
                    "kind": j.kind,
                    "status": j.status,
                    "reason": j.reason,
                    "head_sha": j.head_sha,
                    "created_at": j.created_at,
                }
                for j in panel.jobs[:10]
            ],
            # A7.1: the newest stored narrative of the PR (compare its head_sha with run.head_sha).
            "narrative": panel.narrative,
            "narrative_status": panel.narrative_status,
        }
        untrusted = [
            "$.pr.title",
            "$.pr.head_branch",
            "$.pr.base_branch",
            "$.run.summary_md",
            "$.run.status_reason",
            *paths_for(
                "$.findings[*]", ("title", "path", "category", "status_reason", "fix_prompt")
            ),
            *NARRATIVE_UNTRUSTED_PATHS,
        ]
        if include_threads:
            untrusted.append("$.findings[*].thread[*].body")
        return envelope(_jsonify(payload), untrusted)

    async def get_finding(
        self, caller: ReviewsCaller, *, repo: str, pr_number: int, fingerprint: str
    ) -> dict[str, Any]:
        require_scope(caller, SCOPE_READ)
        repo_l = check_repo(repo)
        fp = check_fingerprint(fingerprint)
        rows = await self._panel_rows(repo_l, pr_number)
        panel = rows.build()
        found = next((f for f in panel.findings if f.fingerprint == fp), None)
        if found is None:
            raise _err("not_found", f"No finding {fp} on {repo_l}#{pr_number}.")
        thread = _threads(rows).get(found.id, [])
        raw = next((r for r in rows.findings if str(r["id"]) == found.id), {})
        f = found
        payload = {
            "repo": repo_l,
            "pr_number": pr_number,
            "finding": {
                "id": f.id,
                "fingerprint": f.fingerprint,
                "severity": f.severity,
                "category": f.category,
                "taxonomy_class": f.taxonomy_class,
                "title": f.title,
                "body": wrap(f.body, source="finding_body", ident=f.fingerprint),
                "anchor": {
                    "path": f.path,
                    "start_line": f.start_line,
                    "end_line": f.end_line,
                    "side": f.side,
                    "last_seen_head_sha": raw.get("last_seen_head_sha"),
                },
                "existing_code": f.existing_code,
                "suggestion": f.suggestion,
                "fix_prompt": f.fix_prompt,
                "evidence": f.evidence,
                "claims_to_check": f.claims_to_check,
                "confidence": f.confidence,
                "blocking": f.blocking,
                "explanation_md": "" if f.explanation_is_fallback else f.explanation_md,
                "verification": {"verdict": f.verification, "trail": None},
                "status": f.status,
                "status_source": f.status_source,
                "status_reason": f.status_reason,
                "disputed_by_human": f.disputed_by_human,
                "history": [_history(e) for e in f.events],
                "github_comment_url": f.github_comment_url,
                "thread": thread,
            },
        }
        untrusted = paths_for(
            "$.finding",
            (
                "title",
                "body",
                "category",
                "existing_code",
                "suggestion",
                "fix_prompt",
                "evidence",
                "claims_to_check",
                "explanation_md",
                "status_reason",
            ),
        ) + [
            "$.finding.anchor.path",
            "$.finding.history[*].reason",
            "$.finding.thread[*].body",
        ]
        return envelope(_jsonify(payload), untrusted)

    async def search_findings(
        self,
        caller: ReviewsCaller,
        *,
        query: str | None = None,
        repo: str | None = None,
        status: list[str] | None = None,
        severity: list[str] | None = None,
        taxonomy_class: str | None = None,
        path_glob: str | None = None,
        author: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 25,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        require_scope(caller, SCOPE_READ)
        statuses = tuple(dict.fromkeys(s.strip().lower() for s in status or () if s.strip()))
        severities = tuple(dict.fromkeys(s.strip().upper() for s in severity or () if s.strip()))
        bad = [s for s in statuses if s not in FINDING_STATUSES] + [
            s for s in severities if s not in SEVERITIES
        ]
        if bad:
            raise _err(
                "invalid_input",
                f"unknown status or severity: {', '.join(bad)}. Statuses: "
                f"{', '.join(FINDING_STATUSES)}. Severities: {', '.join(SEVERITIES)}.",
            )
        limit = max(1, min(int(limit), MAX_SEARCH_FINDINGS))
        offset = decode_cursor(cursor)
        search = FindingSearch(
            query=(query or "").strip()[:200] or None,
            repo=check_repo(repo) if repo else None,
            statuses=statuses,
            severities=severities,
            taxonomy_class=taxonomy_class or None,
            path_glob=(path_glob or "").strip()[:300] or None,
            author=(author or "").strip()[:100] or None,
            since=_parse_time(since, "since"),
            until=_parse_time(until, "until"),
            limit=limit + 1,
            offset=offset,
        )
        rows = await self.store.search_findings(search, tenant_id=self.tenant_id)
        more = len(rows) > limit
        items = [
            {
                "repo": r["repo"],
                "pr_number": r["pr_number"],
                "pr_title": r.get("pr_title"),
                "pr_author": r.get("author_login"),
                "fingerprint": r["fingerprint"],
                "severity": r["severity"],
                "category": r.get("category"),
                "taxonomy_class": r.get("taxonomy_class"),
                "title": r["title"],
                "path": r["path"],
                "start_line": r.get("start_line"),
                "end_line": r.get("end_line"),
                "status": r["status"],
                "blocking": bool(r.get("blocking")),
                "first_seen_at": r.get("first_seen_at"),
                "last_seen_head_sha": r.get("last_seen_head_sha"),
            }
            for r in rows[:limit]
        ]
        return envelope(
            _jsonify(
                {
                    "findings": items,
                    "next_cursor": encode_cursor(offset + limit) if more else None,
                }
            ),
            paths_for("$.findings[*]", ("title", "path", "category", "pr_title")),
        )

    # ================================================================ actions

    async def _identity(self, caller: ReviewsCaller, repo: str) -> tuple[str | None, bool]:
        """The caller's linked GitHub login and whether Neura has seen it with write access."""
        login = await self.store.github_login(caller.user_id)
        if not login:
            return None, False
        association = await self.store.login_association(repo, login, tenant_id=self.tenant_id)
        return login, (association or "").upper() in TRUSTED_ASSOCIATIONS

    async def _finding_row(self, repo: str, pr_number: int, fp: str) -> dict[str, Any]:
        row = await self.store.get_finding(repo, pr_number, fp, tenant_id=self.tenant_id)
        if row is None:
            raise _err("not_found", f"No finding {fp} on {repo}#{pr_number}.")
        return row

    async def _current_head(
        self, repo: str, pr_number: int, meta: Mapping[str, Any] | None
    ) -> str | None:
        head, _ = await self._current_head_at(repo, pr_number, meta)
        return head

    async def _current_head_at(
        self, repo: str, pr_number: int, meta: Mapping[str, Any] | None
    ) -> tuple[str | None, datetime | None]:
        """The PR's head and GitHub's ``updated_at`` for it: the ``github_prs`` cache or the head
        intake observed last, ordered by GitHub's clock on both sides (a tie goes to the
        observation, as the cache's own upsert does). The cache is updated after intake on a
        push, so a stale cached head must not win (it would supersede the new head's pending
        recheck); an older review that completes after the push is not an observation."""
        cached = (meta or {}).get("head_sha")
        if not (isinstance(cached, str) and SHA_RE.match(cached)):
            cached = None
        cached_at = _as_datetime((meta or {}).get("updated_at_remote"))
        seen = await self.jobs_repo.latest_observed_head(repo, pr_number, tenant_id=self.tenant_id)
        if seen is None:
            if cached is not None:
                return cached, cached_at
            head = await self.jobs_repo.latest_head(repo, pr_number, tenant_id=self.tenant_id)
            return head, None
        seen_head, seen_at = seen
        observed_at = _as_datetime(seen_at)
        if cached is None or seen_head == cached:
            return seen_head, max((t for t in (observed_at, cached_at) if t), default=None)
        if cached_at is None or observed_at is None or observed_at >= cached_at:
            return seen_head, observed_at
        return cached, cached_at

    def _actor(self, caller: ReviewsCaller, login: str | None, *, is_pr_author: bool, write: bool):
        from neura_review.feedback.events import Actor, ActorKind

        return Actor(
            login=(login or f"neura:{caller.user_id}").lower(),
            kind=ActorKind.AGENT,
            is_pr_author=is_pr_author,
            has_write_access=write,
        )

    async def set_finding_status(
        self,
        caller: ReviewsCaller,
        *,
        repo: str,
        pr_number: int,
        fingerprint: str,
        status: str,
        reason: str,
        fixed_in_sha: str | None = None,
    ) -> dict[str, Any]:
        require_scope(caller, SCOPE_ACT)
        repo_l = check_repo(repo)
        fp = check_fingerprint(fingerprint)
        if status not in SET_STATUSES:
            raise _err("invalid_input", "status must be fixed, wontfix or dispute.")
        text = check_reason(reason)
        if fixed_in_sha is not None and not SHA_PREFIX_RE.match(fixed_in_sha):
            raise _err("invalid_input", "fixed_in_sha must be 7 to 40 hex characters.")
        row = await self._finding_row(repo_l, pr_number, fp)
        blocking = bool(row.get("blocking"))
        login, write = await self._identity(caller, repo_l)
        if blocking and not login:
            raise _err(
                "github_identity_required",
                "This finding is blocking. Link your GitHub account in Neura "
                "(/settings/identities) before acting on a blocking finding.",
            )
        meta = await self.review_repo.get_pr_meta(
            repo=repo_l, pr_number=pr_number, tenant_id=self.tenant_id
        )
        pr_author = str((meta or {}).get("author_login") or "").lower()
        actor = self._actor(
            caller, login, is_pr_author=bool(login and login.lower() == pr_author), write=write
        )
        if status == "wontfix":
            return await self._wontfix(caller, row, actor, text)
        if status == "dispute":
            return await self._dispute(caller, row, actor, text)
        return await self._claim_fix(
            caller, repo_l, pr_number, row, actor, text, fixed_in_sha, meta
        )

    async def _wontfix(
        self, caller: ReviewsCaller, row: dict[str, Any], actor: Any, reason: str
    ) -> dict[str, Any]:
        from neura_review.feedback.events import Channel, DismissRequested

        event = DismissRequested(
            actor=actor, reason=reason, channel=Channel.COMPANION_UI, finding_valid=True
        )
        change = await self._apply_request(caller, row, event)
        if not change.accepted:
            return self._refused_change(change)
        if not change.changed:
            note = (
                f"The finding is already {change.to_status}; nothing changed. A coding agent "
                "cannot clear a blocking finding (D12)."
            )
        elif change.to_status == "disputed":
            note = (
                "A coding agent cannot clear a blocking finding (D12). Recorded as a dispute; "
                "the finding stays blocking until a verified fix or a maintainer's decision."
            )
        else:
            note = (
                "Dismissed as won't fix. If a later review rates this finding blocking, the "
                "dismissal lapses and it becomes disputed (D12)."
            )
        return self._changed(change, note)

    async def _dispute(
        self, caller: ReviewsCaller, row: dict[str, Any], actor: Any, reason: str
    ) -> dict[str, Any]:
        from neura_review.feedback.events import Channel, DisputeRequested

        event = DisputeRequested(actor=actor, reason=reason, channel=Channel.COMPANION_UI)
        change = await self._apply_request(caller, row, event)
        if not change.accepted:
            return self._refused_change(change)
        if not change.changed:
            note = "The finding is already disputed; nothing changed."
        else:
            note = (
                "Recorded as a dispute for a human to decide. A dispute never clears a finding: "
                "a blocking one stays blocking until a verified fix or a maintainer's decision. "
                "Nothing was posted to GitHub."
            )
        return self._changed(change, note)

    async def _apply_request(self, caller: ReviewsCaller, row: dict[str, Any], event: Any) -> Any:
        """Bridge an agent's request on the finding row under its lock and write the result."""
        from dataclasses import replace

        from neura.reviews.status_bridge import bridge

        extra = {
            "via": "review_mcp",
            "channel": "companion_ui",
            "user_id": caller.user_id,
            "token_id": caller.token_id,
        }

        def decide(locked: dict[str, Any]) -> Any:
            # Bridged on the row under its lock: a run that made the finding blocking since
            # it was read cannot be dismissed by an agent (D12).
            change = bridge(locked, event)
            if (
                change.accepted
                and change.to_status == "disputed"
                and change.from_status not in DISPUTABLE_FROM
            ):
                # A resolved, defended or stale finding no longer counts against the PR; an
                # agent's dispute must not turn it back into a blocker a human has to clear.
                return replace(
                    change,
                    accepted=False,
                    to_status=change.from_status,
                    event_kind=None,
                    payload={
                        **change.payload,
                        **extra,
                        "note": f"the finding is {change.from_status} and no longer counts "
                        "against the PR; a coding agent cannot dispute it back into a blocker",
                    },
                )
            return replace(change, payload={**change.payload, **extra})

        change = await self.status_store.apply_locked(
            str(row["id"]), decide, tenant_id=self.tenant_id
        )
        if change is None:
            raise _err("not_found", "The finding no longer exists.")
        return change

    @staticmethod
    def _refused_change(change: Any) -> dict[str, Any]:
        return envelope(
            {
                "accepted": False,
                "status": change.from_status,
                "previous_status": change.from_status,
                "recheck": None,
                "note": change.payload.get("note") or "refused by the status machine",
            },
            [],
        )

    @staticmethod
    def _changed(change: Any, note: str) -> dict[str, Any]:
        return envelope(
            {
                "accepted": True,
                "status": change.to_status,
                "previous_status": change.from_status,
                "recheck": None,
                "note": note,
            },
            [],
        )

    async def _claim_fix(
        self,
        caller: ReviewsCaller,
        repo: str,
        pr_number: int,
        row: dict[str, Any],
        actor: Any,
        reason: str,
        fixed_in_sha: str | None,
        meta: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        from neura.reviews.recheck import LIVE_STATUSES, MAX_FINDINGS

        current = str(row.get("status") or "open")
        if current not in LIVE_STATUSES:
            return envelope(
                {
                    "accepted": False,
                    "status": current,
                    "previous_status": current,
                    "recheck": None,
                    "note": f"The finding is already {current}; there is nothing to re-check.",
                },
                [],
            )
        recheck = await self._queue_recheck(repo, pr_number, meta, target_id=str(row["id"]))
        await self.store.append_finding_event(
            str(row["id"]),
            "fix_claimed",
            {
                "via": "review_mcp",
                "machine_event": "fix_claimed",
                "actor_kind": "agent",
                "user_id": caller.user_id,
                "token_id": caller.token_id,
                "reason": reason,
                "fixed_in_sha": fixed_in_sha.lower() if fixed_in_sha else None,
                "recheck": recheck,
                "follow_ups": ["recheck"],
            },
            actor=actor.login,
            tenant_id=self.tenant_id,
        )
        if recheck["queued"]:
            note = (
                "Fix claim recorded; the status is unchanged. The verifier re-checks the finding "
                f"at {str(recheck.get('head_sha'))[:12]} and marks it fixed only if it agrees."
            )
        elif recheck["reason"] == "outside_recheck_window":
            note = (
                "Fix claim recorded; the status is unchanged. No re-check was queued: a re-check "
                f"verifies the first {MAX_FINDINGS} live findings of the PR (by severity "
                "and location) and this one is not among them, so the verifier would not see it. "
                "It becomes checkable once earlier findings are resolved."
            )
        else:
            note = (
                "Fix claim recorded; the status is unchanged. No re-check was queued "
                f"({recheck['reason']})."
            )
        return envelope(
            {
                "accepted": True,
                "status": current,
                "previous_status": current,
                "recheck": recheck,
                "note": note,
            },
            [],
        )

    async def _queue_recheck(
        self,
        repo: str,
        pr_number: int,
        meta: Mapping[str, Any] | None,
        *,
        target_id: str | None = None,
    ) -> dict[str, Any]:
        from neura.reviews.recheck import recheck_candidates

        def refused(why: str) -> dict[str, Any]:
            return {"queued": False, "created": False, "job_id": None, "reason": why}

        if meta is not None and pr_state(meta) in ("closed", "merged"):
            return refused("pr_not_open")
        head = await self._current_head(repo, pr_number, meta)
        if head is None:
            return refused("head_unknown")
        if target_id is not None:
            # A recheck verifies only the worker's candidate window (the same rows, the same
            # selection); a claimed finding outside it would be accepted and never checked.
            findings = await self.review_repo.list_findings(
                repo=repo, pr_number=pr_number, tenant_id=self.tenant_id
            )
            if target_id not in {str(f.get("id")) for f in recheck_candidates(findings, head)}:
                return refused("outside_recheck_window")
        since = self.now() - timedelta(hours=1)
        recent = await self.store.count_audit(
            tool="set_finding_status",
            repo=repo,
            pr_number=pr_number,
            since=since,
            result_flag="recheck.created",
            tenant_id=self.tenant_id,
        )
        if recent >= RECHECKS_PER_PR_HOUR:
            return refused("recheck_rate_limited")
        await self.jobs_repo.supersede_pending(
            repo, pr_number, "recheck", keep_head=head, tenant_id=self.tenant_id
        )
        result = await self.jobs_repo.enqueue(
            NewReviewJob(
                kind="recheck",
                repo=repo,
                pr_number=pr_number,
                head_sha=head,
                dedupe_key=f"recheck:{repo}#{pr_number}@{head}",
            ),
            tenant_id=self.tenant_id,
        )
        job = result.job or {}
        if result.created:
            why = "queued"
        elif job:
            why = "already_queued"
        else:
            return refused("dedupe_race")
        return {
            "queued": True,
            "created": bool(result.created),
            "job_id": str(job.get("id")) if job.get("id") else None,
            "head_sha": head,
            "reason": why,
        }

    async def request_rereview(
        self,
        caller: ReviewsCaller,
        *,
        repo: str,
        pr_number: int,
        reason: str,
        mode: str = "incremental",
    ) -> dict[str, Any]:
        require_scope(caller, SCOPE_ACT)
        repo_l = check_repo(repo)
        if mode not in ("incremental", "full"):
            raise _err("invalid_input", "mode must be incremental or full.")
        check_reason(reason)
        login, write = await self._identity(caller, repo_l)
        if not login:
            raise _err(
                "github_identity_required",
                "request_rereview needs your GitHub account linked in Neura "
                "(/settings/identities).",
            )
        if not write:
            raise _err(
                "write_access_required",
                f"Neura has not seen {login} act on {repo_l} with write access "
                "(OWNER, MEMBER or COLLABORATOR). Ask a maintainer, or comment "
                "'@platform review' on the PR.",
            )
        runs = await self.review_repo.list_runs(
            repo=repo_l, pr_number=pr_number, tenant_id=self.tenant_id
        )
        if not runs:
            raise _err("not_found", f"No review found for {repo_l}#{pr_number}.")

        def refused(why: str, note: str) -> dict[str, Any]:
            return envelope({"queued": False, "job_id": None, "reason": why, "note": note}, [])

        meta = await self.review_repo.get_pr_meta(
            repo=repo_l, pr_number=pr_number, tenant_id=self.tenant_id
        )
        if meta is not None and pr_state(meta) in ("closed", "merged"):
            return refused("pr_not_open", "The PR is not open.")
        recent = await self.store.count_audit(
            tool="request_rereview",
            repo=repo_l,
            pr_number=pr_number,
            since=self.now() - timedelta(hours=1),
            result_flag="created",
            tenant_id=self.tenant_id,
        )
        if recent >= REREVIEWS_PER_PR_HOUR:
            return refused(
                "rate_limited", f"At most {REREVIEWS_PER_PR_HOUR} re-reviews per PR per hour."
            )
        head, head_at = await self._current_head_at(repo_l, pr_number, meta)
        if head is None:
            return refused("head_unknown", "Neura does not know this PR's head commit.")
        base = next(
            (r.get("base_sha") for r in runs if r.get("head_sha") == head and r.get("base_sha")),
            None,
        ) or next((r.get("base_sha") for r in runs if r.get("base_sha")), None)
        if not (isinstance(base, str) and SHA_RE.match(base)):
            return refused("base_unknown", "Neura does not know this PR's base commit.")
        queued = await self.review_repo.enqueue_queued_run(
            QueuedReviewRun(
                repo=repo_l,
                pr_number=pr_number,
                head_sha=head,
                base_sha=base,
                trigger="manual",
                mode="incremental" if mode == "incremental" else "full",
                # GitHub's updated_at for the head chosen, so a newer head still wins over it.
                github_pr_updated_at=head_at,
            ),
            # An explicit full request reviews the head again, as "@platform review full" does;
            # an incremental one stays once per head.
            rerun=mode == "full",
            tenant_id=self.tenant_id,
        )
        if not queued.created and queued.reason in ("already_reviewed", "stale_head"):
            return refused(
                queued.reason,
                f"Head {head[:12]} was already reviewed."
                if queued.reason == "already_reviewed"
                else "A newer head of this PR is already known.",
            )
        run = queued.run
        if not queued.created and run is not None:
            # A pending run of this head wins (a push's incremental review, say), and the worker
            # runs the row's mode.
            run_id = str(run["id"])
            run_mode = str(run.get("mode") or "full")
            upgrade = mode == "full" and run_mode != "full"
            if await self.jobs_repo.has_live_run_job(run_id, tenant_id=self.tenant_id):
                # Another job works on the row: join it. A full request upgrades it while it is
                # still queued; once a worker started it, say so instead of reporting full.
                if upgrade:
                    if not await self.jobs_repo.set_run_mode(
                        run_id, "full", only_queued=True, tenant_id=self.tenant_id
                    ):
                        return refused(
                            "incremental_in_progress",
                            f"An incremental review of {head[:12]} is already running; ask for "
                            "a full review again once it posts.",
                        )
                    run_mode = "full"
                return envelope(
                    {
                        "queued": True,
                        "created": False,
                        "job_id": None,
                        "head_sha": head,
                        "mode": run_mode,
                        "reason": "already_queued",
                        "note": (
                            f"A {run_mode} review of {head[:12]} is already queued or running; "
                            "it posts as usual."
                        ),
                    },
                    [],
                )
            # An orphaned row (its job gone): this request's job takes it over, in the mode
            # asked for, as the comment command does.
            if upgrade:
                if not await self.jobs_repo.set_run_mode(run_id, "full", tenant_id=self.tenant_id):
                    return refused(
                        "dedupe_race", "A review of this head changed state meanwhile; retry."
                    )
                run_mode = "full"
            mode = run_mode
        from neura.reviews.dispatch import review_dedupe_key

        job = await self.jobs_repo.enqueue(
            NewReviewJob(
                kind="review",
                repo=repo_l,
                pr_number=pr_number,
                head_sha=head,
                run_id=queued.run["id"] if queued.run else None,
                dedupe_key=review_dedupe_key(repo_l, pr_number, head, command=True),
            ),
            tenant_id=self.tenant_id,
        )
        if job.job is None:
            return refused("dedupe_race", "A review job for this head changed state; retry.")
        return envelope(
            {
                "queued": True,
                "created": bool(job.created),
                "job_id": str(job.job.get("id")),
                "head_sha": head,
                "mode": mode,
                "reason": "queued" if job.created else "already_queued",
                "note": "The review runs as neura[bot] and posts as usual.",
            },
            [],
        )

    # =============================================================== feedback

    async def rate_finding(
        self,
        caller: ReviewsCaller,
        *,
        repo: str,
        pr_number: int,
        fingerprint: str,
        rating: str,
        reason: str,
        agent: str | None = None,
    ) -> dict[str, Any]:
        require_scope(caller, SCOPE_READ)
        from neura_review.feedback.events import ReactionAdded
        from neura_review.feedback.reactions import reaction_signal
        from neura_review.feedback.status import apply

        from neura.reviews.status_bridge import POLICY, state_from_row

        repo_l = check_repo(repo)
        fp = check_fingerprint(fingerprint)
        if rating not in RATING_REACTIONS:
            raise _err("invalid_input", "rating must be useful, wrong or unclear.")
        text = check_reason(reason)
        row = await self._finding_row(repo_l, pr_number, fp)
        login = await self.store.github_login(caller.user_id)
        actor = self._actor(caller, login, is_pr_author=False, write=False)
        content = RATING_REACTIONS[rating]
        event = ReactionAdded(actor=actor, content=content)
        after = apply(state_from_row(row), event, POLICY)
        transition = after.history[-1]
        signal = reaction_signal(content, actor)
        assert signal is not None and not transition.changed

        def reaction_payload(previous: str | None, feedback_id: str) -> dict[str, Any]:
            return {
                "via": "review_mcp",
                "machine_event": "ReactionAdded",
                "actor_kind": "agent",
                "content": content,
                "reaction": signal.reaction.value,
                "signal": signal.kind.value,
                "polarity": signal.polarity,
                "weight": signal.weight,
                "rating": rating,
                "replaces": previous,
                "replaces_content": RATING_REACTIONS.get(previous or ""),
                "feedback_id": feedback_id,
                "note": transition.note,
            }

        # One standing rating per person and finding, as one reaction per person on GitHub: the
        # comparison and both writes run under the finding's row lock, so overlapping identical
        # calls record one rating.
        saved = await self.store.record_rating(
            {
                "kind": "finding_rating",
                "user_id": caller.user_id,
                "token_id": caller.token_id,
                "agent": (agent or "").strip()[:100] or None,
                "repo": repo_l,
                "pr_number": pr_number,
                "finding_id": str(row["id"]),
                "fingerprint": fp,
                "rating": rating,
                "reason": text,
                "reaction": signal.reaction.value,
                "signal": signal.kind.value,
                "polarity": signal.polarity,
                "weight": signal.weight,
            },
            reaction_payload,
            actor=actor.login,
            tenant_id=self.tenant_id,
        )
        if saved is None:
            return envelope(
                {
                    "recorded": False,
                    "feedback_id": None,
                    "rating": rating,
                    "signal": None,
                    "status": str(row.get("status") or "open"),
                    "note": f"You already rated this finding {rating}; nothing new was recorded.",
                },
                [],
            )
        previous = saved["previous"]
        return envelope(
            {
                "recorded": True,
                "feedback_id": saved["id"],
                "rating": rating,
                "signal": {
                    "reaction": signal.reaction.value,
                    "kind": signal.kind.value,
                    "polarity": signal.polarity,
                    "weight": signal.weight,
                },
                "status": str(row.get("status") or "open"),
                "note": (
                    "A rating is a weak signal for review quality; it never changes status. "
                    + (f"It replaces your earlier rating ({previous})." if previous else "")
                ).strip(),
            },
            [],
        )

    async def submit_feedback(
        self,
        caller: ReviewsCaller,
        *,
        tool_name: str,
        problem: str,
        severity: str,
        tried: str = "",
        repo: str | None = None,
        pr_number: int | None = None,
        run_id: str | None = None,
        agent: str | None = None,
    ) -> dict[str, Any]:
        require_scope(caller, SCOPE_READ)
        name = (tool_name or "").strip()
        if not name or len(name) > 100:
            raise _err("invalid_input", "tool_name must be 1 to 100 characters.")
        if severity not in FEEDBACK_SEVERITIES:
            raise _err(
                "invalid_input", f"severity must be one of {', '.join(FEEDBACK_SEVERITIES)}."
            )
        what = (problem or "").strip()
        if len(what) < 3 or len(what) > 4000:
            raise _err("invalid_input", "problem must be 3 to 4000 characters.")
        attempt = (tried or "").strip()
        if len(attempt) > 4000:
            raise _err("invalid_input", "tried must be at most 4000 characters.")
        if pr_number is not None and repo is None:
            raise _err("invalid_input", "pr_number needs repo.")
        saved = await self.store.insert_feedback(
            {
                "kind": "tool",
                "user_id": caller.user_id,
                "token_id": caller.token_id,
                "agent": (agent or "").strip()[:100] or None,
                "tool_name": name,
                "tried": attempt or None,
                "problem": what,
                "severity": severity,
                "repo": check_repo(repo) if repo else None,
                "pr_number": pr_number,
                "run_id": (run_id or "").strip()[:100] or None,
            },
            tenant_id=self.tenant_id,
        )
        return envelope(
            {
                "recorded": True,
                "feedback_id": saved["id"],
                "note": "Thank you; the team reads these.",
            },
            [],
        )


# ------------------------------------------------------------------ shaping


def _review_row(row: Mapping[str, Any], v: Any) -> dict[str, Any]:
    return {
        "repo": row["repo"],
        "pr_number": int(row["pr_number"]),
        "title": row.get("title"),
        "author": row.get("author_login"),
        "url": row.get("url") or None,
        "state": row.get("pr_state"),
        "draft": bool(row.get("draft")),
        "head_branch": row.get("head_branch"),
        "base_branch": row.get("base_branch") or row.get("base_ref"),
        "head_sha": row.get("head_sha"),
        "pr_head_sha": row.get("pr_head_sha") or None,
        "verdict": v.to_dict(),
        "confidence_score": row.get("confidence_score"),
        "open_findings": {
            **{s: int(row.get(f"open_{s.lower()}") or 0) for s in SEVERITIES},
            "total": int(row.get("open_total") or 0),
            "blocking": int(row.get("blocking_open") or 0),
        },
        "run_id": str(row["run_id"]),
        "run_status": row.get("run_status"),
        "run_status_reason": row.get("run_status_reason"),
        "review_count": int(row.get("review_count") or 0),
        "reviewed_at": row.get("run_updated_at"),
        "activity_at": row.get("activity_at"),
    }


_HISTORY_KEYS = (
    "machine_event",
    "from",
    "to",
    "accepted",
    "note",
    "actor_kind",
    "via",
    "stance",
    "claimed_sha",
    "head_sha",
    "recheck_passed",
    "fixed_in_sha",
    "rating",
    "signal",
    "reason",
)


def _history(e: Any) -> dict[str, Any]:
    payload = e.payload or {}
    out: dict[str, Any] = {
        "seq": e.seq,
        "event": e.event,
        "actor": e.actor,
        "at": e.created_at,
    }
    for key in _HISTORY_KEYS:
        if key in payload and isinstance(payload[key], str | int | float | bool | type(None)):
            out[key] = payload[key]
    if isinstance(out.get("reason"), str):
        out["reason"] = out["reason"][:REASON_MAX]
    return out


def _threads(rows: Any) -> dict[str, list[dict[str, Any]]]:
    """Each finding's thread, oldest first: people's replies plus the bot's own posts."""
    from neura.server.api_reviews_panel import finding_replies

    by_finding_rows = attach_replies(rows.findings, rows.replies)
    events: dict[str, list[dict[str, Any]]] = {}
    for e in rows.events:
        events.setdefault(str(e["finding_id"]), []).append(e)
    out: dict[str, list[dict[str, Any]]] = {}
    for f in rows.findings:
        fid = str(f["id"])
        raw = by_finding_rows.get(fid, [])
        association = {str(r["id"]): r.get("actor_association") for r in raw}
        # GitHub edits and deletions win over the bot's event copies, as in the panel.
        merged = finding_replies(raw, sorted(events.get(fid, []), key=lambda e: e.get("seq", 0)))
        out[fid] = [
            {
                "id": r.id,
                "kind": r.kind,
                "author": r.author,
                "association": association.get(r.id),
                "is_bot": r.author_is_bot,
                "is_pr_author": r.author_is_pr_author,
                "body": wrap(r.body, source="thread_reply", ident=r.id),
                "created_at": r.created_at,
            }
            for r in merged[-MAX_THREAD:]
        ]
    return out


def _as_datetime(value: Any) -> datetime | None:
    """A timezone-aware datetime from a DB value or ISO string, or None."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)
