"""Pydantic v2 models mirroring the design-system Postgres schema.

These are the **contract** that seven downstream lens subagents will build
against; treat them as a stable public surface. Field names mirror the
Postgres columns exactly. Where the schema doc and the agent navigation
guide disagree about an enum set, the model widens to ``str`` rather than
risk silently dropping rows.

The four "agent-facing prose fields" appear on every block-level row
(component / section / screen / page / flow) and on action_sequences:

- ``when_used`` — when to reach for this block.
- ``how_behaves`` — visual / state behavior (hover, focus, loading…).
- ``interactions`` — keyboard, ARIA, touch targets.
- ``information`` — what data it accepts or displays.

References:

- ``design_system_schema_v2.md`` (sections 1–17) — canonical schema.
- ``docs/AGENT_DB_GUIDE.md`` — query patterns and enum catalog.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import json

from pydantic import BaseModel, ConfigDict, Field, model_validator

# ---------------------------------------------------------------------------
# Enums (mirrored as Literal aliases for typed import sites)
# ---------------------------------------------------------------------------

BlockStatus = Literal["draft", "proposed", "approved", "rejected", "deprecated"]
"""Lifecycle state of any block row."""

BlockKind = Literal[
    "flow",
    "page",
    "screen",
    "section",
    "component",
    "token",
    "animation",
    "sequence",
]
"""Polymorphic discriminator used by satellite tables (target_kind / owner_kind)."""

ComponentCategory = Literal[
    "form",
    "navigation",
    "feedback",
    "data_display",
    "layout",
    "overlay",
    "utility",
    "typography",
    "media",
    "disclosure",
    "action",
]
"""Coarse grouping for components (11 values per AGENT_DB_GUIDE.md)."""

ShellArea = Literal["main", "sidebar_left", "sidebar_right", "header", "modal"]
"""Where in the screen shell a section lives."""

Surface = Literal["extension", "workshop", "both"]
"""Which Neura product surface a block belongs to."""

TokenFamily = Literal[
    "color",
    "typography",
    "spacing",
    "radius",
    "shadow",
    "motion",
    "opacity",
    "z_index",
    "breakpoint",
    "icon",
]
"""Ten token families with documented JSON value shapes."""

PrototypeSource = Literal[
    "llm_generated",
    "sketch",
    "rendered",
    "figma",
    "screenshot",
    "video",
]

PrototypeModel = Literal[
    "claude_opus_4_7",
    "dalle_3",
    "figma_export",
    "storybook_capture",
    "other",
]

SequenceSignal = Literal["signal_1", "signal_2", "signal_3"]


# ---------------------------------------------------------------------------
# Base + helpers
# ---------------------------------------------------------------------------


class _ORMModel(BaseModel):
    """Shared base — tolerant decoding from asyncpg ``Record`` mappings."""

    model_config = ConfigDict(
        extra="ignore",
        populate_by_name=True,
        from_attributes=True,
    )


class _BlockBase(_ORMModel):
    """Shape every block row (component/section/screen/page/flow) shares."""

    id: UUID
    slug: str
    name: str
    when_used: str
    how_behaves: str
    interactions: str
    information: str
    status: BlockStatus = "draft"
    version: int = 1
    created_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    canonical_prototype_id: UUID | None = None


# ---------------------------------------------------------------------------
# Hierarchy: component → section → screen → page → flow
# ---------------------------------------------------------------------------


class Component(_BlockBase):
    """A primitive UI brick (button, input, dialog, tag…)."""

    category: ComponentCategory | None = None
    tags: list[str] = Field(default_factory=list)
    component_path: str | None = None
    props_schema: dict[str, Any] | None = None
    default_props: dict[str, Any] | None = None
    storybook_ref: str | None = None
    description: str | None = None


class Section(_BlockBase):
    """A composable region inside a screen (sidebar, modal, header block)."""

    shell_area: ShellArea | None = None
    layout_config: dict[str, Any] | None = None
    parent_section_id: UUID | None = None
    storybook_ref: str | None = None
    description: str | None = None


class Screen(_BlockBase):
    """A full-screen canvas filling one layout region of its parent page."""

    # ``screen_position`` is intentionally widened to ``str``: the schema doc
    # documents 10 layout-region values, the agent guide documents 5
    # narrative-position values. Both shapes can coexist in older rows; the
    # frontend will normalize for display.
    screen_position: str | None = None
    surface: Surface | None = None
    page_id: UUID | None = None
    is_default_screen: bool = False
    description: str | None = None
    storybook_ref: str | None = None
    purpose: str | None = None


class Page(_BlockBase):
    """A route-bound product page; one row per URL pattern."""

    surface: Surface | None = None
    parent_page_id: UUID | None = None
    route_path: str | None = None
    purpose: str | None = None
    description: str | None = None


class Flow(_BlockBase):
    """A high-level user journey across pages."""

    user_persona: str | None = None
    surface: Surface | None = None
    success_criteria: str | None = None
    design_principles: str | None = None
    anti_patterns: str | None = None
    feature_area: str | None = None
    actions_summary: dict[str, Any] | None = None
    use_cases: list[str] = Field(default_factory=list)
    description: str | None = None


# ---------------------------------------------------------------------------
# Polymorphic satellites
# ---------------------------------------------------------------------------


class Prototype(_ORMModel):
    """A visual artifact attached to any block.

    ``target_kind`` + ``target_id`` form the polymorphic FK.
    ``is_live_rendition=True`` marks the always-current code screenshot
    (at most one per block).
    """

    id: UUID
    target_kind: BlockKind
    target_id: UUID
    source: PrototypeSource
    image_url: str
    video_url: str | None = None
    thumbnail_url: str | None = None
    is_live_rendition: bool = False
    prompt: str | None = None
    model: PrototypeModel | None = None
    parent_id: UUID | None = None
    notes: str | None = None
    created_by: str | None = None
    created_at: datetime | None = None


class BlockState(_ORMModel):
    """A named state of a block (hover, loading, empty, collapsed…)."""

    id: UUID
    owner_kind: BlockKind
    owner_id: UUID
    name: str
    description: str
    trigger_kind: str | None = None
    trigger_params: dict[str, Any] | None = None
    visual_changes: dict[str, Any] | None = None
    canonical_prototype_id: UUID | None = None
    is_default: bool = False
    created_at: datetime | None = None


class Animation(_ORMModel):
    """A named, reusable animation in the library."""

    id: UUID
    slug: str
    name: str
    description: str
    duration_ms: int
    delay_ms: int = 0
    easing: str
    keyframes: dict[str, Any] | None = None
    framer_motion_config: dict[str, Any] | None = None
    css_class: str | None = None
    preview_video_url: str | None = None
    canonical_prototype_id: UUID | None = None
    category: str | None = None
    tags: list[str] = Field(default_factory=list)
    status: BlockStatus = "draft"
    version: int = 1
    created_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class StateTransition(_ORMModel):
    """An edge in a block's state graph (from one block_state to another)."""

    id: UUID
    owner_kind: BlockKind
    owner_id: UUID
    from_state_id: UUID | None = None
    to_state_id: UUID
    trigger_kind: str
    trigger_params: dict[str, Any] | None = None
    description: str | None = None
    conditions: dict[str, Any] | None = None
    animation_id: UUID | None = None
    action_id: UUID | None = None
    priority: int = 100
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------


