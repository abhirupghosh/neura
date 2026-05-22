"""Input models for the design-system MCP write tools.

These are the **public contract** of the write surface — every ``create_*``
and ``add_*`` MCP tool takes one of these as its argument schema. They
ship through ``list_block_schemas`` so designer agents can introspect
the required-vs-optional shape of each kind before they call a writer.

Design rules (mirror the read-path conventions):

- ``from __future__ import annotations`` everywhere.
- Slugs are kebab-case (``^[a-z0-9]+(-[a-z0-9]+)*$``), capped at 64 chars.
- Prose fields (``when_used`` / ``how_behaves`` / ``interactions`` /
  ``information``) are required for block creates that have them; the
  shape mirrors the ``_BlockBase`` Pydantic split.
- Foreign keys come in as **slugs**, not UUIDs — the writer resolves
  them. This keeps the tool surface human-friendly: agents don't have
  to maintain a slug→UUID cache.
- ``status`` is intentionally NOT on any input model. Every MCP create
  is forced to ``draft``; human approval lives in the UI. The auth
  guard in :mod:`neura.design_system.writers` enforces this — input
  models simply never expose the field.

Per-field constraints (length floors / ceilings) are deliberately
permissive on the lower bound (>=20 chars for prose, >=1 for slugs)
because we want agents to draft fast and iterate. The upper bounds
(4000 chars for prose) protect the DB from runaway pasted-in payloads.
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from neura.design_system.models import (
    ActionKind,
    BlockKind,
    BlockStatus,
    ComponentCategory,
    SequenceSignal,
    ShellArea,
    TokenFamily,
)

# ---------------------------------------------------------------------------
# Field-level constants
# ---------------------------------------------------------------------------

SLUG_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"
"""Kebab-case slug: lowercase letters/digits separated by single hyphens.

