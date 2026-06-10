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

import json
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator


def _coerce_json_object(value: Any) -> Any:
    """Tolerate a double-encoded JSONB cell on read.

    A ``jsonb`` column whose value was written double-``json.dumps``-wrapped
    decodes (via the pool's ``json.loads`` codec) to a ``str`` instead of a
    ``dict`` — see the writer bug this guards against. Without this, a single
    such row fails ``model_validate`` and 500s the entire list endpoint
    (``repositories._rows_to_models`` validates rows in one comprehension).
    Here we unwrap one layer when we get a JSON-string; anything else passes
    through untouched so well-formed dicts and ``None`` are unaffected.
    """
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


# A ``jsonb`` object field that recovers gracefully from a double-encoded row.
JsonObject = Annotated[dict[str, Any] | None, BeforeValidator(_coerce_json_object)]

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

ShellArea = Literal["main", "sidebar_left", "sidebar_right", "header", "modal", "footer_bar"]
"""Where in the screen shell a section lives.

``footer_bar`` was added in design-system v2.4 (migration 004) for fixed
bottom regions of chat composer screens (send button, model picker, etc.).
"""

Surface = Literal["extension", "workshop", "both"]
"""Legacy Neura surface enum.

The underlying ``flows.surface`` column was dropped in v2.3 (migration 003)
because surface is a block-level property, not a journey-level one. This
``Literal`` alias is kept temporarily so other modules (inputs / writers /
mcp_server) that still reference it keep importing — they will be cleaned
up by the Pydantic-side fix task. Do NOT add this back to any persisted
model class."""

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

ActionKind = Literal["click", "submit", "change", "navigate", "shortcut"]
"""The five kinds of structured events an action can represent (per schema_v2 §11)."""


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


class _HierarchyBase(_ORMModel):
    """Common identity + lifecycle fields shared by every hierarchy row.

    Production schema parity (May 2026): every row in components, sections,
    screens, pages, **and flows** carries the columns below. The four prose
    fields (``when_used``/``how_behaves``/``interactions``/``information``)
    live one layer down on :class:`_BlockBase` because the ``flows`` table
    does NOT have them — only component/section/screen/page do.

    Keeping the two bases narrow means model-validation faithfully reflects
    the column-level contract on each table. Use ``Flow`` (this base) when
    you don't want to require prose, and ``_BlockBase`` when you do.
    """

    id: UUID
    slug: str
    name: str
    description: str | None = None
    status: BlockStatus = "draft"
    version: int = 1
    created_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    canonical_prototype_id: UUID | None = None


class _BlockBase(_HierarchyBase):
    """Hierarchy rows that ALSO carry the four agent-facing prose fields.

    Production tables that match: ``components``, ``sections``, ``screens``,
    ``pages``. The ``flows`` table is intentionally narrower and extends
    :class:`_HierarchyBase` directly.
    """

    when_used: str
    how_behaves: str
    interactions: str
    information: str


# ---------------------------------------------------------------------------
# Hierarchy: component → section → screen → page → flow
# ---------------------------------------------------------------------------


class Component(_BlockBase):
    """A primitive UI brick (button, input, dialog, tag…)."""

    category: ComponentCategory | None = None
    tags: list[str] = Field(default_factory=list)
    component_path: str | None = None
    props_schema: JsonObject = None
    default_props: JsonObject = None
    storybook_ref: str | None = None


class Section(_BlockBase):
    """A composable region inside a screen (sidebar, modal, header block).

    .. deprecated:: 2026 (composition system retired)
        The sections composition surface is no longer served. Model kept
        for matview / infra paths — do NOT delete.
    """

    shell_area: ShellArea | None = None
    layout_config: dict[str, Any] | None = None
    parent_section_id: UUID | None = None
    storybook_ref: str | None = None


class Screen(_BlockBase):
    """A full-screen canvas filling one layout region of its parent page.

    .. deprecated:: 2026 (composition system retired)
        The screens composition surface is no longer served. Model kept for
        matview / infra paths — do NOT delete.
    """

    # Production column is ``position_in_screen`` (text). Aliased here so
    # existing consumers can also pass ``screen_position`` thanks to
    # ``populate_by_name=True`` on :class:`_ORMModel`.
    position_in_screen: str | None = Field(default=None, alias="screen_position")
    page_id: UUID | None = None
    is_default_screen: bool = False
    storybook_ref: str | None = None
    purpose: str | None = None


