"""Tests for ``neura.design_system.models``.

Heavy emphasis on the ``_FullBase._unpack_block_json`` validator that
flattens the nested-JSON shape returned by the ``*_full`` materialized
views and decodes satellite arrays that arrive as JSON strings.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from neura.design_system.models import (
    ActionSequence,
    Animation,
    BlockState,
    Component,
    ComponentFull,
    DesignSystemConfig,
    Flow,
    FlowFull,
    FlowPage,
    HealthReport,
    Page,
    PageFull,
    Prototype,
    Screen,
    ScreenFull,
    ScreenSection,
    Section,
    SectionComponent,
    SectionFull,
    SequenceStep,
    StateTransition,
    Token,
    TokenFamily,
)

# ---------------------------------------------------------------------------
# Factories
# ---------------------------------------------------------------------------


def _block_prose() -> dict[str, str]:
    return {
        "when_used": "Use when the user needs X.",
        "how_behaves": "Hover lifts; focus shows ring.",
        "interactions": "Enter/Space activate; tab traversable.",
        "information": "Accepts a label and an icon.",
    }


def _nested_component_payload(**overrides: Any) -> dict[str, Any]:
    """Mimic the materialized view shape for ``component_full``."""
    component_id = str(uuid4())
    nested = {
        **_block_prose(),
        "tags": ["primary", "cta"],
        "component_path": "src/components/Button.tsx",
        "props_schema": {"label": "string"},
        "default_props": {"variant": "primary"},
        "canonical_prototype_id": None,
        "created_by": "agent-1",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
    }
    row: dict[str, Any] = {
        "id": component_id,
        "slug": "button",
        "name": "Button",
        "category": "action",
        "status": "approved",
        "version": 3,
        "component": nested,
        "states": None,
        "prototypes": None,
        "actions": None,
        "animations": None,
        "revisions": None,
        "canonical_image_url": None,
    }
    row.update(overrides)
    return row


def _flat_component_row(**overrides: Any) -> dict[str, Any]:
    """Mimic a row coming out of the flat ``components`` table SELECT."""
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "slug": "button",
        "name": "Button",
        **_block_prose(),
        "category": "action",
        "tags": ["cta"],
        "component_path": "src/components/Button.tsx",
        "props_schema": {"label": "string"},
        "default_props": {"variant": "primary"},
        "storybook_ref": "components-button--default",
        "description": "Standard button.",
        "status": "approved",
        "version": 1,
        "created_by": "agent-1",
        "created_at": datetime(2026, 1, 1),
        "updated_at": datetime(2026, 1, 2),
        "canonical_prototype_id": None,
    }
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# Flat block models (no validator)
# ---------------------------------------------------------------------------


class TestFlatBlockModels:
    """Flat tables decode into the matching pydantic model."""

    def test_component_validates_row(self) -> None:
        """``Component.model_validate`` accepts a typical flat row."""
        row = _flat_component_row()
        component = Component.model_validate(row)
        assert component.slug == "button"
        assert component.category == "action"
        assert component.tags == ["cta"]
        assert component.status == "approved"
        assert component.version == 1

    def test_component_recovers_double_encoded_jsonb_props(self) -> None:
        """A double-encoded JSONB cell decodes to a JSON-string, not a dict.

        Guards the production 500 where ``default_props`` for slug
        ``otp-input`` was stored double-``json.dumps``-wrapped: the pool's
        codec ``json.loads`` yielded the ``str`` ``'{"length": 6}'``, which
        used to fail ``Component`` validation and 500 the whole list.
        """
        row = _flat_component_row(
            default_props='{"length": 6}',
            props_schema='{"otp": true}',
        )
        component = Component.model_validate(row)
        assert component.default_props == {"length": 6}
        assert component.props_schema == {"otp": True}

    def test_component_props_passthrough_dict_and_none(self) -> None:
        """Well-formed dicts and NULLs are untouched by the coercion."""
        row = _flat_component_row(default_props={"variant": "x"}, props_schema=None)
        component = Component.model_validate(row)
        assert component.default_props == {"variant": "x"}
        assert component.props_schema is None

    def test_component_non_json_string_props_passes_through(self) -> None:
        """A string that isn't valid JSON is left as-is (validation then fails)."""
        row = _flat_component_row(default_props="not json")
        with pytest.raises(ValidationError):
            Component.model_validate(row)

    def test_section_validates_row(self) -> None:
        """``Section`` accepts a row with ``shell_area`` and layout config."""
        row = {
            "id": str(uuid4()),
            "slug": "topbar",
            "name": "Top bar",
            **_block_prose(),
            "shell_area": "header",
            "layout_config": {"sticky": True},
            "parent_section_id": None,
            "storybook_ref": None,
            "description": "Top of screen.",
            "status": "draft",
            "version": 1,
        }
        section = Section.model_validate(row)
        assert section.shell_area == "header"
        assert section.layout_config == {"sticky": True}

    def test_screen_validates_row(self) -> None:
        """``Screen`` accepts the position + page_id row shape.

        The production column is ``position_in_screen``. The model exposes
        a ``screen_position`` alias so older payloads still validate.
        """
        row = {
            "id": str(uuid4()),
            "slug": "inbox",
            "name": "Inbox",
            **_block_prose(),
            "position_in_screen": "primary",
            "page_id": None,
            "is_default_screen": True,
            "description": "The main inbox view.",
            "storybook_ref": None,
            "purpose": "Triage emails.",
            "status": "approved",
            "version": 2,
        }
        screen = Screen.model_validate(row)
        assert screen.position_in_screen == "primary"
        assert screen.is_default_screen is True

    def test_screen_validates_legacy_screen_position_alias(self) -> None:
        """``screen_position`` (legacy) is accepted via Pydantic alias."""
        row = {
            "id": str(uuid4()),
            "slug": "inbox",
            "name": "Inbox",
            **_block_prose(),
            "screen_position": "primary",
            "is_default_screen": False,
            "status": "approved",
            "version": 1,
        }
        screen = Screen.model_validate(row)
        assert screen.position_in_screen == "primary"

    def test_page_validates_row(self) -> None:
        """``Page`` accepts a route-bound row."""
        row = {
            "id": str(uuid4()),
            "slug": "inbox",
            "name": "Inbox",
            **_block_prose(),
            "surface": "workshop",
            "parent_page_id": None,
            "route_path": "/inbox",
            "purpose": "Triage emails.",
            "description": "Main inbox page.",
            "status": "approved",
            "version": 1,
        }
        page = Page.model_validate(row)
        assert page.route_path == "/inbox"

    def test_flow_validates_row(self) -> None:
        """``Flow`` accepts a journey row with use cases — no prose fields.

        Production ``flows`` lacks ``when_used``/``how_behaves``/
        ``interactions``/``information``/``feature_area``; the model
        intentionally narrows to match.
        """
        row = {
            "id": str(uuid4()),
            "slug": "onboarding",
            "name": "Onboarding",
            "user_persona": "First-time user",
            "surface": "extension",
            "success_criteria": "User installs and signs in.",
            "design_principles": "Minimum friction.",
            "anti_patterns": "Modal overload.",
            "actions_summary": {"primary": "Install"},
            "use_cases": ["install", "first-run"],
            "description": "Welcome journey.",
            "status": "draft",
            "version": 1,
        }
        flow = Flow.model_validate(row)
        assert flow.use_cases == ["install", "first-run"]
        assert flow.actions_summary == {"primary": "Install"}