class Token(_ORMModel):
    """A design token row (color/spacing/typography/…)."""

    id: UUID
    family: TokenFamily
    name: str
    value: dict[str, Any]
    description: str | None = None
    usage_notes: str | None = None
    alias_of: UUID | None = None
    canonical_prototype_id: UUID | None = None
    status: BlockStatus = "draft"
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ---------------------------------------------------------------------------
# Action sequences
# ---------------------------------------------------------------------------


class ActionSequence(_ORMModel):
    """A canonical user journey that may cross multiple blocks."""

    id: UUID
    slug: str
    name: str
    description: str
    feature_area: str | None = None
    starts_on_kind: BlockKind | None = None
    starts_on_id: UUID | None = None
    ends_on_kind: BlockKind | None = None
    ends_on_id: UUID | None = None
    when_used: str
    user_goal: str
    preconditions: str | None = None
    expected_outcome: str | None = None
    emits_signals: list[SequenceSignal] = Field(default_factory=list)
    canonical_prototype_id: UUID | None = None
    status: BlockStatus = "draft"
    version: int = 1
    created_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SequenceStep(_ORMModel):
    """One step inside an :class:`ActionSequence` (tree-shaped via parent_step_id)."""

    id: UUID
    sequence_id: UUID
    parent_step_id: UUID | None = None
    branch_label: str | None = None
    position: int
    action_id: UUID | None = None
    on_kind: BlockKind
    on_id: UUID
    precondition_state_id: UUID | None = None
    postcondition_state_id: UUID | None = None
    branch_condition: dict[str, Any] | None = None
    emits_signal: SequenceSignal | None = None
    input_example: dict[str, Any] | None = None
    notes: str | None = None
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# Junctions
# ---------------------------------------------------------------------------


class FlowPage(_ORMModel):
    """flow_pages junction — order of pages within a flow."""

    flow_id: UUID
    page_id: UUID
    position: int
    is_entry: bool = False
    is_exit: bool = False
    transitions: dict[str, Any] | None = None


class ScreenSection(_ORMModel):
    """screen_sections junction — sections placed inside a screen."""

    id: UUID | None = None
    screen_id: UUID
    section_id: UUID
    position: int
    slot_name: str | None = None
    shell_area: ShellArea | None = None
    config_override: dict[str, Any] | None = None
    props_override: dict[str, Any] | None = None