class Page(_BlockBase):
    """A route-bound product page; one row per URL pattern.

    .. deprecated:: 2026 (composition system retired)
        The pages composition surface is no longer served. Model kept for
        matview / infra paths — do NOT delete.
    """

    route_path: str | None = None
    purpose: str | None = None


class Flow(_HierarchyBase):
    """A high-level user journey across pages.

    .. deprecated:: 2026 (composition system retired)
        The flows composition surface is no longer served. Model kept for
        matview / infra paths — do NOT delete.

    ``flows`` is the one hierarchy table without the four prose fields, so
    we extend :class:`_HierarchyBase` directly. Keeps the contract honest:
    a ``Flow`` instance never claims to have ``when_used`` etc.

    v2.3 (migration 003) removed the ``surface`` column from this table —
    a flow is a journey across blocks, not a place. Per-block surface
    metadata, if needed, lives on pages / screens / sections / components.
    ``user_persona`` is NOT-NULL at the DB layer.
    """

    user_persona: str
    success_criteria: str | None = None
    design_principles: str | None = None
    anti_patterns: str | None = None
    actions_summary: dict[str, Any] | None = None
    use_cases: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Polymorphic satellites
# ---------------------------------------------------------------------------


class Prototype(_ORMModel):
    """A visual artifact attached to any block.

    ``target_kind`` + ``target_id`` form the polymorphic FK.
    ``is_live_rendition=True`` marks the always-current code screenshot
    (at most one per block).

    Migration 008 added ``run_id`` + ``variant_index`` so shotgun-emitted
    variants can be grouped back into their batch. Both are nullable so
    pre-008 rows remain valid.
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
    run_id: UUID | None = None
    variant_index: int | None = None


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
    """A design token row (color/spacing/typography/…).

    The production ``design_tokens`` table intentionally omits ``status``
    and ``version`` — tokens are an append-only registry, not a lifecycle-
    managed block. Do NOT add those fields back unless the schema gains
    matching columns.
    """

    id: UUID
    family: TokenFamily
    name: str
    value: dict[str, Any]
    description: str | None = None
    usage_notes: str | None = None
    alias_of: UUID | None = None
    canonical_prototype_id: UUID | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ---------------------------------------------------------------------------
# Actions (the named events sequence_steps reference)
# ---------------------------------------------------------------------------


class Action(_ORMModel):
    """A structured, named event a user (or system) can perform on a block.

    .. deprecated:: 2026 (composition system retired)
        Part of the retired composition surface. Model kept — do NOT delete.

    Actions live polymorphically: ``owner_kind`` + ``owner_id`` point at any
    block in the hierarchy. They're the named vocabulary that
    ``sequence_steps.action_id`` references and ``state_transitions.action_id``
    fires; per schema_v2 §11.
    """

    id: UUID
    owner_kind: BlockKind
    owner_id: UUID
    name: str
    kind: ActionKind
    description: str | None = None
    event_name: str | None = None
    destination_screen: UUID | None = None
    destination_page: UUID | None = None
    payload_schema: dict[str, Any] | None = None
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# Action sequences
# ---------------------------------------------------------------------------


class ActionSequence(_ORMModel):
    """A canonical user journey that may cross multiple blocks.

    .. deprecated:: 2026 (composition system retired)
        Part of the retired composition surface. Model kept — do NOT delete.
    """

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
    """One step inside an :class:`ActionSequence` (tree-shaped via parent_step_id).

    .. deprecated:: 2026 (composition system retired)
        Part of the retired composition surface. Model kept — do NOT delete.
    """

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
#
# DEPRECATED (composition system retired 2026): every junction model below
# (FlowPage / FlowFlow / ScreenSection / SectionComponent) is part of the
# retired composition surface and is no longer served over HTTP/MCP. The
# models are kept — other modules / matview build paths reference them. Do
# NOT delete.
# ---------------------------------------------------------------------------


class FlowPage(_ORMModel):
    """flow_pages junction — order of pages within a flow. DEPRECATED (2026)."""

    id: UUID | None = None
    flow_id: UUID
    page_id: UUID
    position: int
    is_entry: bool = False
    is_exit: bool = False
    transitions: dict[str, Any] | None = None


class FlowFlow(_ORMModel):
    """flow_flows junction (v2.3, migration 003) — parent → child flow nesting.

    DEPRECATED (composition system retired 2026): model kept; not served.

    A parent flow decomposes into one or more named child branches; the
    parent's "summation" action_sequence is computed by traversing children
    in ``(branch_label NULLS FIRST, position)`` order. ``branch_label`` is
    NULL for the primary spine and a string for alt / failure branches
    (``'edit'``, ``'regenerate'``, ``'failure:popup_blocked'``, …).
    """

    id: UUID | None = None
    parent_id: UUID
    child_id: UUID
    branch_label: str | None = None
    position: int
    created_at: datetime | None = None


class ScreenSection(_ORMModel):
    """screen_sections junction — sections placed inside a screen. DEPRECATED (2026)."""

    id: UUID | None = None
    screen_id: UUID
    section_id: UUID
    position: int
    slot_name: str | None = None
    shell_area: ShellArea | None = None
    config_override: dict[str, Any] | None = None
    props_override: dict[str, Any] | None = None


class SectionComponent(_ORMModel):
    """section_components junction — components into a section. DEPRECATED (2026)."""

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


def _unpack_full_view_payload(data: Any) -> Any:
    """Flatten a ``*_full`` materialized-view row.

    The views serialize the parent block as a nested JSON column
    (``component`` / ``section`` / ``screen`` / ``page`` / ``flow``) plus
    satellite arrays (states, prototypes, actions, …) that can arrive as
    JSON strings or NULL. This helper is shared by every ``_Full*Base`` so
    the unpacking logic lives in one place.
    """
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
            # Top-level keys already in `data` (id, slug, status, etc.) win
            # — they're the canonical view-level identifiers.
            for k, v in nested.items():
                data.setdefault(k, v)
    # Materialized views serialize satellite arrays as a json column
    # (asyncpg returns those as raw strings, not parsed lists) and use NULL
    # when the aggregated set is empty. Decode + coerce to [].
    for arr_key in (
        "states",
        "prototypes",
        "actions",
        "animations",
        "revisions",
        "components",
        "child_sections",
        "child_flows",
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


class _FullSatellitesMixin(_ORMModel):
    """Shared satellite-array fields for every ``*_full`` view.

    Doesn't define the validator — each concrete ``*Full`` model picks
    the right hierarchy base (block-prose vs hierarchy-only for flows)
    and applies :func:`_unpack_full_view_payload` via its own validator.
    """

    canonical_image_url: str | None = None
    states: list[dict[str, Any]] = Field(default_factory=list)
    prototypes: list[dict[str, Any]] = Field(default_factory=list)
    actions: list[dict[str, Any]] = Field(default_factory=list)
    animations: list[dict[str, Any]] = Field(default_factory=list)
    revisions: list[dict[str, Any]] = Field(default_factory=list)


class _FullBase(_FullSatellitesMixin, _BlockBase):
    """``*_full`` shape for tables that carry the four prose fields.

    Used by ComponentFull / SectionFull / ScreenFull / PageFull.
    FlowFull uses :class:`_FullFlowBase` because the ``flows`` table
    (and therefore ``flow_full``) does not carry the prose fields.
    """

    @model_validator(mode="before")
    @classmethod
    def _unpack_block_json(cls, data: Any) -> Any:
        return _unpack_full_view_payload(data)


class _FullFlowBase(_FullSatellitesMixin, _HierarchyBase):
    """``flow_full`` shape — narrower because ``flows`` lacks prose fields."""

    @model_validator(mode="before")
    @classmethod
    def _unpack_block_json(cls, data: Any) -> Any:
        return _unpack_full_view_payload(data)


class ComponentFull(_FullBase):
    """``component_full`` — a component plus its satellites."""

    category: ComponentCategory | None = None
    tags: list[str] = Field(default_factory=list)
    component_path: str | None = None
    props_schema: JsonObject = None
    default_props: JsonObject = None


class SectionFull(_FullBase):
    """``section_full`` — a section plus its components (with positions) + satellites.

    .. deprecated:: 2026 (composition system retired)
        The ``/sections/{slug}/full`` read route is no longer served. The
        model + its ``nested_sections``/``child_sections`` reconciliation
        stay intact (matview column contract is byte-stable per the 0.3.0
        plan) — do NOT delete or alter the reconciliation.
    """

    shell_area: ShellArea | None = None
    layout_config: dict[str, Any] | None = None
    parent_section_id: UUID | None = None
    components: list[dict[str, Any]] = Field(default_factory=list)
    child_sections: list[dict[str, Any]] = Field(default_factory=list)


class ScreenFull(_FullBase):
    """``screen_full`` — a screen plus its sections (in order) + satellites.

    .. deprecated:: 2026 (composition system retired)
        The ``/screens/{slug}/full`` read route is no longer served. Model +
        matview contract kept intact — do NOT delete.
    """

    position_in_screen: str | None = Field(default=None, alias="screen_position")
    page_id: UUID | None = None
    is_default_screen: bool = False
    storybook_ref: str | None = None
    purpose: str | None = None
    sections: list[dict[str, Any]] = Field(default_factory=list)


class PageFull(_FullBase):
    """``page_full`` — a page plus its screens (default first, then by position).

    .. deprecated:: 2026 (composition system retired)
        The ``/pages/{slug}/full`` read route is no longer served. Model +
        matview contract kept intact — do NOT delete.
    """

    route_path: str | None = None
    purpose: str | None = None
    screens: list[dict[str, Any]] = Field(default_factory=list)


class FlowFull(_FullFlowBase):
    """``flow_full`` — a flow plus its pages, child flows, and satellites.

    .. deprecated:: 2026 (composition system retired)
        The ``/flows/{slug}/full`` read route is no longer served. Model +
        matview contract kept intact — do NOT delete.

    Uses :class:`_FullFlowBase` (no prose fields) because the underlying
    ``flows`` table doesn't carry ``when_used``/``how_behaves`` etc.

    v2.3 (migration 003): ``surface`` was dropped; ``child_flows`` was added
    as a satellite aggregation over the ``flow_flows`` junction (ordered by
    branch_label NULLS FIRST, then position). ``user_persona`` is NOT-NULL
    at the DB layer.
    """

    user_persona: str
    success_criteria: str | None = None
    design_principles: str | None = None
    anti_patterns: str | None = None
    actions_summary: dict[str, Any] | None = None
    use_cases: list[str] = Field(default_factory=list)
    pages: list[dict[str, Any]] = Field(default_factory=list)
    child_flows: list[dict[str, Any]] = Field(default_factory=list)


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


# ---------------------------------------------------------------------------
# Stories (Storybook source files served from the design-system-schema repo)
# ---------------------------------------------------------------------------


class ComponentStories(BaseModel):
    """Source code of a component's Storybook stories file.

    Returned by ``GET /components/{slug}/stories`` so the workbench can
    show the ``*.stories.tsx`` alongside the component itself. When the
    component has no ``component_path`` or the resolved stories file
    doesn't exist on disk, ``exists`` is ``False`` and ``source`` is
    empty — the endpoint still returns HTTP 200 so the UI can render an
    empty-state instead of a generic error page.
    """

    path: str
    language: Literal["tsx"] = "tsx"
    source: str = ""
    exists: bool = False


# ---------------------------------------------------------------------------
# Schema introspection (raw row + column metadata for the schema-row tab)
# ---------------------------------------------------------------------------


class SchemaColumn(BaseModel):
    """One column from a canonical block table.

    Sourced from ``information_schema.columns`` + ``pg_catalog`` so the
    workbench can render a typed inspector without re-implementing
    Postgres type parsing on the frontend.
    """

    name: str
    type: str
    nullable: bool
    is_jsonb: bool = False
    fk_to: str | None = None


class SchemaRow(BaseModel):
    """Raw canonical row + column metadata for one block.

    Returned by ``GET /{plural}/{slug}/schema-row``. ``row`` is the
    untyped JSON projection of the canonical table row (all columns,
    JSONB included). ``columns`` mirrors that row's schema so the
    frontend can pick types without round-tripping to Postgres again.
    """

    kind: Literal["component", "section", "screen", "page", "flow"]
    row: dict[str, Any]
    columns: list[SchemaColumn]
    updated_at: datetime | None = None
    version: int | None = None


# ---------------------------------------------------------------------------
# Component → token bindings (drag-to-bind junction; migration 009)
# ---------------------------------------------------------------------------


class ComponentTokenBinding(_ORMModel):
    """One ``component_tokens`` row — a single (component prop → token) binding.

    The composite primary key ``(component_id, prop_name)`` enforces one
    token per prop. Bindings denormalise ``token_family`` and
    ``token_name`` so the inspector can render labels without a second
    fetch.
    """

    component_id: UUID
    token_id: UUID
    token_family: str
    token_name: str
    prop_name: str
    created_at: datetime


# ---------------------------------------------------------------------------
# Block code (migration 007) — versioned source of truth for blocks
# ---------------------------------------------------------------------------


BlockCodeLanguage = Literal["react_tsx", "html", "css", "tailwind"]
"""Languages the block_code table accepts (mirrors the CHECK constraint
in migration 007). Adding a new language requires both an enum widening
here AND an ALTER TABLE … DROP/ADD CHECK in a follow-up migration."""


class BlockCode(_ORMModel):
    """Versioned source code for a design-system block.

    Per migration 007: one row per (target_kind, target_id, language,
    version). The ``is_current=true`` row is the renderer's source of
    truth; older versions are retained via ``parent_id`` for diff +
    restore. ``status`` reuses the standard block_status lifecycle so
    code drafts can move through the same approval flow as the blocks
    they implement.
    """

    id: UUID
    target_kind: BlockKind
    target_id: UUID
    language: BlockCodeLanguage
    source: str
    version: int
    is_current: bool
    status: BlockStatus
    parent_id: UUID | None = None
    created_by: str | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Prototype shotgun (migration 008) — runs, variants, feedback
# ---------------------------------------------------------------------------


PrototypeRunStatus = Literal["pending", "running", "completed", "failed", "cancelled"]
"""Lifecycle states of one ``prototype_runs`` row.