class TestPrototype:
    """Tests for the polymorphic prototype model."""

    def test_validates_real_shape(self) -> None:
        """Prototype validates id + polymorphic FK + image url."""
        row = {
            "id": str(uuid4()),
            "target_kind": "component",
            "target_id": str(uuid4()),
            "source": "rendered",
            "image_url": "https://cdn/x.png",
            "video_url": None,
            "thumbnail_url": None,
            "is_live_rendition": True,
            "prompt": None,
            "model": "storybook_capture",
            "parent_id": None,
            "notes": None,
            "created_by": None,
            "created_at": None,
        }
        proto = Prototype.model_validate(row)
        assert proto.is_live_rendition is True
        assert proto.source == "rendered"
        assert proto.model == "storybook_capture"


class TestToken:
    """Tests for the design-token model."""

    @pytest.mark.parametrize(
        "family",
        [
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
        ],
    )
    def test_token_family_accepts_all_ten_families(self, family: TokenFamily) -> None:
        """Token accepts every one of the 10 documented families."""
        token = Token.model_validate(
            {
                "id": str(uuid4()),
                "family": family,
                "name": "token-name",
                "value": {"raw": "value"},
                "description": None,
                "usage_notes": None,
                "alias_of": None,
                "canonical_prototype_id": None,
                "status": "approved",
                "version": 1,
            }
        )
        assert token.family == family
        assert token.value == {"raw": "value"}


