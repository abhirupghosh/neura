"""Deterministic graph-grounding seam for Brainstorm Partner chat."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Protocol

GRAPH_GROUNDING_TOOL_NAME = "graph.grounding"
GROUNDING_TOOL_CALL_ID = "graph-grounding"
SlashCommandName = Literal["profile", "trace", "decide"]


@dataclass(frozen=True)
class GroundingContext:
    """Requester and conversation metadata used for visibility-aware grounding."""

    asker_user_id: str
    tenant_id: str = "platform"
    conversation_id: int | None = None
    project_id: str | None = None
    has_prior_sapna_touchpoint: bool = False


@dataclass(frozen=True)
class SlashCommand:
    """Parsed backend-supported composer slash command."""

    name: SlashCommandName
    argument: str


@dataclass(frozen=True)
class GroundingResult:
    """Serializable graph grounding payload stored as a synthetic tool result."""

    source_pills: list[dict[str, Any]] = field(default_factory=list)
    graph_context: dict[str, Any] = field(default_factory=dict)
    cited_entity_ids: list[str] = field(default_factory=list)
    asker_visibility: dict[str, Any] = field(default_factory=dict)
    per_asker_addenda: list[dict[str, Any]] = field(default_factory=list)
    suggested_followups: list[str] = field(default_factory=list)
    slash_command_response: dict[str, Any] | None = None
    discussed_in: list[dict[str, Any]] = field(default_factory=list)

    def to_metadata(self) -> dict[str, Any]:
        """Return the API-facing metadata shape."""
        return {
            "type": GRAPH_GROUNDING_TOOL_NAME,
            "source_pills": self.source_pills,
            "graph_context": self.graph_context,
            "graph_context_entities": self.graph_context.get("entities", []),
            "cited_entity_ids": self.cited_entity_ids,
            "asker_visibility": self.asker_visibility,
            "per_asker_addenda": self.per_asker_addenda,
            "suggested_followups": self.suggested_followups,
            "slash_command_response": self.slash_command_response,
            "discussed_in": self.discussed_in,
        }

    def to_tool_result(self) -> dict[str, Any]:
        """Return a synthetic tool result compatible with conversation tool_calls JSON."""
        return {
            "type": "tool.result",
            "call_id": GROUNDING_TOOL_CALL_ID,
            "tool_name": GRAPH_GROUNDING_TOOL_NAME,
            "result": self.to_metadata(),
            "error": None,
        }

    def to_prompt_context(self) -> str:
        """Return compact grounding context for the LLM prompt."""
        blocks: list[str] = []
        if self.source_pills:
            blocks.append("Source pills:")
            for pill in self.source_pills[:8]:
                label = pill.get("label") or pill.get("title") or pill.get("id")
                excerpt = pill.get("excerpt") or pill.get("description") or ""
                blocks.append(f"- {label}: {excerpt}")
        entities = self.graph_context.get("entities", [])
        if entities:
            blocks.append("Graph context entities:")
            for entity in entities[:8]:
                label = entity.get("label") or entity.get("display_name") or entity.get("id")
                entity_type = entity.get("type") or entity.get("entity_type") or "entity"
                blocks.append(f"- {label} ({entity_type})")
        if self.per_asker_addenda:
            blocks.append("Per-asker addenda:")
            for addendum in self.per_asker_addenda[:5]:
                blocks.append(f"- {addendum.get('text') or addendum.get('summary') or addendum}")
        if not blocks:
            return ""
        return (
            "Use this graph grounding when relevant. Preserve canonical claims separately from "
            "per-asker addenda and cite source pills by label.\n" + "\n".join(blocks)
        )


class GraphGroundingService(Protocol):
    """Grounding service protocol used by ChatAgent and tests."""

    async def ground(self, query: str, context: GroundingContext) -> GroundingResult:
        pass

    async def respond_to_slash_command(
        self,
        command: SlashCommand,
        context: GroundingContext,
    ) -> GroundingResult:
        pass


class NullGraphGroundingService:
    """Safe deterministic fallback when no graph service is configured."""

    async def ground(self, query: str, context: GroundingContext) -> GroundingResult:
        del query, context
        return GroundingResult(
            asker_visibility={"status": "not_configured", "visible": True},
        )

    async def respond_to_slash_command(
        self,
        command: SlashCommand,
        context: GroundingContext,
    ) -> GroundingResult:
        del context
        label = {
            "profile": "Profile",
            "trace": "Trace",
            "decide": "Decision",
        }[command.name]
        content = f"{label} lookup is not configured for '{command.argument}'."
        return GroundingResult(
            asker_visibility={"status": "not_configured", "visible": True},
            slash_command_response={
                "command": command.name,
                "argument": command.argument,
                "content": content,
            },
        )


class DeterministicGraphGroundingService:
    """Small production-safe grounding fallback until DB-backed retrieval is wired.

    The service is intentionally deterministic: it gives Phase 2b a stable
    contract for citations, graph context, per-asker addenda, and slash commands
    without making network calls or guessing beyond known org-brain fixtures.
    """

    def __init__(self, trace_service: Any | None = None) -> None:
        if trace_service is None:
            from neura.brainstorm.trace import DeterministicCrossSourceTraceService

            trace_service = DeterministicCrossSourceTraceService()
        self._trace_service = trace_service

    async def ground(self, query: str, context: GroundingContext) -> GroundingResult:
        normalized = query.lower()
        trace = await self._trace_service.trace(query)
        if trace is not None:
            return trace.result
        if "sapna" in normalized and "postgres" in normalized:
            return _sapna_postgres_grounding(context)
        return GroundingResult(
            asker_visibility={
                "visible": True,
                "label": "Workspace-visible",
                "reason": "No graph-specific citation was selected for this prompt.",
            },
            suggested_followups=[
                "Trace this answer to source systems",
                "Show related decisions",
                "Turn this into a Linear issue",
            ],
        )

    async def respond_to_slash_command(
        self,
        command: SlashCommand,
        context: GroundingContext,
    ) -> GroundingResult:
        # This deterministic Phase 2b fixture does not yet need asker context;
        # DB-backed implementations must still apply requester visibility here.
        if command.name == "profile":
            return _profile_command(command.argument)
        if command.name == "trace":
            trace = await self._trace_service.trace(command.argument)
            if trace is None:
                return GroundingResult(
                    asker_visibility={
                        "visible": True,
                        "label": "Asker visibility: no cited trace",
                        "reason": "No matching graph trace was found for this artifact.",
                    },
                    suggested_followups=[
                        "Try /trace chat-panel",
                        "Try /trace source-pills",
                        "Try /trace citation-drawer",
                    ],
                    slash_command_response={
                        "command": "trace",
                        "argument": command.argument,
                        "content": f"No graph trace found for {command.argument}.",
                    },
                )
            grounding = trace.result
            return GroundingResult(
                **{
                    **asdict(grounding),
                    "slash_command_response": {
                        "command": "trace",
                        "argument": command.argument,
                        "content": (
                            f"Trace for {command.argument}: GitHub commit -> Slack review thread "
                            "-> Linear scope -> design meeting -> Figma frame."
                        ),
                    },
                }
            )
        return _decision_command(command.argument)


def parse_slash_command(message: str) -> SlashCommand | None:
    """Parse supported slash commands without interpreting normal chat text."""
    stripped = message.strip()
    if not stripped.startswith("/"):
        return None
    command, _, argument = stripped[1:].partition(" ")
    normalized = command.lower()
    if normalized not in {"profile", "trace", "decide"}:
        return None
    argument = argument.strip()
    if not argument:
        return None
    return SlashCommand(name=normalized, argument=argument)  # type: ignore[arg-type]


def extract_grounding_metadata(tool_calls: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Extract top-level message metadata from stored graph.grounding tool result."""
    for call in tool_calls or []:
        if call.get("tool_name") != GRAPH_GROUNDING_TOOL_NAME:
            continue
        result = call.get("result")
        if isinstance(result, dict):
            return result
    return {}