No leading/trailing hyphens; no double hyphens; no underscores or
uppercase. Slug uniqueness is enforced at the DB layer (unique index);
the regex is purely surface-level (a typo before round-trip)."""

SLUG_MAX_LEN = 64

PROSE_MIN_LEN = 20
PROSE_MAX_LEN = 4000


def _strip(v: str) -> str:
    """Trim whitespace; used by the prose validators below."""
    return v.strip()


# ---------------------------------------------------------------------------
# Bases
# ---------------------------------------------------------------------------


class _InputBase(BaseModel):
    """Shared model_config — strict by default.

    ``extra="forbid"`` means any unexpected field is a validation error.
    That's the right call for write inputs: typos like ``status="approved"``
    would otherwise be silently dropped. The writer's own audit check
    *also* rejects an explicit ``status``, but stopping it here means the
    Pydantic JSON-Schema surfaced via ``list_block_schemas`` advertises
    exactly the fields the writer accepts.
    """

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        populate_by_name=True,
    )


class _SlugMixin(_InputBase):
    """Carries the common ``slug`` field used by every block create."""

    slug: str = Field(
        ...,
        min_length=1,
        max_length=SLUG_MAX_LEN,
        pattern=SLUG_PATTERN,
        description="Kebab-case identifier, unique within the table.",
    )


class _ProseMixin(BaseModel):
    """The four agent-facing prose fields shared by component/section/screen/page.

    Lives as a mixin (not on ``_BlockCreateBase``) so :class:`SectionCreate`
    can inherit it independently of :class:`ComponentCreate` without
    multiple-inheritance gymnastics. Each field is stripped and
    length-checked; an empty/short input fails validation with a clear
    message that an agent can self-correct on.
    """

    when_used: str = Field(
        ...,
        min_length=PROSE_MIN_LEN,
        max_length=PROSE_MAX_LEN,
        description="When to reach for this block; the UX problem it solves.",
    )
    how_behaves: str = Field(
        ...,
        min_length=PROSE_MIN_LEN,
        max_length=PROSE_MAX_LEN,
        description="Visual / state behaviour (hover, focus, loading, disabled).",
    )
    interactions: str = Field(
        ...,
        min_length=PROSE_MIN_LEN,
        max_length=PROSE_MAX_LEN,
        description="Keyboard model, ARIA roles, touch targets.",
    )
    information: str = Field(
        ...,
        min_length=PROSE_MIN_LEN,
        max_length=PROSE_MAX_LEN,
        description="What data this block accepts or displays.",
    )

    @field_validator("when_used", "how_behaves", "interactions", "information")
    @classmethod
    def _trim_prose(cls, v: str) -> str:
        return _strip(v)


# ---------------------------------------------------------------------------
# Block creates
# ---------------------------------------------------------------------------


class ComponentCreate(_SlugMixin, _ProseMixin):
    """Args for the ``create_component`` MCP tool.

    Required: ``slug``, ``name``, the four prose fields.
    Optional: category / tags / storybook / component_path / props_schema /
    default_props / description.
    """

    name: str = Field(..., min_length=1, max_length=200)
    category: ComponentCategory | None = None
    tags: list[str] = Field(default_factory=list, max_length=50)
    storybook_ref: str | None = Field(default=None, max_length=512)
    component_path: str | None = Field(default=None, max_length=512)
    props_schema: dict[str, Any] | None = None
    default_props: dict[str, Any] | None = None
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class SectionCreate(_SlugMixin, _ProseMixin):
    """Args for the ``create_section`` MCP tool.

    ``parent_section_slug`` is a slug, not a UUID — the writer resolves it.

    Sub-section composition. When a section is created with
    ``parent_section_slug`` set, it joins the parent's child stream at
    ``position`` (required for sub-sections, rejected otherwise — see
    the DB-level CHECK constraint ``sections_subsection_position_required``).
    ``slot_name`` and ``config_override`` mirror the same-named columns
    on ``section_components`` / ``screen_sections`` and ride the parent
    renderer's interleaved layout.
    """

    name: str = Field(..., min_length=1, max_length=200)
    shell_area: ShellArea | None = None
    layout_config: dict[str, Any] | None = None
    parent_section_slug: str | None = Field(
        default=None, max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN
    )
    position: int | None = Field(default=None, ge=1)
    slot_name: str | None = Field(default=None, max_length=200)
    config_override: dict[str, Any] | None = None
    storybook_ref: str | None = Field(default=None, max_length=512)
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class ScreenCreate(_SlugMixin, _ProseMixin):
    """Args for the ``create_screen`` MCP tool.

    ``page_slug`` is a slug, not a UUID — the writer resolves it.
    """

    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    page_slug: str | None = Field(default=None, max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    position_in_screen: str | None = Field(default=None, max_length=64)
    is_default_screen: bool = False
    purpose: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    storybook_ref: str | None = Field(default=None, max_length=512)


class PageCreate(_SlugMixin, _ProseMixin):
    """Args for the ``create_page`` MCP tool."""

    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    route_path: str | None = Field(default=None, max_length=512)
    purpose: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class FlowCreate(_SlugMixin):
    """Args for the ``create_flow`` MCP tool.

    Flows lack the four prose fields in the live schema; they instead
    carry user_persona / success_criteria / etc. See
    :class:`neura.design_system.models.Flow` for the rationale.

    Post-v2.3: the ``surface`` column has been dropped from ``flows``;
    flow scoping now lives on the parent flow via ``flow_flows``. The
    ``user_persona`` column is NOT-NULL in the live DB, so it's required
    on this input too — the writer would otherwise raise a 23502 that
    no agent can self-correct without re-reading the schema.
    """

    name: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN)
    user_persona: str = Field(..., min_length=1, max_length=PROSE_MAX_LEN)
    success_criteria: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    design_principles: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    anti_patterns: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    use_cases: list[str] = Field(default_factory=list, max_length=50)
    actions_summary: dict[str, Any] | None = None


class SequenceCreate(_SlugMixin):
    """Args for the ``create_sequence`` MCP tool.

    Sequences sit alongside the hierarchy as a sixth lens; they reference
    the block where they start/end via (kind, slug) pairs. The writer
    resolves each slug to a UUID and stores ``starts_on_id`` /
    ``ends_on_id``.
    """

    name: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN)
    user_goal: str = Field(..., min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN)
    when_used: str = Field(..., min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN)
    feature_area: str | None = Field(default=None, max_length=200)
    starts_on_kind: str | None = None
    starts_on_slug: str | None = Field(default=None, max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    ends_on_kind: str | None = None
    ends_on_slug: str | None = Field(default=None, max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    preconditions: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    expected_outcome: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    emits_signals: list[SequenceSignal] = Field(default_factory=list, max_length=10)


class TokenCreate(_InputBase):
    """Args for the ``create_token`` MCP tool.

    Tokens are NOT slug-keyed — they use ``(family, name)`` for uniqueness.
    The ``value`` JSONB shape is family-specific; the writer does not
    validate the shape (per AGENT_DB_GUIDE §1.1, that lives in the
    consumer, not in the seeder).
    """

    family: TokenFamily
    name: str = Field(..., min_length=1, max_length=200)
    value: dict[str, Any] = Field(..., description="Family-specific value (see schema §14).")
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    usage_notes: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    alias_of: UUID | None = None


class ActionCreate(_InputBase):
    """Args for the ``create_action`` MCP tool.

    Actions are the structured event vocabulary referenced by
    ``sequence_steps.action_id`` and ``state_transitions.action_id`` (per
    schema_v2 §11). They attach polymorphically to any block via
    ``(owner_kind, owner_slug)`` — the writer resolves the slug to the
    block's UUID for ``owner_id``.

    Actions are NOT slug-keyed (the live table has no ``slug`` column).
    The closest thing to a natural key is ``(owner_kind, owner_id, name)``,
    so the writer enforces uniqueness on that composite to keep
    ``find_action(owner, name)`` stable for seed-and-resolve flows.
    """

    owner_kind: BlockKind = Field(
        ...,
        description="One of: flow / page / screen / section / component / sequence.",
    )
    owner_slug: str = Field(
        ...,
        max_length=SLUG_MAX_LEN,
        pattern=SLUG_PATTERN,
        description="Slug of the block this action attaches to.",
    )
    name: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="Short identifier, e.g. 'submit_reply' or 'open_drawer'.",
    )
    kind: ActionKind = Field(
        ...,
        description="One of: click / submit / change / navigate / shortcut.",
    )
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    event_name: str | None = Field(
        default=None,
        max_length=200,
        description="The structured event emitted, e.g. 'ticket.submitted'.",
    )
    destination_screen_slug: str | None = Field(
        default=None,
        max_length=SLUG_MAX_LEN,
        pattern=SLUG_PATTERN,
        description="Slug of the screen this action navigates to (if any).",
    )
    destination_page_slug: str | None = Field(
        default=None,
        max_length=SLUG_MAX_LEN,
        pattern=SLUG_PATTERN,
        description="Slug of the page this action navigates to (if any).",
    )
    payload_schema: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Link table creates
# ---------------------------------------------------------------------------


class SectionComponentAdd(_InputBase):
    """Args for the ``add_section_component`` MCP tool.

    Wires a component into a section at a given position. Density is
    enforced by the writer: positions run 1..N within a parent, no gaps.
    """

    section_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    component_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    position: int = Field(..., ge=1)
    slot_name: str | None = Field(default=None, max_length=200)
    props_override: dict[str, Any] | None = None


class ScreenSectionAdd(_InputBase):
    """Args for the ``add_screen_section`` MCP tool."""

    screen_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    section_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    position: int = Field(..., ge=1)
    slot_name: str | None = Field(default=None, max_length=200)
    props_override: dict[str, Any] | None = None


class FlowPageAdd(_InputBase):
    """Args for the ``add_flow_page`` MCP tool.

    The live ``flow_pages`` table doesn't carry separate ``transition_kind``
    / ``transition_params`` columns — both fold into a single
    ``transitions`` JSONB column. We expose the conceptual fields on the
    input model for clarity, and the writer composes them into the JSONB
    blob.

    ``is_entry`` / ``is_exit`` are exposed so designer agents can mark a
    page as a flow's entry or exit point at link time; the live schema
    already carries the columns.
    """

    flow_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    page_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    position: int = Field(..., ge=1)
    is_entry: bool = False
    is_exit: bool = False
    transition_kind: str | None = Field(default=None, max_length=200)
    transition_params: dict[str, Any] | None = None


class FlowFlowAdd(_InputBase):
    """Args for the ``add_flow_flow`` MCP tool.

    Wires a child flow under a parent flow in the ``flow_flows`` junction
    (introduced by migration 003). ``branch_label`` distinguishes parallel
    branches under the same parent (e.g. the "happy path" branch vs the
    "escalation" branch), so the unique key is
    ``(parent_id, branch_label, position)`` rather than the usual
    ``(parent_id, position)``. The writer enforces dense 1..N positions
    within a ``(parent, branch_label)`` bucket — gaps still raise
    ``position_not_dense``.
    """

    parent_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    child_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    branch_label: str | None = Field(default=None, max_length=200)
    position: int = Field(..., ge=1)

    @model_validator(mode="after")
    def _reject_self_parent(self) -> FlowFlowAdd:
        """A flow cannot be its own child — that would be a 1-cycle in the
        flow-nesting graph and create an infinite ``flow_full`` expansion.
        """
        if self.parent_slug == self.child_slug:
            raise ValueError("parent_slug and child_slug must differ; a flow cannot nest itself.")
        return self


class SequenceStepAdd(_InputBase):
    """Args for the ``add_sequence_step`` MCP tool.

    Sequence steps form a tree: ``parent_step_id`` self-references. We
    accept it as UUID directly because steps are internal to a sequence
    and the agent already has the parent's ID from the response of a
    prior ``add_sequence_step`` call.

    ``on_kind`` + ``on_id`` are the block the step targets — same
    polymorphic discriminator used by satellite tables.
    """

    sequence_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    parent_step_id: UUID | None = None
    position: int = Field(..., ge=1)
    action_id: UUID
    on_kind: str = Field(..., description="One of: flow / page / screen / section / component.")
    on_id: UUID
    precondition_state_id: UUID | None = None
    postcondition_state_id: UUID | None = None
    branch_label: str | None = Field(default=None, max_length=200)
    branch_condition: dict[str, Any] | None = None
    emits_signal: SequenceSignal | None = None
    input_example: dict[str, Any] | None = None
    notes: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


# ---------------------------------------------------------------------------
# Block code (migration 007)
# ---------------------------------------------------------------------------


# 200_000 chars is enough for a multi-file React component or a full page
# of templated HTML — comfortably above what designer agents emit today
# (~20k chars) but bounded so a runaway paste can't blow up the row.
BLOCK_CODE_MAX_LEN = 200_000


class ShotgunLaunchInput(BaseModel):
    """Body for ``POST /design-system/{kind}/{slug}/shotgun``.

    Launches a prototype-shotgun run for the named block. ``count``
    follows the DB CHECK constraint (1..12). ``image_size`` is optional;
    when absent, the engine falls back to
    ``Settings.shotgun_default_image_size``. ``parent_run_id`` is the
    "regenerate with feedback" hook — the engine threads it onto the
    new row so the lineage is queryable.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    count: int = Field(default=5, ge=1, le=12)
    focus_prompt: str | None = Field(default=None, max_length=2000)
    parent_run_id: UUID | None = None
    image_size: str | None = Field(
        default=None,
        description="One of 1024x1024, 1024x1536, 1536x1024.",
    )

    @field_validator("image_size")
    @classmethod
    def _validate_image_size(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if v not in ("1024x1024", "1024x1536", "1536x1024"):
            raise ValueError("image_size must be one of 1024x1024, 1024x1536, 1536x1024.")
        return v


class PrototypeFeedbackInput(BaseModel):
    """Body for ``POST /design-system/prototypes/{id}/feedback``.

    All three fields are optional so the UI can persist partial
    verdicts: a vote without a rank, a comment without a vote, etc. The
    upsert key is ``(prototype_id, user_id)`` so a subsequent call from
    the same user overwrites the prior row rather than appending.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    vote: str | None = Field(default=None)
    rank: int | None = Field(default=None, ge=1, le=100)
    comment: str | None = Field(default=None, max_length=4000)

    @field_validator("vote")
    @classmethod
    def _validate_vote(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        if v not in ("thumbs_up", "thumbs_down"):
            raise ValueError("vote must be one of thumbs_up, thumbs_down, or null.")
        return v


class PrototypePromoteInput(BaseModel):
    """Body for ``PATCH /design-system/prototypes/{id}``.

    Today the only mutation supported on the prototypes table from the
    web tier is "flip this row to canonical". Modeling the body as a
    discriminated payload (rather than a bare boolean) leaves room for
    future fields (rename, soft-delete) without breaking the wire.

    Set ``is_live_rendition: true`` to promote the row to canonical for
    its ``(target_kind, target_id)`` — the previous canonical (if any)
    is demoted inside the same transaction.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    is_live_rendition: bool = Field(
        ...,
        description=(
            "Must be true. Demoting via this route is not supported — the "
            "writer always swaps so exactly one row is canonical per block."
        ),
    )

    @field_validator("is_live_rendition")
    @classmethod
    def _must_be_true(cls, v: bool) -> bool:
        if v is not True:
            raise ValueError("is_live_rendition must be true; the route only supports promotion.")
        return v


class BlockCodeWriteInput(BaseModel):
    """Body for ``PUT /design-system/{kind}/{slug}/code/{language}``.

    Each PUT creates a new version of the (block, language) code: the
    prior current row is flipped to ``is_current=false`` and a new row
    lands with ``is_current=true``, ``parent_id`` pointing at the prior
    version. ``status`` defaults to ``"draft"`` to match every other
    write entry point — approval stays a human UI action.

    The language is in the URL, not the body, so the route shape mirrors
    the read side (``GET .../code/{language}``).
    """

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=False,  # source code keeps its leading/trailing whitespace
        populate_by_name=True,
    )

    source: str = Field(
        ...,
        min_length=1,
        max_length=BLOCK_CODE_MAX_LEN,
        description="Raw source code — never empty.",
    )
    status: BlockStatus = "draft"