class TestActionSequenceAndSteps:
    """Sequences + tree-shaped steps."""

    def test_action_sequence_validates(self) -> None:
        """ActionSequence accepts a typical row."""
        seq = ActionSequence.model_validate(
            {
                "id": str(uuid4()),
                "slug": "submit-task",
                "name": "Submit a task",
                "description": "Flow for submitting a new task.",
                "feature_area": "tasks",
                "starts_on_kind": "page",
                "starts_on_id": str(uuid4()),
                "ends_on_kind": "screen",
                "ends_on_id": str(uuid4()),
                "when_used": "When user wants to create a task.",
                "user_goal": "Submit a task.",
                "preconditions": "Logged in.",
                "expected_outcome": "Task created.",
                "emits_signals": ["signal_1"],
                "canonical_prototype_id": None,
                "status": "approved",
                "version": 1,
            }
        )
        assert seq.emits_signals == ["signal_1"]
        assert seq.starts_on_kind == "page"

    def test_sequence_step_validates(self) -> None:
        """SequenceStep accepts a row with position + on_kind/id."""
        step = SequenceStep.model_validate(
            {
                "id": str(uuid4()),
                "sequence_id": str(uuid4()),
                "parent_step_id": None,
                "branch_label": None,
                "position": 1,
                "action_id": None,
                "on_kind": "component",
                "on_id": str(uuid4()),
                "precondition_state_id": None,
                "postcondition_state_id": None,
                "branch_condition": None,
                "emits_signal": "signal_2",
                "input_example": {"q": "hello"},
                "notes": "first",
            }
        )
        assert step.position == 1
        assert step.emits_signal == "signal_2"


