"""NotionDailyDigest — org-scope daily summary of recent Notion activity.

Phase 4c of NEURA-615 (project 014). Mirrors the
:mod:`neura.automations.kinds.github_ship_brief` shape: deterministic
data fetch, no fan-out, no LLM in the hot path. The kind scans the
authenticated Notion workspace for pages whose ``last_edited_time``
falls inside the lookback window, groups by database, and produces a
typed brief with one summary, per-page cards (capped), and a
per-database tally.

Notes on the design:

* The brief is deterministic from the Notion search results — the
  ``one_line_summary`` per page is synthesized from the page title so
  reruns against the same window are stable. The kind's
  ``default_model_config`` exists so a future iteration can hand the
  blocks back to the model for richer prose without changing the wire
  schema.
* Scope is org-level: a single workspace token (``NOTION_TOKEN`` via
  :func:`neura.config.get_settings`) drives the fetch. There is no
  per-user identity hop here — that lives in Phase 4a and the
  identity-link surfaces. The kind never reads the fan-out context.
* Page cards are capped at :data:`TOP_N_PAGE_CARDS`; the
  ``DigestSummaryBlock.headline`` documents when truncation happened
  so the UI doesn't lie about scale.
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

# Maximum number of page cards rendered in one digest. Anything beyond
# this is reflected in the ``DigestSummaryBlock`` totals + headline but
# not rendered as an individual card — keeps the daily digest scannable.
TOP_N_PAGE_CARDS = 25

# Hard cap on Notion ``/search`` pages walked per run. Notion returns
# at most 100 per page; 5 pages = 500 candidate items, which is well
# beyond the top-N we render and gives us a deterministic upper bound
# on API spend regardless of workspace size.
_NOTION_SEARCH_MAX_PAGES = 5
_NOTION_SEARCH_PAGE_SIZE = 100


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


class NotionDailyDigestInputs(BaseModel):
    """User-facing config for one NotionDailyDigest instance."""

    lookback_hours: int = Field(
        default=24,
        ge=1,
        le=24 * 7,
        description="Window of Notion edits to summarize.",
    )
    include_databases: list[str] = Field(
        default_factory=list,
        description=(
            "Optional allowlist of Notion database IDs. Empty list "
            "(default) means 'include everything the workspace token "
            "can see'."
        ),
    )


# ---------------------------------------------------------------------------
# Brief blocks
# ---------------------------------------------------------------------------


class DigestSummaryBlock(BriefBlock):
    type: Literal["notion_daily_digest.summary"] = "notion_daily_digest.summary"
    headline: str
    page_count: int
    database_count: int
    contributor_count: int
    window_hours: int


class PageCardBlock(BriefBlock):
    type: Literal["notion_daily_digest.page_card"] = "notion_daily_digest.page_card"
    notion_page_id: str
    title: str
    database: str | None
    last_edited_by: str | None
    last_edited_at: datetime
    one_line_summary: str


class WorkspaceTallyRow(BaseModel):
    database: str
    page_count: int


class WorkspaceTallyBlock(BriefBlock):
    type: Literal["notion_daily_digest.workspace_tally"] = "notion_daily_digest.workspace_tally"
    rows: list[WorkspaceTallyRow]


# Bucket label used when a page's parent isn't a database (workspace-
# rooted page, page-rooted child page, etc.). Surfacing a single bucket
# keeps the tally legible without inventing per-parent labels.
_UNDATABASED_LABEL = "(no database)"


# ---------------------------------------------------------------------------
# Kind
# ---------------------------------------------------------------------------


@register
class NotionDailyDigest(AutomationKind):
    """Daily org-wide Notion "what changed" digest."""

    name: ClassVar[str] = "notion_daily_digest"
    version: ClassVar[int] = 1
    inputs_schema: ClassVar[type[BaseModel]] = NotionDailyDigestInputs
    block_types: ClassVar[list[type[BriefBlock]]] = [
        DigestSummaryBlock,
        PageCardBlock,
        WorkspaceTallyBlock,
    ]
    default_model_config: ClassVar[ModelConfig] = ModelConfig(
        provider="deepseek",
        model_id="deepseek/deepseek-v4-pro",
        reasoning_effort="medium",
        max_output_tokens=2048,
        fallback_model=None,
    )
    default_tool_grants: ClassVar[ToolGrants] = ToolGrants(
        mcp_servers=["notion"],
        dollar_cap=0.5,
    )
    default_schedule_cron: ClassVar[str] = "0 9 * * *"
    default_schedule_tz: ClassVar[str] = "UTC"

    async def run(self, ctx: RunContext) -> Brief:
        inputs: NotionDailyDigestInputs = ctx.inputs  # type: ignore[assignment]
        window_start = datetime.now(UTC) - timedelta(hours=inputs.lookback_hours)
        include_dbs = {_normalize_id(d) for d in inputs.include_databases if d}

        client = await self._resolve_client()
        if client is None:
            await ctx.chat.write_tool_result(
                call_id="notion.search:bootstrap",
                result=None,
                error={"type": "no_notion_token"},
            )
            return Brief(
                blocks=[
                    self._build_summary(
                        pages=[],
                        window_hours=inputs.lookback_hours,
                    ),
                    self._build_tally(pages=[]),
                ]
            )

        pages = await self._fetch_recent_pages(
            ctx=ctx,
            client=client,
            window_start=window_start,
            include_databases=include_dbs,
        )

        # Sort by last_edited_at DESC so the top-N card slice is the
        # most-recent activity. Tie-break on page id for stability.
        pages.sort(
            key=lambda p: (p["last_edited_at"], p["notion_page_id"]),
            reverse=True,
        )

        summary = self._build_summary(pages=pages, window_hours=inputs.lookback_hours)
        cards = [self._build_card(p) for p in pages[:TOP_N_PAGE_CARDS]]
        tally = self._build_tally(pages=pages)
        return Brief(blocks=[summary, *cards, tally])

    # ------------------------------------------------------------------
    # Notion fetch
    # ------------------------------------------------------------------

    async def _fetch_recent_pages(
        self,
        *,
        ctx: RunContext,
        client: Any,
        window_start: datetime,
        include_databases: set[str],
    ) -> list[dict[str, Any]]:
        """Walk Notion ``/search``, filter to in-window pages, return trimmed dicts."""
        call_id = "notion.search:recent_pages"
        await ctx.chat.write_tool_use(
            call_id=call_id,
            tool_name="notion.search",
            arguments={
                "object_type": "page",
                "window_start": window_start.isoformat(),
                "page_size": _NOTION_SEARCH_PAGE_SIZE,
            },
        )
        try:
            raw_results = await self._paginate_search(client)
        except Exception as exc:  # noqa: BLE001 - tool boundary
            await ctx.chat.write_tool_result(
                call_id=call_id,
                result=None,
                error={"type": "notion_api_error", "detail": repr(exc)},
            )
            return []

        kept: list[dict[str, Any]] = []
        for item in raw_results:
            if (item.get("object") or "page") != "page":
                continue
            last_edited_at = _parse_dt(item.get("last_edited_time"))
            if last_edited_at is None or last_edited_at < window_start:
                continue
            database_id = _database_parent_id(item)
            if include_databases and (
                database_id is None or _normalize_id(database_id) not in include_databases
            ):
                continue
            kept.append(
                {
                    "notion_page_id": str(item.get("id") or ""),
                    "title": str(item.get("title") or "(untitled)"),
                    "database": database_id,
                    # Notion's trimmed search payload doesn't carry
                    # last_edited_by; the kind keeps the field on the
                    # block schema for forward-compat with a future
                    # detail-fetch and surfaces ``None`` for now.
                    "last_edited_by": None,
                    "last_edited_at": last_edited_at,
                }
            )

        await ctx.chat.write_tool_result(
            call_id=call_id,
            result={
                "candidate_count": len(raw_results),
                "kept_count": len(kept),
            },
        )
        return kept

    async def _paginate_search(self, client: Any) -> list[dict[str, Any]]:
        """Sort by ``last_edited_time`` descending and walk up to N pages.

        The trimmed :class:`neura.notion.client.NotionClient.search`
        helper doesn't surface ``next_cursor`` (it trims the response
        to ``{results: [...]}`` for chat-friendly display), so the
        kind reaches through to the raw ``_request`` to drive the
        cursor explicitly. Bounded by :data:`_NOTION_SEARCH_MAX_PAGES`.
        """
        body_template: dict[str, Any] = {
            "query": "",
            "page_size": _NOTION_SEARCH_PAGE_SIZE,
            "filter": {"value": "page", "property": "object"},
            "sort": {"direction": "descending", "timestamp": "last_edited_time"},
        }
        all_items: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(_NOTION_SEARCH_MAX_PAGES):
            body = dict(body_template)
            if cursor:
                body["start_cursor"] = cursor
            raw = await client._request("POST", "/search", json=body)  # noqa: SLF001 - intentional
            results = raw.get("results") or []
            all_items.extend(results)
            if not raw.get("has_more"):
                break
            cursor = raw.get("next_cursor")
            if not cursor:
                break
        return all_items

    async def _resolve_client(self) -> Any | None:
        """Construct a :class:`NotionClient` from the workspace token.

        Lazy import keeps the kind importable in unit tests that stub
        out the Notion surface. Returns ``None`` when no token is
        configured — the kind degrades to an empty digest in that case.
        """
        from neura.config import get_settings
        from neura.notion.client import NotionClient

        token = get_settings().NOTION_TOKEN
        if not token:
            return None
        return NotionClient(token=token)

    # ------------------------------------------------------------------
    # Block builders
    # ------------------------------------------------------------------

    def _build_summary(
        self,
        *,
        pages: list[dict[str, Any]],
        window_hours: int,
    ) -> DigestSummaryBlock:
        databases = {p["database"] for p in pages if p.get("database")}
        contributors = {p["last_edited_by"] for p in pages if p.get("last_edited_by")}
        headline = (
            f"{len(pages)} Notion pages edited across {len(databases)} databases"
            if pages
            else "No Notion activity in the window"
        )
        if len(pages) > TOP_N_PAGE_CARDS:
            headline += f" — top {TOP_N_PAGE_CARDS} cards shown"
        return DigestSummaryBlock(
            headline=headline,
            page_count=len(pages),
            database_count=len(databases),
            contributor_count=len(contributors),
            window_hours=window_hours,
        )

    def _build_card(self, page: dict[str, Any]) -> PageCardBlock:
        title = str(page.get("title") or "(untitled)")
        one_line = title if len(title) <= 140 else title[:137] + "..."
        return PageCardBlock(
            notion_page_id=str(page["notion_page_id"]),
            title=title,
            database=page.get("database"),
            last_edited_by=page.get("last_edited_by"),
            last_edited_at=page["last_edited_at"],
            one_line_summary=one_line,
        )

    def _build_tally(self, *, pages: list[dict[str, Any]]) -> WorkspaceTallyBlock:
        per_db: dict[str, int] = {}
        for page in pages:
            label = page.get("database") or _UNDATABASED_LABEL
            per_db[label] = per_db.get(label, 0) + 1
        rows = [
            WorkspaceTallyRow(database=label, page_count=count)
            for label, count in sorted(per_db.items(), key=lambda kv: kv[1], reverse=True)
        ]
        return WorkspaceTallyBlock(rows=rows)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _parse_dt(value: Any) -> datetime | None:
    """Best-effort ISO-8601 parse, returning ``None`` on failure."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _database_parent_id(item: dict[str, Any]) -> str | None:
    """Return the parent database UUID if the page lives in a database."""
    parent = item.get("parent")
    if not isinstance(parent, dict):
        return None
    # Both the raw Notion shape (``{"type": "database_id", "database_id": "..."}``)
    # and the trimmed shape (``{"type": "database_id", "id": "..."}``) are
    # accepted — the kind is used downstream of both the raw fetch and
    # the trimmed search helper.
    if parent.get("type") != "database_id":
        return None
    return parent.get("database_id") or parent.get("id")


def _normalize_id(value: str) -> str:
    """Normalize a Notion UUID for set membership (strip dashes, lowercase)."""
    return value.replace("-", "").lower()