Defined as a ``Literal`` (not the wider ``BlockStatus``) because shotgun
runs are batch-job state, not block-publication state — the words mean
different things on each table."""


PrototypeFeedbackVote = Literal["thumbs_up", "thumbs_down"]
"""Reviewer vote on a single variant. ``None`` is also accepted at the
DB layer (the row tracks "user has seen this but hasn't voted")."""


PrototypeImageSize = Literal["1024x1024", "1024x1536", "1536x1024"]
"""Image dimensions the shotgun engine accepts.

Mirrors ``Settings.shotgun_default_image_size``. The OpenAI Images API
validates this server-side too; the closed enum here is the contract
for the public REST + MCP surfaces."""


class PrototypeRun(_ORMModel):
    """One shotgun invocation: a batch of N variant generations.

    ``model`` is free-text (not the legacy ``PrototypeModel`` enum) so
    the engine can persist OpenAI's exact image-model identifier
    (``gpt-image-2-2026-04-21``) without needing a destructive
    ``ALTER TYPE`` on prod each time the model rev's.
    """

    id: UUID
    target_kind: BlockKind
    target_id: UUID
    model: str
    count: int
    focus_prompt: str | None = None
    prompt_context: dict[str, Any] | None = None
    status: PrototypeRunStatus
    parent_run_id: UUID | None = None
    error: str | None = None
    created_by: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


class PrototypeFeedback(_ORMModel):
    """One reviewer's verdict on a single variant.

    ``UNIQUE(prototype_id, user_id)`` at the DB layer means there is at
    most one feedback row per (variant, reviewer). A subsequent vote
    upserts in place rather than appending — the audit trail comes
    from ``updated_at``, not row history.
    """

    id: UUID
    prototype_id: UUID
    user_id: str
    vote: PrototypeFeedbackVote | None = None
    rank: int | None = None
    comment: str | None = None
    created_at: datetime
    updated_at: datetime


class PrototypeRunWithVariants(PrototypeRun):
    """A run plus its image variants and per-variant feedback rows.

    The ``feedback_by_prototype`` map is the wire shape the iteration UI
    consumes: keyed by prototype UUID (stringified by the JSON encoder),
    valued by every reviewer's latest verdict on that variant.
    """

    variants: list[Prototype] = Field(default_factory=list)
    feedback_by_prototype: dict[UUID, list[PrototypeFeedback]] = Field(default_factory=dict)