class TestSatelliteModels:
    """Other satellite models we expose."""

    def test_block_state_validates(self) -> None:
        state = BlockState.model_validate(
            {
                "id": str(uuid4()),
                "owner_kind": "component",
                "owner_id": str(uuid4()),
                "name": "hover",
                "description": "Hover state.",
                "trigger_kind": "pointer",
                "trigger_params": {"event": "mouseenter"},
                "visual_changes": {"shadow": "lg"},
                "canonical_prototype_id": None,
                "is_default": False,
            }
        )
        assert state.name == "hover"
        assert state.is_default is False

    def test_animation_validates(self) -> None:
        anim = Animation.model_validate(
            {
                "id": str(uuid4()),
                "slug": "fade-in",
                "name": "Fade in",
                "description": "Standard fade.",
                "duration_ms": 200,
                "delay_ms": 0,
                "easing": "ease-out",
                "keyframes": None,
                "framer_motion_config": None,
                "css_class": "fade-in",
                "preview_video_url": None,
                "canonical_prototype_id": None,
                "category": "entrance",
                "tags": ["subtle"],
                "status": "approved",
                "version": 1,
            }
        )
        assert anim.duration_ms == 200
        assert anim.tags == ["subtle"]

    def test_state_transition_validates(self) -> None:
        t = StateTransition.model_validate(
            {
                "id": str(uuid4()),
                "owner_kind": "component",
                "owner_id": str(uuid4()),
                "from_state_id": None,
                "to_state_id": str(uuid4()),
                "trigger_kind": "click",
                "trigger_params": None,
                "description": "Default -> active",
                "conditions": None,
                "animation_id": None,
                "action_id": None,
                "priority": 50,
            }
        )
        assert t.priority == 50

    def test_flow_page_validates(self) -> None:
        fp = FlowPage.model_validate(
            {
                "flow_id": str(uuid4()),
                "page_id": str(uuid4()),
                "position": 0,
                "is_entry": True,
                "is_exit": False,
                "transitions": None,
            }
        )
        assert fp.is_entry is True

    def test_screen_section_validates(self) -> None:
        ss = ScreenSection.model_validate(
            {
                "id": str(uuid4()),
                "screen_id": str(uuid4()),
                "section_id": str(uuid4()),
                "position": 2,
                "slot_name": "main",
                "shell_area": "main",
                "config_override": None,
                "props_override": None,
            }
        )
        assert ss.shell_area == "main"

    def test_section_component_validates(self) -> None:
        sc = SectionComponent.model_validate(
            {
                "id": str(uuid4()),
                "section_id": str(uuid4()),
                "component_id": str(uuid4()),
                "position": 1,
                "slot_name": "primary",
                "props_override": {"size": "lg"},
                "agent_notes": "Use the large variant.",
            }
        )
        assert sc.position == 1


# ---------------------------------------------------------------------------
# Materialized-view full models — focus area
# ---------------------------------------------------------------------------


