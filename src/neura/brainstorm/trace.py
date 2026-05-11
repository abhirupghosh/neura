"""Deterministic cross-source trace primitives for Brainstorm Partner."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Any

from neura.brainstorm.grounding import GroundingResult

TRACE_CACHE_TTL_SECONDS = 60 * 60


@dataclass(frozen=True)
class CrossSourceTrace:
    """Resolved PR -> commit -> discussion -> ticket -> meeting -> design trace."""

    artifact_id: str
    matched_question: str
    result: GroundingResult
    cached_until: str


class DeterministicCrossSourceTraceService:
    """Reference trace service with a one-hour per-artifact cache."""

    def __init__(self, ttl_seconds: int = TRACE_CACHE_TTL_SECONDS) -> None:
        self._ttl_seconds = ttl_seconds
        self._cache: dict[str, tuple[float, CrossSourceTrace]] = {}

    async def trace(self, query_or_artifact: str) -> CrossSourceTrace | None:
        artifact_id = _resolve_artifact_id(query_or_artifact)
        if artifact_id is None:
            return None

        now = monotonic()
        cached = self._cache.get(artifact_id)
        if cached and cached[0] > now:
            return deepcopy(cached[1])

        trace = _build_reference_trace(artifact_id, query_or_artifact)
        self._cache[artifact_id] = (now + self._ttl_seconds, trace)
        return deepcopy(trace)


def reference_trace_questions() -> list[str]:
    """Return the Phase 2b dogfood questions covered by deterministic seed data."""

    return [
        "Why does the chat panel exist? Trace it from commits to design discussions.",
        "Why are source pills shown inline in Brainstorm responses?",
        "Why does the graph context panel sit in the right rail?",
        "Why does the citation drawer show asker visibility?",
        "Why did we add slash commands to the chat composer?",
    ]


def _resolve_artifact_id(query_or_artifact: str) -> str | None:
    normalized = query_or_artifact.strip().lower()
    if not normalized:
        return None
    if "chat-panel" in normalized or "chat panel" in normalized or "full-bleed" in normalized:
        return "chat-panel"
    if "source-pill" in normalized or "source pill" in normalized or "inline" in normalized:
        return "source-pills"
    if "graph context" in normalized or "right rail" in normalized:
        return "graph-context-panel"
    if "citation drawer" in normalized or "asker visibility" in normalized:
        return "citation-drawer"
    if "slash command" in normalized or "/profile" in normalized or "/trace" in normalized:
        return "slash-commands"
    return None


def _build_reference_trace(artifact_id: str, question: str) -> CrossSourceTrace:
    spec = _TRACE_SPECS[artifact_id]
    source_pills = [
        _pill(
            f"github-{artifact_id}",
            "GitHub",
            "github",
            spec["github"],
            url=f"https://github.com/abhirupghosh/neura/commit/{spec['commit']}",
        ),
        _pill(
            f"slack-{artifact_id}",
            "Slack",
            "slack",
            spec["slack"],
            url=f"https://neura.slack.com/archives/neura/p-{artifact_id}",
        ),
        _pill(
            f"linear-{artifact_id}",
            "Linear",
            "linear",
            spec["linear"],
            url=f"https://linear.app/platform/issue/{spec['linear_key']}",
        ),
        _pill(f"meeting-{artifact_id}", "Design meeting", "notion", spec["meeting"]),
        _pill(f"figma-{artifact_id}", "Figma", "figma", spec["figma"]),
    ]
    entities = [
        {
            "id": f"github-commit-{artifact_id}",
            "type": "commit",
            "label": f"{spec['commit']} {spec['title']}",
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
            "id": f"meeting-{artifact_id}-design",
            "type": "meeting",
            "label": spec["meeting_title"],
            "subtitle": "Source evidence and graph-context decision",
            "source_system": "notion",
        },
    ]
    trace = [
        {
            "id": f"trace-github-{artifact_id}",
            "title": "GitHub commit",
            "description": spec["github"],
            "source_system": "github",
            "url": f"https://github.com/abhirupghosh/neura/commit/{spec['commit']}",
        },
        {
            "id": f"trace-slack-{artifact_id}",
            "title": "Slack review thread",
            "description": spec["slack"],
            "source_system": "slack",
            "url": f"https://neura.slack.com/archives/neura/p-{artifact_id}",
        },
        {
            "id": f"trace-linear-{artifact_id}",
            "title": "Linear scope",
            "description": spec["linear"],
            "source_system": "linear",
            "url": f"https://linear.app/platform/issue/{spec['linear_key']}",
        },
        {
            "id": f"trace-meeting-{artifact_id}",
            "title": "Design meeting",
            "description": spec["meeting"],
            "source_system": "notion",
        },
        {
            "id": f"trace-figma-{artifact_id}",
            "title": "Figma frame",
            "description": spec["figma"],
            "source_system": "figma",
        },
    ]
    result = GroundingResult(
        source_pills=source_pills,
        graph_context={"entities": entities, "trace": trace},
        cited_entity_ids=[entity["id"] for entity in entities],
        asker_visibility={
            "visible": True,
            "label": "Asker visibility: visible",
            "reason": "All cited trace sources are workspace-visible for this asker.",
        },
        suggested_followups=spec["followups"],
        discussed_in=[
            {
                "id": f"slack-{artifact_id}",
                "title": spec["slack_title"],
                "location": "Slack",
                "occurred_at": None,
                "url": f"https://neura.slack.com/archives/neura/p-{artifact_id}",
                "sources": [source_pills[1]],
            },
            {
                "id": f"meeting-{artifact_id}-design",
                "title": spec["meeting_title"],
                "location": "Notion meeting notes",
                "occurred_at": None,
                "url": None,
                "sources": [source_pills[3]],
            },
        ],
    )
    cached_until = (datetime.now(UTC) + timedelta(seconds=TRACE_CACHE_TTL_SECONDS)).isoformat()
    return CrossSourceTrace(
        artifact_id=artifact_id,
        matched_question=question,
        result=result,
        cached_until=cached_until,
    )


def _pill(
    pill_id: str,
    label: str,
    source_system: str,
    excerpt: str,
    *,
    url: str | None = None,
) -> dict[str, Any]:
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


_TRACE_SPECS: dict[str, dict[str, Any]] = {
    "chat-panel": {
        "title": "chat panel",
        "commit": "abc123",
        "github": "Commit abc123 introduced the chat panel shell and conversation persistence.",
        "slack": "Sapna asked for graph context to stay visible while brainstorming.",
        "linear": "NEURA-2B scoped Brainstorm Partner source-pill streaming and graph context.",
        "linear_key": "NEURA-2B",
        "meeting": "The design review kept source evidence one interaction away in a right rail.",
        "meeting_title": "Chat panel design review",
        "figma": "Frame chat-panel-v1 defines the source rail and citation drawer layout.",
        "slack_title": "#neura-dev chat panel review",
        "followups": [
            "Show the design meeting evidence",
            "Open the related Linear scope",
            "Explain what changed after Sapna's review",
        ],
    },
    "source-pills": {
        "title": "source pills",
        "commit": "def456",
        "github": "Commit def456 added source-pill metadata to assistant messages.",
        "slack": "The review thread asked for provenance directly beside claims.",
        "linear": "NEURA-2B-1 made source pills the default Brainstorm citation pattern.",
        "linear_key": "NEURA-2B-1",
        "meeting": "Design notes rejected hidden citations in favor of visible pills.",
        "meeting_title": "Source-pill interaction review",
        "figma": "Frame source-pill-streaming-v1 shows inline pills below answer chunks.",
        "slack_title": "#neura-dev source-pill review",
        "followups": ["Compare drawer evidence", "Open source-pill design frame"],
    },
    "graph-context-panel": {
        "title": "graph context panel",
        "commit": "fed789",
        "github": "Commit fed789 added the graph-context right rail to chat.",
        "slack": "Sapna wanted linked people, commits, and meetings visible during brainstorming.",
        "linear": "NEURA-2B-2 scoped the T-D8 right-rail delta.",
        "linear_key": "NEURA-2B-2",
        "meeting": "The team chose a persistent rail over expanding every citation inline.",
        "meeting_title": "Graph-context rail review",
        "figma": "Frame graph-context-rail-v1 defines linked entities and trace sections.",
        "slack_title": "#neura-dev graph-context review",
        "followups": ["Show linked entities", "Trace the graph-context decision"],
    },
    "citation-drawer": {
        "title": "citation drawer",
        "commit": "c1t8e9",
        "github": "Commit c1t8e9 added asker visibility to citation evidence.",
        "slack": "The trust review asked every source to explain why the asker can see it.",
        "linear": "NEURA-2B-3 scoped the citation drawer trust signal.",
        "linear_key": "NEURA-2B-3",
        "meeting": "Design review selected an evidence drawer instead of dense footnotes.",
        "meeting_title": "Citation drawer trust review",
        "figma": "Frame citation-drawer-v1 shows the asker visibility block.",
        "slack_title": "#neura-dev citation-drawer review",
        "followups": ["Open citation trust review", "Show visibility checks"],
    },
    "slash-commands": {
        "title": "slash commands",
        "commit": "51a5h0",
        "github": "Commit 51a5h0 added /profile, /trace, and /decide commands.",
        "slack": "The dogfood thread asked for command shortcuts in repeated graph workflows.",
        "linear": "NEURA-2B-4 scoped command parsing for Brainstorm Partner.",
        "linear_key": "NEURA-2B-4",
        "meeting": "The implementation review kept slash commands deterministic and auditable.",
        "meeting_title": "Slash-command workflow review",
        "figma": "Frame slash-command-palette-v1 shows command suggestions in composer.",
        "slack_title": "#neura-dev slash-command review",
        "followups": ["Try /profile sapna-g", "Trace a different artifact"],
    },
}
