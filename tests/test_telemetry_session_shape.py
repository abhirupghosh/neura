"""Pure-Python unit tests for the SessionShapeService (NEURA-648).

Exercises :func:`neura.telemetry.session_shape.compute_shape_increment`
and :func:`neura.telemetry.session_shape.stuck_loop_check` against the
two canonical shapes documented in ADR-0023 Decision 5:

* Shape increment — one delta per event-type bucket, distinct-set
  semantics for the per-batch ``distinct_*`` columns, token roll-up
  for all four token columns, dominant_model argmax by token weight.
* Stuck-loop detection — two independent rules: ≥3 identical-input
  tool calls, ≥3 consecutive shell-errors. Tests cover the
  threshold-1 / at-threshold / above-threshold cases plus the
  "shouldn't trip" cases (mixed bag, missing canonical, different
  inputs across the streak).

No DB I/O — these helpers are pure. Tests live alongside the existing
``tests/test_telemetry_derivation.py`` unit suite.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from neura.telemetry.derivation import FactEvent
from neura.telemetry.session_shape import (
    STUCK_LOOP_THRESHOLD,
    compute_shape_increment,
    stuck_loop_check,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


_SESSION_ID = "00000000-0000-0000-0000-000000000aaa"
_BASE_TS = datetime(2026, 5, 30, 12, 0, 0, tzinfo=UTC)


def _fact(
    event_type: str = "user_message",
    *,
    occurred_at: datetime | None = None,
    tool_name_canonical: str | None = None,
    tool_call_input_hash: str | None = None,
    error_type: str | None = None,
    file_path: str | None = None,
    skill_name: str | None = None,
    slash_command: str | None = None,
    hook_outcome: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cache_read_tokens: int | None = None,
    cache_create_tokens: int | None = None,
    gen_ai_response_model: str | None = None,
    gen_ai_request_model: str | None = None,
    source_event_id: str | None = None,
) -> FactEvent:
    """Build a FactEvent with only the fields the test cares about.

    Every column the SessionShapeService inspects is exposed as a
    keyword argument; identity / provider columns default to stable
    test stand-ins.
    """
    return FactEvent(
        session_id=_SESSION_ID,
        user_id="user-x",
        occurred_at=occurred_at or _BASE_TS,
        event_type=event_type,
        provider="claude",
        source_event_id=source_event_id or "00000000-0000-0000-0000-000000000bbb",
        tool_name_canonical=tool_name_canonical,
        tool_call_input_hash=tool_call_input_hash,
        error_type=error_type,
        file_path=file_path,
        skill_name=skill_name,
        slash_command=slash_command,
        hook_outcome=hook_outcome,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_create_tokens=cache_create_tokens,
        gen_ai_response_model=gen_ai_response_model,
        gen_ai_request_model=gen_ai_request_model,
    )


# ---------------------------------------------------------------------------
# compute_shape_increment — per-event-type increments
# ---------------------------------------------------------------------------


class TestShapeIncrementEventTypes:
    """One event of each type maps to the expected counter delta."""

    def test_empty_input_returns_zeros(self) -> None:
        delta = compute_shape_increment([])
        assert delta["total_events"] == 0
        assert delta["user_msgs"] == 0
        assert delta["asst_msgs"] == 0
        assert delta["tool_calls"] == 0
        assert delta["dominant_model"] is None
        assert delta["max_occurred_at"] is None

    def test_user_message_bumps_user_counters(self) -> None:
        delta = compute_shape_increment([_fact("user_message")])
        assert delta["total_events"] == 1
        assert delta["user_msgs"] == 1
        assert delta["user_turn_count"] == 1
        # Doesn't bump any of the other event-type buckets.
        assert delta["asst_msgs"] == 0
        assert delta["tool_calls"] == 0

    def test_user_message_with_tool_error_excluded_from_turn_count(self) -> None:
        """A user_message marked error_type='tool_error' is a tool_result
        roll-up, not a real user turn — user_msgs still bumps, but
        user_turn_count does not."""
        delta = compute_shape_increment([_fact("user_message", error_type="tool_error")])
        assert delta["user_msgs"] == 1
        assert delta["user_turn_count"] == 0

    def test_assistant_message_bumps_asst_msgs(self) -> None:
        delta = compute_shape_increment([_fact("assistant_message")])
        assert delta["asst_msgs"] == 1
        assert delta["user_msgs"] == 0

    def test_tool_call_bumps_tool_calls(self) -> None:
        delta = compute_shape_increment([_fact("tool_call", tool_name_canonical="shell")])
        assert delta["tool_calls"] == 1
        assert delta["distinct_tools_used"] == 1

    def test_tool_result_bumps_tool_results(self) -> None:
        delta = compute_shape_increment([_fact("tool_result")])
        assert delta["tool_results"] == 1

    def test_subagent_spawn_bumps_subagent_count(self) -> None:
        delta = compute_shape_increment([_fact("subagent_spawn")])
        assert delta["subagent_count"] == 1

    def test_interruption_bumps_interruption_count(self) -> None:
        delta = compute_shape_increment([_fact("interruption")])
        assert delta["interruption_count"] == 1

    def test_plan_update_bumps_plan_update_count(self) -> None:
        delta = compute_shape_increment([_fact("plan_update")])
        assert delta["plan_update_count"] == 1

    def test_tool_denial_bumps_tool_denial_count(self) -> None:
        delta = compute_shape_increment([_fact("tool_denial")])
        assert delta["tool_denial_count"] == 1

    def test_hook_event_blocking_bumps_hook_block_count(self) -> None:
        delta = compute_shape_increment([_fact("hook_event", hook_outcome="hook_blocking_error")])
        assert delta["hook_block_count"] == 1

    def test_hook_event_non_blocking_does_not_bump(self) -> None:
        delta = compute_shape_increment(
            [_fact("hook_event", hook_outcome="hook_non_blocking_error")]
        )
        assert delta["hook_block_count"] == 0
        # total_events still bumps for any event.
        assert delta["total_events"] == 1

    def test_system_message_only_bumps_total_events(self) -> None:
        delta = compute_shape_increment([_fact("system_message")])
        assert delta["total_events"] == 1
        # No other bucket fires.
        for col in (
            "user_msgs",
            "asst_msgs",
            "tool_calls",
            "tool_results",
            "subagent_count",
            "hook_block_count",
        ):
            assert delta[col] == 0


# ---------------------------------------------------------------------------
# compute_shape_increment — distinct-bucket semantics
# ---------------------------------------------------------------------------


class TestShapeIncrementDistinctBuckets:
    """``distinct_*`` and ``files_touched_count`` use per-batch sets."""

    def test_distinct_tools_used_counts_unique_canonicals(self) -> None:
        facts = [
            _fact("tool_call", tool_name_canonical="shell"),
            _fact("tool_call", tool_name_canonical="file_read"),
            _fact("tool_call", tool_name_canonical="shell"),  # duplicate
        ]
        delta = compute_shape_increment(facts)
        assert delta["tool_calls"] == 3
        assert delta["distinct_tools_used"] == 2

    def test_distinct_skills_used_counts_unique_skills(self) -> None:
        facts = [
            _fact("user_message", skill_name="freeze"),
            _fact("user_message", skill_name="unfreeze"),
            _fact("user_message", skill_name="freeze"),  # duplicate
        ]
        delta = compute_shape_increment(facts)
        assert delta["distinct_skills_used"] == 2

    def test_files_touched_count_uses_unique_paths(self) -> None:
        facts = [
            _fact("tool_call", tool_name_canonical="file_read", file_path="/a.py"),
            _fact("tool_call", tool_name_canonical="file_edit", file_path="/b.py"),
            _fact("tool_call", tool_name_canonical="file_read", file_path="/a.py"),
        ]
        delta = compute_shape_increment(facts)
        assert delta["files_touched_count"] == 2

    def test_null_skill_does_not_contribute(self) -> None:
        delta = compute_shape_increment(
            [_fact("user_message"), _fact("user_message", skill_name="foo")]
        )
        assert delta["distinct_skills_used"] == 1


# ---------------------------------------------------------------------------
# compute_shape_increment — tokens + dominant_model
# ---------------------------------------------------------------------------


class TestShapeIncrementTokens:
    """Token columns sum across the batch; dominant_model is argmax."""

    def test_token_columns_sum(self) -> None:
        facts = [
            _fact(
                "assistant_message",
                input_tokens=100,
                output_tokens=50,
                cache_read_tokens=2000,
                cache_create_tokens=400,
            ),
            _fact(
                "assistant_message",
                input_tokens=200,
                output_tokens=75,
                cache_read_tokens=2500,
                cache_create_tokens=0,
            ),
        ]
        delta = compute_shape_increment(facts)
        assert delta["total_input_tokens"] == 300
        assert delta["total_output_tokens"] == 125
        assert delta["total_cache_read_tokens"] == 4500
        assert delta["total_cache_create_tokens"] == 400

    def test_null_tokens_treated_as_zero(self) -> None:
        delta = compute_shape_increment([_fact("assistant_message")])
        assert delta["total_input_tokens"] == 0
        assert delta["total_output_tokens"] == 0

    def test_dominant_model_argmax_by_token_weight(self) -> None:
        # opus-4.7 issues 500 output tokens total; sonnet issues 100.
        # Opus wins.
        facts = [
            _fact(
                "assistant_message",
                gen_ai_response_model="claude-opus-4-7",
                output_tokens=500,
            ),
            _fact(
                "assistant_message",
                gen_ai_response_model="claude-sonnet-4-5",
                output_tokens=100,
            ),
        ]
        delta = compute_shape_increment(facts)
        assert delta["dominant_model"] == "claude-opus-4-7"

    def test_dominant_model_falls_back_to_request_model(self) -> None:
        delta = compute_shape_increment(
            [_fact("assistant_message", gen_ai_request_model="claude-opus")]
        )
        assert delta["dominant_model"] == "claude-opus"

    def test_no_model_yields_null_dominant(self) -> None:
        delta = compute_shape_increment([_fact("assistant_message", output_tokens=100)])
        assert delta["dominant_model"] is None


# ---------------------------------------------------------------------------
# compute_shape_increment — timeline + slash commands
# ---------------------------------------------------------------------------


class TestShapeIncrementMisc:
    """Other rollups: slash commands, timeline."""

    def test_slash_commands_count(self) -> None:
        facts = [
            _fact("user_message", slash_command="freeze", skill_name="freeze"),
            _fact("user_message", slash_command="commit-phase", skill_name="commit-phase"),
            _fact("user_message"),
        ]
        delta = compute_shape_increment(facts)
        assert delta["slash_commands_count"] == 2

    def test_max_occurred_at_is_latest(self) -> None:
        t0 = _BASE_TS
        t1 = _BASE_TS + timedelta(seconds=30)
        t2 = _BASE_TS + timedelta(seconds=60)
        facts = [
            _fact("user_message", occurred_at=t1),
            _fact("user_message", occurred_at=t0),  # earlier
            _fact("user_message", occurred_at=t2),  # latest
        ]
        delta = compute_shape_increment(facts)
        assert delta["max_occurred_at"] == t2


# ---------------------------------------------------------------------------
# stuck_loop_check — rule 1 (identical tool repeat)
# ---------------------------------------------------------------------------


class TestStuckLoopIdenticalTool:
    """≥3 consecutive identical (canonical, input_hash) rows trip."""

    def test_threshold_constant_is_three(self) -> None:
        """ADR-0023 Decision 5 anchors the threshold at 3."""
        assert STUCK_LOOP_THRESHOLD == 3

    def test_three_identical_shell_calls_trip(self) -> None:
        facts = [
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="abc12345"),
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="abc12345"),
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="abc12345"),
        ]
        detected, tool = stuck_loop_check(facts)
        assert detected is True
        assert tool == "shell"

    def test_two_identical_calls_do_not_trip(self) -> None:
        facts = [
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="abc12345"),
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="abc12345"),
        ]
        detected, tool = stuck_loop_check(facts)
        assert detected is False
        assert tool is None

    def test_three_identical_canonical_but_different_hashes_do_not_trip(self) -> None:
        """Same tool, different inputs — three different commands in a
        row is not a stuck-loop."""
        facts = [
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="hash1111"),
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="hash2222"),
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="hash3333"),
        ]
        detected, _ = stuck_loop_check(facts)
        assert detected is False

    def test_null_canonical_resets_streak(self) -> None:
        """A non-tool event between two identical calls breaks the streak."""
        facts = [
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="abc12345"),
            _fact("user_message"),  # canonical=None, hash=None — resets
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="abc12345"),
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="abc12345"),
        ]
        # Only 2 consecutive after the reset → no trip.
        detected, _ = stuck_loop_check(facts)
        assert detected is False

    def test_four_identical_calls_trip(self) -> None:
        facts = [
            _fact("tool_call", tool_name_canonical="search", tool_call_input_hash="ffffeeee"),
        ] * 4
        detected, tool = stuck_loop_check(facts)
        assert detected is True
        assert tool == "search"

    def test_input_with_no_hash_does_not_trip(self) -> None:
        """Both canonical and hash must be non-null to participate."""
        facts = [
            _fact("tool_call", tool_name_canonical="shell"),  # hash=None
            _fact("tool_call", tool_name_canonical="shell"),
            _fact("tool_call", tool_name_canonical="shell"),
        ]
        detected, _ = stuck_loop_check(facts)
        assert detected is False


# ---------------------------------------------------------------------------
# stuck_loop_check — rule 2 (bash error loop)
# ---------------------------------------------------------------------------


class TestStuckLoopBashError:
    """≥3 consecutive shell-errors trip regardless of input identity."""

    def test_three_shell_errors_trip(self) -> None:
        facts = [
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="hash1",
                error_type="shell_nonzero_exit",
            ),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="hash2",
                error_type="tool_error",
            ),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="hash3",
                error_type="shell_nonzero_exit",
            ),
        ]
        detected, tool = stuck_loop_check(facts)
        assert detected is True
        assert tool == "shell"

    def test_two_shell_errors_do_not_trip(self) -> None:
        facts = [
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="hash1",
                error_type="shell_nonzero_exit",
            ),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="hash2",
                error_type="shell_nonzero_exit",
            ),
        ]
        detected, _ = stuck_loop_check(facts)
        assert detected is False

    def test_shell_errors_broken_by_success_do_not_trip(self) -> None:
        facts = [
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="h1",
                error_type="shell_nonzero_exit",
            ),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="h2",
                # No error — breaks the streak.
            ),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="h3",
                error_type="shell_nonzero_exit",
            ),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="h4",
                error_type="shell_nonzero_exit",
            ),
        ]
        detected, _ = stuck_loop_check(facts)
        assert detected is False

    def test_shell_error_amid_other_tools_does_not_trip_rule2(self) -> None:
        """Shell errors interleaved with non-shell tools — no streak."""
        facts = [
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="h1",
                error_type="shell_nonzero_exit",
            ),
            _fact("tool_call", tool_name_canonical="file_read", tool_call_input_hash="h2"),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="h3",
                error_type="shell_nonzero_exit",
            ),
            _fact("tool_call", tool_name_canonical="file_read", tool_call_input_hash="h4"),
        ]
        detected, _ = stuck_loop_check(facts)
        assert detected is False


# ---------------------------------------------------------------------------
# stuck_loop_check — interleaving + mixed-rule cases
# ---------------------------------------------------------------------------


class TestStuckLoopMixed:
    """Independence of the two rules + the input length floor."""

    def test_below_threshold_returns_immediately(self) -> None:
        facts = [
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="h"),
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="h"),
        ]
        # Below threshold of 3 — early return.
        detected, _ = stuck_loop_check(facts)
        assert detected is False

    def test_empty_input(self) -> None:
        detected, tool = stuck_loop_check([])
        assert detected is False
        assert tool is None

    def test_alternating_tools_no_trip(self) -> None:
        """Mixed bag (shell, file_read, shell, file_read) — individual
        tools repeat but never consecutively."""
        facts = [
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="h1"),
            _fact("tool_call", tool_name_canonical="file_read", tool_call_input_hash="h2"),
            _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="h1"),
            _fact("tool_call", tool_name_canonical="file_read", tool_call_input_hash="h2"),
        ]
        detected, _ = stuck_loop_check(facts)
        assert detected is False

    def test_rule1_trips_before_rule2_when_both_present(self) -> None:
        """Identical-input streak appears before bash-error streak in
        the trailing window — rule 1 wins because the per-rule scan
        runs rule 1 first."""
        facts = [
            _fact("tool_call", tool_name_canonical="search", tool_call_input_hash="ident"),
            _fact("tool_call", tool_name_canonical="search", tool_call_input_hash="ident"),
            _fact("tool_call", tool_name_canonical="search", tool_call_input_hash="ident"),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="a",
                error_type="shell_nonzero_exit",
            ),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="b",
                error_type="shell_nonzero_exit",
            ),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="c",
                error_type="shell_nonzero_exit",
            ),
        ]
        detected, tool = stuck_loop_check(facts)
        assert detected is True
        assert tool == "search"

    def test_only_rule2_present_returns_shell(self) -> None:
        """No identical-input streak, but a shell-error streak — rule 2
        catches it after rule 1 returns false."""
        facts = [
            _fact("tool_call", tool_name_canonical="search", tool_call_input_hash="h1"),
            _fact("tool_call", tool_name_canonical="search", tool_call_input_hash="h2"),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="a",
                error_type="tool_error",
            ),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="b",
                error_type="tool_error",
            ),
            _fact(
                "tool_call",
                tool_name_canonical="shell",
                tool_call_input_hash="c",
                error_type="tool_error",
            ),
        ]
        detected, tool = stuck_loop_check(facts)
        assert detected is True
        assert tool == "shell"


# ---------------------------------------------------------------------------
# Parametrised: streak length boundary
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "expected_detected"),
    [
        (1, False),
        (2, False),
        (3, True),
        (5, True),
        (10, True),
    ],
)
def test_identical_streak_length_boundary(count: int, expected_detected: bool) -> None:
    """The detector trips at exactly 3 — one below is clean, one at is dirty."""
    facts = [
        _fact("tool_call", tool_name_canonical="shell", tool_call_input_hash="abc")
        for _ in range(count)
    ]
    detected, _ = stuck_loop_check(facts)
    assert detected is expected_detected