class TestComponentFullUnpackValidator:
    """Tests for ``_FullBase._unpack_block_json`` on ComponentFull."""

    def test_unpacks_nested_component_dict_into_flat_fields(self) -> None:
        """A typical nested-dict row validates and exposes flat fields."""
        row = _nested_component_payload()
        full = ComponentFull.model_validate(row)
        assert full.slug == "button"
        assert full.when_used == "Use when the user needs X."
        assert full.tags == ["primary", "cta"]
        assert full.component_path == "src/components/Button.tsx"
        assert full.props_schema == {"label": "string"}

    def test_decodes_prototypes_arriving_as_json_string(self) -> None:
        """A JSON-string ``prototypes`` field is decoded into a list of dicts."""
        protos = [
            {
                "id": str(uuid4()),
                "target_kind": "component",
                "target_id": str(uuid4()),
                "source": "rendered",
                "image_url": "https://cdn/a.png",
                "is_live_rendition": True,
            }
        ]
        row = _nested_component_payload(prototypes=json.dumps(protos))
        full = ComponentFull.model_validate(row)
        assert isinstance(full.prototypes, list)
        assert len(full.prototypes) == 1
        assert full.prototypes[0]["source"] == "rendered"

    def test_decodes_states_arriving_as_json_string(self) -> None:
        """A JSON-string ``states`` field is decoded."""
        states = [{"name": "hover", "description": "lift"}]
        row = _nested_component_payload(states=json.dumps(states))
        full = ComponentFull.model_validate(row)
        assert full.states == states

    @pytest.mark.parametrize(
        "arr_key",
        ["states", "prototypes", "actions", "animations", "revisions"],
    )
    def test_null_satellite_arrays_coerce_to_empty_list(self, arr_key: str) -> None:
        """A NULL/None aggregate is normalized to an empty list."""
        row = _nested_component_payload(**{arr_key: None})
        full = ComponentFull.model_validate(row)
        assert getattr(full, arr_key) == []

    def test_top_level_keys_win_over_nested_keys(self) -> None:
        """View-level ``id``/``slug``/``status`` are preserved, never overwritten."""
        nested = {
            **_block_prose(),
            "id": str(uuid4()),  # nested id should LOSE
            "slug": "nested-slug",  # nested slug should LOSE
            "status": "deprecated",  # nested status should LOSE
            "tags": ["x"],
            "component_path": None,
            "props_schema": None,
            "default_props": None,
            "canonical_prototype_id": None,
        }
        top_id = str(uuid4())
        row = {
            "id": top_id,
            "slug": "button",
            "name": "Button",
            "category": "action",
            "status": "approved",
            "version": 1,
            "component": nested,
            "states": None,
            "prototypes": None,
            "actions": None,
            "animations": None,
            "revisions": None,
        }
        full = ComponentFull.model_validate(row)
        assert str(full.id) == top_id
        assert full.slug == "button"
        assert full.status == "approved"

    def test_component_as_json_string_is_loaded_and_unpacked(self) -> None:
        """A JSON-string ``component`` column is decoded and flattened."""
        nested = {
            **_block_prose(),
            "tags": ["x"],
            "component_path": "foo.tsx",
            "props_schema": None,
            "default_props": None,
            "canonical_prototype_id": None,
        }
        row = _nested_component_payload(component=json.dumps(nested))
        full = ComponentFull.model_validate(row)
        assert full.when_used == "Use when the user needs X."
        assert full.component_path == "foo.tsx"

    def test_component_full_recovers_double_encoded_default_props(self) -> None:
        """``ComponentFull`` recovers a double-encoded ``default_props`` cell too."""
        nested = {
            **_block_prose(),
            "tags": [],
            "component_path": None,
            "props_schema": None,
            "default_props": '{"length": 6}',
            "canonical_prototype_id": None,
        }
        row = _nested_component_payload(component=nested)
        full = ComponentFull.model_validate(row)
        assert full.default_props == {"length": 6}

    def test_malformed_component_json_does_not_crash(self) -> None:
        """Bad JSON in ``component`` is skipped, validator continues."""
        # Top-level prose fields supplied directly so model still validates.
        row = {
            "id": str(uuid4()),
            "slug": "button",
            "name": "Button",
            **_block_prose(),
            "category": "action",
            "status": "approved",
            "version": 1,
            "component": "{not-valid-json",
            "states": None,
            "prototypes": None,
            "actions": None,
            "animations": None,
            "revisions": None,
            "tags": [],
            "component_path": None,
            "props_schema": None,
            "default_props": None,
            "canonical_prototype_id": None,
        }
        full = ComponentFull.model_validate(row)
        assert full.slug == "button"
        assert full.prototypes == []

    def test_malformed_satellite_json_coerces_to_empty_list(self) -> None:
        """Bad JSON in a satellite array becomes ``[]``."""
        row = _nested_component_payload(prototypes="not-json")
        full = ComponentFull.model_validate(row)
        assert full.prototypes == []

    def test_non_dict_input_is_passed_through(self) -> None:
        """Non-dict inputs flow through ``_unpack_block_json`` untouched.

        Pydantic will raise its own validation error downstream, but the
        validator must not crash on a list/string/int.
        """
        with pytest.raises(ValidationError):
            ComponentFull.model_validate(["not", "a", "dict"])


class TestSectionFullUnpack:
    """SectionFull unpacks ``section`` + decodes ``components`` / ``child_sections``."""

    def test_unpacks_section_nested_dict(self) -> None:
        nested_section = {
            **_block_prose(),
            "shell_area": "main",
            "layout_config": {"grid": "12"},
            "parent_section_id": None,
            "canonical_prototype_id": None,
        }
        components = [{"id": str(uuid4()), "slug": "button", "position": 0}]
        child_sections = [{"id": str(uuid4()), "slug": "subhead", "position": 0}]
        row = {
            "id": str(uuid4()),
            "slug": "main-region",
            "name": "Main region",
            "status": "approved",
            "version": 1,
            "section": nested_section,
            "components": json.dumps(components),
            "child_sections": json.dumps(child_sections),
            "states": None,
            "prototypes": None,
            "actions": None,
            "animations": None,
            "revisions": None,
        }
        full = SectionFull.model_validate(row)
        assert full.shell_area == "main"
        assert full.layout_config == {"grid": "12"}
        assert len(full.components) == 1
        assert full.components[0]["slug"] == "button"
        assert len(full.child_sections) == 1