def _chat_panel_trace() -> GroundingResult:
    source_pills = [
        source_pill(
            "github-chat-panel",
            "GitHub",
            "github",
            "Commit abc123 introduced the chat panel shell and conversation persistence.",
            url="https://github.com/abhirupghosh/neura/commit/abc123",
        ),
        source_pill(
            "slack-chat-panel",
            "Slack",
            "slack",
            "Sapna asked for graph context to stay visible while brainstorming.",
            url="https://neura.slack.com/archives/neura/p-chat-panel",
        ),
        source_pill(
            "linear-chat-panel",
            "Linear",
            "linear",
            "NEURA-2B scoped Brainstorm Partner source-pill streaming and graph context.",
            url="https://linear.app/platform/issue/NEURA-2B",
        ),
        source_pill(
            "meeting-chat-panel",
            "Design meeting",
            "notion",
            "The design review kept source evidence one interaction away in a right rail.",
        ),
        source_pill(
            "figma-chat-panel",
            "Figma",
            "figma",
            "Frame chat-panel-v1 defines the source rail and citation drawer layout.",
        ),
    ]
    entities = [
        {
            "id": "github-commit-chat-panel",
            "type": "commit",
            "label": "abc123 chat panel commit",
            "subtitle": "GitHub",
            "source_system": "github",
        },
        {
            "id": "person-sapna-g",
            "type": "person",
            "label": "Sapna G",
            "subtitle": "Design/product reviewer",
            "source_system": "slack",
        },
        {
            "id": "meeting-chat-panel-design",
            "type": "meeting",
            "label": "Chat panel design review",
            "subtitle": "Source-pill and graph-context decision",
            "source_system": "notion",
        },
    ]
    trace = [
        {
            "id": "trace-github-chat-panel",
            "title": "GitHub commit",
            "description": "Chat panel shell and persistence landed in the app.",
            "source_system": "github",
            "url": "https://github.com/abhirupghosh/neura/commit/abc123",
        },
        {
            "id": "trace-slack-chat-panel",
            "title": "Slack review thread",
            "description": "Sapna requested graph context beside the answer.",
            "source_system": "slack",
            "url": "https://neura.slack.com/archives/neura/p-chat-panel",
        },
        {
            "id": "trace-linear-chat-panel",
            "title": "Linear scope",
            "description": "NEURA-2B captured Brainstorm Partner source-pill streaming.",
            "source_system": "linear",
            "url": "https://linear.app/platform/issue/NEURA-2B",
        },
        {
            "id": "trace-meeting-chat-panel",
            "title": "Design meeting",
            "description": "Meeting notes locked the evidence drawer and right rail.",
            "source_system": "notion",
        },
    ]
    return GroundingResult(
        source_pills=source_pills,
        graph_context={"entities": entities, "trace": trace},
        cited_entity_ids=[entity["id"] for entity in entities],
        asker_visibility={
            "visible": True,
            "label": "Asker visibility: visible",
            "reason": "All cited sources are workspace-visible for this asker.",
        },
        suggested_followups=[
            "Show the design meeting evidence",
            "Open the related Linear scope",
            "Explain what changed after Sapna's review",
        ],
        discussed_in=[
            {
                "id": "slack-chat-panel",
                "title": "#neura-dev chat panel review",
                "location": "Slack",
                "occurred_at": None,
                "url": "https://neura.slack.com/archives/neura/p-chat-panel",
                "sources": [source_pills[1]],
            },
            {
                "id": "meeting-chat-panel-design",
                "title": "Chat panel design review",
                "location": "Notion meeting notes",
                "occurred_at": None,
                "url": None,
                "sources": [source_pills[3]],
            },
        ],
    )