class SectionComponent(_ORMModel):
    """section_components junction — components slotted into a section."""

    id: UUID | None = None
    section_id: UUID
    component_id: UUID
    position: int
    slot_name: str | None = None
    props_override: dict[str, Any] | None = None
    agent_notes: str | None = None


# ---------------------------------------------------------------------------
# Materialized view rows (denormalized, fast read paths)
# ---------------------------------------------------------------------------


class _FullBase(_BlockBase):
    """Shared shape for the ``*_full`` materialized views.

    The views return the parent block as a nested JSON column (``component``
    / ``section`` / ``screen`` / ``page`` / ``flow``) plus flat satellite
    arrays (states, prototypes, actions, animations, revisions). The
    ``_unpack_block_json`` validator flattens that nested column into the
    base block fields before pydantic validates, so consumers see the
    familiar ``when_used``/``how_behaves``/``interactions``/``information``
    fields inherited from ``_BlockBase``.
    """

    canonical_image_url: str | None = None
    states: list[dict[str, Any]] = Field(default_factory=list)
    prototypes: list[dict[str, Any]] = Field(default_factory=list)
    actions: list[dict[str, Any]] = Field(default_factory=list)
    animations: list[dict[str, Any]] = Field(default_factory=list)
    revisions: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _unpack_block_json(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        for key in ("component", "section", "screen", "page", "flow"):
            nested = data.get(key)
            if nested is None:
                continue
            if isinstance(nested, str):
                try:
                    nested = json.loads(nested)
                except json.JSONDecodeError:
                    continue
            if isinstance(nested, dict):
                # Top-level keys already in `data` (id, slug, status, etc.)
                # win — they're the canonical view-level identifiers.
                for k, v in nested.items():
                    data.setdefault(k, v)
        # Materialized views serialize satellite arrays as a json column
        # (asyncpg returns those as raw strings, not parsed lists) and use
        # NULL when the aggregated set is empty. Decode + coerce to [].
        for arr_key in (
            "states",
            "prototypes",
            "actions",
            "animations",
            "revisions",
            "components",
            "child_sections",
            "sections",
            "screens",
            "pages",
        ):
            value = data.get(arr_key)
            if value is None:
                data[arr_key] = []
            elif isinstance(value, str):
                try:
                    data[arr_key] = json.loads(value)
                except json.JSONDecodeError:
                    data[arr_key] = []
        return data


class ComponentFull(_FullBase):
    """``component_full`` — a component plus its satellites."""

    category: ComponentCategory | None = None
    tags: list[str] = Field(default_factory=list)
    component_path: str | None = None
    props_schema: dict[str, Any] | None = None
    default_props: dict[str, Any] | None = None


class SectionFull(_FullBase):
    """``section_full`` — a section plus its components (with positions) + satellites."""

    shell_area: ShellArea | None = None
    layout_config: dict[str, Any] | None = None
    parent_section_id: UUID | None = None
    components: list[dict[str, Any]] = Field(default_factory=list)
    child_sections: list[dict[str, Any]] = Field(default_factory=list)


class ScreenFull(_FullBase):
    """``screen_full`` — a screen plus its sections (in order) + satellites."""

    screen_position: str | None = None
    surface: Surface | None = None
    page_id: UUID | None = None
    sections: list[dict[str, Any]] = Field(default_factory=list)


class PageFull(_FullBase):
    """``page_full`` — a page plus its screens (default first, then by position)."""

    route_path: str | None = None
    surface: Surface | None = None
    purpose: str | None = None
    screens: list[dict[str, Any]] = Field(default_factory=list)


class FlowFull(_FullBase):
    """``flow_full`` — a flow plus its pages (in journey order) + satellites."""

    user_persona: str | None = None
    surface: Surface | None = None
    success_criteria: str | None = None
    design_principles: str | None = None
    anti_patterns: str | None = None
    feature_area: str | None = None
    pages: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


class HealthReport(_ORMModel):
    """Liveness + row-count snapshot of the design-system Postgres.

    Surfaces three signals the UI uses to decide what to render:

    - ``ok`` — were we able to reach the DB and run a trivial query?
    - ``row_counts`` — per-table counts; lets the dashboard show liveness.
    - ``pool_status`` — coarse asyncpg pool state for the SRE rail.
    - ``error`` — when ``ok=False``, a short string explaining why.
    """

    ok: bool
    row_counts: dict[str, int] = Field(default_factory=dict)
    pool_status: str = "disconnected"
    error: str | None = None


class DesignSystemConfig(BaseModel):
    """Public config the frontend can fetch (no secrets, safe to ship)."""

    storybook_url: str | None = None