class TestScreenFullUnpack:
    """ScreenFull unpacks ``screen`` + decodes ``sections``."""

    def test_unpacks_screen_nested_dict(self) -> None:
        nested_screen = {
            **_block_prose(),
            "position_in_screen": "primary",
            "page_id": None,
            "is_default_screen": True,
            "canonical_prototype_id": None,
        }
        sections = [{"id": str(uuid4()), "slug": "main", "position": 0}]
        row = {
            "id": str(uuid4()),
            "slug": "inbox",
            "name": "Inbox",
            "status": "approved",
            "version": 1,
            "screen": nested_screen,
            "sections": json.dumps(sections),
            "states": None,
            "prototypes": None,
            "actions": None,
            "animations": None,
            "revisions": None,
        }
        full = ScreenFull.model_validate(row)
        assert full.position_in_screen == "primary"
        assert full.is_default_screen is True
        assert len(full.sections) == 1


class TestPageFullUnpack:
    """PageFull unpacks ``page`` + decodes ``screens``."""

    def test_unpacks_page_nested_dict(self) -> None:
        nested_page = {
            **_block_prose(),
            "route_path": "/inbox",
            "surface": "workshop",
            "purpose": "triage",
            "canonical_prototype_id": None,
        }
        screens = [{"id": str(uuid4()), "slug": "default", "is_default_screen": True}]
        row = {
            "id": str(uuid4()),
            "slug": "inbox",
            "name": "Inbox",
            "status": "approved",
            "version": 1,
            "page": nested_page,
            "screens": json.dumps(screens),
            "states": None,
            "prototypes": None,
            "actions": None,
            "animations": None,
            "revisions": None,
        }
        full = PageFull.model_validate(row)
        assert full.route_path == "/inbox"
        assert len(full.screens) == 1


class TestFlowFullUnpack:
    """FlowFull unpacks ``flow`` + decodes ``pages``."""

    def test_unpacks_flow_nested_dict(self) -> None:
        """``flow_full`` has NO prose fields and NO ``feature_area``."""
        nested_flow = {
            "user_persona": "First-time user",
            "surface": "extension",
            "success_criteria": "user installs",
            "design_principles": "low friction",
            "anti_patterns": "modal overload",
            "use_cases": ["install", "first-run"],
            "actions_summary": {"primary": "Install"},
            "canonical_prototype_id": None,
        }
        pages = [{"id": str(uuid4()), "slug": "welcome", "position": 0}]
        row = {
            "id": str(uuid4()),
            "slug": "onboarding",
            "name": "Onboarding",
            "status": "approved",
            "version": 1,
            "flow": nested_flow,
            "pages": json.dumps(pages),
            "states": None,
            "prototypes": None,
            "actions": None,
            "animations": None,
            "revisions": None,
        }
        full = FlowFull.model_validate(row)
        assert full.user_persona == "First-time user"
        assert full.use_cases == ["install", "first-run"]
        assert full.actions_summary == {"primary": "Install"}
        assert len(full.pages) == 1


class TestHealthReportAndConfig:
    """The two trivial response wrappers."""

    def test_health_report_defaults(self) -> None:
        report = HealthReport(ok=False)
        assert report.row_counts == {}
        assert report.pool_status == "disconnected"
        assert report.error is None

    def test_design_system_config_default(self) -> None:
        cfg = DesignSystemConfig()
        assert cfg.storybook_url is None