def _sapna_postgres_grounding(context: GroundingContext) -> GroundingResult:
    addenda = []
    if context.has_prior_sapna_touchpoint:
        addenda.append(
            {
                "id": "sapna-postgres-personal-touchpoint",
                "text": (
                    "Visible only to you: your prior Sapna touchpoint emphasized keeping the "
                    "Postgres cutover reversible."
                ),
                "reason": "Visible only to you because this conversation already referenced Sapna.",
                "sources": ["slack-sapna-postgres"],
            }
        )
    source = source_pill(
        "linear-sapna-postgres",
        "Linear",
        "linear",
        (
            "Sapna's canonical stance: Postgres is acceptable when rollback and RLS checks "
            "are explicit."
        ),
        url="https://linear.app/platform/issue/NEURA-POSTGRES",
    )
    return GroundingResult(
        source_pills=[source],
        graph_context={
            "entities": [
                {
                    "id": "person-sapna-g",
                    "type": "person",
                    "label": "Sapna G",
                    "subtitle": "Postgres cutover reviewer",
                    "source_system": "linear",
                }
            ],
            "trace": [
                {
                    "id": "trace-linear-sapna-postgres",
                    "title": "Linear Postgres decision",
                    "description": "Rollback and RLS gates are the acceptance criteria.",
                    "source_system": "linear",
                    "url": "https://linear.app/platform/issue/NEURA-POSTGRES",
                }
            ],
        },
        cited_entity_ids=["person-sapna-g"],
        asker_visibility={
            "visible": True,
            "label": "Asker visibility: canonical workspace answer",
            "reason": "Canonical answer is workspace-visible; addenda depends on asker history.",
        },
        per_asker_addenda=addenda,
        suggested_followups=["Trace Sapna's Postgres comments", "Summarize the rollback gates"],
    )