# ---------------------------------------------------------------------------
# Public registry — name → model class
# ---------------------------------------------------------------------------


# Kind → input class for block creates. Keyed by the conceptual block
# kind (singular noun) so the ``list_block_schemas(kind=…)`` lookup
# is intuitive: ``list_block_schemas("component")`` returns the
# ``ComponentCreate`` schema.
BLOCK_CREATE_INPUTS: dict[str, type[BaseModel]] = {
    "component": ComponentCreate,
    "section": SectionCreate,
    "screen": ScreenCreate,
    "page": PageCreate,
    "flow": FlowCreate,
    "sequence": SequenceCreate,
    "token": TokenCreate,
    "action": ActionCreate,
}

# Link-table create inputs. Keyed by the junction's conceptual name so
# the schema-introspection tool can advertise all 12 inputs in one go.
LINK_CREATE_INPUTS: dict[str, type[BaseModel]] = {
    "section_component": SectionComponentAdd,
    "screen_section": ScreenSectionAdd,
    "flow_page": FlowPageAdd,
    "flow_flow": FlowFlowAdd,
    "sequence_step": SequenceStepAdd,
}


# Combined view consumed by ``list_block_schemas`` (block + link tables).
ALL_CREATE_INPUTS: dict[str, type[BaseModel]] = {
    **BLOCK_CREATE_INPUTS,
    **LINK_CREATE_INPUTS,
}


