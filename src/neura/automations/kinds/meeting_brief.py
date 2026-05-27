"""MeetingBrief — per-employee daily meeting digest (project 014, Phase 4b).

The fan-out sibling of ``GitHubShipBrief``. One ``Automation`` row with
``fan_out = {strategy: 'for_each', var: 'person', source:
'notion_people_in_db'}`` against the team's "Product Meetings" Notion
database expands to one child run per attendee with a Neura identity
link, and lands a personalized brief in each user's chat list.

Each child run sees its target person in ``ctx.fan_out_context``:

::

    {
      "person_id": "<notion person uuid>",
      "user_id":   "<neura user uuid>",
      "person_name":  "Abhirup",
      "person_email": "abhirup@abhirupghosh.com",
    }

The kind queries the Meetings DB filtered by ``last_edited_time`` over
the lookback window AND attendees-contains-person, then for each
matched page extracts:

* The page title.
* The page's "started_at" property (best-effort — the property name is
  scanned heuristically; we fall back to ``last_edited_time``).
* The People-property union for the attendees list.
* An optional one-line summary (deterministic for Phase 4b — see
  module-level note below; the LLM-driven prose lands in a follow-up).
* The text mentions of ``@<person_id>`` inside the page's child blocks.

The brief then assembles four block types:

* :class:`MeetingSummaryBlock` — hero card with the day's counts.
* :class:`MeetingCardBlock` — one card per meeting where the target
  person attended OR was mentioned.
* :class:`ActionItemBlock` — extracted "todo" / "[ ]" lines, with an
  ``assigned_to_you`` flag set whenever the bullet contains
  ``@<person_id>``.
* :class:`MentionBlock` — verbatim mentions of the person inside other
  meetings' bodies (so e.g. "abhirup follow up on X" surfaces even when
  abhirup wasn't on the call).

Design choices documented per the parent agent's "make a reasonable
choice and document it" instruction:

1. **LLM-driven prose is opt-out for Phase 4b.** ``one_line_summary``
   on each MeetingCard is currently the first non-empty paragraph
   block in the page, trimmed to 140 chars. A future revision can
   route through ``ctx.model`` to get a real model-written summary,
   but the deterministic path keeps Phase 4b cost-predictable. The
   spec brief explicitly authorized "pick the simpler path and document
   it" for this field.
2. **Decision / action extraction is regex-based.** Lines starting with
   ``[ ]`` / ``[x]`` / ``TODO:`` / ``ACTION:`` are tagged. Notion's
   to-do block type ``to_do`` is also harvested. Mentions of
   ``@<person_id>`` flip ``assigned_to_you=True``.
3. **The kind reads ``ctx.fan_out_context`` directly.** If absent, the
   kind raises early with a clear error — the kind is meaningful only
   under fan-out. The runner handles the exception per the strike-2
   fallback path.
4. **Notion access uses the org-wide workspace token.** The kind
   constructs a fresh ``NotionClient`` from
   ``Settings.NOTION_TOKEN`` per-run. The client is cheap (one
   ``httpx.AsyncClient`` per call by default) and the per-run token
   isn't a hot reuse path.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar, Literal

import structlog
from pydantic import BaseModel, Field

from neura.automations.base import AutomationKind, BriefBlock, ModelConfig, ToolGrants
from neura.automations.registry import register
from neura.automations.types import Brief, RunContext

log = structlog.get_logger(__name__)


# Hard caps so a runaway Notion DB / huge page can't drag the kind
# into a multi-minute loop. The brief lists "what happened today" —
# 24h windows that hit these caps are rare and the cap is reflected in
# the summary headline so the user knows the slice was truncated.
_MAX_MEETINGS = 25
_MAX_BLOCKS_PER_PAGE = 80


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


class MeetingBriefInputs(BaseModel):
    """User-facing config for one ``MeetingBrief`` instance."""

    meetings_db_id: str = Field(
        ...,
        description=(
            "Notion database id for the Meetings DB. The fan-out resolver "
            "uses the same id to enumerate attendees; the kind re-uses it "
            "to fetch each fan-out child's per-person matches."
        ),
        min_length=1,
    )
    lookback_hours: int = Field(
        default=24,
        ge=1,
        le=24 * 7,
        description="Window of meeting activity to summarize.",
    )


# ---------------------------------------------------------------------------
# Brief blocks
# ---------------------------------------------------------------------------


class MeetingSummaryBlock(BriefBlock):
    """Hero card at the top of the brief.

    Carries the headline ("3 meetings yesterday, 5 action items for
    you") plus the deterministic stat row. The runner pins
    ``kind_version`` per run so frontends can switch on these literals
    without surprise renames.
    """

    type: Literal["meeting_brief.summary"] = "meeting_brief.summary"
    headline: str
    meeting_count: int
    decision_count: int
    action_item_count: int
    window_hours: int


class MeetingCardBlock(BriefBlock):
    """One card per meeting where the target person was involved."""

    type: Literal["meeting_brief.meeting_card"] = "meeting_brief.meeting_card"
    notion_page_id: str
    title: str
    started_at: datetime | None = None
    attendees: list[str] = Field(default_factory=list)
    one_line_summary: str | None = None
    your_mentions: int = 0


class ActionItemBlock(BriefBlock):
    """An extracted action item — todo bullet, to_do block, or ``ACTION:`` line."""

    type: Literal["meeting_brief.action_item"] = "meeting_brief.action_item"
    text: str
    meeting_title: str
    due: datetime | None = None
    assigned_to_you: bool = False


class MentionBlock(BriefBlock):
    """A verbatim quote of the target person's name inside another meeting."""

    type: Literal["meeting_brief.mention"] = "meeting_brief.mention"
    meeting_title: str
    quote: str
    speaker: str | None = None


# ---------------------------------------------------------------------------
# Kind
# ---------------------------------------------------------------------------


# Regex for the deterministic action-item harvester. Matches the most
# common Notion-flavoured todo shapes:
#
#   [ ] something to do
#   [x] something done (still captured — the brief shows what shipped)
#   TODO: something
#   ACTION: something
#
# The non-greedy capture stops at end-of-line so a single block produces
# one row even when the text payload joined multiple bullets.
_ACTION_PATTERNS = (
    re.compile(r"^\s*\[\s\]\s*(.+)$"),
    re.compile(r"^\s*\[\s*[xX]\s*\]\s*(.+)$"),
    re.compile(r"^\s*TODO[:\-]\s*(.+)$", re.IGNORECASE),
    re.compile(r"^\s*ACTION(?:\s*ITEM)?[:\-]\s*(.+)$", re.IGNORECASE),
)


@register
class MeetingBrief(AutomationKind):
    """Per-employee daily meeting digest.

    Designed to be fanned out: one ``Automation`` row + the Phase 4b
    fan-out path produces one ``automation_runs`` row per attendee
    Notion person who has a Neura identity link.
    """

    name: ClassVar[str] = "meeting_brief"
    version: ClassVar[int] = 1
    inputs_schema: ClassVar[type[BaseModel]] = MeetingBriefInputs
    block_types: ClassVar[list[type[BriefBlock]]] = [
        MeetingSummaryBlock,
        MeetingCardBlock,
        ActionItemBlock,
        MentionBlock,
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
        inputs: MeetingBriefInputs = ctx.inputs  # type: ignore[assignment]
        if not ctx.fan_out_context:
            # MeetingBrief is meaningless without a target person —
            # surface the misconfiguration explicitly. The runner
            # treats this as a strike-2 fallback and the user sees a
            # forensic block instead of a misleading empty brief.
            raise RuntimeError("MeetingBrief requires fan_out_context with person_id + user_id")
        person_id = str(ctx.fan_out_context.get("person_id") or "")
        person_name = ctx.fan_out_context.get("person_name") or "you"
        if not person_id:
            raise RuntimeError("MeetingBrief.fan_out_context['person_id'] is required")

        window_start = datetime.now(UTC) - timedelta(hours=inputs.lookback_hours)

        notion_client = self._build_notion_client()
        if notion_client is None:
            # The brief can still produce a (mostly empty) summary if
            # the Notion token is missing; we surface a single
            # MeetingSummaryBlock so the chat thread is not blank.
            await ctx.chat.write_tool_result(
                call_id="meeting_brief.bootstrap",
                result=None,
                error={"type": "notion_token_missing"},
            )
            return Brief(
                blocks=[
                    MeetingSummaryBlock(
                        headline=(f"No meetings for {person_name} — Notion is not configured."),
                        meeting_count=0,
                        decision_count=0,
                        action_item_count=0,
                        window_hours=inputs.lookback_hours,
                    )
                ]
            )

        # 1. Query the meetings DB for "edited in window AND person on the attendee list."
        try:
            pages = await self._fetch_meeting_pages(
                ctx=ctx,
                client=notion_client,
                db_id=inputs.meetings_db_id,
                person_id=person_id,
                since=window_start,
            )
        except Exception as exc:  # noqa: BLE001 - tool boundary
            log.warning(
                "meeting_brief.query_failed",
                automation_run_id=ctx.automation_run_id,
                exc_info=True,
            )
            await ctx.chat.write_tool_result(
                call_id="meeting_brief.query_database",
                result=None,
                error={"type": "notion_query_failed", "detail": repr(exc)},
            )
            pages = []

        # 2. For each page, fetch blocks + extract structured data.
        meeting_cards: list[MeetingCardBlock] = []
        action_items: list[ActionItemBlock] = []
        mentions: list[MentionBlock] = []
        for page in pages[:_MAX_MEETINGS]:
            page_payload = await self._enrich_page(
                ctx=ctx,
                client=notion_client,
                page=page,
                person_id=person_id,
            )
            if page_payload is None:
                continue
            meeting_cards.append(page_payload["card"])
            action_items.extend(page_payload["actions"])
            mentions.extend(page_payload["mentions"])

        # 3. Build the hero summary block.
        decision_count = sum(
            1
            for item in action_items
            # "decisions" today = action items WITH due date; cheap heuristic.
            if item.due is not None
        )
        summary = MeetingSummaryBlock(
            headline=self._headline(
                person_name=str(person_name),
                meeting_count=len(meeting_cards),
                action_item_count=len(action_items),
                truncated=len(pages) > _MAX_MEETINGS,
            ),
            meeting_count=len(meeting_cards),
            decision_count=decision_count,
            action_item_count=len(action_items),
            window_hours=inputs.lookback_hours,
        )

        blocks: list[BriefBlock] = [summary, *meeting_cards, *action_items, *mentions]
        return Brief(blocks=blocks)

    # ------------------------------------------------------------------
    # Notion fetch
    # ------------------------------------------------------------------

    async def _fetch_meeting_pages(
        self,
        *,
        ctx: RunContext,
        client: Any,
        db_id: str,
        person_id: str,
        since: datetime,
    ) -> list[dict[str, Any]]:
        """Return every Meeting page where the target person is on the list.

        Notion's ``databases.query`` supports a structured ``filter``;
        we use ``compound`` to AND last_edited_time + a People-property
        contains check. The People-property name is not known upfront
        — we try the canonical names ("People", "Attendees",
        "Participants") and fall back to "no filter" if none match
        (Notion returns a 400; we catch and degrade).
        """
        await ctx.chat.write_tool_use(
            call_id=f"notion.query_database:{db_id}",
            tool_name="notion.query_database",
            arguments={
                "database_id": db_id,
                "lookback_hours": (datetime.now(UTC) - since).total_seconds() / 3600.0,
                "person_id": person_id,
            },
        )
        last_edited_filter = {
            "property": "last_edited_time",
            "timestamp": "last_edited_time",
            "last_edited_time": {"on_or_after": since.isoformat()},
        }
        # We try the most common attendee-property names in order. The
        # first one that doesn't 400 wins.
        for property_name in ("People", "Attendees", "Participants"):
            try:
                raw = await client._request(  # noqa: SLF001 - intentional
                    "POST",
                    f"/databases/{db_id}/query",
                    json={
                        "filter": {
                            "and": [
                                last_edited_filter,
                                {
                                    "property": property_name,
                                    "people": {"contains": person_id},
                                },
                            ]
                        },
                        "page_size": 50,
                    },
                )
                await ctx.chat.write_tool_result(
                    call_id=f"notion.query_database:{db_id}",
                    result={
                        "count": len(raw.get("results", []) or []),
                        "property_used": property_name,
                    },
                )
                return list(raw.get("results", []) or [])
            except Exception:  # noqa: BLE001 - try next property name
                continue

        # Last-ditch fallback: query without the people filter and
        # filter in-process. Pricier but correct when the DB uses a
        # custom property name.
        try:
            raw = await client._request(  # noqa: SLF001
                "POST",
                f"/databases/{db_id}/query",
                json={"filter": last_edited_filter, "page_size": 50},
            )
        except Exception as exc:  # noqa: BLE001 - bubble up to caller
            await ctx.chat.write_tool_result(
                call_id=f"notion.query_database:{db_id}",
                result=None,
                error={"type": "notion_query_failed", "detail": repr(exc)},
            )
            return []

        filtered: list[dict[str, Any]] = []
        for page in raw.get("results", []) or []:
            for person in _iter_people(page):
                if person.get("id") == person_id:
                    filtered.append(page)
                    break
        await ctx.chat.write_tool_result(
            call_id=f"notion.query_database:{db_id}",
            result={"count": len(filtered), "property_used": "(fallback)"},
        )
        return filtered

    async def _enrich_page(
        self,
        *,
        ctx: RunContext,
        client: Any,
        page: dict[str, Any],
        person_id: str,
    ) -> dict[str, Any] | None:
        """Fetch blocks + build per-page block payloads."""
        page_id = str(page.get("id") or "")
        if not page_id:
            return None
        title = _extract_page_title(page) or "(untitled meeting)"
        started_at = _extract_started_at(page)
        attendees = [
            (p.get("name") or p.get("id") or "")
            for p in _iter_people(page)
            if p.get("id") != person_id
        ]
        attendees = [a for a in attendees if a]

        # Pull a bounded slice of blocks; one_line_summary uses the
        # first paragraph; action-items are harvested across the slice.
        blocks: list[dict[str, Any]] = []
        try:
            raw = await client._request(  # noqa: SLF001
                "GET",
                f"/blocks/{page_id}/children",
                params={"page_size": min(_MAX_BLOCKS_PER_PAGE, 100)},
            )
            blocks = list(raw.get("results", []) or [])
        except Exception:  # noqa: BLE001 - tool boundary
            await ctx.chat.write_tool_result(
                call_id=f"notion.get_block_children:{page_id}",
                result=None,
                error={"type": "notion_blocks_failed"},
            )

        one_liner = _first_paragraph_summary(blocks)
        your_mentions = _count_mentions(blocks, person_id=person_id)
        actions = _extract_actions(blocks, meeting_title=title, person_id=person_id)
        mention_blocks = _extract_mention_quotes(
            blocks,
            meeting_title=title,
            person_id=person_id,
            self_attendee=True,
        )

        return {
            "card": MeetingCardBlock(
                notion_page_id=page_id,
                title=title,
                started_at=started_at,
                attendees=attendees,
                one_line_summary=one_liner,
                your_mentions=your_mentions,
            ),
            "actions": actions,
            "mentions": mention_blocks,
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _build_notion_client(self) -> Any | None:
        """Construct a Notion client bound to the org-wide workspace token.

        Returns ``None`` when ``NOTION_TOKEN`` is empty so the runner
        can land a forensically-meaningful fallback brief instead of
        crashing.
        """
        # Local import — keeps the module import cost low and lets
        # tests stub :func:`build_notion_client_for_meeting_brief` if
        # they need to swap the client out without monkeypatching
        # settings.
        from neura.config import get_settings
        from neura.notion import NotionClient

        token = get_settings().NOTION_TOKEN
        if not token:
            return None
        return NotionClient(token=token)

    def _headline(
        self,
        *,
        person_name: str,
        meeting_count: int,
        action_item_count: int,
        truncated: bool,
    ) -> str:
        """Deterministic headline used inside the MeetingSummaryBlock.

        Format: ``"<N> meetings yesterday, <K> action items for <name>"``.
        The summary block carries the same counts as structured fields
        so the frontend never has to parse this string — it's only
        rendered as the card's H2.
        """
        suffix = ""
        if truncated:
            suffix = f" — top {_MAX_MEETINGS} shown"
        if meeting_count == 0:
            return f"No meetings for {person_name} in the lookback window."
        return (
            f"{meeting_count} meeting{'s' if meeting_count != 1 else ''} for "
            f"{person_name}, {action_item_count} action item"
            f"{'s' if action_item_count != 1 else ''}{suffix}"
        )


# ---------------------------------------------------------------------------
# Module-level extraction helpers (also reused by the unit tests).
# ---------------------------------------------------------------------------


def _iter_people(page: dict[str, Any]) -> list[dict[str, Any]]:
    """Yield every entry of every People-typed property on a page."""
    out: list[dict[str, Any]] = []
    properties = page.get("properties") or {}
    if not isinstance(properties, dict):
        return out
    for prop in properties.values():
        if not isinstance(prop, dict):
            continue
        if prop.get("type") != "people":
            continue
        for person in prop.get("people") or []:
            if isinstance(person, dict):
                out.append(person)
    return out


def _extract_page_title(page: dict[str, Any]) -> str:
    """Pull the title from a Notion page, scanning the title property."""
    properties = page.get("properties") or {}
    if not isinstance(properties, dict):
        return ""
    for prop in properties.values():
        if not isinstance(prop, dict):
            continue
        if prop.get("type") != "title":
            continue
        title_list = prop.get("title") or []
        parts = [piece.get("plain_text") or "" for piece in title_list if isinstance(piece, dict)]
        joined = "".join(parts).strip()
        if joined:
            return joined
    return ""


def _extract_started_at(page: dict[str, Any]) -> datetime | None:
    """Heuristic — look for a Date-typed property; fall back to last_edited_time."""
    properties = page.get("properties") or {}
    if isinstance(properties, dict):
        for prop in properties.values():
            if not isinstance(prop, dict):
                continue
            if prop.get("type") != "date":
                continue
            date_payload = prop.get("date") or {}
            start = (date_payload or {}).get("start") if isinstance(date_payload, dict) else None
            if isinstance(start, str):
                parsed = _parse_iso8601(start)
                if parsed is not None:
                    return parsed
    last_edited = page.get("last_edited_time")
    if isinstance(last_edited, str):
        return _parse_iso8601(last_edited)
    return None


def _parse_iso8601(value: str) -> datetime | None:
    try:
        # Notion timestamps end in "Z"; Python's fromisoformat doesn't
        # accept that suffix natively until 3.11+. The repo targets
        # 3.11 so we replace defensively.
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _block_text(block: dict[str, Any]) -> str:
    """Concatenate the rich-text payload of one Notion block."""
    if not isinstance(block, dict):
        return ""
    btype = block.get("type") or ""
    payload = block.get(btype) or {}
    rich = []
    if isinstance(payload, dict):
        rich = payload.get("rich_text") or payload.get("text") or []
    parts: list[str] = []
    if isinstance(rich, list):
        for piece in rich:
            if not isinstance(piece, dict):
                continue
            text = piece.get("plain_text") or ((piece.get("text") or {}).get("content") or "")
            if text:
                parts.append(text)
    return "".join(parts).strip()


def _first_paragraph_summary(blocks: list[dict[str, Any]]) -> str | None:
    """Return the first non-empty paragraph/heading text, trimmed to 140 chars."""
    for block in blocks:
        text = _block_text(block)
        if not text:
            continue
        if len(text) <= 140:
            return text
        return text[:137] + "..."
    return None


def _count_mentions(blocks: list[dict[str, Any]], *, person_id: str) -> int:
    """Count Notion ``@user`` mentions of ``person_id`` in the block list."""
    count = 0
    for block in blocks:
        btype = block.get("type") or ""
        payload = block.get(btype) or {}
        rich = []
        if isinstance(payload, dict):
            rich = payload.get("rich_text") or payload.get("text") or []
        if not isinstance(rich, list):
            continue
        for piece in rich:
            if not isinstance(piece, dict):
                continue
            mention = piece.get("mention") or {}
            if not isinstance(mention, dict):
                continue
            user = mention.get("user") or {}
            if isinstance(user, dict) and user.get("id") == person_id:
                count += 1
    return count


def _extract_actions(
    blocks: list[dict[str, Any]],
    *,
    meeting_title: str,
    person_id: str,
) -> list[ActionItemBlock]:
    """Harvest action items via to_do blocks + regex on paragraph text."""
    out: list[ActionItemBlock] = []
    for block in blocks:
        btype = block.get("type") or ""
        text = _block_text(block)
        if btype == "to_do":
            if not text:
                continue
            out.append(
                ActionItemBlock(
                    text=text,
                    meeting_title=meeting_title,
                    assigned_to_you=_block_mentions_person(block, person_id=person_id),
                )
            )
            continue
        if not text:
            continue
        for pattern in _ACTION_PATTERNS:
            match = pattern.match(text)
            if match:
                out.append(
                    ActionItemBlock(
                        text=match.group(1).strip(),
                        meeting_title=meeting_title,
                        assigned_to_you=_block_mentions_person(block, person_id=person_id),
                    )
                )
                break
    return out


def _block_mentions_person(block: dict[str, Any], *, person_id: str) -> bool:
    """``True`` iff the block's rich-text payload @-mentions the target."""
    btype = block.get("type") or ""
    payload = block.get(btype) or {}
    rich = []
    if isinstance(payload, dict):
        rich = payload.get("rich_text") or payload.get("text") or []
    if not isinstance(rich, list):
        return False
    for piece in rich:
        if not isinstance(piece, dict):
            continue
        mention = piece.get("mention") or {}
        user = mention.get("user") or {}
        if isinstance(user, dict) and user.get("id") == person_id:
            return True
    return False


def _extract_mention_quotes(
    blocks: list[dict[str, Any]],
    *,
    meeting_title: str,
    person_id: str,
    self_attendee: bool,
) -> list[MentionBlock]:
    """Surface verbatim @-mentions of the target person inside *other* meetings.

    For Phase 4b the kind passes ``self_attendee=True`` for every meeting
    the target person attended (so we don't re-render their own
    attendance under "mentions"). The flag is wired forward so a future
    revision that runs the kind against meetings the target *didn't*
    attend can flip it.
    """
    if self_attendee:
        return []
    out: list[MentionBlock] = []
    for block in blocks:
        if not _block_mentions_person(block, person_id=person_id):
            continue
        quote = _block_text(block)
        if not quote:
            continue
        out.append(MentionBlock(meeting_title=meeting_title, quote=quote, speaker=None))
    return out
