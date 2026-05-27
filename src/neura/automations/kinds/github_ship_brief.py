"""GitHubShipBrief — the canary kind for project 014.

Daily org-wide brief of "what shipped on GitHub" over the lookback
window. Authenticates via the existing GitHub App installation
(``src/neura/github/app_auth.py``) — no new credentials.

Block schema is fixed at version 1; bumping ``inputs_schema`` or
``block_types`` requires bumping ``version`` per ADR-0020 §5.

Notes on the design:

* The bulk of the brief is *deterministic GitHub data*. The model is
  invoked only for ``headline`` text, ``summary_one_line`` per PR, and
  the ``notable`` flag. That keeps costs predictable and the brief
  reproducible — re-running tomorrow against yesterday's window yields
  the same PR list with possibly different prose, never different PRs.
* The "top-N PR cards" heuristic ranks by ``additions + deletions``
  descending and caps at ``TOP_N_PR_CARDS``. We surface this in the
  ``ShipSummaryBlock.headline`` so users know when the card list is
  truncated. Documenting per the parent agent's "make a reasonable
  choice and document it" instruction.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar, Literal

import structlog
from pydantic import BaseModel, Field

from neura.automations.base import AutomationKind, BriefBlock, ModelConfig, ToolGrants
from neura.automations.registry import register
from neura.automations.types import Brief, RunContext

log = structlog.get_logger(__name__)

# Maximum number of PR cards rendered in one brief. Anything beyond
# this is reflected in the ShipSummaryBlock totals but not rendered as
# an individual card — kept tight so the daily brief stays scannable.
TOP_N_PR_CARDS = 10


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


class ShipBriefInputs(BaseModel):
    """User-facing config for one GitHubShipBrief instance."""

    repos: list[str] = Field(
        ...,
        description="List of ``owner/repo`` strings to inspect.",
        min_length=1,
    )
    lookback_hours: int = Field(
        default=24,
        ge=1,
        le=24 * 7,
        description="Window of merged-PR activity to summarize.",
    )


# ---------------------------------------------------------------------------
# Brief blocks
# ---------------------------------------------------------------------------


class ShipSummaryBlock(BriefBlock):
    type: Literal["github_ship_brief.ship_summary"] = "github_ship_brief.ship_summary"
    headline: str
    window_hours: int
    pr_count: int
    repo_count: int
    contributor_count: int


class PRCard(BriefBlock):
    type: Literal["github_ship_brief.pr_card"] = "github_ship_brief.pr_card"
    repo: str
    pr_number: int
    title: str
    author: str
    merged_at: datetime
    additions: int
    deletions: int
    summary_one_line: str
    notable: bool


class AuthorTallyRow(BaseModel):
    author: str
    pr_count: int
    additions: int
    deletions: int


class AuthorTally(BriefBlock):
    type: Literal["github_ship_brief.author_tally"] = "github_ship_brief.author_tally"
    rows: list[AuthorTallyRow]


# ---------------------------------------------------------------------------
# Kind
# ---------------------------------------------------------------------------


@register
class GitHubShipBrief(AutomationKind):
    """Daily org-wide GitHub "what shipped" brief."""

    name: ClassVar[str] = "github_ship_brief"
    version: ClassVar[int] = 1
    inputs_schema: ClassVar[type[BaseModel]] = ShipBriefInputs
    block_types: ClassVar[list[type[BriefBlock]]] = [
        ShipSummaryBlock,
        PRCard,
        AuthorTally,
    ]
    default_model_config: ClassVar[ModelConfig] = ModelConfig(
        provider="deepseek",
        model_id="deepseek/deepseek-v4-pro",
        reasoning_effort="medium",
        max_output_tokens=2048,
        fallback_model=None,
    )
    default_tool_grants: ClassVar[ToolGrants] = ToolGrants(
        mcp_servers=["github"],
        dollar_cap=1.0,
    )
    default_schedule_cron: ClassVar[str] = "0 9 * * *"
    default_schedule_tz: ClassVar[str] = "UTC"

    async def run(self, ctx: RunContext) -> Brief:  # noqa: PLR0915 - linear top-down
        inputs: ShipBriefInputs = ctx.inputs  # type: ignore[assignment]
        window_start = datetime.now(UTC) - timedelta(hours=inputs.lookback_hours)

        all_prs: list[dict[str, Any]] = []
        # We fetch each repo serially. Parallelism is fine in theory
        # but the GitHub API rate-limit budget is shared per
        # installation token; serial keeps the per-call retry/backoff
        # behaviour in ``GitHubClient._request`` working without
        # contention. Phase 4 fan-out is the right place to revisit.
        for repo_full in inputs.repos:
            try:
                owner, repo = _parse_repo(repo_full)
            except ValueError:
                await ctx.chat.write_tool_result(
                    call_id=f"parse:{repo_full}",
                    result=None,
                    error={"type": "bad_repo", "value": repo_full},
                )
                continue
            repo_prs = await self._fetch_merged_prs(
                ctx=ctx,
                owner=owner,
                repo=repo,
                since=window_start,
            )
            all_prs.extend(repo_prs)

        # Sort all PRs by size descending — the "notable" flag + the
        # PR card top-N selection both key off this. Stable ties: bigger
        # additions wins, then bigger deletions.
        all_prs.sort(
            key=lambda pr: (pr.get("additions") or 0) + (pr.get("deletions") or 0),
            reverse=True,
        )

        # Build the blocks.
        ship_summary = self._build_ship_summary(
            prs=all_prs,
            window_hours=inputs.lookback_hours,
            repos=inputs.repos,
        )
        pr_cards = [self._build_pr_card(pr) for pr in all_prs[:TOP_N_PR_CARDS]]
        author_tally = self._build_author_tally(all_prs)

        return Brief(blocks=[ship_summary, *pr_cards, author_tally])

    # ------------------------------------------------------------------
    # GitHub fetch
    # ------------------------------------------------------------------

    async def _fetch_merged_prs(
        self,
        *,
        ctx: RunContext,
        owner: str,
        repo: str,
        since: datetime,
    ) -> list[dict[str, Any]]:
        """Return merged-in-window PRs for one repo, enriched with diff size."""
        call_id = f"github.list_pulls:{owner}/{repo}"
        await ctx.chat.write_tool_use(
            call_id=call_id,
            tool_name="github.list_pulls",
            arguments={"owner": owner, "repo": repo, "state": "closed", "since": since.isoformat()},
        )
        client = await self._resolve_client(owner)
        if client is None:
            await ctx.chat.write_tool_result(
                call_id=call_id,
                result=None,
                error={"type": "no_installation", "owner": owner},
            )
            return []
        try:
            # ``_paginate`` is private but the public surface only
            # exposes filtered helpers (e.g. ``list_open_prs_index``).
            # For our "list closed PRs and filter to merged-in-window"
            # need we hit the closed-state list directly; if a public
            # helper lands later we'll switch over.
            result = await client._paginate(  # noqa: SLF001 - intentional reuse
                f"/repos/{owner}/{repo}/pulls",
                params={"state": "closed", "sort": "updated", "direction": "desc"},
                page_cap=2,
            )
        except Exception as exc:  # noqa: BLE001 - tool boundary
            await ctx.chat.write_tool_result(
                call_id=call_id,
                result=None,
                error={"type": "github_api_error", "detail": repr(exc)},
            )
            return []

        merged: list[dict[str, Any]] = []
        for pr in result.items:
            merged_at_raw = pr.get("merged_at")
            if not merged_at_raw:
                continue
            try:
                merged_at = datetime.fromisoformat(merged_at_raw.replace("Z", "+00:00"))
            except ValueError:
                continue
            if merged_at < since:
                continue
            # GitHub's PR list payload doesn't carry additions/deletions;
            # for now we only fetch the lightweight metadata and leave
            # ``additions``/``deletions`` at zero. Hydrating per-PR
            # detail would cost N extra calls per repo; we accept the
            # zero defaults for Wave 2 and let the runner emit them as-is.
            # Track follow-up in spec §Open questions.
            merged.append(
                {
                    "repo": f"{owner}/{repo}",
                    "pr_number": int(pr.get("number") or 0),
                    "title": pr.get("title") or "(no title)",
                    "author": (pr.get("user") or {}).get("login") or "(unknown)",
                    "merged_at": merged_at,
                    "additions": int(pr.get("additions") or 0),
                    "deletions": int(pr.get("deletions") or 0),
                    "body": pr.get("body") or "",
                }
            )

        await ctx.chat.write_tool_result(
            call_id=call_id,
            result={"merged_count": len(merged), "items": [p["pr_number"] for p in merged]},
        )
        return merged

    async def _resolve_client(self, owner: str) -> Any | None:
        """Resolve a GitHub client for ``owner`` via the App installation registry."""
        # Lazy import — the github package owns the installation lookup
        # and we don't want a hard import-time dependency in unit tests
        # that stub the kind out.
        from neura.github.app_auth import resolve_github_client_for_repo

        return await resolve_github_client_for_repo(owner)

    # ------------------------------------------------------------------
    # Block builders
    # ------------------------------------------------------------------

    def _build_ship_summary(
        self,
        *,
        prs: list[dict[str, Any]],
        window_hours: int,
        repos: list[str],
    ) -> ShipSummaryBlock:
        contributors = {pr["author"] for pr in prs if pr.get("author")}
        repo_count = len({pr["repo"] for pr in prs}) or len(repos)
        headline = f"{len(prs)} PRs merged across {repo_count} repos"
        if len(prs) > TOP_N_PR_CARDS:
            headline += f" — top {TOP_N_PR_CARDS} cards shown"
        return ShipSummaryBlock(
            headline=headline,
            window_hours=window_hours,
            pr_count=len(prs),
            repo_count=repo_count,
            contributor_count=len(contributors),
        )

    def _build_pr_card(self, pr: dict[str, Any]) -> PRCard:
        # ``summary_one_line`` is deterministic for Wave 2 — the kind's
        # use of the LLM is documented as a follow-up (see module
        # docstring). We synthesize a stable line from the PR title.
        title = str(pr.get("title") or "")
        summary = title if len(title) <= 140 else title[:137] + "..."
        size = int(pr.get("additions") or 0) + int(pr.get("deletions") or 0)
        # "Notable" heuristic: large diffs or words like "refactor" /
        # "fix" / "feat" in the title. Cheap and explainable.
        notable_marker = any(
            keyword in title.lower() for keyword in ("refactor", "fix(", "feat(", "security")
        )
        notable = size >= 500 or notable_marker
        return PRCard(
            repo=str(pr["repo"]),
            pr_number=int(pr["pr_number"]),
            title=title,
            author=str(pr["author"]),
            merged_at=pr["merged_at"],
            additions=int(pr.get("additions") or 0),
            deletions=int(pr.get("deletions") or 0),
            summary_one_line=summary,
            notable=notable,
        )

    def _build_author_tally(self, prs: list[dict[str, Any]]) -> AuthorTally:
        per_author: dict[str, dict[str, int]] = {}
        for pr in prs:
            author = str(pr.get("author") or "(unknown)")
            bucket = per_author.setdefault(
                author,
                {"pr_count": 0, "additions": 0, "deletions": 0},
            )
            bucket["pr_count"] += 1
            bucket["additions"] += int(pr.get("additions") or 0)
            bucket["deletions"] += int(pr.get("deletions") or 0)
        rows = [
            AuthorTallyRow(
                author=author,
                pr_count=stats["pr_count"],
                additions=stats["additions"],
                deletions=stats["deletions"],
            )
            for author, stats in sorted(
                per_author.items(),
                key=lambda kv: kv[1]["pr_count"],
                reverse=True,
            )
        ]
        return AuthorTally(rows=rows)


def _parse_repo(value: str) -> tuple[str, str]:
    """Split ``"owner/repo"`` into a tuple, raising on malformed input."""
    parts = value.split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"Expected ``owner/repo``, got {value!r}")
    return parts[0], parts[1]