# ---------------------------------------------------------------------------
# REST write inputs (phase 9)
#
# These are the bodies used by ``POST/PATCH/DELETE /api/design-system/...``
# and stand in addition to the MCP-side ``*Create`` / ``*Add`` models above.
#
# Why a separate hierarchy:
#
# - REST creates accept ``status`` so a designer agent can ship a row at
#   ``proposed`` immediately (the MCP surface deliberately omits the field
#   to force ``draft``).
# - REST creates accept ``description`` and the four prose fields by name
#   (mirroring the schema columns 1:1) so the frontend can post the same
#   shape the read API returns.
# - PATCH inputs make every field optional and use ``model_dump(exclude_unset=True)``
#   in the writer so only the keys present in the body get touched.
# ---------------------------------------------------------------------------


class _RestBlockCreateBase(_SlugMixin):
    """Shared base for REST block creates.

    All five kinds (component/section/screen/page/flow) carry ``slug``,
    ``name``, and an optional ``status``. The four prose fields and any
    kind-specific columns live on the per-kind subclass below.
    """

    name: str = Field(..., min_length=1, max_length=200)
    status: BlockStatus = "draft"


class _RestProseMixin(BaseModel):
    """The four prose fields, required for component/section/screen/page.

    Same min/max bounds as :class:`_ProseMixin` so the REST and MCP
    surfaces share validation rules — a value that passes one passes
    the other.
    """

    when_used: str = Field(..., min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN)
    how_behaves: str = Field(..., min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN)
    interactions: str = Field(..., min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN)
    information: str = Field(..., min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN)

    @field_validator("when_used", "how_behaves", "interactions", "information")
    @classmethod
    def _trim_rest_prose(cls, v: str) -> str:
        return _strip(v)