def _profile_command(argument: str) -> GroundingResult:
    normalized = argument.strip().lower()
    is_sapna_profile = normalized in {"sapna", "sapna-g", "sapna g"}
    display_name = "Sapna G" if is_sapna_profile else argument.strip()
    profile_slug = normalized.replace(" ", "-")
    entity_id = "person-sapna-g" if is_sapna_profile else f"person-{profile_slug}"
    pill_id = "profile-sapna-g" if is_sapna_profile else f"profile-{profile_slug}"
    excerpt = (
        "Sapna G reviews product direction, design evidence, and Postgres rollout risk."
        if is_sapna_profile
        else f"{display_name} profile fixture data."
    )
    source = source_pill(
        pill_id,
        "Profile",
        "entity",
        excerpt,
    )
    content = (
        f"{display_name} profile\n"
        "Role: product and design reviewer\n"
        "Current stance: keep graph evidence visible, separate canonical answers from "
        "per-asker addenda, "
        "and make Postgres rollout gates explicit."
    )
    return GroundingResult(
        source_pills=[source],
        graph_context={
            "entities": [
                {
                    "id": entity_id,
                    "type": "person",
                    "label": display_name,
                    "subtitle": "Product and design reviewer",
                    "source_system": "entity",
                }
            ],
            "trace": [],
        },
        cited_entity_ids=[entity_id],
        asker_visibility={
            "visible": True,
            "label": "Asker visibility: visible",
            "reason": "Profile summary uses workspace-visible entity facts.",
        },
        suggested_followups=["Trace Sapna's Postgres stance", "Open related decisions"],
        slash_command_response={"command": "profile", "argument": argument, "content": content},
    )


def _decision_command(argument: str) -> GroundingResult:
    source = source_pill(
        "decision-brainstorm",
        "Decision",
        "decision",
        f"Decision prompt captured for: {argument}",
    )
    content = (
        f"Decision brief: {argument}\n"
        "Known evidence supports making the tradeoff explicit, citing the graph, and recording the "
        "decision as a typed fact once approved."
    )
    return GroundingResult(
        source_pills=[source],
        graph_context={"entities": [], "trace": []},
        cited_entity_ids=[],
        asker_visibility={"visible": True, "label": "Asker visibility: visible"},
        suggested_followups=["Create a decision record", "Find dissenting evidence"],
        slash_command_response={"command": "decide", "argument": argument, "content": content},
    )


def source_pill(
    pill_id: str,
    label: str,
    source_system: str,
    excerpt: str,
    *,
    url: str | None = None,
) -> dict[str, Any]:
    """Build the shared source-pill payload used by grounding and trace fixtures."""
    return {
        "id": pill_id,
        "label": label,
        "source_system": source_system,
        "source_label": label,
        "excerpt": excerpt,
        "url": url,
        "source_url": url,
        "confidence": 0.92,
        "asker_visibility": {
            "visible": True,
            "label": "Asker visibility: visible",
            "reason": "The source is visible to this asker.",
        },
    }