class ComponentCreateInput(_RestBlockCreateBase, _RestProseMixin):
    """Body for ``POST /api/design-system/components``."""

    category: ComponentCategory | None = None
    tags: list[str] = Field(default_factory=list, max_length=50)
    storybook_ref: str | None = Field(default=None, max_length=512)
    component_path: str | None = Field(default=None, max_length=512)
    props_schema: dict[str, Any] | None = None
    default_props: dict[str, Any] | None = None
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class SectionCreateInput(_RestBlockCreateBase, _RestProseMixin):
    """Body for ``POST /api/design-system/sections``.

    See :class:`SectionCreate` for the sub-section composition fields
    (``position``, ``slot_name``, ``config_override``).
    """

    shell_area: ShellArea | None = None
    layout_config: dict[str, Any] | None = None
    parent_section_slug: str | None = Field(
        default=None, max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN
    )
    position: int | None = Field(default=None, ge=1)
    slot_name: str | None = Field(default=None, max_length=200)
    config_override: dict[str, Any] | None = None
    storybook_ref: str | None = Field(default=None, max_length=512)
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class ScreenCreateInput(_RestBlockCreateBase, _RestProseMixin):
    """Body for ``POST /api/design-system/screens``."""

    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    page_slug: str | None = Field(default=None, max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    position_in_screen: str | None = Field(default=None, max_length=64)
    is_default_screen: bool = False
    purpose: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    storybook_ref: str | None = Field(default=None, max_length=512)


class PageCreateInput(_RestBlockCreateBase, _RestProseMixin):
    """Body for ``POST /api/design-system/pages``."""

    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    route_path: str | None = Field(default=None, max_length=512)
    purpose: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class FlowCreateInput(_RestBlockCreateBase):
    """Body for ``POST /api/design-system/flows``.

    Flows do not carry the four prose fields. ``user_persona`` is NOT-NULL
    in the live schema, so it's required here too.
    """

    description: str = Field(..., min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN)
    user_persona: str = Field(..., min_length=1, max_length=PROSE_MAX_LEN)
    success_criteria: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    design_principles: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    anti_patterns: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    use_cases: list[str] = Field(default_factory=list, max_length=50)
    actions_summary: dict[str, Any] | None = None


# --- PATCH inputs ---------------------------------------------------------
#
# Every field is optional; the writer uses ``model_dump(exclude_unset=True)``
# to build a SET clause that touches only the keys present in the body.
# ``model_config = ConfigDict(extra="forbid")`` (inherited from
# :class:`_InputBase`) catches typos at the wire boundary.


class _RestProsePatchMixin(BaseModel):
    """Optional prose fields for PATCH — same bounds as the create mixin."""

    when_used: str | None = Field(default=None, min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN)
    how_behaves: str | None = Field(
        default=None, min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN
    )
    interactions: str | None = Field(
        default=None, min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN
    )
    information: str | None = Field(
        default=None, min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN
    )

    @field_validator("when_used", "how_behaves", "interactions", "information")
    @classmethod
    def _trim_rest_prose_patch(cls, v: str | None) -> str | None:
        return _strip(v) if v is not None else None


class _RestBlockPatchBase(_InputBase):
    """Shared optional fields across every PATCH variant."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    status: BlockStatus | None = None


class ComponentPatchInput(_RestBlockPatchBase, _RestProsePatchMixin):
    """Body for ``PATCH /api/design-system/components/{slug}``."""

    category: ComponentCategory | None = None
    tags: list[str] | None = Field(default=None, max_length=50)
    storybook_ref: str | None = Field(default=None, max_length=512)
    component_path: str | None = Field(default=None, max_length=512)
    props_schema: dict[str, Any] | None = None
    default_props: dict[str, Any] | None = None
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class SectionPatchInput(_RestBlockPatchBase, _RestProsePatchMixin):
    """Body for ``PATCH /api/design-system/sections/{slug}``.

    Sub-section composition fields (``parent_section_slug``, ``position``,
    ``slot_name``, ``config_override``) can be patched here too.
    Re-parenting a section sets / clears these together. The DB CHECK
    ``sections_subsection_position_required`` keeps them coherent: a
    section either has ``parent_section_id IS NOT NULL`` AND
    ``position IS NOT NULL``, or both are NULL.
    """

    shell_area: ShellArea | None = None
    layout_config: dict[str, Any] | None = None
    parent_section_slug: str | None = Field(
        default=None, max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN
    )
    position: int | None = Field(default=None, ge=1)
    slot_name: str | None = Field(default=None, max_length=200)
    config_override: dict[str, Any] | None = None
    storybook_ref: str | None = Field(default=None, max_length=512)
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class ScreenPatchInput(_RestBlockPatchBase, _RestProsePatchMixin):
    """Body for ``PATCH /api/design-system/screens/{slug}``."""

    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    position_in_screen: str | None = Field(default=None, max_length=64)
    is_default_screen: bool | None = None
    purpose: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    storybook_ref: str | None = Field(default=None, max_length=512)


class PagePatchInput(_RestBlockPatchBase, _RestProsePatchMixin):
    """Body for ``PATCH /api/design-system/pages/{slug}``."""

    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    route_path: str | None = Field(default=None, max_length=512)
    purpose: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class FlowPatchInput(_RestBlockPatchBase):
    """Body for ``PATCH /api/design-system/flows/{slug}``.

    Flows lack the four prose fields, so :class:`_RestProsePatchMixin` is
    not mixed in — fields here mirror :class:`FlowCreateInput` instead.
    """

    description: str | None = Field(
        default=None, min_length=PROSE_MIN_LEN, max_length=PROSE_MAX_LEN
    )
    user_persona: str | None = Field(default=None, min_length=1, max_length=PROSE_MAX_LEN)
    success_criteria: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    design_principles: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    anti_patterns: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    use_cases: list[str] | None = Field(default=None, max_length=50)
    actions_summary: dict[str, Any] | None = None


# --- Tokens ---------------------------------------------------------------


class TokenCreateInput(_InputBase):
    """Body for ``POST /api/design-system/tokens``."""

    family: TokenFamily
    name: str = Field(..., min_length=1, max_length=200)
    value: dict[str, Any] = Field(..., description="Family-specific JSONB value.")
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class TokenPatchInput(_InputBase):
    """Body for ``PATCH /api/design-system/tokens/{token_id}``.

    Tokens lack a ``status`` workflow in the live schema (per AGENT_DB_GUIDE
    §14 they're an append-only registry); patch is restricted to mutable
    metadata only.
    """

    value: dict[str, Any] | None = None
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    usage_notes: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class ComponentTokenBindInput(_InputBase):
    """Body for ``PUT /api/design-system/components/{slug}/tokens/{prop_name}``.

    The path carries the component slug and the prop name; the body
    carries only the token id we're binding to. Drag-to-bind in the
    Inspector hits this endpoint with the same token_id on every drop
    — the writer UPSERTs onto the composite (component_id, prop_name)
    key so repeated calls are idempotent.
    """

    token_id: UUID


# --- Junction inputs ------------------------------------------------------


class SectionComponentCreateInput(_InputBase):
    """Body for ``POST /api/design-system/sections/{section_slug}/components``.

    ``position`` is optional — when omitted the writer appends at the end
    (``max(position) + 1`` for the parent). This matches the REST spec's
    "no position → end of list" idiom while keeping MCP's stricter
    :class:`SectionComponentAdd` (position required) unchanged.
    """

    component_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    position: int | None = Field(default=None, ge=1)
    slot_name: str | None = Field(default=None, max_length=200)
    props_override: dict[str, Any] | None = None
    agent_notes: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class SectionComponentPatchInput(_InputBase):
    """Body for ``PATCH /api/design-system/section-components/{junction_id}``.

    The writer rewrites every field present in ``model_dump(exclude_unset=True)``.
    Moving a junction's ``position`` runs the density check against the
    *new* slot the same way :class:`SectionComponentWriter.create` does.
    """

    position: int | None = Field(default=None, ge=1)
    slot_name: str | None = Field(default=None, max_length=200)
    props_override: dict[str, Any] | None = None
    agent_notes: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class ScreenSectionCreateInput(_InputBase):
    """Body for ``POST /api/design-system/screens/{screen_slug}/sections``."""

    section_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    position: int | None = Field(default=None, ge=1)
    slot_name: str | None = Field(default=None, max_length=200)
    props_override: dict[str, Any] | None = None


class ScreenSectionPatchInput(_InputBase):
    """Body for ``PATCH /api/design-system/screen-sections/{junction_id}``."""

    position: int | None = Field(default=None, ge=1)
    slot_name: str | None = Field(default=None, max_length=200)
    props_override: dict[str, Any] | None = None


class FlowPageCreateInput(_InputBase):
    """Body for ``POST /api/design-system/flows/{flow_slug}/pages``."""

    page_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    position: int | None = Field(default=None, ge=1)
    is_entry: bool = False
    is_exit: bool = False
    transition_kind: str | None = Field(default=None, max_length=200)
    transition_params: dict[str, Any] | None = None


class FlowPagePatchInput(_InputBase):
    """Body for ``PATCH /api/design-system/flow-pages/{junction_id}``."""

    position: int | None = Field(default=None, ge=1)
    is_entry: bool | None = None
    is_exit: bool | None = None
    transition_kind: str | None = Field(default=None, max_length=200)
    transition_params: dict[str, Any] | None = None


class FlowFlowCreateInput(_InputBase):
    """Body for ``POST /api/design-system/flows/{flow_slug}/flows``.

    ``flow_slug`` in the URL is the **parent** slug; ``child_slug`` is in
    the body. ``branch_label`` distinguishes parallel branches so density
    is per ``(parent, branch_label)`` rather than per parent.
    """

    child_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    branch_label: str | None = Field(default=None, max_length=200)
    position: int | None = Field(default=None, ge=1)


class FlowFlowPatchInput(_InputBase):
    """Body for ``PATCH /api/design-system/flow-flows/{junction_id}``."""

    position: int | None = Field(default=None, ge=1)
    branch_label: str | None = Field(default=None, max_length=200)


# ---------------------------------------------------------------------------
# Batch composition: set_children
# ---------------------------------------------------------------------------
#
# These power the unified :class:`SetChildrenInput` / ``set_children`` MCP
# tool. The mental model is "describe the desired children, the server
# computes the diff": each child carries the natural-key handle (its slug
# for block-shaped children) plus any per-junction config. Order in the
# list IS the desired position (1..N maps to index 0..N-1 plus 1).
#
# Why per-kind ``*ChildSpec`` instead of one big union: each junction
# table carries a slightly different shape (``section_components`` adds
# ``agent_notes``; ``flow_pages`` carries ``is_entry``/``is_exit`` +
# transitions; ``flow_flows`` carries ``branch_label``). A single shape
# would either over-permit fields irrelevant to the chosen pair or under-
# constrain by accepting ``extra="allow"``. Per-kind specs keep the JSON
# Schema surfaced via ``list_block_schemas``-style introspection tight.


class _BaseChildSpec(_InputBase):
    """Shared shape for every child in a :class:`SetChildrenInput` payload.

    The ``slug`` field is the natural-key handle the diff matches on: a
    child with the same slug as an existing junction row is treated as an
    update; a child with a new slug is an insert; an existing row whose
    slug doesn't appear in the input is removed. Slugs are the **child
    block's** slug, not the junction row's UUID.
    """

    slug: str = Field(
        ...,
        max_length=SLUG_MAX_LEN,
        pattern=SLUG_PATTERN,
        description="Slug of the child block (component, section, page, or flow).",
    )


class SectionComponentChildSpec(_BaseChildSpec):
    """A component-in-section child for ``set_children(parent_kind='section', ...)``."""

    slot_name: str | None = Field(default=None, max_length=200)
    props_override: dict[str, Any] | None = None
    agent_notes: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class ScreenSectionChildSpec(_BaseChildSpec):
    """A section-in-screen child for ``set_children(parent_kind='screen', ...)``."""

    slot_name: str | None = Field(default=None, max_length=200)
    props_override: dict[str, Any] | None = None


class FlowPageChildSpec(_BaseChildSpec):
    """A page-in-flow child for ``set_children(parent_kind='flow', child_kind='page', ...)``."""

    is_entry: bool = False
    is_exit: bool = False
    transition_kind: str | None = Field(default=None, max_length=200)
    transition_params: dict[str, Any] | None = None


class FlowFlowChildSpec(_BaseChildSpec):
    """A flow-in-flow child for ``set_children(parent_kind='flow', child_kind='flow', ...)``.

    ``branch_label`` partitions density per-branch; calls that mix branch
    labels under the same parent reconcile *one* branch at a time — pass
    ``branch_label`` consistently across every child in the payload.
    """

    branch_label: str | None = Field(default=None, max_length=200)


# Public mapping consumed by the MCP tool layer to pick the right spec for
# a given ``(parent_kind, child_kind)`` pair. Kept in one place so the
# tool, writer, and tests agree on the supported pairs.
SET_CHILDREN_CHILD_SPECS: dict[tuple[str, str], type[BaseModel]] = {
    ("section", "component"): SectionComponentChildSpec,
    ("screen", "section"): ScreenSectionChildSpec,
    ("flow", "page"): FlowPageChildSpec,
    ("flow", "flow"): FlowFlowChildSpec,
}


class SetChildrenInput(_InputBase):
    """Args for the ``set_children`` MCP tool.

    The caller describes the **desired** child list for one parent block;
    the server computes the diff against the current list and applies
    inserts / updates / deletes atomically in a single transaction.

    Match key: every child's ``slug``. A child with a slug that already
    appears under the parent is treated as an update (slot_name /
    props_override / branch_label / etc. may change). A child with a slug
    not currently linked is inserted. An existing junction whose child
    slug doesn't appear in ``children`` is removed. Positions are
    rewritten 1..N to match the input order in the same transaction.

    Supported ``(parent_kind, child_kind)`` pairs:

    - ``("section", "component")`` → ``section_components``
    - ``("screen", "section")`` → ``screen_sections``
    - ``("flow", "page")`` → ``flow_pages``
    - ``("flow", "flow")`` → ``flow_flows`` (set ``branch_label`` per child)

    **Not supported:** ``("page", "screen")`` — screens point at pages via
    a FK on the child (``screens.page_id``), not a junction; use
    ``add_screen`` with ``page_slug`` or the REST PATCH. ``("sequence",
    "sequence_step")`` — sequence steps are tree-shaped; use the
    per-step ``add_sequence_step`` / ``remove_sequence_step`` tools.

    Empty ``children`` is a legal payload — it removes every existing
    link under the parent. Use ``dry_run=True`` to preview the diff
    without writing.
    """

    parent_kind: Literal["section", "screen", "flow"] = Field(
        ...,
        description="One of: 'section', 'screen', 'flow'.",
    )
    parent_slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    child_kind: Literal["component", "section", "page", "flow"] = Field(
        ...,
        description="One of: 'component', 'section', 'page', 'flow'.",
    )
    children: list[dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "Desired child list. Order is the desired 1..N position. Each "
            "entry's shape depends on (parent_kind, child_kind): see the "
            "tool docstring for the full schema per pair."
        ),
    )
    dry_run: bool = Field(
        default=False,
        description="When true, compute the diff but skip the writes. The "
        "result still reports `added` / `updated` / `removed` shapes the "
        "writer *would* produce.",
    )

    @model_validator(mode="after")
    def _validate_pair(self) -> SetChildrenInput:
        """Reject unsupported ``(parent_kind, child_kind)`` pairs early."""
        key = (str(self.parent_kind), str(self.child_kind))
        if key not in SET_CHILDREN_CHILD_SPECS:
            supported = sorted(SET_CHILDREN_CHILD_SPECS.keys())
            raise ValueError(
                f"set_children: unsupported (parent_kind={self.parent_kind!r}, "
                f"child_kind={self.child_kind!r}) pair. Supported pairs: "
                f"{supported}. For page→screen, use create_screen with "
                f"page_slug or REST PATCH /screens/{{slug}}. For "
                f"sequence→sequence_step, use add_sequence_step / "
                f"remove_sequence_step (tree-shaped)."
            )
        return self


class JunctionReorderInput(_InputBase):
    """Body for the ``/reorder`` batch endpoint on every junction.

    ``ordered_junction_ids`` is the new top-to-bottom order; the writer
    sets each row's ``position`` to its index in the list (1-based) in a
    single transaction. Missing IDs (rows that exist for this parent but
    aren't in the list) are rejected with ``incomplete_reorder``; extra
    IDs (rows that don't belong to this parent) are rejected with
    ``foreign_junction_id``.
    """

    ordered_junction_ids: list[UUID] = Field(..., min_length=1)


# Re-exported for the writer / router so callers can import from one place.
REST_BLOCK_CREATE_INPUTS: dict[str, type[BaseModel]] = {
    "components": ComponentCreateInput,
    "sections": SectionCreateInput,
    "screens": ScreenCreateInput,
    "pages": PageCreateInput,
    "flows": FlowCreateInput,
}

REST_BLOCK_PATCH_INPUTS: dict[str, type[BaseModel]] = {
    "components": ComponentPatchInput,
    "sections": SectionPatchInput,
    "screens": ScreenPatchInput,
    "pages": PagePatchInput,
    "flows": FlowPatchInput,
}


# ---------------------------------------------------------------------------
# Token update (NEURA-558)
# ---------------------------------------------------------------------------


class TokenUpdate(_InputBase):
    """Args for the ``update_token`` MCP tool.

    Mirrors the REST ``PATCH /api/design-system/tokens/{token_id}`` body but
    targets the token by its **natural key** ``(family, name)`` rather than
    a UUID — every other write tool in the MCP surface accepts natural keys
    (slugs / family-name pairs), and tokens are no exception.

    The ``patch`` field is a sub-object: every key inside is optional, and
    only the keys present are written. An empty patch raises
    ``empty_patch`` (HTTP 422 equivalent) at the writer because there is
    nothing to do — surfacing the error helps designer agents notice when
    their templating dropped fields silently.

    Why no ``id`` field: keeping the surface to one shape avoids the dual
    code path (UUID *or* natural key) that the REST endpoint has by
    historical accident. Per-user gated.
    """

    family: TokenFamily = Field(
        ...,
        description="Token family (color / typography / spacing / …).",
    )
    name: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="Token name within the family.",
    )
    patch: dict[str, Any] = Field(
        ...,
        description=(
            "Patch dict — supported keys: ``value`` (jsonb), ``description`` "
            "(str), ``usage_notes`` (str). Empty raises ``empty_patch``."
        ),
    )

    @model_validator(mode="after")
    def _validate_patch(self) -> TokenUpdate:
        allowed = {"value", "description", "usage_notes"}
        extra = set(self.patch.keys()) - allowed
        if extra:
            raise ValueError(
                f"update_token: unsupported patch keys {sorted(extra)!r}. "
                f"Allowed: {sorted(allowed)!r}."
            )
        return self


# ---------------------------------------------------------------------------
# Lifecycle (NEURA-559)
# ---------------------------------------------------------------------------


# Kinds that have a ``status`` column and therefore support the
# draft → proposed lifecycle move. Tokens lack the column (append-only
# registry per AGENT_DB_GUIDE §14) and are rejected at the input layer.
SUBMIT_FOR_REVIEW_KINDS: tuple[str, ...] = (
    "component",
    "section",
    "screen",
    "page",
    "flow",
    "sequence",
)


class SubmitForReview(_InputBase):
    """Args for the ``submit_for_review`` MCP tool.

    Lifts the named block's ``status`` from ``draft`` → ``proposed``.
    Approval past ``proposed`` (to ``approved`` / ``rejected``) stays a
    human UI action — MCP cannot promote a row that far. Per-user gated.

    Tokens are intentionally not supported: ``design_tokens`` is an
    append-only registry and has no ``status`` column. Passing
    ``target_kind='token'`` raises ``invalid_input``.
    """

    target_kind: Literal[
        "component",
        "section",
        "screen",
        "page",
        "flow",
        "sequence",
    ] = Field(
        ...,
        description=(
            "Block kind. One of: component / section / screen / page / "
            "flow / sequence. Tokens are not supported (no status column)."
        ),
    )
    slug: str = Field(
        ...,
        max_length=SLUG_MAX_LEN,
        pattern=SLUG_PATTERN,
        description="Slug of the block to submit for review.",
    )


# ---------------------------------------------------------------------------
# Prototype promotion (NEURA-560)
# ---------------------------------------------------------------------------


class PromotePrototypeToCanonical(_InputBase):
    """Args for the ``promote_prototype_to_canonical`` MCP tool.

    Thin wrapper over the existing REST ``PATCH /prototypes/{id}`` —
    flips the named row to ``is_live_rendition=TRUE`` and demotes the
    previous canonical for the same ``(target_kind, target_id)`` in one
    transaction. Per-user gated.
    """

    prototype_id: UUID = Field(
        ...,
        description="UUID of the prototype variant to promote.",
    )


# ---------------------------------------------------------------------------
# Bulk seed (NEURA-561)
# ---------------------------------------------------------------------------


class _SeedComponentSpec(_InputBase):
    """One component entry inside :class:`SeedBlockGraph`.

    Mirrors :class:`ComponentCreate` but every prose field is optional —
    the writer fills required prose with the same minimum-length stub on
    INSERT so partial seed payloads stay legal. Updates only touch keys
    that are explicitly present (``model_dump(exclude_unset=True)``).
    """

    slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    category: ComponentCategory | None = None
    tags: list[str] | None = Field(default=None, max_length=50)
    storybook_ref: str | None = Field(default=None, max_length=512)
    component_path: str | None = Field(default=None, max_length=512)
    props_schema: dict[str, Any] | None = None
    default_props: dict[str, Any] | None = None
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    when_used: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    how_behaves: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    interactions: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    information: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class _SeedSectionComponentChild(_InputBase):
    slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    slot_name: str | None = Field(default=None, max_length=200)
    props_override: dict[str, Any] | None = None
    agent_notes: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class _SeedSectionSpec(_InputBase):
    slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    shell_area: ShellArea | None = None
    layout_config: dict[str, Any] | None = None
    parent_section_slug: str | None = Field(
        default=None, max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN
    )
    storybook_ref: str | None = Field(default=None, max_length=512)
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    when_used: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    how_behaves: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    interactions: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    information: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    components: list[_SeedSectionComponentChild] = Field(default_factory=list)


class _SeedScreenSectionChild(_InputBase):
    slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    slot_name: str | None = Field(default=None, max_length=200)
    props_override: dict[str, Any] | None = None


class _SeedScreenSpec(_InputBase):
    slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    page_slug: str | None = Field(default=None, max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    position_in_screen: str | None = Field(default=None, max_length=64)
    is_default_screen: bool = False
    purpose: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    storybook_ref: str | None = Field(default=None, max_length=512)
    when_used: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    how_behaves: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    interactions: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    information: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    sections: list[_SeedScreenSectionChild] = Field(default_factory=list)


class _SeedPageSpec(_InputBase):
    slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    route_path: str | None = Field(default=None, max_length=512)
    purpose: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    when_used: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    how_behaves: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    interactions: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    information: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    # Convenience: a page may declare its screens by slug. The writer
    # patches each screen's ``page_id`` to point at this page once both
    # rows exist. Optional — order matters for entry-point selection but
    # is not enforced here.
    screens: list[str] = Field(default_factory=list, max_length=50)


class _SeedFlowPageChild(_InputBase):
    slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    position: int | None = Field(default=None, ge=1)
    is_entry: bool = False
    is_exit: bool = False
    transition_kind: str | None = Field(default=None, max_length=200)
    transition_params: dict[str, Any] | None = None


class _SeedFlowFlowChild(_InputBase):
    slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    branch_label: str | None = Field(default=None, max_length=200)
    position: int | None = Field(default=None, ge=1)


class _SeedFlowSpec(_InputBase):
    slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    user_persona: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    success_criteria: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    design_principles: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    anti_patterns: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    use_cases: list[str] | None = Field(default=None, max_length=50)
    actions_summary: dict[str, Any] | None = None
    pages: list[_SeedFlowPageChild] = Field(default_factory=list)
    flows: list[_SeedFlowFlowChild] = Field(default_factory=list)


class _SeedSequenceStepSpec(_InputBase):
    """One step inside a seeded sequence.

    Steps form a tree via ``parent_step_id`` — but the seed layer uses
    ``parent_position`` (the parent step's position number within the
    same sequence) so seeds remain natural-key driven. ``position``
    within the parent is required; the writer rewrites the tree in input
    order if ``position`` is omitted.
    """

    signal_kind: SequenceSignal | None = None
    action_id: UUID | None = None
    on_kind: str | None = None
    on_id: UUID | None = None
    parent_position: int | None = Field(default=None, ge=1)
    position: int | None = Field(default=None, ge=1)
    precondition_state_id: UUID | None = None
    postcondition_state_id: UUID | None = None
    branch_label: str | None = Field(default=None, max_length=200)
    branch_condition: dict[str, Any] | None = None
    emits_signal: SequenceSignal | None = None
    input_example: dict[str, Any] | None = None
    notes: str | None = Field(default=None, max_length=PROSE_MAX_LEN)


class _SeedSequenceSpec(_InputBase):
    slug: str = Field(..., max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    user_goal: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    when_used: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    feature_area: str | None = Field(default=None, max_length=200)
    starts_on_kind: str | None = None
    starts_on_slug: str | None = Field(default=None, max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    ends_on_kind: str | None = None
    ends_on_slug: str | None = Field(default=None, max_length=SLUG_MAX_LEN, pattern=SLUG_PATTERN)
    preconditions: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    expected_outcome: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    emits_signals: list[SequenceSignal] | None = Field(default=None, max_length=10)
    steps: list[_SeedSequenceStepSpec] = Field(default_factory=list)


class _SeedTokenSpec(_InputBase):
    family: TokenFamily
    name: str = Field(..., min_length=1, max_length=200)
    value: dict[str, Any] | None = None
    description: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    usage_notes: str | None = Field(default=None, max_length=PROSE_MAX_LEN)
    alias_of: UUID | None = None


class SeedBlockGraph(_InputBase):
    """Args for the ``seed_block_graph`` MCP tool.

    Bulk-seed a full block tree in one transaction. The order of writes
    walks the dependency DAG so an entry in one section can name a
    component that lives in the same payload:

        tokens → components → sections (+ section_components)
            → screens (+ screen_sections + page_id back-fills)
            → pages → flows (+ flow_pages + flow_flows)
            → sequences (+ sequence_steps)

    Idempotency:

    - Each block matches an existing row by **natural key** (slug for
      blocks; ``(family, name)`` for tokens). A match becomes an UPDATE
      whose patch is ``model_dump(exclude_unset=True)``; a miss becomes
      an INSERT stamped with ``status='draft'``.
    - Junction rows reconcile by ``(parent, child)`` natural keys the
      same way :class:`SetChildrenInput` does.
    - Re-running with the same ``idempotency_key`` short-circuits via
      the ``seed_runs`` table: if a row already exists with the same
      key and ``status='success'``, the writer returns the recorded
      summary without touching the schema.

    ``dry_run=True``: compute the full plan (added / updated / unchanged
    per block kind) and return it without writing. Useful for previewing
    a seed PR before merging.
    """

    tokens: list[_SeedTokenSpec] = Field(default_factory=list, max_length=500)
    components: list[_SeedComponentSpec] = Field(default_factory=list, max_length=500)
    sections: list[_SeedSectionSpec] = Field(default_factory=list, max_length=500)
    screens: list[_SeedScreenSpec] = Field(default_factory=list, max_length=500)
    pages: list[_SeedPageSpec] = Field(default_factory=list, max_length=500)
    flows: list[_SeedFlowSpec] = Field(default_factory=list, max_length=500)
    sequences: list[_SeedSequenceSpec] = Field(default_factory=list, max_length=500)
    dry_run: bool = Field(default=False)
    idempotency_key: str | None = Field(
        default=None,
        max_length=200,
        description=(
            "Optional idempotency token. Re-running with the same value "
            "short-circuits to the recorded summary."
        ),
    )


__all__ = [
    "ALL_CREATE_INPUTS",
    "ActionCreate",
    "BLOCK_CODE_MAX_LEN",
    "BLOCK_CREATE_INPUTS",
    "BlockCodeWriteInput",
    "ComponentCreate",
    "ComponentCreateInput",
    "ComponentPatchInput",
    "FlowCreate",
    "FlowCreateInput",
    "FlowFlowAdd",
    "FlowFlowCreateInput",
    "FlowFlowPatchInput",
    "FlowPageAdd",
    "FlowPageCreateInput",
    "FlowPagePatchInput",
    "FlowPatchInput",
    "FlowFlowChildSpec",
    "FlowPageChildSpec",
    "JunctionReorderInput",
    "LINK_CREATE_INPUTS",
    "PROSE_MAX_LEN",
    "PROSE_MIN_LEN",
    "PageCreate",
    "PageCreateInput",
    "PagePatchInput",
    "PrototypeFeedbackInput",
    "REST_BLOCK_CREATE_INPUTS",
    "REST_BLOCK_PATCH_INPUTS",
    "ScreenCreate",
    "ScreenCreateInput",
    "ScreenPatchInput",
    "ScreenSectionAdd",
    "ScreenSectionChildSpec",
    "ScreenSectionCreateInput",
    "ScreenSectionPatchInput",
    "ShotgunLaunchInput",
    "SLUG_MAX_LEN",
    "SLUG_PATTERN",
    "SET_CHILDREN_CHILD_SPECS",
    "SectionComponentAdd",
    "SectionComponentChildSpec",
    "SectionComponentCreateInput",
    "SectionComponentPatchInput",
    "SetChildrenInput",
    "SectionCreate",
    "SectionCreateInput",
    "SectionPatchInput",
    "SequenceCreate",
    "SequenceStepAdd",
    "ComponentTokenBindInput",
    "TokenCreate",
    "TokenCreateInput",
    "TokenPatchInput",
    "TokenUpdate",
    "SubmitForReview",
    "SUBMIT_FOR_REVIEW_KINDS",
    "PromotePrototypeToCanonical",
    "SeedBlockGraph",
]
